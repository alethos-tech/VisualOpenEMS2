"""Read a native CST Studio Suite ``.cst`` project (Variant B).

A ``.cst`` file written by CST 2020 or later is a ZIP archive whose record
signatures are renamed (``DE`` instead of ``PK``) and whose headers carry four
extra time-stamp bytes.  Nothing in it is encrypted: the members are plain
deflate streams.  This module

1. unpacks the container (central directory first, CRC-checked),
2. reads the modelling history (``Model/3D/ModelHistory.json``, or the VBA
   text in ``Model/3D/Model.mod`` for projects without it): units, frequency
   range, background, boundaries, mesh settings, ports, transforms, materials
   and CST-native bricks,
3. tessellates the STEP geometry CST keeps inside the project via FreeCADCmd,
   restores the CST solid names and applies the history's translations,

and writes the result as a standard CST *export package* (``manifest.json`` plus
one STL per solid).  :func:`app.freecad_io.cst_import.inspect_cst_package`
then treats it exactly like a package exported by the CST macro, so the
import dialog, the port inference and the project merge are shared.

Everything the reader cannot find in the file is filled in with a stated
assumption.  Each fact is recorded with its provenance (``read``,
``assumed``, ``missing`` or ``ignored``) in ``cst_native_report.json`` and shown
in the import dialog, so nothing is silently guessed.

Personal data is not propagated: the archive comment (it carries a licence
string), the translator logs (user and machine names) and the original
import paths are never copied into the report; only file base names are.
"""

from __future__ import annotations

import ast
import json
import math
import operator
import re
import shutil
import struct
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np

NATIVE_REPORT_NAME = "cst_native_report.json"

# Status keys of a fact; the dialog shows them as labels.
READ, ASSUMED, MISSING, IGNORED = "read", "assumed", "missing", "ignored"

#: Upper bound on the unpacked size, a guard against a malformed archive.
MAX_UNPACKED_BYTES = 2 * 1024**3
#: Length given to a zero-thickness CST port plane, as a fraction of the
#: picked solid's depth along the port axis, capped at PORT_LENGTH_MAX_MM.
PORT_LENGTH_FRACTION = 0.25
PORT_LENGTH_MAX_MM = 0.5
#: FreeCAD linear deflection for the STEP tessellation (mm).
TESSELLATION_DEFLECTION_MM = 0.02

_OLE_MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")
_LOCAL_SIGS = (b"DE\x03\x04", b"PK\x03\x04")
_CENTRAL_SIGS = (b"DE\x01\x02", b"PK\x01\x02")
_EOCD_SIGS = (b"PK\x05\x06", b"DE\x05\x06")

_LENGTH_TO_MM = {
    "m": 1000.0, "cm": 10.0, "mm": 1.0, "um": 1e-3, "nm": 1e-6,
    "in": 25.4, "inch": 25.4, "mil": 0.0254, "ft": 304.8,
}
_FREQ_TO_GHZ = {"hz": 1e-9, "khz": 1e-6, "mhz": 1e-3, "ghz": 1.0, "thz": 1e3, "phz": 1e6}


class CstNativeError(RuntimeError):
    """The file is not a ``.cst`` project this reader understands."""


# --------------------------------------------------------------------------- #
# Facts (provenance of every value shown to the user)
# --------------------------------------------------------------------------- #
@dataclass
class CstFact:
    group: str
    item: str
    value: str
    status: str = READ
    note: str = ""


@dataclass
class _Port:
    number: int
    label: str = ""
    lo: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    hi: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    picked_solid: str = ""
    modes: int = 1
    orientation: str = ""
    coordinates: str = ""

    @property
    def name(self) -> str:
        return self.label or str(self.number)


@dataclass
class _Model:
    unit: str = "mm"
    unit_read: bool = False
    freq_ghz: tuple[float, float] | None = None
    background: dict[str, str] = field(default_factory=dict)
    boundary: dict[str, str] = field(default_factory=dict)
    mesh: dict[str, str] = field(default_factory=dict)
    solver: str = ""
    template: str = ""
    step_imports: list[str] = field(default_factory=list)
    ports: list[_Port] = field(default_factory=list)
    #: (kind, targets, vector expressions, caption)
    transforms: list[tuple[str, list[str], list[str], str]] = field(default_factory=list)
    materials: dict[str, dict[str, str]] = field(default_factory=dict)
    solid_material: dict[str, str] = field(default_factory=dict)
    bricks: list[dict[str, Any]] = field(default_factory=list)
    deleted: set[str] = field(default_factory=set)
    renamed: dict[str, str] = field(default_factory=dict)
    parameters: dict[str, float] = field(default_factory=dict)
    parameter_exprs: dict[str, str] = field(default_factory=dict)
    unhandled: list[str] = field(default_factory=list)
    history_steps: int = 0


