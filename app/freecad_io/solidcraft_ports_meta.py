"""Ports stored inside a Solidcraft design.

Two sources are supported:

* ``com.visualopenems.ports`` design metadata: a semantic port list whose
  entries reference stable face names.  This is what a Solidcraft plugin or
  ``tools/solidcraft_ports.py`` writes.
* ``PORT_<name>[_<type>]`` marker bodies: a solid marker's bounding box or a
  surface marker's largest planar face.  Marker bodies are not imported as EM
  geometry.

Both produce ordinary manifest port dictionaries, so VisualopenEMS keeps using
its normal importer and port validation.
"""

from __future__ import annotations

import math
import re
from typing import Any, Iterable

import numpy as np

from app.freecad_io.solidcraft_faces import (
    build_face_pair_port,
    build_face_port,
)

PORTS_METADATA_KEY = "com.visualopenems.ports"
PORTS_METADATA_FORMAT = "visualopenems-ports-v1"
_MARKER_RE = re.compile(
    r"^PORT_(?P<name>[A-Za-z0-9_.-]+?)(?:_(?P<kind>lumped|msl|rect|rect_waveguide|circ|circ_waveguide))?$",
    re.IGNORECASE,
)
_KIND_ALIASES = {
    "rect": "rect_waveguide",
    "circ": "circ_waveguide",
    "lumped": "lumped",
    "msl": "msl",
    "rect_waveguide": "rect_waveguide",
    "circ_waveguide": "circ_waveguide",
}
_AXES = ("x", "y", "z")


def is_port_marker_name(name: str) -> bool:
    return marker_port_name(name) is not None


def marker_port_excited(name: str) -> bool:
    text = str(name or "").strip().casefold()
    return text.endswith("_ex") or text.endswith("_excite")


def marker_port_name(name: str) -> tuple[str, str] | None:
    """Return ``(port_name, kind)`` for a ``PORT_*`` body name.

    ``_ex``/``_excite`` at the end marks the port as excited.
    """
    text = str(name or "").strip()
    if marker_port_excited(text):
        text = text.rsplit("_", 1)[0]
    match = _MARKER_RE.match(text)
    if match is None:
        return None
    kind = str(match.group("kind") or "lumped").lower()
    return str(match.group("name")), _KIND_ALIASES.get(kind, kind)


def _vec3(raw: Any) -> list[float] | None:
    try:
        values = [float(item) for item in raw]
    except (TypeError, ValueError):
        return None
    if len(values) != 3 or not all(math.isfinite(value) for value in values):
        return None
    return values


def _metadata_block(metadata: Any) -> Any:
    if isinstance(metadata, dict) and PORTS_METADATA_KEY in metadata:
        return metadata[PORTS_METADATA_KEY]
    return metadata


def _metadata_ports(metadata: Any) -> list[dict[str, Any]]:
    block = _metadata_block(metadata)
    if isinstance(block, list):
        return [dict(item) for item in block if isinstance(item, dict)]
    if isinstance(block, dict):
        raw = block.get("ports")
        if isinstance(raw, list):
            return [dict(item) for item in raw if isinstance(item, dict)]
    return []


def metadata_has_ports(metadata: Any) -> bool:
    return bool(_metadata_ports(metadata))


