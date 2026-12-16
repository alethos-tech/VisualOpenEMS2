"""Face inventory and face-based port placement for Solidcraft snapshots.

A Solidcraft exchange snapshot names every face (``F1:+z``, ``F1:side``, ...)
and carries its analytic surface.  This module normalises that into a small
record with area, centroid, bounds and in-plane extents, and derives editable
VisualopenEMS port dictionaries from a selected face.
"""

from __future__ import annotations

import math
import re
from typing import Any, Iterable

import numpy as np

_AXES = ("x", "y", "z")


def _normalise(vector: Iterable[float]) -> np.ndarray:
    raw = np.asarray(list(vector), dtype=float)
    length = float(np.linalg.norm(raw))
    if not math.isfinite(length) or length <= 0.0:
        raise ValueError("zero-length vector")
    return raw / length


def _vector(raw: Any) -> np.ndarray | None:
    try:
        values = np.asarray(list(raw), dtype=float)
    except (TypeError, ValueError):
        return None
    if values.shape != (3,) or not np.isfinite(values).all():
        return None
    return values


def _axis_letter(vector: Iterable[float], *, tolerance: float = 1e-6) -> str:
    values = np.asarray(list(vector), dtype=float)
    if values.shape != (3,):
        raise ValueError("expected a 3D vector")
    index = int(np.argmax(np.abs(values)))
    if abs(float(values[index])) < 1.0 - 1e-6:
        raise ValueError("face normal is not axis-aligned")
    return _AXES[index]


def _face_positions(body: dict[str, Any]) -> np.ndarray:
    try:
        positions = np.asarray(body.get("positions") or [], dtype=float)
    except (TypeError, ValueError):
        return np.empty((0, 3), dtype=float)
    if positions.ndim != 2 or positions.shape[1] != 3:
        return np.empty((0, 3), dtype=float)
    return positions


def _face_geometry(
    positions: np.ndarray, face: dict[str, Any]
) -> tuple[float, np.ndarray, np.ndarray, np.ndarray]:
    triangles = face.get("triangles") or []
    try:
        indices = np.asarray(triangles, dtype=int)
    except (TypeError, ValueError):
        indices = np.empty((0, 3), dtype=int)
    if indices.ndim != 2 or indices.shape[1] != 3 or indices.size == 0:
        raise ValueError("face has no triangles")
    if indices.min() < 0 or indices.max() >= len(positions):
        raise ValueError("face triangle index is outside the body positions")
    corners = positions[indices]
    edges = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    areas = 0.5 * np.linalg.norm(edges, axis=1)
    total = float(areas.sum())
    if total <= 0.0:
        raise ValueError("face has zero area")
    centroids = corners.mean(axis=1)
    center = (centroids * areas[:, None]).sum(axis=0) / total
    used = positions[np.unique(indices.reshape(-1))]
    lo = used.min(axis=0)
    hi = used.max(axis=0)
    return total, center, lo, hi