# --------------------------------------------------------------------------- #
# 1. Container
# --------------------------------------------------------------------------- #
def _safe_member(name: str) -> str | None:
    member = name.replace("\\", "/").lstrip("/")
    parts = [p for p in member.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." or ":" in p for p in parts):
        return None
    return "/".join(parts)


def _inflate(blob: bytes, method: int) -> bytes:
    if method == 0:
        return blob
    if method == 8:
        return zlib.decompressobj(-15).decompress(blob)
    raise CstNativeError(f"unsupported compression method {method}")


def _members_from_central(data: bytes) -> list[tuple[str, int, int, int, int, int]] | None:
    """Return ``(name, method, crc, csize, usize, local_offset)`` from the central directory."""
    eocd = max(data.rfind(sig) for sig in _EOCD_SIGS)
    if eocd < 0 or eocd + 22 > len(data):
        return None
    _sig, _d, _cd, _n, total, _size, offset, _clen = struct.unpack_from("<4sHHHHIIH", data, eocd)
    out = []
    pos = offset
    for _ in range(total):
        sig = data[pos : pos + 4]
        if sig not in _CENTRAL_SIGS:
            return None
        if sig == b"PK\x01\x02":  # standard 46-byte record
            (method, crc, csize, usize, nlen, xlen, clen, off) = (
                struct.unpack_from("<H", data, pos + 10)[0],
                *struct.unpack_from("<III", data, pos + 16),
                *struct.unpack_from("<HHH", data, pos + 28),
                struct.unpack_from("<I", data, pos + 42)[0],
            )
            head = 46
        else:  # CST: 50-byte record (8 time-stamp bytes instead of 4)
            method = struct.unpack_from("<H", data, pos + 10)[0]
            crc, csize, usize = struct.unpack_from("<III", data, pos + 20)
            nlen, xlen, clen = struct.unpack_from("<HHH", data, pos + 32)
            off = struct.unpack_from("<I", data, pos + 46)[0]
            head = 50
        name = data[pos + head : pos + head + nlen].decode("utf-8", "replace")
        out.append((name, method, crc, csize, usize, off))
        pos += head + nlen + xlen + clen
    return out


def _local_data_start(data: bytes, offset: int) -> int:
    sig = data[offset : offset + 4]
    if sig == b"PK\x03\x04":
        nlen, xlen = struct.unpack_from("<HH", data, offset + 26)
        return offset + 30 + nlen + xlen
    if sig == b"DE\x03\x04":
        nlen, xlen = struct.unpack_from("<HH", data, offset + 30)
        return offset + 34 + nlen + xlen
    raise CstNativeError(f"no local header at offset {offset}")


def _members_by_scan(data: bytes) -> list[tuple[str, int, int, int, int, int]]:
    """Fallback for a damaged central directory: walk the local headers."""
    out = []
    pos = data.find(b"DE\x03\x04")
    while pos >= 0:
        method = struct.unpack_from("<H", data, pos + 8)[0]
        crc, csize, usize = struct.unpack_from("<III", data, pos + 18)
        nlen = struct.unpack_from("<H", data, pos + 30)[0]
        name = data[pos + 34 : pos + 34 + nlen].decode("utf-8", "replace")
        out.append((name, method, crc, csize, usize, pos))
        pos = data.find(b"DE\x03\x04", _local_data_start(data, pos) + csize)
    return out


def unpack_cst(path: str | Path, dest: str | Path, warnings: list[str] | None = None) -> list[str]:
    """Unpack a ``.cst`` container into ``dest``; return the member names written."""
    warnings = warnings if warnings is not None else []
    data = Path(path).read_bytes()
    if data[:8] == _OLE_MAGIC:
        raise CstNativeError(
            "This .cst file uses the pre-2020 OLE container. Open and save it once "
            "in CST 2020 or later, or export a CST package with the macro."
        )
    if data[:4] not in _LOCAL_SIGS:
        raise CstNativeError("not a CST project: unknown container signature")
    members = _members_from_central(data)
    if members is None:
        warnings.append("CST container: central directory unreadable; scanned local headers.")
        members = _members_by_scan(data)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    total = 0
    for name, method, crc, csize, usize, offset in members:
        safe = _safe_member(name)
        if safe is None or name.endswith("/"):
            continue
        total += usize
        if total > MAX_UNPACKED_BYTES:
            raise CstNativeError("CST container unpacks to more than 2 GiB; aborted")
        try:
            start = _local_data_start(data, offset)
            blob = _inflate(data[start : start + csize], method)
        except (CstNativeError, zlib.error, struct.error) as exc:
            warnings.append(f"CST container: member {safe} not readable ({exc}).")
            continue
        if (zlib.crc32(blob) & 0xFFFFFFFF) != crc:
            warnings.append(f"CST container: CRC mismatch in {safe}; member skipped.")
            continue
        target = dest / safe
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(blob)
        written.append(safe)
    return written


# --------------------------------------------------------------------------- #
# 2. History (CST VBA)
# --------------------------------------------------------------------------- #
_KNOWN_OBJECTS = {
    "units", "solver", "background", "boundary", "mesh", "fdsolver", "meshsettings",
    "meshadaption3d", "step", "pick", "port", "transform", "material", "solid", "brick",
    "plot", "postprocess1d", "farfieldplot", "thermalsolver", "component",
}
_TOKEN = re.compile(r'"((?:[^"]|"")*)"|([^\s,()]+)')


def _strip_comment(text: str) -> str:
    """Drop a trailing VBA comment (an apostrophe outside a string literal)."""
    quoted = False
    for i, ch in enumerate(text):
        if ch == '"':
            quoted = not quoted
        elif ch == "'" and not quoted:
            return text[:i]
    return text


def _args(text: str) -> list[str]:
    out = []
    for m in _TOKEN.finditer(_strip_comment(text)):
        quoted, bare = m.groups()
        out.append(quoted.replace('""', '"') if quoted is not None else bare)
    return out


def _blocks(lines: list[str]) -> list[tuple[str, list[tuple[str, list[str]]]]]:
    """Split VBA into ``(object, [(method, args)])``; single statements become one-call blocks."""
    out: list[tuple[str, list[tuple[str, list[str]]]]] = []
    current: tuple[str, list[tuple[str, list[str]]]] | None = None
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("'"):
            continue
        low = line.lower()
        if low.startswith("with "):
            current = (line[5:].strip(), [])
            continue
        if low.startswith("end with"):
            if current is not None:
                out.append(current)
            current = None
            continue
        if current is not None and line.startswith("."):
            m = re.match(r"\.(\w+)\s*(.*)$", line)
            if m:
                current[1].append((m.group(1), _args(m.group(2))))
            continue
        m = re.match(r"([\w.]+?)\.(\w+)\s*\(?(.*?)\)?\s*$", line) or re.match(r"(\w+)()\s*\((.*)\)\s*$", line)
        if m:
            out.append((m.group(1), [(m.group(2), _args(m.group(3)))]))
    return out


_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow}
_FUN: dict[str, Callable[..., float]] = {
    "sqr": math.sqrt, "sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "atn": math.atan, "atan": math.atan, "abs": abs, "exp": math.exp, "log": math.log,
}


