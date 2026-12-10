"""Cartesian axis-aligned bounding boxes for project primitive dicts.

The project stores most primitives with an exact AABB in ``start``/``stop``
(boxes carry their corners, STL/imported meshes their triangle bounds, spheres
and polygons their derived bbox). Cylinders are the exception: they only store
their **axis** endpoints, so the radius must be added on every axis that is
perpendicular to the cylinder axis. The NF2FF fit and any other consumer that
needs the true geometry envelope must go through this helper — reading
``start``/``stop`` directly silently drops the radius (and makes a thin dipole
look like an infinitely thin line).

This mirrors :func:`app.meshing.polar.polar_primitive_bbox` for the cylindrical
coordinate system.
"""

from __future__ import annotations

from typing import Any

_ALLOWED_KINDS = (
    "box",
    "stl",
    "cylinder",
    "cylindrical_shell",
    "sphere",
    "spherical_shell",
    "polygon",
    "rotpoly",
    "wire",
    "curve",
    "lumped",
)


def _span(a: float, b: float) -> tuple[float, float]:
    return (a, b) if a <= b else (b, a)


def primitive_view_bbox(
    prim: dict[str, Any],
) -> tuple[list[float], list[float]] | None:
    """AABB for the viewers, preferring the real polygon outline.

    CSXCAD polygons carry their actual plane/extrusion in ``points`` / ``axis``
    / ``coord`` / ``length``.  Their stored ``start``/``stop`` can come from a
    larger CAD bounding box (e.g. 0…1.651 mm for a copper sheet at z=1.651 mm).
    The Mesh Viewer used that box to focus the slice, so selecting the trace
    put the plane at 0.8255 mm and the trace was not visible.  Use the polygon
    geometry here; every other kind keeps the normal Cartesian AABB.
    """
    if str(prim.get("kind", "box")) == "polygon":
        try:
            from app.meshing.polygon_geometry import polygon_bbox

            bb = polygon_bbox(
                prim.get("points"),
                prim.get("axis", "z"),
                prim.get("coord", 0.0),
                prim.get("length", 0.0),
            )
            if bb is not None:
                return bb
        except Exception:  # noqa: BLE001 — fall back to start/stop
            pass
    return cartesian_primitive_bbox(prim)


def cartesian_primitive_bbox(
    prim: dict[str, Any],
) -> tuple[list[float], list[float]] | None:
    """AABB ``(lo, hi)`` in drawing units for a primitive dict, or ``None``.

    Uses ``start``/``stop`` when present (already the exact bbox for every kind
    except cylinders and shells) and additionally expands the radius onto the
    two axes perpendicular to the cylinder axis.  A shell's ``radius`` is its
    *inner* radius; the wall grows outward by ``shell_width``.
    """
    kind = str(prim.get("kind", "box"))
    if kind not in _ALLOWED_KINDS:
        return None

    start = prim.get("start")
    stop = prim.get("stop")

    if kind in ("cylinder", "cylindrical_shell"):
        if not start or not stop:
            return None
        lo = [0.0, 0.0, 0.0]
        hi = [0.0, 0.0, 0.0]
        axis = None
        for i in range(3):
            lo[i], hi[i] = _span(float(start[i]), float(stop[i]))
            if axis is None and hi[i] - lo[i] > 0.0:
                axis = i
        radius = abs(float(prim.get("radius", 0.0)))
        if kind == "cylindrical_shell":
            radius += abs(float(prim.get("shell_width", 0.0)))
        for i in range(3):
            if i != axis:
                lo[i] -= radius
                hi[i] += radius
        return lo, hi

    if kind in ("sphere", "spherical_shell"):
        center = prim.get("center")
        radius = abs(float(prim.get("radius", 0.0)))
        if kind == "spherical_shell":
            radius += abs(float(prim.get("shell_width", 0.0)))
        if center and len(center) == 3 and (not start or not stop or kind == "spherical_shell"):
            lo = [float(center[i]) - radius for i in range(3)]
            hi = [float(center[i]) + radius for i in range(3)]
            return lo, hi
        if not start or not stop:
            return None

    if not start or not stop:
        return None
    lo = [0.0, 0.0, 0.0]
    hi = [0.0, 0.0, 0.0]
    for i in range(3):
        lo[i], hi[i] = _span(float(start[i]), float(stop[i]))
    return lo, hi


