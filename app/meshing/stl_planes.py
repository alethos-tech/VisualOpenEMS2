"""Grid lines on the flat faces of imported STEP/STL solids.

easyMesh only reads the bounding box of a ``PolyhedronReader`` primitive (its
z handling is AABB-only, and the x/y vertex path needs vertices CSXCAD does not
expose before the file is read).  A stepped or corrugated horn imported from
CAD therefore gets grid lines only on its outer box: every step and slot face
falls somewhere inside a cell and the FDTD model becomes a coarse, shifted
staircase of the real part.

This pass runs right after ``easyMesh.GenerateMesh`` (preview build and solver
script alike, see :func:`app.meshing.easy_wrapper.generate_mesh`):

* every axis-aligned face plane of an imported solid becomes a grid line;
* planes closer than ``min_sep`` collapse to one line (a 4 µm CAD sliver must
  not set the global timestep);
* auto lines that would leave a sliver cell next to a new plane are dropped;
* ``CSXCAD.SmoothMeshLines`` then re-grades the axis (max cell, grading ratio)
  around the new lines.

The face-plane lines are authored coordinates (``coord_diag.source_coordinates``
already lists every STL vertex), so the later repair pass keeps them.

Pure helpers (:func:`face_planes`, :func:`merge_close`, :func:`insert_planes`)
are testable without CSXCAD.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np

_AXES = "xyz"
#: a triangle is flat along an axis when its extent there is below this
#: fraction of its largest extent (CAD exports are exact to ~1e-9)
_FLAT_REL_TOL = 1e-6
#: two coordinates closer than this (relative) are the same line: the app
#: stores geometry in float32, so 3.4 and 3.4000000954 must not make a cell
_SAME_REL_TOL = 1e-6
#: smallest allowed distance between two inserted planes, as a fraction of the
#: max cell, when the project sets no min cell size
DEFAULT_MIN_SEP_FRACTION = 1.0 / 6.0


def load_primitive_triangles(pr: Mapping[str, Any]) -> np.ndarray | None:
    """Triangles ``(n, 3, 3)`` of an ``stl`` primitive, or ``None``."""
    if str(pr.get("kind", "")) != "stl":
        return None
    for key in ("path", "mesh_path", "stl_path"):
        raw = pr.get(key)
        if not raw:
            continue
        p = Path(str(raw))
        if not p.exists():
            continue
        try:
            if p.suffix.lower() == ".npy":
                tris = np.load(str(p))
            else:
                from app.freecad_io.freecad_mesh import load_stl_or_obj_triangles

                tris = load_stl_or_obj_triangles(p)
        except Exception:  # noqa: BLE001 — a missing mesh only skips the pass
            continue
        if tris is None:
            continue
        arr = np.asarray(tris, dtype=float)
        if arr.ndim == 2 and arr.shape[1] == 3 and arr.shape[0] % 3 == 0:
            arr = arr.reshape(-1, 3, 3)
        if arr.ndim == 3 and arr.shape[1:] == (3, 3) and len(arr):
            return arr
    return None


def face_planes(tris: np.ndarray) -> dict[str, list[float]]:
    """Coordinates of the axis-aligned faces of a triangle mesh, per axis."""
    out: dict[str, list[float]] = {ax: [] for ax in _AXES}
    arr = np.asarray(tris, dtype=float)
    if arr.ndim != 3 or arr.shape[1:] != (3, 3) or not len(arr):
        return out
    size = np.ptp(arr.reshape(-1, 3), axis=0).max()
    tol = max(float(size), 1e-12) * _FLAT_REL_TOL
    for i, ax in enumerate(_AXES):
        c = arr[:, :, i]
        flat = np.ptp(c, axis=1) <= tol
        # a degenerate (zero-area) triangle says nothing about a face
        other = [j for j in range(3) if j != i]
        span = np.ptp(arr[:, :, other], axis=1).min(axis=1)
        flat &= span > tol
        if np.any(flat):
            # float32 like every other authored coordinate (quantize.f32), so
            # the plane coincides with the face CSXCAD actually sees
            vals = np.asarray(c[flat, 0], dtype=np.float32).astype(float)
            out[ax] = sorted({float(v) for v in vals})
    return out


def primitive_face_planes(
    primitives: Iterable[Mapping[str, Any]] | None,
) -> dict[str, list[float]]:
    """Union of the face planes of every imported (``stl``) primitive."""
    out: dict[str, set[float]] = {ax: set() for ax in _AXES}
    for pr in primitives or []:
        tris = load_primitive_triangles(pr)
        if tris is None:
            continue
        for ax, vals in face_planes(tris).items():
            out[ax].update(vals)
    return {ax: sorted(vals) for ax, vals in out.items()}


def merge_close(values: Sequence[float], min_sep: float) -> list[float]:
    """Sorted values with neighbours closer than ``min_sep`` collapsed.

    Greedy from the low end: a value is kept when it is at least ``min_sep``
    above the last kept one.  Deterministic, so preview and solver agree.
    """
    kept: list[float] = []
    for v in sorted(float(x) for x in values):
        if not kept or v - kept[-1] >= min_sep:
            kept.append(v)
    return kept


def _fill_cell(
    a: float, b: float, dl: float | None, dr: float | None, ratio: float, max_res: float
) -> list[float]:
    """Interior lines that ramp the cell ``[a, b]`` down to its neighbours.

    ``dl`` / ``dr`` are the neighbouring cell sizes (``None`` at a domain
    end).  Cells grow by ``ratio`` from both ends towards the middle and none
    exceeds ``max_res``.  No new cell may be smaller than the smaller
    neighbour: when that is impossible (a cell less than twice its neighbour),
    nothing is inserted and the jump (at most 2:1) is kept — splitting it
    would only move a worse jump next door and shrink the timestep.
    """
    sl = float(dl) if dl else None
    sr = float(dr) if dr else None
    floor = min(v for v in (sl, sr, float(b) - float(a)) if v is not None)
    lo, hi = float(a), float(b)
    left: list[float] = []
    right: list[float] = []

    def ok(gap: float) -> bool:
        return (
            gap <= max_res * (1 + 1e-9)
            and (sl is None or gap <= ratio * sl * (1 + 1e-9))
            and (sr is None or gap <= ratio * sr * (1 + 1e-9))
        )

    for _ in range(256):
        gap = hi - lo
        if ok(gap):
            break
        grow_left = sr is None or (sl is not None and sl <= sr)
        s = sl if grow_left else sr
        step = min(s * ratio, max_res)
        rest = gap - step
        if rest < step / ratio:
            # the last step would leave a sliver: split what is left in two,
            # but only when both halves stay at least as large as the floor
            if 0.5 * gap >= floor * (1 - 1e-9):
                (left if grow_left else right).append(lo + 0.5 * gap)
            break
        if grow_left:
            lo += step
            left.append(lo)
            sl = step
        else:
            hi -= step
            right.append(hi)
            sr = step
    out = left + right[::-1]
    if out:
        cells = np.diff([float(a)] + out + [float(b)])
        if cells.min() < floor * (1 - 1e-9):
            return []
    return out


def enforce_grading(
    lines: Sequence[float],
    ratio: float,
    max_res: float | None = None,
    max_iter: int = 400,
) -> np.ndarray:
    """Add lines until no two neighbouring cells differ by more than ``ratio``.

    The larger cell of each jump is filled with a two-sided geometric ramp
    (:func:`_fill_cell`): new cells are never smaller than the neighbour they
    grow from, so the min-cell floor and the timestep are unchanged.  Lines are
    only added, never moved; a jump that cannot be improved is left as is.
    """
    arr = np.unique(np.asarray(lines, dtype=float))
    if arr.size < 3 or ratio <= 1.0:
        return arr
    cap = float(max_res) if max_res else float(np.max(np.diff(arr)))
    stuck: set[tuple[float, float]] = set()
    for _ in range(max_iter):
        d = np.diff(arr)
        r = np.maximum(d[1:] / d[:-1], d[:-1] / d[1:])
        order = np.argsort(r)[::-1]
        progress = False
        for j in order:
            if r[j] <= ratio * (1.0 + 1e-6):
                break
            k = j + 1 if d[j + 1] > d[j] else j  # index of the larger cell
            key = (round(float(arr[k]), 12), round(float(arr[k + 1]), 12))
            if key in stuck:
                continue
            dl = float(d[k - 1]) if k > 0 else None
            dr = float(d[k + 1]) if k + 1 < d.size else None
            fill = _fill_cell(arr[k], arr[k + 1], dl, dr, ratio, max(cap, float(d[k])))
            if not fill:
                stuck.add(key)
                continue
            arr = np.unique(np.concatenate([arr, np.asarray(fill, dtype=float)]))
            progress = True
            break
        if not progress:
            break
    return arr


def _smooth(lines: np.ndarray, max_res: float, ratio: float) -> np.ndarray:
    """Cap cells at ``max_res`` (SmoothMeshLines), then fix grading jumps."""
    arr = np.unique(np.asarray(lines, dtype=float))
    try:
        from CSXCAD.SmoothMeshLines import SmoothMeshLines

        out = np.unique(np.asarray(SmoothMeshLines(arr, max_res, ratio), dtype=float))
        if out.size >= arr.size:
            arr = out
    except Exception:  # noqa: BLE001 — keep the unsmoothed grid
        pass
    return enforce_grading(arr, ratio, max_res)


def insert_planes(
    lines: Sequence[float],
    planes: Sequence[float],
    min_sep: float,
    max_res: float,
    ratio: float,
    protected: Iterable[float] = (),
) -> tuple[np.ndarray, list[float]]:
    """Grid of one axis with ``planes`` on it; returns ``(lines, inserted)``.

    Domain ends stay fixed and planes outside the domain are ignored.  An
    existing line within ``min_sep`` of a plane is replaced by the plane unless
    it is protected (a port face, a manual line ...); a plane within ``min_sep``
    of a protected line is represented by that line.
    """
    arr = np.unique(np.asarray(lines, dtype=float))
    if arr.size < 2 or min_sep <= 0:
        return arr, []
    lo, hi = float(arr[0]), float(arr[-1])
    prot = np.asarray(sorted(float(v) for v in protected), dtype=float)
    prot = prot[(prot > lo) & (prot < hi)] if prot.size else prot

    inside = [p for p in merge_close(planes, min_sep) if lo + min_sep <= p <= hi - min_sep]
    new: list[float] = []
    for p in inside:
        if prot.size and np.min(np.abs(prot - p)) < min_sep:
            continue
        if np.min(np.abs(arr - p)) <= _SAME_REL_TOL * max(1.0, abs(p)):
            continue  # already on the grid (up to float32 rounding)
        new.append(p)
    if not new:
        return arr, []
    planes_arr = np.asarray(new, dtype=float)
    keep = []
    for v in arr:
        if v in (lo, hi):
            keep.append(v)
            continue
        if prot.size and np.min(np.abs(prot - v)) <= _SAME_REL_TOL * max(1.0, abs(v)):
            keep.append(v)
            continue
        if np.min(np.abs(planes_arr - v)) < min_sep:
            continue  # would leave a sliver cell next to the new plane
        keep.append(v)
    merged = np.unique(np.concatenate([np.asarray(keep, dtype=float), planes_arr]))
    return _smooth(merged, max_res, ratio), new


def apply_stl_face_planes(
    CSX,
    planes: Mapping[str, Sequence[float]] | None,
    mesh: Any,
    targets: Any,
    protected: Mapping[str, Iterable[float]] | None = None,
    max_res: float | None = None,
) -> dict[str, int]:
    """Put the face planes on the CSX grid; returns ``{axis: n_inserted}``.

    ``max_res`` is the max cell easyMesh actually used (its setup's
    ``max_cellsize``: antenna mode meshes finer than ``targets``).
    """
    if not planes or not any(planes.get(ax) for ax in _AXES):
        return {}
    from app.meshing.coord_diag import requested_min_cellsize

    max_res = float(max_res or targets.max_cell_units)
    try:
        ratio = float(mesh.effective_max_grading_ratio())
    except Exception:  # noqa: BLE001
        ratio = 1.5
    ratio = min(max(ratio, 1.1), 2.0)
    grid = CSX.GetGrid()
    stats: dict[str, int] = {}
    for i, ax in enumerate(_AXES):
        vals = list(planes.get(ax) or [])
        if not vals:
            continue
        floor = requested_min_cellsize(mesh, axis=ax) or 0.0
        min_sep = max(float(floor), DEFAULT_MIN_SEP_FRACTION * max_res)
        lines = np.asarray(grid.GetLines(i), dtype=float)
        prot_ax = list((protected or {}).get(ax) or [])
        # STL vertices are in ``protected`` too: only the non-STL coordinates
        # (ports, dumps, manual lines, other primitives) outrank a plane.
        plane_set = {round(float(v), 9) for v in vals}
        prot_ax = [v for v in prot_ax if round(float(v), 9) not in plane_set]
        new_lines, inserted = insert_planes(
            lines, vals, min_sep, max_res, ratio, protected=prot_ax
        )
        if inserted:
            grid.SetLines(i, new_lines)
            stats[ax] = len(inserted)
    return stats


def stl_plane_setup(project: Any, primitives, manual_lines=None) -> dict | None:
    """``{"planes", "protected"}`` for :func:`apply_stl_face_planes`, or None.

    ``protected`` are the authored coordinates of everything *except* the
    imported solids (ports, dumps, NF2FF, boxes, manual lines): those outrank a
    face plane that lands within ``min_sep`` of them.  Shared by the preview
    build and the solver script so both produce the same grid.
    """
    if str(getattr(getattr(project, "mesh", None), "coord_system", "cartesian")) == "cylindrical":
        return None
    planes = primitive_face_planes(primitives)
    if not any(planes.values()):
        return None
    from app.meshing.coord_diag import source_coordinates

    # A symmetry plane must be a grid line before the cut: without one the
    # cut halves the cell that straddles it (a 0.06 cell becomes 0.03 and
    # halves the timestep).
    try:
        from app.meshing.symmetry import planes as _sym_planes

        for ax, (_kind, coord) in _sym_planes(getattr(project, "boundary", None)).items():
            planes[ax] = sorted(set(planes.get(ax) or []) | {float(coord)})
    except Exception:  # noqa: BLE001 — symmetry is optional here
        pass
    sources = source_coordinates(project, primitives, manual_lines)
    protected = {
        ax: sorted(
            {float(v) for v, tag in sources.get(ax, []) if not str(tag).startswith("stl:")}
        )
        for ax in _AXES
    }
    return {"planes": planes, "protected": protected}


def regrade_axes(
    CSX, axes: Iterable[str], mesh: Any, targets: Any, max_res: float | None = None
) -> dict[str, int]:
    """Re-grade ``axes`` after the repair pass; returns ``{axis: n_added}``.

    The min-cell repair drops auto lines next to the dense face planes and can
    leave grading jumps of 3-4 (and cells above the max cell size).  Smoothing
    only *adds* lines into the larger cell of a jump, so no cell gets smaller
    than its smaller neighbour and the repair's floor stays intact.
    """
    max_res = float(max_res or targets.max_cell_units)
    try:
        ratio = float(mesh.effective_max_grading_ratio())
    except Exception:  # noqa: BLE001
        ratio = 1.5
    ratio = min(max(ratio, 1.1), 2.0)
    grid = CSX.GetGrid()
    out: dict[str, int] = {}
    for ax in axes:
        i = _AXES.index(ax)
        lines = np.unique(np.asarray(grid.GetLines(i), dtype=float))
        if lines.size < 2:
            continue
        new = _smooth(lines, max_res, ratio)
        if new.size > lines.size:
            grid.SetLines(i, new)
            out[ax] = int(new.size - lines.size)
    return out