def evaluate(expr: str, params: dict[str, float]) -> float:
    """Evaluate a CST parameter expression (arithmetic, parameters, a few functions)."""
    text = str(expr).strip().replace("^", "**")
    lowered = {k.lower(): v for k, v in params.items()}
    lowered.setdefault("pi", math.pi)

    def ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
            return float(_BIN[type(node.op)](ev(node.left), ev(node.right)))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            v = ev(node.operand)
            return -v if isinstance(node.op, ast.USub) else v
        if isinstance(node, ast.Name) and node.id.lower() in lowered:
            return float(lowered[node.id.lower()])
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id.lower() in _FUN and len(node.args) == 1):
            return float(_FUN[node.func.id.lower()](ev(node.args[0])))
        raise ValueError(f"unsupported expression: {expr!r}")

    return ev(ast.parse(text, mode="eval"))


def _history_steps(root: Path) -> list[tuple[str, list[str]]]:
    hist = root / "Model" / "3D" / "ModelHistory.json"
    if hist.is_file():
        data = json.loads(hist.read_text(encoding="utf-8-sig"))
        steps = []
        for entry in data.get("history", []):
            code = entry.get("code") or entry.get("content") or []
            if isinstance(code, str):
                code = code.splitlines()
            if entry.get("type", "vba") == "vba" and not entry.get("hidden", False):
                steps.append((str(entry.get("caption", "")), [str(c) for c in code]))
        return steps
    mod = root / "Model" / "3D" / "Model.mod"
    if not mod.is_file():
        return []
    steps: list[tuple[str, list[str]]] = []
    caption, body = "template", []
    for line in mod.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("'@ "):
            steps.append((caption, body))
            caption, body = line[3:].strip(), []
        elif not line.startswith("'[VERSION]"):
            body.append(line)
    steps.append((caption, body))
    return steps