def _face_lookup(faces: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    lookup: dict[tuple[str, str], dict[str, Any]] = {}
    for face in faces:
        body = str(face.get("body") or "").strip().casefold()
        name = str(face.get("name") or "").strip().casefold()
        if name:
            lookup[(body, name)] = face
    return lookup


def _resolve_face_ref(
    ref: Any,
    faces: list[dict[str, Any]],
    lookup: dict[tuple[str, str], dict[str, Any]],
) -> dict[str, Any]:
    body = ""
    name = ""
    if isinstance(ref, str):
        text = ref.strip()
        if "|" in text:
            body, name = [part.strip() for part in text.split("|", 1)]
        else:
            name = text
    elif isinstance(ref, dict):
        body = str(ref.get("body") or "").strip()
        name = str(ref.get("name") or ref.get("face") or "").strip()
    if not name:
        raise ValueError("port face reference has no face name")
    if body:
        face = lookup.get((body.casefold(), name.casefold()))
        if face is None:
            raise ValueError(
                f"face {name!r} not found on body {body!r}"
            )
        return face
    matches = [
        face for face in faces
        if str(face.get("name") or "").strip().casefold() == name.casefold()
    ]
    if not matches:
        raise ValueError(f"face {name!r} not found in the snapshot")
    if len(matches) > 1:
        bodies = ", ".join(sorted(str(face.get("body") or "") for face in matches))
        raise ValueError(
            f"face {name!r} is ambiguous; name its body (found on: {bodies})"
        )
    return matches[0]


def _port_from_definition(
    raw: dict[str, Any],
    faces: list[dict[str, Any]],
    lookup: dict[tuple[str, str], dict[str, Any]],
) -> dict[str, Any]:
    name = str(raw.get("name") or "").strip()
    kind = str(raw.get("type") or "lumped").strip().lower()
    if kind not in _KIND_ALIASES.values():
        raise ValueError(f"unsupported port type {kind!r}")
    refs = raw.get("faces")
    if refs is None and raw.get("face") is not None:
        refs = [raw.get("face")]
    if refs is None and raw.get("source_face"):
        refs = [raw.get("source_face")]
    if isinstance(refs, (str, dict)):
        refs = [refs]
    refs = list(refs or [])
    resolved = [_resolve_face_ref(ref, faces, lookup) for ref in refs]
    explicit_start = _vec3(raw.get("start"))
    explicit_stop = _vec3(raw.get("stop"))
    if (explicit_start is None) != (explicit_stop is None):
        raise ValueError("explicit start and stop must both be given")
    if explicit_start is not None and explicit_stop is not None:
        direction = str(raw.get("direction") or "").strip().lower()
        if direction not in _AXES:
            delta = np.asarray(explicit_stop) - np.asarray(explicit_start)
            direction = _AXES[int(np.argmax(np.abs(delta)))]
        port = {
            "name": name,
            "type": kind,
            "start": explicit_start,
            "stop": explicit_stop,
            "direction": direction,
            "source_face": "|".join(str(face.get("name") or "") for face in resolved),
            "source_body": "|".join(str(face.get("body") or "") for face in resolved),
        }
    elif len(resolved) == 1:
        port = build_face_port(
            resolved[0],
            kind,
            name,
            resistance=float(raw.get("resistance", 50.0) or 50.0),
            excite=bool(raw.get("excite", False)),
        )
    elif len(resolved) == 2 and kind == "lumped":
        port = build_face_pair_port(
            resolved[0],
            resolved[1],
            name,
            resistance=float(raw.get("resistance", 50.0) or 50.0),
            excite=bool(raw.get("excite", False)),
        )
    elif not resolved:
        raise ValueError(f"port {name!r} has no face")
    else:
        raise ValueError(
            f"port {name!r}: {kind} needs one face, lumped may use two"
        )
    # Explicit metadata wins over the face-derived defaults.
    for key in (
        "active",
        "excite",
        "excite_phase_deg",
        "reverse",
        "resistance",
        "sparam_ref_mode",
        "sparam_ref_z0",
        "direction",
        "prop_direction",
        "exc_direction",
        "metal",
        "lumped_width",
        "wg_a",
        "wg_b",
        "wg_radius",
        "wg_mode",
        "wg_pol_ang",
        "coax_r_i",
        "coax_r_o",
        "coax_r_os",
        "coax_pec_material",
        "coax_dielectric_material",
        "strip_height",
        "cpw_gap",
        "notes",
    ):
        if key in raw:
            port[key] = raw[key]
    if not port.get("name"):
        port["name"] = name
    return port


def ports_from_metadata(
    metadata: Any,
    faces: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Build manifest ports from ``com.visualopenems.ports`` metadata."""
    lookup = _face_lookup(faces)
    ports: list[dict[str, Any]] = []
    warnings: list[str] = []
    seen: set[str] = set()
    for index, raw in enumerate(_metadata_ports(metadata)):
        name = str(raw.get("name") or "").strip()
        if not name:
            warnings.append(f"metadata port {index}: missing name; skipped")
            continue
        if name.casefold() in seen:
            warnings.append(f"metadata port {name!r}: duplicate name; skipped")
            continue
        try:
            port = _port_from_definition(raw, faces, lookup)
        except ValueError as exc:
            warnings.append(f"metadata port {name!r}: {exc}; skipped")
            continue
        seen.add(name.casefold())
        ports.append(port)
    return ports, warnings


def _body_bbox(body: dict[str, Any]) -> tuple[list[float], list[float]] | None:
    try:
        positions = np.asarray(body.get("positions") or [], dtype=float)
    except (TypeError, ValueError):
        return None
    if positions.ndim != 2 or positions.shape[1:] != (3,) or positions.size == 0:
        return None
    lo = positions.min(axis=0)
    hi = positions.max(axis=0)
    return lo.tolist(), hi.tolist()


def _surface_marker_face(
    body: dict[str, Any],
    faces: list[dict[str, Any]],
) -> dict[str, Any] | None:
    body_name = str(body.get("name") or "").strip().casefold()
    candidates = [
        face for face in faces
        if str(face.get("body") or "").strip().casefold() == body_name
        and str(face.get("surface_type") or "").lower() == "plane"
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda face: float(face.get("area", 0.0) or 0.0))


def _port_from_solid_marker(
    name: str,
    kind: str,
    lo: list[float],
    hi: list[float],
) -> dict[str, Any]:
    extents = [hi[i] - lo[i] for i in range(3)]
    longest = int(np.argmax(extents))
    shortest = int(np.argmin(extents))
    if extents[longest] <= 0.0:
        raise ValueError("marker has zero size")
    port: dict[str, Any] = {
        "name": name,
        "type": kind,
        "start": lo,
        "stop": hi,
        "source_face": "",
        "source_body": "",
    }
    if kind == "lumped":
        port["direction"] = _AXES[longest]
    elif kind == "msl":
        port["direction"] = _AXES[longest]
        port["prop_direction"] = _AXES[longest]
        port["exc_direction"] = _AXES[shortest]
    elif kind == "rect_waveguide":
        port["direction"] = _AXES[shortest]
        others = sorted(
            (extents[i] for i in range(3) if i != shortest), reverse=True
        )
        port["wg_a"] = float(others[0])
        port["wg_b"] = float(others[1])
        port["wg_mode"] = "TE10"
    elif kind == "circ_waveguide":
        port["direction"] = _AXES[shortest]
        others = [extents[i] for i in range(3) if i != shortest]
        port["wg_radius"] = float(max(others) / 2.0)
        port["wg_mode"] = "TE11"
    return port


def ports_from_marker_bodies(
    snapshot: dict[str, Any],
    faces: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], set[str], list[str]]:
    """Build ports from ``PORT_*`` bodies and return the names to exclude."""
    ports: list[dict[str, Any]] = []
    excluded: set[str] = set()
    warnings: list[str] = []
    seen: set[str] = set()
    for body in snapshot.get("bodies") or []:
        if not isinstance(body, dict):
            continue
        body_name = str(body.get("name") or "").strip()
        parsed = marker_port_name(body_name)
        if parsed is None:
            continue
        name, kind = parsed
        excited = marker_port_excited(body_name)
        if name.casefold() in seen:
            warnings.append(
                f"marker body {body_name!r}: duplicate port {name!r}; skipped"
            )
            continue
        try:
            face = _surface_marker_face(body, faces)
            if face is not None and not bool(body.get("closed", True)):
                port = build_face_port(face, kind, name, excite=excited)
                port["source_body"] = body_name
            else:
                bbox = _body_bbox(body)
                if bbox is None:
                    raise ValueError("marker has no positions")
                port = _port_from_solid_marker(name, kind, *bbox)
                port["excite"] = excited
                port["source_body"] = body_name
        except ValueError as exc:
            warnings.append(f"marker body {body_name!r}: {exc}; skipped")
            continue
        seen.add(name.casefold())
        ports.append(port)
        excluded.add(body_name.casefold())
    return ports, excluded, warnings


def merge_ports(
    *groups: Iterable[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Concatenate port lists, keeping the first occurrence of a name."""
    ports: list[dict[str, Any]] = []
    warnings: list[str] = []
    seen: set[str] = set()
    for group in groups:
        for raw in group:
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("name") or "").strip()
            if not name:
                warnings.append("port without a name; skipped")
                continue
            if name.casefold() in seen:
                warnings.append(f"duplicate port {name!r}; later one skipped")
                continue
            seen.add(name.casefold())
            ports.append(dict(raw))
    return ports, warnings