def domain_air_margin_units(mesh: Any, sim: Any, boundary: Any, targets: Any) -> float:
    """FDTD domain air margin (structure → PML) in drawing units.

    Antenna mode owns a symmetric margin driven by ``sim.antenna_pml_lambda``
    (λ at f_start); otherwise the boundary's own air-margin list applies
    ("auto" resolves to λ/4 at f_max).
    """
    from app.meshing.rules import air_margin_units, wavelength_m

    if getattr(sim, "antenna_mode", False):
        f_lo = min(float(mesh.start_frequency or 0.0), float(mesh.stop_frequency or 0.0))
        if f_lo <= 0.0:
            f_lo = targets.f_max_hz
        frac = float(getattr(sim, "antenna_pml_lambda", 0.5) or 0.5)
        return frac * wavelength_m(f_lo, 1.0) / targets.unit_m
    air = air_margin_units(mesh, list(boundary.air_margin), targets)
    vals = [float(a) for a in air if isinstance(a, (int, float))]
    return min(vals) if vals else 0.0


def domain_box_units(project: Any, primitives: list[dict]) -> tuple[list[float], list[float]] | None:
    """FDTD domain box ``(lo, hi)`` in drawing units from geometry + boundary.

    The mesh viewer uses this to redraw the domain outline immediately after a
    boundary/air-margin edit, without rebuilding the CSX or the mesh.  Returns
    ``None`` when no primitive carries a usable bounding box.
    """
    import math

    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    found = False
    for prim in primitives:
        bb = cartesian_primitive_bbox(prim)
        if bb is None:
            continue
        found = True
        for i in range(3):
            lo[i] = min(lo[i], float(bb[0][i]))
            hi[i] = max(hi[i], float(bb[1][i]))
    if not found or not all(math.isfinite(v) for v in lo + hi):
        return None
    air = [0.0] * 6
    try:
        from app.meshing.rules import air_margin_units, compute_targets

        targets = compute_targets(project.mesh)
        air = [
            float(v)
            for v in air_margin_units(
                project.mesh, list(project.boundary.air_margin), targets
            )
        ]
    except Exception:  # noqa: BLE001 — the outline must not depend on meshing
        air = [0.0] * 6
    if len(air) != 6:
        air = [0.0] * 6
    box_lo = [lo[i] - air[2 * i] for i in range(3)]
    box_hi = [hi[i] + air[2 * i + 1] for i in range(3)]
    from app.meshing.symmetry import clip_box

    return clip_box(box_lo, box_hi, getattr(project, "boundary", None))


def nf2ff_box_clearance_units(
    primitives: list[dict], start, stop
) -> tuple[float, str]:
    """Minimum stand-off between the NF2FF box and the geometry AABB.

    Returns ``(clearance, face)`` in drawing units; negative means the box
    cuts into the geometry.  ``face`` is ``"xmin"``, ``"xmax"``, … for the
    closest face.  Used by the run generator to warn when the box sits in the
    reactive near field (a too-small clearance overestimates Prad/efficiency).
    """
    import math

    lo = [math.inf, math.inf, math.inf]
    hi = [-math.inf, -math.inf, -math.inf]
    found = False
    for prim in primitives or []:
        bbox = cartesian_primitive_bbox(prim)
        if bbox is None:
            continue
        found = True
        for i in range(3):
            lo[i] = min(lo[i], float(bbox[0][i]))
            hi[i] = max(hi[i], float(bbox[1][i]))
    if not found:
        return math.inf, ""
    try:
        faces = [
            (float(lo[0] - start[0]), "xmin"),
            (float(stop[0] - hi[0]), "xmax"),
            (float(lo[1] - start[1]), "ymin"),
            (float(stop[1] - hi[1]), "ymax"),
            (float(lo[2] - start[2]), "zmin"),
            (float(stop[2] - hi[2]), "zmax"),
        ]
    except (TypeError, ValueError, IndexError):
        return math.inf, ""
    return min(faces, key=lambda item: item[0])


