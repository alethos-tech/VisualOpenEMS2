"""ODB++ product-model reader: sources, matrix, tools, attributes, netlists."""

from __future__ import annotations

import gzip
import shutil
import tarfile
import tempfile
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from app.odbpp.features import OdbFeature, OdbFeaturesFile, parse_features

COPPER_TYPES = frozenset({"SIGNAL", "POWER_GROUND", "MIXED"})


@dataclass
class OdbppLayerDef:
    name: str
    type: str = "SIGNAL"
    context: str = "BOARD"
    polarity: str = "POSITIVE"
    row: int = 0
    uid: str = ""
    add_type: str = ""
    start_name: str = ""
    end_name: str = ""
    dielectric_type: str = ""
    dielectric_name: str = ""
    form: str = "RIGID"
    cu_top: str = ""
    cu_bottom: str = ""
    ref: str = ""
    raw: dict[str, str] = field(default_factory=dict)

    @property
    def is_copper(self) -> bool:
        return self.context == "BOARD" and self.type in COPPER_TYPES

    @property
    def is_drill(self) -> bool:
        return self.type == "DRILL"

    @property
    def is_dielectric(self) -> bool:
        return self.type == "DIELECTRIC"

    @property
    def is_negative(self) -> bool:
        return self.polarity.upper() == "NEGATIVE"


@dataclass
class OdbppDrillTool:
    num: int
    type: str = "PLATED"
    type2: str = ""
    finish_size: float = -1.0
    drill_size: float = -1.0
    min_tol: float = 0.0
    max_tol: float = 0.0
    raw: dict[str, str] = field(default_factory=dict)


@dataclass
class OdbppStepRepeat:
    name: str = ""
    x: float = 0.0
    y: float = 0.0
    dx: float = 0.0
    dy: float = 0.0
    nx: int = 1
    ny: int = 1
    angle: float = 0.0
    flip: bool = False
    mirror: bool = False


@dataclass
class OdbppNetPoint:
    net_index: int
    net: str
    radius: float
    x: float
    y: float
    side: str = "T"
    width: float = 0.0
    height: float = 0.0
    epoint: str = ""
    exp: str = ""
    flags: set[str] = field(default_factory=set)
    ld: str = ""
    raw: list[str] = field(default_factory=list)


@dataclass
class OdbppNetlist:
    units: str = ""
    nets: dict[int, str] = field(default_factory=dict)
    points: list[OdbppNetPoint] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Archive/source helpers
# --------------------------------------------------------------------------- #
def _safe_member_parts(name: str) -> tuple[str, ...] | None:
    raw = str(name).replace("\\", "/")
    if raw.startswith("/") or raw.startswith("../") or "/../" in raw:
        return None
    parts = tuple(p for p in raw.split("/") if p and p != ".")
    if not parts or ".." in parts or ":" in parts[0]:
        return None
    return parts


