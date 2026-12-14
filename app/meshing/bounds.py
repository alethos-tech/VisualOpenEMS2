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
    # easyMesh puts the PML cells OUTSIDE the air margin (``PML_8`` appends 8
    # cells of the max cell size), and openEMS absorbs inside the grid: the
    # domain the solver uses therefore ends that much further out.  Without
    # it the outline sat 8 cells inside the grid and the PML lines looked
    # like mesh outside the domain.
    pml = [0.0] * 6
    try:
        from app.meshing.rules import compute_targets as _ct

        boundary = project.boundary
        n_pml = int(getattr(boundary, "pml_size", 8) or 0)
        eff = project.effective_mesh() if hasattr(project, "effective_mesh") else project.mesh
        cell = float(_ct(eff).max_cell_units)
        kinds = [boundary.xmin, boundary.xmax, boundary.ymin, boundary.ymax, boundary.zmin, boundary.zmax]
        pml = [n_pml * cell if str(k).upper().startswith("PML") else 0.0 for k in kinds]
    except Exception:  # noqa: BLE001 — the outline must not depend on meshing
        pml = [0.0] * 6
    box_lo = [lo[i] - air[2 * i] - pml[2 * i] for i in range(3)]
    box_hi = [hi[i] + air[2 * i + 1] + pml[2 * i + 1] for i in range(3)]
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