def nf2ff_fit_box(
    lo: list[float], hi: list[float], margin: float
) -> tuple[list[float], list[float]]:
    """NF2FF integration box: an *equal* ``margin`` on all six faces of the
    geometry bbox ``(lo, hi)``.

    The surface must sit at the same stand-off distance on every face: an
    anisotropic box (e.g. a squeezed z margin) sits partly inside the reactive
    near field on the close faces and yields a tilted ("egg"-shaped) far field
    even for a symmetric source.
    """
    start = [float(lo[i]) - margin for i in range(3)]
    stop = [float(hi[i]) + margin for i in range(3)]
    return start, stop


def nf2ff_box_center(start: list[float], stop: list[float]) -> list[float]:
    """Geometric centre of an NF2FF box ``(start, stop)``."""
    return [0.5 * (float(start[i]) + float(stop[i])) for i in range(3)]


def nf2ff_center_offset(
    start: list[float], stop: list[float], center: list[float] | None
) -> float:
    """Max |``center`` − box centre| over the three axes (drawing units).

    openEMS expands the recorded box faces onto a far-field sphere centred at
    ``nf2ff.center``; the box must be centred on that same point, otherwise the
    surface integral is evaluated off-centre and the pattern comes out distorted
    (e.g. a dipole Dmax 2.1 → 3.3 dBi, a 45° instead of 78° beamwidth). This is a
    pure box-geometry check — it needs no knowledge of the geometry (the source
    may be arbitrarily asymmetric).
    """
    c = nf2ff_box_center(start, stop)
    if not center:
        return max(abs(c[i]) for i in range(3))
    return max(abs(float(center[i]) - c[i]) for i in range(3))


def nf2ff_fit_margin_units(mesh: Any, sim: Any, boundary: Any, targets: Any) -> float:
    """Distance from the geometry bbox to the NF2FF box, in drawing units.

    Antenna mode (``sim.antenna_mode``): ``sim.antenna_nf2ff_lambda`` × λ at
    f_start — λ at the LOWEST band frequency so the surface reaches the far
    field for the whole band — clamped to 0.8× the domain air margin so the box
    stays strictly inside the PML.

    Otherwise (PCB / generic runs): λ/2 at f_max, clamped to 80 % of the air
    margin.  The old ``0.7 × λ/4`` box (0.175 λ) sat in the reactive near
    field of electrically large structures — a horn at 12.5 GHz had only
    3.7 mm stand-off (λ/4 = 5.2 mm) and its NF2FF Prad came out ~2× the
    accepted port power (efficiency > 1).  Half a wavelength keeps the
    integration surface in the radiating near field while still fitting
    inside the PML clearance.
    """
    from app.meshing.rules import wavelength_m

    if getattr(sim, "antenna_mode", False):
        f_lo = min(float(mesh.start_frequency or 0.0), float(mesh.stop_frequency or 0.0))
        if f_lo <= 0.0:
            f_lo = targets.f_max_hz
        frac = float(getattr(sim, "antenna_nf2ff_lambda", 0.5) or 0.5)
        margin = frac * wavelength_m(f_lo, 1.0) / targets.unit_m
        air = domain_air_margin_units(mesh, sim, boundary, targets)
        if air > 0.0:
            margin = min(margin, 0.8 * air)
        return margin
    lam = wavelength_m(max(mesh.start_frequency, mesh.stop_frequency), 1.0)
    margin = 0.5 * lam / targets.unit_m
    air = domain_air_margin_units(mesh, sim, boundary, targets)
    if air > 0.0:
        margin = min(margin, 0.8 * air)
    return margin