def _plane_basis(normal: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    candidate = np.eye(3)[int(np.argmin(np.abs(normal)))]
    u = np.cross(normal, candidate)
    if np.linalg.norm(u) <= 1e-12:
        candidate = np.eye(3)[(int(np.argmin(np.abs(normal))) + 1) % 3]
        u = np.cross(normal, candidate)
    u = _normalise(u)
    v = _normalise(np.cross(normal, u))
    return u, v


def _is_circular(extent_u: float, extent_v: float, area: float) -> bool:
    if extent_u <= 0.0 or extent_v <= 0.0:
        return False
    ratio = min(extent_u, extent_v) / max(extent_u, extent_v)
    if ratio < 0.85:
        return False
    expected = math.pi * (max(extent_u, extent_v) / 2.0) ** 2
    if expected <= 0.0:
        return False
    return abs(area - expected) / expected < 0.15


def snapshot_faces(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """Return face records for every body in a Solidcraft snapshot."""
    result: list[dict[str, Any]] = []
    for body in snapshot.get("bodies") or []:
        if not isinstance(body, dict):
            continue
        body_name = str(body.get("name") or "").strip()
        positions = _face_positions(body)
        if positions.size == 0:
            continue
        for raw_face in body.get("faces") or []:
            if not isinstance(raw_face, dict):
                continue
            try:
                area, center, lo, hi = _face_geometry(positions, raw_face)
            except ValueError:
                continue
            surface = raw_face.get("surface")
            surface = dict(surface) if isinstance(surface, dict) else {}
            surface_type = str(surface.get("type") or "").lower()
            normal = None
            axis = None
            radius = None
            u = v = None
            extent_u = extent_v = 0.0
            circular = False
            if surface_type == "plane":
                normal_raw = _vector(surface.get("normal"))
                if normal_raw is None:
                    continue
                normal = _normalise(normal_raw)
                u, v = _plane_basis(normal)
                corners = positions[np.unique(
                    np.asarray(raw_face.get("triangles") or [], dtype=int).reshape(-1)
                )]
                projected_u = corners @ u
                projected_v = corners @ v
                extent_u = float(projected_u.max() - projected_u.min())
                extent_v = float(projected_v.max() - projected_v.min())
                circular = _is_circular(extent_u, extent_v, area)
            elif surface_type == "cylinder":
                axis_raw = _vector(surface.get("axis"))
                if axis_raw is not None:
                    axis = _normalise(axis_raw)
                try:
                    radius = float(surface.get("radius", 0.0) or 0.0)
                except (TypeError, ValueError):
                    radius = None
            result.append(
                {
                    "body": body_name,
                    "index": int(raw_face.get("index", len(result))),
                    "name": str(raw_face.get("name") or "").strip(),
                    "surface_type": surface_type,
                    "area": area,
                    "center": center.tolist(),
                    "bounds": {"min": lo.tolist(), "max": hi.tolist()},
                    "normal": normal.tolist() if normal is not None else None,
                    "axis": axis.tolist() if axis is not None else None,
                    "radius": radius,
                    "u": u.tolist() if u is not None else None,
                    "v": v.tolist() if v is not None else None,
                    "extent_u": extent_u,
                    "extent_v": extent_v,
                    "circular": bool(circular),
                    "triangle_count": len(raw_face.get("triangles") or []),
                }
            )
    return result


def recommended_port_types(face: dict[str, Any]) -> list[str]:
    """Return the port types that can be derived from this face."""
    surface = str(face.get("surface_type") or "").lower()
    if surface != "plane":
        return []
    normal = face.get("normal")
    if normal is None:
        return []
    try:
        axis = _axis_letter(normal)
    except ValueError:
        return []
    if bool(face.get("circular")):
        return ["lumped", "circ_waveguide"]
    types = ["lumped", "rect_waveguide"]
    if axis in {"x", "y"}:
        types.append("msl")
    return types


def default_port_name(face: dict[str, Any]) -> str:
    body = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(face.get("body") or "Body"))
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(face.get("name") or "Face"))
    text = f"P_{body}_{name}".strip("_")
    if not re.match(r"^[A-Za-z_]", text):
        text = f"P_{text}"
    return text[:64]


def _require_plane(face: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, str]:
    if str(face.get("surface_type") or "").lower() != "plane":
        raise ValueError("this port type needs a planar face")
    normal = _vector(face.get("normal"))
    if normal is None:
        raise ValueError("face has no plane normal")
    normal = _normalise(normal)
    axis = _axis_letter(normal)
    center = _vector(face.get("center"))
    if center is None:
        center = np.zeros(3)
    return normal, center, axis


def _clean_port_name(name: str) -> str:
    text = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name or "")).strip("_")
    if not text:
        raise ValueError("port name is empty")
    if not re.match(r"^[A-Za-z_]", text):
        text = f"P_{text}"
    return text


def build_face_pair_port(
    face_a: dict[str, Any],
    face_b: dict[str, Any],
    name: str,
    *,
    resistance: float = 50.0,
    excite: bool = False,
) -> dict[str, Any]:
    """Build a lumped port between the centroids of two selected faces."""
    center_a = _vector(face_a.get("center"))
    center_b = _vector(face_b.get("center"))
    if center_a is None or center_b is None:
        raise ValueError("selected face has no centroid")
    delta = center_b - center_a
    length = float(np.linalg.norm(delta))
    if length <= 1e-9:
        raise ValueError("the two selected faces have the same centroid")
    axis = _AXES[int(np.argmax(np.abs(delta)))]
    return {
        "name": _clean_port_name(name),
        "type": "lumped",
        "resistance": float(resistance),
        "excite": bool(excite),
        "start": center_a.tolist(),
        "stop": center_b.tolist(),
        "direction": axis,
        "source_face": f"{face_a.get('name') or ''}|{face_b.get('name') or ''}",
        "source_body": f"{face_a.get('body') or ''}|{face_b.get('body') or ''}",
        "notes": "lumped port between two Solidcraft faces",
    }


