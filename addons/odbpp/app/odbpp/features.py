"""Parser for ODB++ features files (layers, profiles, symbols, zones).

The parser is deliberately pure Python (no Qt, no CAD libraries) so it can be
reused by the importer, the inspection step, port suggestions and MCP.  All
coordinates stay in the file's own units; the caller converts them to mm using
the parsed ``UNITS`` directive.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field


#: Attributes whose value references the ``&`` text table.  Other attributes
#: (OPTION / INTEGER / BOOLEAN / FLOAT) keep their raw token.
_TEXT_ATTRS = frozenset(
    {
        ".net_name", ".comp_name", ".pin_name", ".component", ".nomenclature",
        ".geometry", ".test_point", ".pin", ".part_number", ".package",
        ".toeprint", ".openems_port", ".openems_port_type", ".bonding_profile",
    }
)


@dataclass
class OdbSymbolRef:
    name: str
    unit_suffix: str = ""  # "I" | "M" | ""


@dataclass
class OdbRing:
    is_hole: bool
    points: list[tuple[float, float]] = field(default_factory=list)


@dataclass
class OdbFeature:
    kind: str  # pad | line | arc | surface | text | barcode
    polarity: str = "P"
    dcode: int = 0
    attrs: dict[str, str] = field(default_factory=dict)
    fid: str = ""
    # Pad / line / arc / text coordinates in file units
    x: float = 0.0
    y: float = 0.0
    xs: float = 0.0
    ys: float = 0.0
    xe: float = 0.0
    ye: float = 0.0
    xc: float = 0.0
    yc: float = 0.0
    sym: int = -1
    resize: float | None = None
    angle: float = 0.0  # pad orientation, clockwise degrees
    mirror: bool = False
    cw: bool = False
    rings: list[OdbRing] = field(default_factory=list)
    text: str = ""

    @property
    def is_negative(self) -> bool:
        return str(self.polarity).upper() == "N"

    def attr(self, *names: str, default: str = "") -> str:
        wanted = {n.lstrip(".").lower() for n in names}
        for key, value in self.attrs.items():
            if str(key).lstrip(".").lower() in wanted:
                return str(value)
        return default


@dataclass
class OdbFeaturesFile:
    units: str = ""  # "" | "MM" | "INCH"
    fid: str = ""
    symbols: dict[int, OdbSymbolRef] = field(default_factory=dict)
    attr_names: dict[int, str] = field(default_factory=dict)
    attr_values: dict[int, str] = field(default_factory=dict)
    features: list[OdbFeature] = field(default_factory=list)
    declared_count: int = 0
    warnings: list[str] = field(default_factory=list)


def arc_points(
    xs: float,
    ys: float,
    xe: float,
    ye: float,
    xc: float,
    yc: float,
    cw: bool,
    max_error: float = 0.01,
    *,
    min_segments: int = 3,
) -> list[tuple[float, float]]:
    """Tessellate an ODB++ arc excluding the start point, including the end.

    ODB++ arcs use standard mathematical orientation (Y up): ``cw=True`` sweeps
    clockwise.  Coincident start/end points mean a full 360-degree circle.
    """
    r = math.hypot(xs - xc, ys - yc)
    if r <= 1e-12:
        return [(xe, ye)]
    a0 = math.atan2(ys - yc, xs - xc)
    full = math.hypot(xe - xs, ye - ys) <= 1e-9
    if full:
        a1 = a0 - 2.0 * math.pi if cw else a0 + 2.0 * math.pi
    else:
        a1 = math.atan2(ye - yc, xe - xc)
        if cw:
            while a1 >= a0 - 1e-12:
                a1 -= 2.0 * math.pi
        else:
            while a1 <= a0 + 1e-12:
                a1 += 2.0 * math.pi
    delta = a1 - a0
    err = max(float(max_error), 1e-6)
    if err >= r:
        theta = math.pi / 2.0
    else:
        theta = 2.0 * math.acos(max(-1.0, min(1.0, 1.0 - err / r)))
    theta = min(max(theta, math.radians(3.0)), math.radians(45.0))
    n = max(int(min_segments), int(math.ceil(abs(delta) / theta)))
    n = min(n, 720)
    out: list[tuple[float, float]] = []
    for i in range(1, n + 1):
        a = a0 + delta * i / n
        out.append((xc + r * math.cos(a), yc + r * math.sin(a)))
    if not full:
        out[-1] = (xe, ye)
    elif out:
        out[-1] = (xs, ys)
    return out


def _parse_tail(
    tail: str,
    names: dict[int, str],
    values: dict[int, str],
) -> tuple[dict[str, str], str]:
    attrs: dict[str, str] = {}
    fid = ""
    for chunk in tail.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        if chunk.upper().startswith("ID="):
            fid = chunk.split("=", 1)[1].strip()
            continue
        for item in chunk.split(","):
            item = item.strip()
            if not item:
                continue
            if "=" not in item:
                # BOOLEAN attribute listed without a value -> TRUE
                try:
                    idx = int(item.lstrip("$@&"))
                except ValueError:
                    attrs[item] = "1"
                    continue
                attrs[names.get(idx, f"@{idx}")] = "1"
                continue
            raw_idx, raw_val = item.split("=", 1)
            try:
                idx = int(raw_idx.strip().lstrip("$@&"))
            except ValueError:
                attrs[raw_idx.strip()] = raw_val.strip()
                continue
            name = names.get(idx, f"@{idx}")
            value = raw_val.strip()
            base = name.lstrip(".").lower()
            number: int | None = None
            if value:
                try:
                    number = int(value)
                except ValueError:
                    number = None
            if number is not None and number in values and (
                name.lower() in _TEXT_ATTRS or base not in _NON_TEXT_ATTRS
            ):
                value = values[number]
            attrs[name] = value
    return attrs, fid


#: System attributes with non-text numeric/option/boolean values.  Keeping them
#: unresolved avoids mapping an option number to an unrelated & text entry.
_NON_TEXT_ATTRS = frozenset(
    {
        "smd", "test_point", "pad_usage", "via", "toeprint", "component",
        "drill", "slot", "open", "short", "net", "geometry", "smd_pad",
        "through_hole", "blind", "buried", "microvia", "fiducial",
    }
)


def _sym_num(token: str, symbols: dict[int, OdbSymbolRef], warnings: list[str]) -> int:
    try:
        return int(token)
    except (TypeError, ValueError):
        warnings.append(f"Invalid symbol index {token!r} in features file.")
        return -1


def _parse_orient(tokens: list[str], start: int) -> tuple[float, bool]:
    """Return ``(angle_deg, mirror)`` for pad/text orientation tokens."""
    if start >= len(tokens):
        return 0.0, False
    first = tokens[start].strip()
    try:
        lead = int(first)
    except ValueError:
        return 0.0, False
    if 0 <= lead <= 7:
        return float((lead % 4) * 90), bool(lead >= 4)
    if lead in (8, 9):
        angle = 0.0
        rest = first[1:]
        if rest:
            try:
                angle = float(rest)
            except ValueError:
                angle = 0.0
        elif start + 1 < len(tokens):
            try:
                angle = float(tokens[start + 1])
            except ValueError:
                angle = 0.0
        return angle, bool(lead == 9)
    return 0.0, False


def _parse_surface(
    lines: list[str],
    index: int,
    head: str,
    names: dict[int, str],
    values: dict[int, str],
    arc_error: float,
) -> tuple[OdbFeature, int]:
    """Parse one ``S`` surface starting after its head line."""
    body, _sep, tail = head.partition(";")
    fields = body.split()
    polarity = fields[1] if len(fields) > 1 else "P"
    try:
        dcode = int(fields[2]) if len(fields) > 2 else 0
    except ValueError:
        dcode = 0
    attrs, fid = _parse_tail(tail, names, values)
    rings: list[OdbRing] = []
    current: OdbRing | None = None
    n = len(lines)
    while index < n:
        raw = lines[index].strip()
        index += 1
        if not raw or raw.startswith("#"):
            continue
        head_part = raw.split(";", 1)[0].strip()
        tokens = head_part.split()
        if not tokens:
            continue
        cmd = tokens[0].upper()
        if cmd == "SE":
            break
        if cmd == "OE":
            if current is not None:
                if current.points and (
                    abs(current.points[0][0] - current.points[-1][0]) > 1e-9
                    or abs(current.points[0][1] - current.points[-1][1]) > 1e-9
                ):
                    current.points.append(current.points[0])
                rings.append(current)
                current = None
            continue
        if cmd == "OB":
            if len(tokens) >= 3:
                try:
                    x, y = float(tokens[1]), float(tokens[2])
                except ValueError:
                    continue
                ptype = tokens[3].upper() if len(tokens) > 3 else "I"
                current = OdbRing(is_hole=(ptype == "H"), points=[(x, y)])
            continue
        if cmd == "OS":
            if current is not None and len(tokens) >= 3:
                try:
                    current.points.append((float(tokens[1]), float(tokens[2])))
                except ValueError:
                    pass
            continue
        if cmd == "OC":
            if current is not None and len(tokens) >= 6 and current.points:
                try:
                    xe, ye = float(tokens[1]), float(tokens[2])
                    xc, yc = float(tokens[3]), float(tokens[4])
                    cw = tokens[5].upper() == "Y"
                    xs, ys = current.points[-1]
                    current.points.extend(
                        arc_points(xs, ys, xe, ye, xc, yc, cw, arc_error)
                    )
                except ValueError:
                    pass
            continue
    feature = OdbFeature(
        kind="surface",
        polarity=polarity,
        dcode=dcode,
        attrs=attrs,
        fid=fid,
        rings=rings,
    )
    return feature, index


def parse_features(text: str, *, arc_error: float = 0.01) -> OdbFeaturesFile:
    """Parse the text of an ODB++ features/profile/symbol features file."""
    out = OdbFeaturesFile()
    lines: list[str] = []
    for raw in str(text).lstrip("\ufeff").splitlines():
        lines.append(raw.rstrip("\n\r"))
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i].strip()
        i += 1
        if not line or line.startswith("#"):
            continue
        upper = line.upper()
        if upper.startswith("UNITS="):
            value = upper.split("=", 1)[1].strip()
            if value in ("MM", "INCH"):
                out.units = value
            continue
        if line.startswith("$"):
            head = line.split("#", 1)[0].strip()
            parts = head[1:].split()
            if len(parts) >= 2:
                try:
                    idx = int(parts[0])
                except ValueError:
                    continue
                name = parts[1]
                suffix = ""
                if len(parts) >= 3 and parts[2].upper() in ("I", "M"):
                    suffix = parts[2].upper()
                out.symbols[idx] = OdbSymbolRef(name=name, unit_suffix=suffix)
            continue
        if line.startswith("@"):
            head = line.split("#", 1)[0].strip()
            parts = head[1:].split(None, 1)
            if len(parts) == 2:
                try:
                    out.attr_names[int(parts[0])] = parts[1].strip()
                except ValueError:
                    pass
            continue
        if line.startswith("&"):
            parts = line[1:].split(None, 1)
            if len(parts) == 2:
                try:
                    out.attr_values[int(parts[0])] = parts[1].strip()
                except ValueError:
                    pass
            continue
        if line.startswith("F "):
            try:
                out.declared_count = int(line.split()[1])
            except (ValueError, IndexError):
                pass
            continue
        if line.startswith("ID="):
            out.fid = line.split("=", 1)[1].strip()
            continue
        head = line.split(";", 1)[0]
        fields = head.split()
        if not fields:
            continue
        rec = fields[0]
        if rec == "S":
            # Surface records span multiple lines until SE.
            feature, i = _parse_surface(
                lines, i, line, out.attr_names, out.attr_values, arc_error
            )
            if feature.rings:
                out.features.append(feature)
            continue
        tail = line.split(";", 1)[1] if ";" in line else ""
        attrs, fid = _parse_tail(tail, out.attr_names, out.attr_values)
        if rec == "P":
            try:
                x, y = float(fields[1]), float(fields[2])
            except (IndexError, ValueError):
                out.warnings.append(f"Malformed pad record: {line[:60]}")
                continue
            if len(fields) < 6:
                out.warnings.append(f"Malformed pad record: {line[:60]}")
                continue
            pos = 3
            resize: float | None = None
            if fields[pos] == "-1":
                pos += 1
                sym_token = fields[pos] if pos < len(fields) else "-1"
                pos += 1
                if pos < len(fields):
                    try:
                        resize = float(fields[pos])
                    except ValueError:
                        resize = None
                    pos += 1
            else:
                sym_token = fields[pos]
                pos += 1
            polarity = fields[pos] if pos < len(fields) else "P"
            pos += 1
            try:
                dcode = int(float(fields[pos])) if pos < len(fields) else 0
            except ValueError:
                dcode = 0
            pos += 1
            angle, mirror = _parse_orient(fields, pos)
            out.features.append(
                OdbFeature(
                    kind="pad",
                    polarity=polarity,
                    dcode=dcode,
                    attrs=attrs,
                    fid=fid,
                    x=x,
                    y=y,
                    sym=_sym_num(sym_token, out.symbols, out.warnings),
                    resize=resize,
                    angle=angle,
                    mirror=mirror,
                )
            )
        elif rec == "L":
            try:
                xs, ys, xe, ye = (
                    float(fields[1]), float(fields[2]),
                    float(fields[3]), float(fields[4]),
                )
                sym = _sym_num(fields[5], out.symbols, out.warnings)
                polarity = fields[6] if len(fields) > 6 else "P"
                dcode = int(float(fields[7])) if len(fields) > 7 else 0
            except (IndexError, ValueError):
                out.warnings.append(f"Malformed line record: {line[:60]}")
                continue
            out.features.append(
                OdbFeature(
                    kind="line",
                    polarity=polarity,
                    dcode=dcode,
                    attrs=attrs,
                    fid=fid,
                    xs=xs,
                    ys=ys,
                    xe=xe,
                    ye=ye,
                    sym=sym,
                )
            )
        elif rec == "A":
            try:
                xs, ys, xe, ye, xc, yc = (
                    float(fields[1]), float(fields[2]),
                    float(fields[3]), float(fields[4]),
                    float(fields[5]), float(fields[6]),
                )
                sym = _sym_num(fields[7], out.symbols, out.warnings)
                polarity = fields[8] if len(fields) > 8 else "P"
                dcode = int(float(fields[9])) if len(fields) > 9 else 0
                cw = fields[10].upper() == "Y" if len(fields) > 10 else True
            except (IndexError, ValueError):
                out.warnings.append(f"Malformed arc record: {line[:60]}")
                continue
            out.features.append(
                OdbFeature(
                    kind="arc",
                    polarity=polarity,
                    dcode=dcode,
                    attrs=attrs,
                    fid=fid,
                    xs=xs,
                    ys=ys,
                    xe=xe,
                    ye=ye,
                    xc=xc,
                    yc=yc,
                    sym=sym,
                    cw=cw,
                )
            )
        elif rec in ("T", "B"):
            # Text/barcode geometry is not part of the EM copper model.
            continue
    return out


__all__ = [
    "OdbFeature",
    "OdbFeaturesFile",
    "OdbRing",
    "OdbSymbolRef",
    "arc_points",
    "parse_features",
]