def _extract_zip(path: Path, target: Path) -> None:
    target_resolved = target.resolve()
    with zipfile.ZipFile(path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            parts = _safe_member_parts(info.filename)
            if parts is None:
                continue
            dest = target.joinpath(*parts)
            try:
                dest_resolved = dest.resolve()
                if target_resolved not in dest_resolved.parents:
                    continue
            except OSError:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, dest.open("wb") as dst:
                shutil.copyfileobj(src, dst)


def _extract_tar(path: Path, target: Path) -> None:
    target_resolved = target.resolve()
    with tarfile.open(path, "r:*") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            parts = _safe_member_parts(member.name)
            if parts is None:
                continue
            dest = target.joinpath(*parts)
            try:
                if target_resolved not in dest.resolve().parents:
                    continue
            except OSError:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            source = tf.extractfile(member)
            if source is None:
                continue
            with source, dest.open("wb") as dst:
                shutil.copyfileobj(source, dst)


def _find_product_root(base: Path) -> Path:
    candidates: list[Path] = []

    def scan(folder: Path, depth: int) -> None:
        if depth > 2:
            return
        try:
            entries = list(folder.iterdir())
        except OSError:
            return
        for child in entries:
            if not child.is_dir() or child.name.startswith("__MACOSX"):
                continue
            if (child / "matrix" / "matrix").is_file():
                candidates.append(child)
            else:
                scan(child, depth + 1)

    if (base / "matrix" / "matrix").is_file():
        return base
    scan(base, 0)
    if not candidates:
        raise ValueError(
            "Not an ODB++ product model: matrix/matrix was not found."
        )
    candidates.sort(key=lambda p: (len(p.relative_to(base).parts), len(str(p))))
    return candidates[0]


@contextmanager
def open_product_root(source: str | Path) -> Iterator[tuple[Path, Path]]:
    """Yield ``(product_root, source_path)`` for a folder, ZIP or tar archive."""
    path = Path(source)
    if not path.exists():
        raise ValueError(f"ODB++ source not found: {path}")
    if path.is_dir():
        yield _find_product_root(path), path
        return
    if path.is_file() and path.name.lower() == "matrix":
        parent = path.parent
        if parent.name.lower() == "matrix" and (parent / "matrix").is_file():
            yield parent.parent, source
            return
    if not path.is_file():
        raise ValueError(f"ODB++ source is not a file or folder: {path}")
    temp_dir = Path(tempfile.mkdtemp(prefix="openems_odbpp_"))
    try:
        if zipfile.is_zipfile(path):
            _extract_zip(path, temp_dir)
        elif tarfile.is_tarfile(path):
            _extract_tar(path, temp_dir)
        else:
            raise ValueError(
                "ODB++ source must be a product-model folder, ZIP or tar archive "
                f"(got {path.name})."
            )
        yield _find_product_root(temp_dir), path
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def read_text_file(path: Path) -> str:
    """Read an ODB++ text file, transparently handling gzip compression."""
    data = path.read_bytes()
    if data[:2] == b"\x1f\x8b":
        try:
            data = gzip.decompress(data)
        except OSError:
            pass
    elif data[:2] == b"\x78\x9c" or data[:2] == b"\x78\xda":
        try:
            import zlib

            data = zlib.decompress(data)
        except Exception:  # noqa: BLE001
            pass
    return data.decode("utf-8-sig", errors="replace")


def _parse_key_value_blocks(
    text: str,
) -> tuple[dict[str, str], list[tuple[str, dict[str, str]]]]:
    """Parse structured text with ``NAME { KEY=VALUE }`` blocks."""
    globals_: dict[str, str] = {}
    blocks: list[tuple[str, dict[str, str]]] = []
    current: dict[str, str] | None = None
    current_name = ""
    pending = ""
    for raw in str(text).lstrip("\ufeff").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line == "{":
            if current is None:
                current = {}
                current_name = pending or "BLOCK"
                pending = ""
            continue
        if line == "}":
            if current is not None:
                blocks.append((current_name, current))
                current = None
                current_name = ""
            continue
        if "{" in line:
            head = line.split("{", 1)[0].strip()
            if current is not None:
                blocks.append((current_name, current))
            current = {}
            current_name = head or pending or "BLOCK"
            pending = ""
            rest = line.split("{", 1)[1].strip()
            if "}" in rest:
                # one-line block (not used by ODB++, tolerate it)
                part = rest.split("}", 1)[0].strip()
                if "=" in part:
                    k, v = part.split("=", 1)
                    current[k.strip()] = v.strip()
                blocks.append((current_name, current))
                current = None
                current_name = ""
            continue
        if "}" in line and current is not None:
            part = line.split("}", 1)[0].strip()
            if "=" in part:
                k, v = part.split("=", 1)
                current[k.strip()] = v.strip()
            blocks.append((current_name, current))
            current = None
            current_name = ""
            continue
        if "=" in line:
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if current is not None:
                current[key] = value
            else:
                globals_[key] = value
            continue
        # A bare token may be the header whose "{" is on the following line.
        if current is None:
            pending = line.strip()
    if current is not None:
        blocks.append((current_name, current))
    return globals_, blocks


def parse_attrlist(text: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    units = ""
    for raw in str(text).lstrip("\ufeff").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().lower()
        value = value.strip()
        if key == "units":
            units = value.upper()
        else:
            attrs[key] = value
    attrs["$units"] = units
    return attrs


def parse_matrix(text: str) -> tuple[list[dict[str, str]], list[OdbppLayerDef]]:
    _globals, blocks = _parse_key_value_blocks(text)
    steps: list[dict[str, str]] = []
    raw_layers: list[tuple[int, dict[str, str]]] = []
    for index, (name, payload) in enumerate(blocks):
        header = name.strip().upper()
        if header == "STEP":
            steps.append(payload)
        elif header == "LAYER":
            try:
                row = int(payload.get("ROW", "") or index + 1)
            except ValueError:
                row = index + 1
            raw_layers.append((row, payload))
    raw_layers.sort(key=lambda item: item[0])
    layers: list[OdbppLayerDef] = []
    for fallback_row, (row, data) in enumerate(raw_layers, start=1):
        layers.append(
            OdbppLayerDef(
                name=str(data.get("NAME", "") or f"layer_{row}").strip(),
                type=str(data.get("TYPE", "SIGNAL") or "SIGNAL").strip().upper(),
                context=str(data.get("CONTEXT", "BOARD") or "BOARD").strip().upper(),
                polarity=str(
                    data.get("POLARITY", "POSITIVE") or "POSITIVE"
                ).strip().upper(),
                row=row,
                uid=str(data.get("ID", "")).strip(),
                add_type=str(data.get("ADD_TYPE", "")).strip().upper(),
                start_name=str(data.get("START_NAME", "")).strip(),
                end_name=str(data.get("END_NAME", "")).strip(),
                dielectric_type=str(data.get("DIELECTRIC_TYPE", "")).strip().upper(),
                dielectric_name=str(data.get("DIELECTRIC_NAME", "")).strip(),
                form=str(data.get("FORM", "RIGID") or "RIGID").strip().upper(),
                cu_top=str(data.get("CU_TOP", "")).strip(),
                cu_bottom=str(data.get("CU_BOTTOM", "")).strip(),
                ref=str(data.get("REF", "")).strip(),
                raw=dict(data),
            )
        )
    return steps, layers


def parse_tools(text: str) -> tuple[str, dict[int, OdbppDrillTool]]:
    globals_, blocks = _parse_key_value_blocks(text)
    units = str(globals_.get("UNITS", "") or "").strip().upper()
    tools: dict[int, OdbppDrillTool] = {}
    for name, payload in blocks:
        if name.strip().upper() != "TOOLS":
            continue
        try:
            num = int(float(str(payload.get("NUM", "")).strip()))
        except (TypeError, ValueError):
            continue

        def num_field(key: str, default: float = -1.0) -> float:
            try:
                return float(str(payload.get(key, "")).strip())
            except (TypeError, ValueError):
                return default

        tools[num] = OdbppDrillTool(
            num=num,
            type=str(payload.get("TYPE", "PLATED") or "PLATED").strip().upper(),
            type2=str(payload.get("TYPE2", "")).strip().upper(),
            finish_size=num_field("FINISH_SIZE", -1.0),
            drill_size=num_field("DRILL_SIZE", -1.0),
            min_tol=num_field("MIN_TOL", 0.0),
            max_tol=num_field("MAX_TOL", 0.0),
            raw=dict(payload),
        )
    return units, tools


def parse_netlist(text: str) -> OdbppNetlist:
    out = OdbppNetlist()
    for raw in str(text).lstrip("\ufeff").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        upper = line.upper()
        if upper.startswith("UNITS="):
            value = upper.split("=", 1)[1].strip()
            if value in ("MM", "INCH"):
                out.units = value
            continue
        if line.startswith("H "):
            continue
        if line.startswith("$"):
            parts = line.split(None, 1)
            if len(parts) == 2:
                try:
                    serial = int(parts[0][1:])
                except ValueError:
                    continue
                out.nets[serial] = parts[1].strip()
            continue
        tokens = line.split()
        if len(tokens) < 6:
            continue
        try:
            net_index = int(tokens[0])
            radius = float(tokens[1])
            x = float(tokens[2])
            y = float(tokens[3])
        except ValueError:
            continue
        side = tokens[4].upper()[:1]
        pos = 5
        width = height = 0.0
        if pos + 1 < len(tokens):
            try:
                width = float(tokens[pos])
                height = float(tokens[pos + 1])
                pos += 2
            except ValueError:
                width = height = 0.0
        epoint = ""
        exp = ""
        if pos < len(tokens) and tokens[pos].lower() in ("e", "m"):
            epoint = tokens[pos].lower()
            pos += 1
        if pos < len(tokens) and tokens[pos].lower() in ("e", "c", "p", "s"):
            exp = tokens[pos].lower()
            pos += 1
        flags: set[str] = set()
        ld = ""
        for token in tokens[pos:]:
            low = token.lower()
            if low == "staggered":
                flags.add("staggered")
                continue
            if low.startswith("by=") or low.startswith("ld="):
                if low.startswith("ld="):
                    ld = token.split("=", 1)[1]
                continue
            if "=" in token:
                continue
            if low in ("v", "f", "t", "m", "x", "c", "e"):
                flags.add(low)
            else:
                try:
                    float(token)
                except ValueError:
                    flags.add(low)
        net_name = out.nets.get(net_index, "")
        if net_name.strip().upper() == "$NONE$":
            net_name = ""
        out.points.append(
            OdbppNetPoint(
                net_index=net_index,
                net=net_name,
                radius=radius,
                x=x,
                y=y,
                side=side,
                width=width,
                height=height,
                epoint=epoint,
                exp=exp,
                flags=flags,
                ld=ld,
                raw=tokens,
            )
        )
    return out


# --------------------------------------------------------------------------- #
# Product model
# --------------------------------------------------------------------------- #
class OdbppProduct:
    """Lazy access to the files of one ODB++ product model."""

    def __init__(self, root: Path, source: Path) -> None:
        self.root = Path(root)
        self.source = Path(source)
        self.name = self.source.stem or self.root.name
        self.units = "INCH"
        self.info: dict[str, str] = {}
        self.step_name = ""
        self.step_dir: Path | None = None
        self.step_header: dict[str, str] = {}
        self.step_repeats: list[OdbppStepRepeat] = []
        self.step_attrs: dict[str, str] = {}
        self.product_attrs: dict[str, str] = {}
        self.layers: list[OdbppLayerDef] = []
        self.matrix_steps: list[dict[str, str]] = []
        self.warnings: list[str] = []
        self._features_cache: dict[Path, OdbFeaturesFile] = {}
        self._attr_cache: dict[Path, dict[str, str]] = {}
        self._profile_cache: dict[Path, OdbFeaturesFile | None] = {}
        self._symbol_cache: dict[str, OdbFeaturesFile | None] = {}
        self._tools_cache: dict[Path, tuple[str, dict[int, OdbppDrillTool]]] = {}
        self._netlist_cache: OdbppNetlist | None = None
        self._discover()

    # -- filesystem -----------------------------------------------------
    def rel_path(self, relative: str | Path) -> Path | None:
        path = self.root / Path(relative)
        if path.is_file():
            return path
        # tolerate .gz / compressed suffixes on disk
        for suffix in (".gz", ".z"):
            candidate = path.with_name(path.name + suffix)
            if candidate.is_file():
                return candidate
        return None

    def read_text(self, relative: str | Path) -> str | None:
        path = self.rel_path(relative)
        if path is None:
            return None
        try:
            return read_text_file(path)
        except OSError:
            return None

    def _layer_dir(self, layer_name: str) -> Path | None:
        if self.step_dir is None:
            return None
        return self.step_dir / "layers" / layer_name

    def layer_attrlist(self, layer_name: str) -> dict[str, str]:
        folder = self._layer_dir(layer_name)
        if folder is None:
            return {}
        path = folder / "attrlist"
        return self._attrlist_for_path(path)

    def _attrlist_for_path(self, path: Path) -> dict[str, str]:
        key = path
        if key in self._attr_cache:
            return self._attr_cache[key]
        if not path.is_file():
            self._attr_cache[key] = {}
            return {}
        try:
            parsed = parse_attrlist(read_text_file(path))
        except OSError:
            parsed = {}
        self._attr_cache[key] = parsed
        return parsed

    # -- discovery ------------------------------------------------------
    def _discover(self) -> None:
        info_text = self.read_text("misc/info")
        if info_text:
            globals_, _blocks = _parse_key_value_blocks(info_text)
            self.info = globals_
        units = str(self.info.get("UNITS", "") or "").strip().upper()
        if units in ("MM", "INCH"):
            self.units = units
        else:
            # Spec: if misc/info has no UNITS directive, imperial is assumed.
            self.units = "INCH"
        product_name = str(self.info.get("PRODUCT_MODEL_NAME", "") or "").strip()
        if product_name:
            self.name = product_name

        matrix_text = self.read_text("matrix/matrix")
        if matrix_text is None:
            raise ValueError("ODB++ product model has no matrix/matrix file.")
        self.matrix_steps, self.layers = parse_matrix(matrix_text)
        if not self.layers:
            raise ValueError("ODB++ matrix/matrix contains no LAYER blocks.")

        steps_root = self.root / "steps"
        step_dirs: dict[str, Path] = {}
        if steps_root.is_dir():
            for child in steps_root.iterdir():
                if child.is_dir():
                    step_dirs[child.name] = child
        ordered: list[tuple[int, str]] = []
        for idx, step in enumerate(self.matrix_steps):
            name = str(step.get("NAME", "") or "").strip()
            if not name or name not in step_dirs:
                continue
            try:
                col = int(float(step.get("COL", idx + 1)))
            except ValueError:
                col = idx + 1
            ordered.append((col, name))
        ordered.sort(key=lambda item: item[0])
        if ordered:
            self.step_name = ordered[0][1]
            if len(ordered) > 1:
                names = ", ".join(name for _col, name in ordered)
                self.warnings.append(
                    f"Multiple steps in product model ({names}); importing "
                    f"'{self.step_name}'."
                )
        elif step_dirs:
            self.step_name = sorted(step_dirs)[0]
            self.warnings.append(
                f"Matrix has no step matching steps/ folders; using "
                f"'{self.step_name}'."
            )
        if self.step_name:
            self.step_dir = step_dirs.get(self.step_name) or (
                self.root / "steps" / self.step_name
            )
        if self.step_dir is None or not self.step_dir.is_dir():
            raise ValueError(
                "ODB++ product model has no steps/<step> folder (matrix STEP "
                "entries or steps directory missing)."
            )

        hdr_text = self.read_text(
            Path("steps") / self.step_name / "stephdr"
        )
        if hdr_text:
            globals_, blocks = _parse_key_value_blocks(hdr_text)
            self.step_header = globals_
            for name, payload in blocks:
                if name.strip().upper() != "STEP-REPEAT":
                    continue

                def num(key: str, default: float = 0.0) -> float:
                    try:
                        return float(str(payload.get(key, "")).strip())
                    except (TypeError, ValueError):
                        return default

                self.step_repeats.append(
                    OdbppStepRepeat(
                        name=str(payload.get("NAME", "")).strip(),
                        x=num("X"),
                        y=num("Y"),
                        dx=num("DX"),
                        dy=num("DY"),
                        nx=int(num("NX", 1.0) or 1),
                        ny=int(num("NY", 1.0) or 1),
                        angle=num("ANGLE"),
                        flip=str(payload.get("FLIP", "NO")).strip().upper()
                        in ("YES", "Y", "TRUE", "1"),
                        mirror=str(payload.get("MIRROR", "NO")).strip().upper()
                        in ("YES", "Y", "TRUE", "1"),
                    )
                )
            if self.step_repeats:
                self.warnings.append(
                    "Nested step repeats (STEP-REPEAT) in stephdr are not "
                    "expanded; only the primary step content is imported."
                )

        attr_text = self.read_text(
            Path("steps") / self.step_name / "attrlist"
        )
        self.step_attrs = (
            parse_attrlist(attr_text) if attr_text is not None else {}
        )
        misc_attr_text = self.read_text("misc/attrlist")
        self.product_attrs = (
            parse_attrlist(misc_attr_text) if misc_attr_text is not None else {}
        )

    # -- layer lists ----------------------------------------------------
    def copper_layers(self) -> list[OdbppLayerDef]:
        return [layer for layer in self.layers if layer.is_copper]

    def drill_layers(self) -> list[OdbppLayerDef]:
        result = []
        for layer in self.layers:
            if not layer.is_drill or layer.context != "BOARD":
                continue
            if layer.add_type in ("BACKDRILL", "DUAL_DIAMETER"):
                self.warnings.append(
                    f"Drill sub-type {layer.add_type} on layer '{layer.name}' "
                    "is ignored."
                )
                continue
            result.append(layer)
        return result

    def dielectric_layers(self) -> list[OdbppLayerDef]:
        return [layer for layer in self.layers if layer.is_dielectric]

    def other_layers(self) -> list[OdbppLayerDef]:
        copper = {id(l) for l in self.copper_layers()}
        drills = {id(l) for l in self.drill_layers()}
        return [
            l for l in self.layers
            if id(l) not in copper and id(l) not in drills and not l.is_dielectric
        ]

    def layer_by_name(self, name: str) -> OdbppLayerDef | None:
        for layer in self.layers:
            if layer.name == name:
                return layer
        return None

    # -- physical parameters -------------------------------------------
    def _attr_units_to_mm(self, units_value: str) -> float:
        value = str(units_value or "").strip().upper()
        if value == "MM":
            return 1.0
        if value == "INCH":
            return 25.4
        return 25.4 if self.units == "INCH" else 1.0

    def board_thickness_mm(self, fallback: float = 1.6) -> float:
        for attrs in (self.step_attrs, self.product_attrs):
            raw = attrs.get(".board_thickness")
            if not raw:
                continue
            units_value = str(attrs.get("$units", "") or "").upper()
            # Official .board_thickness units are MIL_MICRON (mils for INCH
            # files, microns for MM files), see sysattr table.  Tolerate a
            # non-conforming exporter that stored inch/mm directly as a
            # fallback.
            factors = [
                0.0254 if units_value == "INCH" else 0.001,
                self._attr_units_to_mm(units_value),
            ]
            try:
                number = float(str(raw).split()[0])
            except (TypeError, ValueError):
                number = 0.0
            for factor in factors:
                value = number * factor
                if 0.05 <= value <= 100.0:
                    return float(value)
        # Fall back to summing dielectric layer thickness attributes.
        total = 0.0
        found = 0
        dielectric = self.dielectric_layers()
        for layer in dielectric:
            attrs = self.layer_attrlist(layer.name)
            thick_raw = attrs.get(".layer_dielectric")
            if not thick_raw:
                continue
            try:
                thick = float(str(thick_raw).split()[0])
            except (TypeError, ValueError):
                continue
            if thick <= 0:
                continue
            total += thick * self._attr_units_to_mm(attrs.get("$units", ""))
            found += 1
        if found and found == len(dielectric) and 0.05 <= total <= 100.0:
            return float(total)
        return float(fallback)

    def dielectric_thickness_mm(self, layer_name: str) -> float:
        attrs = self.layer_attrlist(layer_name)
        raw = attrs.get(".layer_dielectric")
        if not raw:
            return 0.0
        try:
            value = float(str(raw).split()[0])
        except (TypeError, ValueError):
            return 0.0
        if value <= 0:
            return 0.0
        return value * self._attr_units_to_mm(attrs.get("$units", ""))

    # -- features / profiles / tools / symbols --------------------------
    def layer_features(
        self, layer_name: str, *, arc_error: float = 0.01
    ) -> OdbFeaturesFile:
        folder = self._layer_dir(layer_name)
        if folder is None:
            return OdbFeaturesFile()
        path = folder / "features"
        resolved = path if path.is_file() else None
        if resolved is None:
            text = self.read_text(Path("steps") / self.step_name / "layers"
                                   / layer_name / "features")
            if text is None:
                return OdbFeaturesFile(warnings=[f"Layer '{layer_name}' has no features file."])
            parsed = parse_features(text, arc_error=arc_error)
            if not parsed.units:
                parsed.units = self.units
            return parsed
        cached = self._features_cache.get(resolved)
        if cached is not None:
            return cached
        text = self.read_text(resolved)
        parsed = parse_features(text or "", arc_error=arc_error)
        if not parsed.units:
            parsed.units = self.units
        self._features_cache[resolved] = parsed
        return parsed

    def profile_features(
        self, *, arc_error: float = 0.01
    ) -> OdbFeaturesFile | None:
        relative = Path("steps") / self.step_name / "profile"
        path = self.rel_path(relative)
        key = path if path is not None else relative
        if key in self._profile_cache:
            return self._profile_cache[key]
        text = self.read_text(relative)
        if text is None:
            self._profile_cache[key] = None
            return None
        parsed = parse_features(text, arc_error=arc_error)
        if not parsed.units:
            parsed.units = self.units
        self._profile_cache[key] = parsed
        return parsed

    def layer_profile_features(
        self, layer_name: str, *, arc_error: float = 0.01
    ) -> OdbFeaturesFile | None:
        relative = Path("steps") / self.step_name / "layers" / layer_name / "profile"
        text = self.read_text(relative)
        if text is None:
            return None
        parsed = parse_features(text, arc_error=arc_error)
        if not parsed.units:
            parsed.units = self.units
        return parsed

    def layer_units(self, layer_name: str) -> str:
        features = self.layer_features(layer_name)
        return features.units or self.units

    def tools(self, layer_name: str) -> tuple[str, dict[int, OdbppDrillTool]]:
        folder = self._layer_dir(layer_name)
        if folder is None:
            return self.units, {}
        path = folder / "tools"
        if path in self._tools_cache:
            return self._tools_cache[path]
        text = self.read_text(
            Path("steps") / self.step_name / "layers" / layer_name / "tools"
        )
        if text is None:
            result = (self.layer_units(layer_name), {})
        else:
            units, tools = parse_tools(text)
            if not units:
                units = self.layer_units(layer_name)
            result = (units, tools)
        self._tools_cache[path] = result
        return result

    def user_symbol_features(
        self, symbol_name: str, *, arc_error: float = 0.01
    ) -> OdbFeaturesFile | None:
        key = str(symbol_name)
        if key in self._symbol_cache:
            return self._symbol_cache[key]
        clean = key.replace("\\", "/").strip("/")
        if not clean or ".." in clean.split("/") or clean.startswith("/"):
            self._symbol_cache[key] = None
            return None
        relative = Path("symbols") / clean / "features"
        text = self.read_text(relative)
        if text is None:
            self._symbol_cache[key] = None
            return None
        parsed = parse_features(text, arc_error=arc_error)
        if not parsed.units:
            parsed.units = self.units
        self._symbol_cache[key] = parsed
        return parsed

    def netlist(self) -> OdbppNetlist:
        if self._netlist_cache is not None:
            return self._netlist_cache
        base = Path("steps") / self.step_name / "netlists"
        for name in ("refnet", "cadnet"):
            text = self.read_text(base / name / "netlist")
            if text is None:
                continue
            parsed = parse_netlist(text)
            if not parsed.units:
                parsed.units = self.units
            self._netlist_cache = parsed
            return parsed
        self._netlist_cache = OdbppNetlist(units=self.units)
        return self._netlist_cache

    def feature_bounds(self, layer_name: str) -> tuple[float, float, float, float] | None:
        """Quick coordinate bounding box of a layer in file units (no symbols)."""
        features = self.layer_features(layer_name)
        return features_bounds(features.features)


def features_bounds(
    features: list[OdbFeature],
) -> tuple[float, float, float, float] | None:
    xs: list[float] = []
    ys: list[float] = []
    for feature in features:
        if feature.kind in ("pad",):
            xs.append(feature.x)
            ys.append(feature.y)
        elif feature.kind in ("line", "arc"):
            xs.extend([feature.xs, feature.xe])
            ys.extend([feature.ys, feature.ye])
        elif feature.kind == "surface":
            for ring in feature.rings:
                for px, py in ring.points:
                    xs.append(px)
                    ys.append(py)
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


__all__ = [
    "COPPER_TYPES",
    "OdbppDrillTool",
    "OdbppLayerDef",
    "OdbppNetPoint",
    "OdbppNetlist",
    "OdbppProduct",
    "OdbppStepRepeat",
    "features_bounds",
    "open_product_root",
    "parse_attrlist",
    "parse_matrix",
    "parse_netlist",
    "parse_tools",
    "read_text_file",
]