def build_face_port(
    face: dict[str, Any],
    port_type: str,
    name: str,
    *,
    resistance: float = 50.0,
    excite: bool = False,
) -> dict[str, Any]:
    """Build a manifest-port dictionary from one snapshot face."""
    kind = str(port_type or "").strip().lower()
    common: dict[str, Any] = {
        "name": _clean_port_name(name),
        "type": kind,
        "resistance": float(resistance),
        "excite": bool(excite),
        "source_face": str(face.get("name") or ""),
        "source_body": str(face.get("body") or ""),
    }
    if kind in {"lumped", "msl", "rect_waveguide", "circ_waveguide"}:
        normal, center, axis = _require_plane(face)
    else:
        raise ValueError(f"unsupported face port type {kind!r}")

    u = _vector(face.get("u"))
    v = _vector(face.get("v"))
    extent_u = float(face.get("extent_u") or 0.0)
    extent_v = float(face.get("extent_v") or 0.0)
    if u is None or v is None or extent_u <= 0.0 or extent_v <= 0.0:
        raise ValueError("face has no usable in-plane extent")

    if kind == "lumped":
        # A single face carries no second conductor, so place the lumped line
        # across the face along its longest in-plane extent.  The excitation
        # direction is the line's own axis (openEMS requires a non-zero length
        # along it); the normal is kept in the provenance fields.
        if extent_u >= extent_v:
            span_vec = u
            span = extent_u
        else:
            span_vec = v
            span = extent_v
        span_axis = _axis_letter(span_vec)
        start = center - span_vec * span / 2.0
        stop = center + span_vec * span / 2.0
        common.update(
            {
                "start": start.tolist(),
                "stop": stop.tolist(),
                "direction": span_axis,
            }
        )
        return common

    if kind == "msl":
        if axis not in {"x", "y"}:
            raise ValueError(
                "an MSL port needs a face normal along x or y "
                "(the propagation direction)"
            )
        if extent_u <= extent_v:
            exc_direction = u
            exc_axis = _axis_letter(u)
            span = extent_u
        else:
            exc_direction = v
            exc_axis = _axis_letter(v)
            span = extent_v
        start = center - exc_direction * span / 2.0
        stop = center + exc_direction * span / 2.0
        common.update(
            {
                "start": start.tolist(),
                "stop": stop.tolist(),
                "direction": axis,
                "prop_direction": axis,
                "exc_direction": exc_axis,
            }
        )
        return common

    lo = _vector((face.get("bounds") or {}).get("min"))
    hi = _vector((face.get("bounds") or {}).get("max"))
    if lo is None or hi is None:
        raise ValueError("face has no bounds")
    if kind == "rect_waveguide":
        if bool(face.get("circular")):
            raise ValueError("a circular face needs circ_waveguide")
        axis_index = _AXES.index(axis)
        a_axis = (_AXES[(axis_index + 1) % 3])
        b_axis = (_AXES[(axis_index + 2) % 3])
        a_index = _AXES.index(a_axis)
        b_index = _AXES.index(b_axis)
        a = float(hi[a_index] - lo[a_index])
        b = float(hi[b_index] - lo[b_index])
        if a <= 0.0 or b <= 0.0:
            raise ValueError("waveguide face has zero width or height")
        common.update(
            {
                "start": lo.tolist(),
                "stop": hi.tolist(),
                "direction": axis,
                "wg_a": a,
                "wg_b": b,
                "wg_mode": "TE10",
            }
        )
        return common

    if not bool(face.get("circular")):
        raise ValueError("circ_waveguide needs a circular face")
    radius = max(extent_u, extent_v) / 2.0
    if radius <= 0.0:
        raise ValueError("circular face has no radius")
    start = center - u * radius
    stop = center + u * radius
    common.update(
        {
            "start": start.tolist(),
            "stop": stop.tolist(),
            "direction": axis,
            "wg_radius": radius,
            "wg_mode": "TE11",
        }
    )
    return common