def _vec(args: list[str], model: _Model) -> list[float] | None:
    try:
        return [evaluate(a, model.parameters) for a in args[:2]]
    except ValueError:
        return None


def parse_history(root: Path) -> _Model:
    """Read the CST modelling history into a :class:`_Model`."""
    model = _Model()
    params = root / "Model" / "Parameters.json"
    if params.is_file():
        for p in json.loads(params.read_text(encoding="utf-8-sig")).get("parameters", []):
            name = str(p.get("name", "")).strip()
            if not name:
                continue
            model.parameter_exprs[name] = str(p.get("expr", p.get("value", "")))
            try:
                model.parameters[name] = float(str(p.get("value", "nan")))
            except ValueError:
                pass
    hist = root / "Model" / "3D" / "ModelHistory.json"
    if hist.is_file():
        general = json.loads(hist.read_text(encoding="utf-8-sig")).get("general", {})
        if general.get("length"):
            model.unit, model.unit_read = str(general["length"]).lower(), True
        freq = general.get("frequency") or {}
        try:
            k = _FREQ_TO_GHZ[str(freq.get("unit", "GHz")).lower()]
            model.freq_ghz = (float(freq["minimum"]) * k, float(freq["maximum"]) * k)
        except (KeyError, ValueError):
            pass
    freq_unit = "ghz"
    last_pick = ""
    steps = _history_steps(root)
    model.history_steps = len(steps)
    for caption, code in steps:
        if caption.lower().startswith("use template:"):
            model.template = caption.split(":", 1)[1].strip()
        handled = False
        for obj, calls in _blocks(code):
            o = obj.lower()
            handled = handled or o in _KNOWN_OBJECTS or obj == "ChangeSolverType"
            if o == "units":
                for meth, a in calls:
                    if meth.lower() == "setunit" and len(a) >= 2:
                        if a[0].lower() == "length":
                            model.unit, model.unit_read = a[1].lower(), True
                        elif a[0].lower() == "frequency":
                            freq_unit = a[1].lower()
                    elif meth.lower() == "geometry" and a:
                        model.unit, model.unit_read = a[0].lower(), True
                    elif meth.lower() == "frequency" and a:
                        freq_unit = a[0].lower()
            elif o == "solver" and calls[0][0].lower() == "frequencyrange":
                rng = _vec(calls[0][1], model)
                if rng:
                    k = _FREQ_TO_GHZ.get(freq_unit, 1.0)
                    model.freq_ghz = (rng[0] * k, rng[1] * k)
            elif o == "background":
                model.background.update({m: (a[0] if a else "") for m, a in calls})
            elif o == "boundary":
                model.boundary.update({m: (a[0] if a else "") for m, a in calls})
            elif o in ("mesh", "fdsolver", "meshsettings", "meshadaption3d"):
                mtype = ""
                for m, a in calls:
                    ml = m.lower()
                    if ml == "setmeshtype" and a:
                        mtype = a[0]
                    elif ml == "set" and len(a) >= 2:
                        model.mesh[f"{obj}[{mtype}].{a[0]}" if mtype else f"{obj}.{a[0]}"] = a[1]
                    elif ml not in ("reset", "create"):
                        model.mesh[f"{obj}.{m}"] = a[0] if a else ""
            elif obj == "ChangeSolverType":
                model.solver = calls[0][1][0] if calls[0][1] else ""
            elif o == "step":
                for m, a in calls:
                    if m.lower() == "filename" and a:
                        model.step_imports.append(Path(a[0].lstrip("*").replace("\\", "/")).name)
            elif o == "pick":
                for m, a in calls:
                    if m.lower().startswith("pick") and a and ":" in a[0]:
                        last_pick = a[0]
                    elif m.lower() == "clearallpicks":
                        last_pick = ""
            elif o == "port":
                model.ports.append(_parse_port(calls, last_pick, model))
            elif o == "transform":
                _parse_transform(calls, caption, model)
            elif o == "material":
                props = {m: (a[0] if a else "") for m, a in calls if m.lower() != "create"}
                if props.get("Name"):
                    folder = props.get("Folder", "")
                    full = f"{folder}/{props['Name']}" if folder else props["Name"]
                    model.materials[full] = props
            elif o == "solid":
                for m, a in calls:
                    ml = m.lower()
                    if ml == "changematerial" and len(a) >= 2:
                        model.solid_material[a[0]] = a[1]
                    elif ml == "delete" and a:
                        model.deleted.add(a[0])
                    elif ml == "rename" and len(a) >= 2:
                        model.renamed[a[0]] = a[1]
                    else:
                        model.unhandled.append(caption)
            elif o == "brick":
                props = {m: a for m, a in calls}
                model.bricks.append(props)
        if not handled and caption and code:
            model.unhandled.append(caption)
    return model