def nf2ff_auto_fit(
    primitives: list[dict],
    mesh: Any,
    sim: Any,
    boundary: Any,
    targets: Any,
) -> tuple[list[float], list[float]] | None:
    """Fit the automatic NF2FF box around the geometry AABB.

    Returns ``(start, stop)`` or ``None`` when no primitive carries a usable
    bounding box.  This is the headless counterpart of the GUI's
    "Fit NF2FF to Geometry" action and is used before every run so a freshly
    generated project cannot keep the 2 mm model default.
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
    if not found or not all(math.isfinite(v) for v in lo + hi):
        return None
    margin = nf2ff_fit_margin_units(mesh, sim, boundary, targets)
    return nf2ff_fit_box(lo, hi, margin)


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


#: NF2FF box placement rule, shared by the automatic fit, the pre-run check and
#: the tests: the box stands at least ``λ/10`` off the geometry and at least
#: ``λ/4`` inside the PML, both at λ_min (the highest sweep frequency).
NF2FF_MIN_GEOMETRY_CLEARANCE_LAMBDA = 0.1
NF2FF_MIN_PML_CLEARANCE_LAMBDA = 0.25
#: Cells of slack kept between the PML rule and the air margin: the PML lines
#: and the box faces are both snapped onto the grid, which can eat up to about
#: a cell each out of the nominal distance.
NF2FF_PML_SNAP_SLACK_CELLS = 2.0


def nf2ff_clearance_limits_units(targets: Any) -> tuple[float, float]:
    """``(min geometry clearance, min PML clearance)`` of the NF2FF box, drawing units."""
    lam = float(targets.lambda_min_units)
    return (
        NF2FF_MIN_GEOMETRY_CLEARANCE_LAMBDA * lam,
        NF2FF_MIN_PML_CLEARANCE_LAMBDA * lam,
    )


def _ruled_margin_units(desired: float, air: float, targets: Any) -> float:
    """Clamp a desired box margin to the placement rule for a given air margin.

    The box may stand off the geometry by at most ``air − λ/4 − slack`` (so it
    keeps λ/4 from the PML) and by at least ``λ/10``.  When the air margin is
    too small for both, the geometry clearance wins and the pre-run check
    reports the PML violation, telling the user to enlarge the air margin.
    """
    geo_min, pml_min = nf2ff_clearance_limits_units(targets)
    if air <= 0.0:
        return max(desired, geo_min)
    slack = NF2FF_PML_SNAP_SLACK_CELLS * float(targets.max_cell_units)
    cap = air - pml_min - slack
    return max(geo_min, min(desired, cap))


def nf2ff_required_air_margin_units(targets: Any) -> float:
    """Smallest air margin (geometry → PML) that satisfies the placement rule."""
    geo_min, pml_min = nf2ff_clearance_limits_units(targets)
    return geo_min + pml_min + NF2FF_PML_SNAP_SLACK_CELLS * float(targets.max_cell_units)


#: Stand-off below which the pre-run check reports the NF2FF box as sitting in
#: the reactive near field (λ/4 at λ_min).  Stricter than the λ/10 floor of the
#: placement rule: λ/10 still records a usable surface, λ/4 is the recommended
#: distance, and the fit reaches it whenever the air margin leaves room.
NF2FF_RECOMMENDED_CLEARANCE_LAMBDA = 0.25


def nf2ff_air_margin_advice(mesh: Any, sim: Any, targets: Any) -> dict:
    """What it takes to give the fitted NF2FF box a λ/4 geometry clearance.

    Returns ``{"clearance", "air_margin"}`` in drawing units (the λ/4 target
    and the smallest air margin that lets the fit reach it: λ/4 + λ/4 to the
    PML + snap slack), plus ``"antenna_pml_lambda"`` — the Antenna-mode "PML
    distance" factor (× λ at f_start, rounded up to 0.05) that yields that air
    margin — and ``"text"``, a one-line instruction naming the GUI field.
    """
    import math

    from app.meshing.rules import wavelength_m

    lam = float(targets.lambda_min_units)
    clearance = NF2FF_RECOMMENDED_CLEARANCE_LAMBDA * lam
    _geo_min, pml_min = nf2ff_clearance_limits_units(targets)
    slack = NF2FF_PML_SNAP_SLACK_CELLS * float(targets.max_cell_units)
    air = clearance + pml_min + slack
    f_lo = min(float(mesh.start_frequency or 0.0), float(mesh.stop_frequency or 0.0))
    if f_lo <= 0.0:
        f_lo = float(targets.f_max_hz)
    lam_start = wavelength_m(f_lo, 1.0) / float(targets.unit_m)
    factor = math.ceil(air / lam_start * 20.0 - 1e-9) / 20.0 if lam_start > 0 else 0.0
    if getattr(sim, "antenna_mode", False):
        text = (
            "Simulation Parameters -> Simulation-Parameter tab -> Antenna "
            f"simulation -> PML distance >= {factor:.2f} x lambda (air margin "
            f">= {air:.4g}), Apply, Build Mesh, then Fit NF2FF"
        )
    else:
        text = (
            "Simulation Parameters -> Simulation-Parameter tab -> Boundary "
            "conditions -> untick 'Air margin auto' and set the air margin "
            f">= {air:.4g} (or Antenna simulation mode with PML distance >= "
            f"{factor:.2f} x lambda), Apply, Build Mesh, then Fit NF2FF"
        )
    return {
        "clearance": clearance,
        "air_margin": air,
        "antenna_pml_lambda": factor,
        "text": text,
    }


def nf2ff_pml_clearance_units(
    lines: list[Any], pml_cells: list[int], start: list[float], stop: list[float]
) -> tuple[float, str]:
    """Minimum distance from the NF2FF box to the inner PML boundary.

    ``lines`` are the x, y, z grid lines; ``pml_cells`` the PML thickness in
    cells of each face (``xmin, xmax, ymin, ymax, zmin, zmax``; 0 for a face
    that is not PML).  Returns ``(clearance, face)``; ``(inf, "")`` when no face
    is PML.  Negative means the box reaches into the PML.
    """
    import math

    names = ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax")
    best = (math.inf, "")
    for axis in range(3):
        grid = sorted(float(v) for v in lines[axis])
        lo = min(float(start[axis]), float(stop[axis]))
        hi = max(float(start[axis]), float(stop[axis]))
        n_lo, n_hi = int(pml_cells[2 * axis]), int(pml_cells[2 * axis + 1])
        if n_lo > 0 and len(grid) > n_lo:
            best = min(best, (lo - grid[n_lo], names[2 * axis]))
        if n_hi > 0 and len(grid) > n_hi:
            best = min(best, (grid[-1 - n_hi] - hi, names[2 * axis + 1]))
    return best


def nf2ff_fit_margin_units(mesh: Any, sim: Any, boundary: Any, targets: Any) -> float:
    """Distance from the geometry bbox to the NF2FF box, in drawing units.

    The desired stand-off is ``sim.antenna_nf2ff_lambda`` × λ at f_start in
    antenna mode (``sim.antenna_mode``), else λ/2 at f_max.  It is then held to
    the placement rule (:func:`_ruled_margin_units`): at least λ/10 off the
    geometry, at least λ/4 (plus two cells of snapping slack) inside the PML.

    The former cap — 0.8 × the air margin — left only 0.2 × the air margin to
    the PML: with the default λ/2 margin at W-band that was 0.4 mm nominal and
    one cell (0.18 mm) after the grid snap, so the recording surface sat in the
    PML's reach.  An equivalence-principle surface does not need λ/2 of
    stand-off; it needs to enclose every source and to record clean fields,
    which the PML does not provide.  The 'Edit box…' dialog (manual mode) can
    still place the box anywhere; the pre-run check then reports a violation.
    """
    from app.meshing.rules import wavelength_m

    air = domain_air_margin_units(mesh, sim, boundary, targets)
    if getattr(sim, "antenna_mode", False):
        f_lo = min(float(mesh.start_frequency or 0.0), float(mesh.stop_frequency or 0.0))
        if f_lo <= 0.0:
            f_lo = targets.f_max_hz
        frac = float(getattr(sim, "antenna_nf2ff_lambda", 0.5) or 0.5)
        desired = frac * wavelength_m(f_lo, 1.0) / targets.unit_m
    else:
        lam = wavelength_m(max(mesh.start_frequency, mesh.stop_frequency), 1.0)
        desired = 0.5 * lam / targets.unit_m
    return _ruled_margin_units(desired, air, targets)


def fit_dump_box_to_grid(
    start: list[float], stop: list[float], lines: list[list[float]], tol: float = 1e-6
) -> tuple[list[float], list[float], list[str]] | None:
    """Fit a field-dump box into the FDTD grid; return ``(lo, hi, notes)``.

    ``lines`` are the x, y and z grid lines (drawing units).  Every axis is
    clipped to the domain, so a dump drawn for the full structure still records
    the computed part of a symmetry model.  A flat dump that lies on an outer
    face of the domain (a symmetry wall, PEC/PMC or the PML edge) records no
    usable field there, so it is moved to the next grid line inward.  ``notes``
    says what was changed; it is empty when the box already fitted.  Return
    ``None`` when the box misses the domain on some axis.
    """
    lo = [min(float(start[i]), float(stop[i])) for i in range(3)]
    hi = [max(float(start[i]), float(stop[i])) for i in range(3)]
    notes: list[str] = []
    for i, axis in enumerate("xyz"):
        grid = sorted(float(v) for v in lines[i])
        if len(grid) < 2:
            continue
        g0, g1 = grid[0], grid[-1]
        if hi[i] < g0 - tol or lo[i] > g1 + tol:
            return None
        flat = hi[i] - lo[i] <= tol
        if not flat and (lo[i] < g0 - tol or hi[i] > g1 + tol):
            lo[i], hi[i] = max(lo[i], g0), min(hi[i], g1)
            notes.append(
                f"{axis} clipped to the computed domain {lo[i]:.6g} .. {hi[i]:.6g}"
            )
        if flat and len(grid) >= 3:
            face = "min" if abs(lo[i] - g0) <= tol else "max" if abs(lo[i] - g1) <= tol else ""
            if face:
                lo[i] = hi[i] = grid[1] if face == "min" else grid[-2]
                notes.append(
                    f"plane on the {axis}{face} domain face (symmetry or boundary "
                    f"wall, no usable field there) moved one cell inside to "
                    f"{axis} = {lo[i]:.6g}"
                )
    return lo, hi, notes