def _parse_port(calls: list[tuple[str, list[str]]], picked: str, model: _Model) -> _Port:
    props = {m.lower(): a for m, a in calls}
    port = _Port(number=int(float((props.get("portnumber") or ["0"])[0] or 0)))
    port.label = (props.get("label") or [""])[0]
    port.modes = int(float((props.get("numberofmodes") or ["1"])[0] or 1))
    port.orientation = (props.get("orientation") or [""])[0]
    port.coordinates = (props.get("coordinates") or [""])[0]
    port.picked_solid = picked.split(",")[0]
    lo, hi = [0.0] * 3, [0.0] * 3
    for i, ax in enumerate("xyz"):
        rng = _vec(props.get(f"{ax}range", ["0", "0"]), model) or [0.0, 0.0]
        add = _vec(props.get(f"{ax}rangeadd", ["0", "0"]), model) or [0.0, 0.0]
        lo[i] = min(rng) - add[0]
        hi[i] = max(rng) + add[1]
    port.lo, port.hi = lo, hi
    return port


def _parse_transform(calls: list[tuple[str, list[str]]], caption: str, model: _Model) -> None:
    targets: list[str] = []
    vector: list[str] = []
    kind = ""
    multiple = False
    for m, a in calls:
        ml = m.lower()
        if ml in ("name", "addname") and a:
            targets.append(a[0])
        elif ml == "vector":
            vector = a[:3]
        elif ml == "transform" and len(a) >= 2:
            kind = a[1].lower()
        elif ml == "multipleobjects" and a:
            multiple = a[0].lower() == "true"
    if multiple:
        kind = f"{kind} (copy)"
    model.transforms.append((kind, targets, vector, caption))


# --------------------------------------------------------------------------- #
# 3. Geometry
# --------------------------------------------------------------------------- #
def step_solid_names(step_path: Path) -> list[str]:
    """CST solid names (``component:solid``) in STEP order."""
    text = step_path.read_text(encoding="latin-1", errors="replace")
    names = re.findall(r"(?:MANIFOLD_SOLID_BREP|BREP_WITH_VOIDS|SHELL_BASED_SURFACE_MODEL)\s*\(\s*'([^']*)'", text)
    return [n.replace("|", ":") for n in names]


def _box_triangles(lo: list[float], hi: list[float]) -> np.ndarray:
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    v = np.array([[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
                  [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]])
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
             (2, 3, 7), (2, 7, 6), (1, 2, 6), (1, 6, 5), (0, 4, 7), (0, 7, 3)]
    return np.array([[v[a], v[b], v[c]] for a, b, c in faces], dtype=float)


def _write_stl(tris, path: Path) -> None:
    from app.csxcad_builder.triangle_mesh import write_binary_stl

    write_binary_stl(path, tris)


# --------------------------------------------------------------------------- #
# 4. Conversion to an export package
# --------------------------------------------------------------------------- #
def _f(v: float) -> str:
    return f"{v:.6g}"


def _boundary_map(value: str) -> tuple[str, str]:
    """Map a CST boundary to the manifest vocabulary; return ``(kind, status)``."""
    text = value.strip().lower()
    if text in ("electric", "pec"):
        return "PEC", READ
    if text in ("magnetic", "pmc"):
        return "PMC", READ
    if text in ("expanded open", "open", "open (add space)", "open add space"):
        return "PML", ASSUMED
    return "", IGNORED


def convert_cst_project(
    cst_path: str | Path,
    out_dir: str | Path,
    freecad_cmd: str | Path | None,
    warnings: list[str] | None = None,
) -> Path:
    """Convert ``cst_path`` into an export package in ``out_dir``; return the manifest path."""
    warnings = warnings if warnings is not None else []
    cst_path = Path(cst_path)
    out = Path(out_dir)
    if out.exists():
        shutil.rmtree(out, ignore_errors=True)
    raw = out / "_cst"
    unpack_cst(cst_path, raw, warnings)
    model = parse_history(raw)
    facts: list[CstFact] = []
    add = lambda *a, **k: facts.append(CstFact(*a, **k))  # noqa: E731 - local shorthand

    version = ""
    hist = raw / "Model" / "3D" / "ModelHistory.json"
    if hist.is_file():
        version = str(json.loads(hist.read_text(encoding="utf-8-sig")).get("general", {}).get("version", ""))
    add("Project", "CST version", version or "unknown", READ if version else MISSING)
    add("Project", "History steps", str(model.history_steps))
    if model.template:
        add("Project", "Template", model.template, READ,
            "the template itself is not stored in the .cst, only the commands it put in the history")

    # --- units ---------------------------------------------------------------
    unit = model.unit if model.unit in _LENGTH_TO_MM else "mm"
    to_mm = _LENGTH_TO_MM[unit]
    add("Units", "Length", unit, READ if model.unit_read else ASSUMED)

    # --- parameters ------------------------------------------------------------
    for name, expr in model.parameter_exprs.items():
        val = model.parameters.get(name)
        add("Parameters", name, f"{expr} = {_f(val)}" if val is not None else expr,
            READ if val is not None else MISSING)

    # --- frequency -------------------------------------------------------------
    if model.freq_ghz:
        add("Frequency", "Range", f"{_f(model.freq_ghz[0])} – {_f(model.freq_ghz[1])} GHz")
    else:
        add("Frequency", "Range", "not set", MISSING, "project value kept")

    # --- solver and mesh (informational: openEMS meshes differently) ----------
    add("Solver", "Type", model.solver or "not set", READ if model.solver else MISSING,
        "Time Domain corresponds to FDTD (openEMS)" if "time" in model.solver.lower() else "")
    add("Solver", "Excitation", "not in file", MISSING,
        "VisualOpenEMS Gaussian pulse over the frequency range")
    for key, val in model.mesh.items():
        add("Mesh (CST)", key, val, IGNORED, "for information only; the openEMS grid is generated afresh")
    add("Mesh (CST)", "Cells per wavelength", "not in file", MISSING,
        "set in the CST template or default; VisualOpenEMS mesh settings kept")
    add("Mesh (CST)", "Mesh lines / cell count", "not in file", MISSING,
        "CST keeps them in the Result folder next to the .cst")

    # --- boundaries and background --------------------------------------------
    boundaries: dict[str, str] = {}
    for side in ("Xmin", "Xmax", "Ymin", "Ymax", "Zmin", "Zmax"):
        cst_val = model.boundary.get(side, "")
        if not cst_val:
            add("Boundaries", side, "not set", MISSING, "project value kept")
            continue
        kind, status = _boundary_map(cst_val)
        if kind:
            boundaries[side.lower()] = kind
        add("Boundaries", side, f"{cst_val} → {kind or 'unchanged'}" + (" (8 cells)" if kind == "PML" else ""),
            status, "CST 'open' corresponds to a PML in openEMS" if kind == "PML" else "")
    for ax in "XYZ":
        sym = model.boundary.get(f"{ax}symmetry", "")
        if sym and sym.lower() != "none":
            add("Boundaries", f"{ax} symmetry", sym, IGNORED, "set it by hand in the symmetry settings")
        elif sym:
            add("Boundaries", f"{ax} symmetry", "none")
    bg_type = model.background.get("Type", "")
    if bg_type:
        add("Background", "Type", f"{bg_type}, εr={model.background.get('Epsilon', '1')}, "
            f"µr={model.background.get('Mu', '1')}",
            READ if bg_type.lower() == "normal" else IGNORED)
    spaces = [model.background.get(f"{a}{s}Space", "") for a in "XYZ" for s in ("min", "max")]
    if any(spaces):
        add("Background", "Extra space", ", ".join(s or "0" for s in spaces) + f" {unit}", READ,
            "CST adds its own space for 'open'; VisualOpenEMS applies its clearance rule")

    # --- geometry: STEP solids --------------------------------------------------
    geo_dir = out / "stl"
    geo_dir.mkdir(parents=True, exist_ok=True)
    objects: list[dict[str, Any]] = []
    solids: dict[str, Any] = {}  # CST name -> triangles (mm)
    steps = sorted((raw / "Model" / "3D").glob("*.stp")) + sorted((raw / "Model" / "3D").glob("*.step"))
    for name in model.step_imports:
        add("Geometry", "STEP import", name)
    if freecad_cmd and not Path(freecad_cmd).is_file():
        from app.platform_tools import default_freecad_cmd

        found = default_freecad_cmd()
        if found.is_file():
            add("Geometry", "FreeCADCmd", str(found), ASSUMED,
                "the path in Settings does not exist; an installed version was found")
            freecad_cmd = found
    if steps and freecad_cmd:
        from app.freecad_io.freecad_mesh import tessellate_cad_to_meshes

        for step in steps:
            names = step_solid_names(step)
            res = tessellate_cad_to_meshes(
                step, freecad_cmd, out / "_tess" / step.stem,
                linear_deflection=TESSELLATION_DEFLECTION_MM, timeout=900, analytic=False,
            )
            warnings.extend(res.warnings)
            if len(res.objects) == len(names):
                labels = names
                add("Geometry", step.name, f"{len(names)} solids, names from STEP")
            else:
                labels = [o.name for o in res.objects]
                add("Geometry", step.name,
                    f"{len(res.objects)} solids (STEP lists {len(names)})", ASSUMED,
                    "names from FreeCAD; mapping to CST names uncertain")
            for obj, label in zip(res.objects, labels):
                if obj.npy_path:
                    solids[label] = np.load(obj.npy_path).astype(float)
    elif steps:
        add("Geometry", "STEP", f"{len(steps)} file(s)", MISSING,
            "FreeCADCmd not found (Settings → Paths); geometry not tessellated")
    else:
        add("Geometry", "STEP", "no embedded STEP file", MISSING)

    for brick in model.bricks:
        try:
            name = f"{brick['Component'][0]}:{brick['Name'][0]}"
            lo = [0.0] * 3
            hi = [0.0] * 3
            for i, ax in enumerate("XYZ"):
                rng = _vec(brick[f"{ax}range"], model)
                if rng is None:
                    raise ValueError(ax)
                lo[i], hi[i] = min(rng) * to_mm, max(rng) * to_mm
            solids[name] = _box_triangles(lo, hi)
            if brick.get("Material"):
                model.solid_material.setdefault(name, brick["Material"][0])
            add("Geometry", name, "CST brick", READ)
        except (KeyError, IndexError, ValueError):
            add("Geometry", "Brick", str(brick.get("Name", ["?"])[0]), IGNORED,
                "dimensions could not be evaluated")

    for old, new in model.renamed.items():
        if old in solids:
            solids[new] = solids.pop(old)
    for gone in model.deleted:
        solids.pop(gone, None)

    # --- transforms ---------------------------------------------------------------
    port_shift: dict[str, list[float]] = {}
    for kind, targets, vector, caption in model.transforms:
        if kind != "translate":
            add("Transforms", caption, kind or "unknown", IGNORED,
                "only translations are applied")
            continue
        try:
            shift = [evaluate(e, model.parameters) * to_mm for e in vector]
        except ValueError as exc:
            add("Transforms", caption, str(exc), IGNORED)
            continue
        names = []
        for target in targets:
            kind_, _, name = target.partition("$")
            if kind_ == "solid" and name in solids:
                solids[name] = solids[name] + np.asarray(shift)
                names.append(name)
            elif kind_ == "port":
                port_shift[name.removeprefix("port")] = [
                    a + b for a, b in zip(port_shift.get(name.removeprefix("port"), [0.0] * 3), shift)
                ]
                names.append(name)
        add("Transforms", caption,
            f"translation ({', '.join(_f(s) for s in shift)}) mm applied to {', '.join(names) or '—'}")

    # --- materials ----------------------------------------------------------------
    materials: list[dict[str, Any]] = []
    for full, props in model.materials.items():
        mtype = props.get("Type", "Normal").lower()
        entry: dict[str, Any] = {"name": full}
        if mtype == "pec":
            entry["kind"] = "pec"
        elif mtype == "lossy metal":
            entry.update(kind="conducting_sheet", kappa=float(props.get("Sigma", props.get("Kappa", "5.8e7")) or 5.8e7))
        else:
            entry.update(kind="dielectric", epsilon=float(props.get("Epsilon", "1") or 1),
                         permeability=float(props.get("Mu", "1") or 1),
                         kappa=float(props.get("Kappa", "0") or 0),
                         tand=float(props.get("TanD", "0") or 0))
        materials.append(entry)
        add("Materials", full, entry["kind"])

    for name, tris in solids.items():
        stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("._") or "solid"
        stl = geo_dir / f"{stem}.stl"
        _write_stl(tris, stl)
        mat = model.solid_material.get(name, "")
        if not mat:
            mat = "PEC"
            add("Materials", name, "PEC", ASSUMED,
                "the .cst assigns no material to this solid (CST default for a STEP import)")
        else:
            add("Materials", name, mat)
        pts = tris.reshape(-1, 3)
        objects.append({
            "name": name, "file": f"stl/{stl.name}", "material": mat,
            "component": name.split(":", 1)[0] if ":" in name else "",
            "bounds_min": pts.min(axis=0).tolist(), "bounds_max": pts.max(axis=0).tolist(),
        })
    if not any(m["name"].lower() == "pec" for m in materials):
        materials.append({"name": "PEC", "kind": "pec"})

    # --- ports --------------------------------------------------------------------
    ports: list[dict[str, Any]] = []
    centre_all = None
    if solids:
        allp = np.concatenate([t.reshape(-1, 3) for t in solids.values()])
        centre_all = 0.5 * (allp.min(axis=0) + allp.max(axis=0))
    for i, port in enumerate(sorted(model.ports, key=lambda p: p.number)):
        shift = port_shift.get(str(port.number), [0.0] * 3)
        lo = [v * to_mm + s for v, s in zip(port.lo, shift)]
        hi = [v * to_mm + s for v, s in zip(port.hi, shift)]
        ext = [h - l for l, h in zip(lo, hi)]
        axis = min(range(3), key=lambda k: ext[k])
        picked = port.picked_solid.split(",")[0].strip()
        sol = solids.get(picked)
        if sol is not None:
            pts = sol.reshape(-1, 3)
            centre = 0.5 * (pts[:, axis].min() + pts[:, axis].max())
            depth = float(pts[:, axis].max() - pts[:, axis].min())
            basis = f"pointing into the picked solid {picked}"
        else:
            centre = float(centre_all[axis]) if centre_all is not None else lo[axis] - 1.0
            depth = 2.0
            basis = "pointing to the model centre (no picked solid)"
        plane = lo[axis]
        sign = 1.0 if centre >= plane else -1.0
        length = min(PORT_LENGTH_MAX_MM, PORT_LENGTH_FRACTION * depth) if depth > 0 else PORT_LENGTH_MAX_MM
        start, stop = list(lo), list(hi)
        start[axis] = plane
        stop[axis] = plane + sign * length
        ports.append({
            "name": port.name, "type": "mode solver waveguide", "start": start, "stop": stop,
            "direction": "xyz"[axis], "excite": i == 0, "mode": "TE10", "modes": port.modes,
        })
        add("Ports", f"Port {port.name}",
            f"waveguide port, plane {'xyz'[axis]} = {_f(plane)} mm, "
            f"area {_f(ext[(axis + 1) % 3])} × {_f(ext[(axis + 2) % 3])} mm, {port.modes} mode(s)")
        add("Ports", f"Port {port.name} length/direction",
            f"{_f(length)} mm towards {'+' if sign > 0 else '−'}{'xyz'[axis]}", ASSUMED,
            f"CST ports have no length; {basis}")
    if ports:
        add("Ports", "Excitation", f"port {ports[0]['name']} excited, others passive", ASSUMED,
            "CST excites every port in turn; openEMS needs one run per excited port")
        add("Ports", "Type", "2-D mode-solver port (as in CST)", ASSUMED,
            "the opening and the mode are computed from the geometry in the port plane")

    for caption in sorted(set(model.unhandled)):
        add("History", caption, "not evaluated", IGNORED)

    manifest: dict[str, Any] = {
        "project": cst_path.stem,
        "units": {"geometry": "mm", "frequency": "GHz"},
        "objects": objects,
        "materials": materials,
        "ports": ports,
        "boundaries": boundaries,
        "pml_size": 8,
        "source": "native .cst",
    }
    if model.freq_ghz:
        manifest["frequency"] = {"start": model.freq_ghz[0], "stop": model.freq_ghz[1], "unit": "GHz"}
    manifest_path = out / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (out / NATIVE_REPORT_NAME).write_text(
        json.dumps([asdict(f) for f in facts], indent=2, ensure_ascii=False), encoding="utf-8"
    )
    shutil.rmtree(raw, ignore_errors=True)
    shutil.rmtree(out / "_tess", ignore_errors=True)
    return manifest_path


def load_native_report(root: str | Path) -> list[CstFact]:
    """Return the facts written next to a converted package (empty when absent)."""
    path = Path(root) / NATIVE_REPORT_NAME
    if not path.is_file():
        return []
    return [CstFact(**f) for f in json.loads(path.read_text(encoding="utf-8"))]


__all__ = [
    "ASSUMED", "IGNORED", "MISSING", "READ", "CstFact", "CstNativeError",
    "convert_cst_project", "evaluate", "load_native_report", "parse_history",
    "step_solid_names", "unpack_cst",
]
