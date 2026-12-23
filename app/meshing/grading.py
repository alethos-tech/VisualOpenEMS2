"""Final grading pass: re-space the automatic lines between fixed lines.

The earlier passes (easyMesh, imported-solid face planes, ports, metal-edge
refinement, repairs) each keep their own lines graded, but the grid they leave
behind can still hold jumps of 2:1 where two of them meet - e.g. a 0.3 mm gap
between two slot faces of a corrugated horn split 0.114 + 0.186 next to a
0.098 cell.  Adding lines one cell at a time cannot fix that without creating
smaller cells; re-spacing the whole gap can (three 0.1 cells).

The pass works per *interval* between two consecutive fixed lines (authored
coordinates: geometry, ports, manual lines, and the domain ends):

* only intervals that violate the grading ratio are touched (inside, or
  against the cells on either side);
* the new spacing never has fewer cells than the old one, no cell is smaller
  than the smallest cell already on the axis (the time step stays the same)
  and none exceeds the max cell size;
* fixed lines never move, and neither do the two lines around an authored
  coordinate that is not on the grid (that cell is not re-spaced either);
  an interval with no feasible spacing is kept;
* first, a row of fixed lines closer than the max cell that alternates
  between whole and halved cells gets its lone automatic lines removed
  (see :func:`_merge_split_runs`) - halving such a row cannot be graded.

Pure functions; :func:`apply_final_grading` writes the CSX grid.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

import numpy as np

_AXES = "xyz"
#: two coordinates closer than this (relative) are the same line (float32 grid)
_SAME_REL_TOL = 1e-6
#: tolerance on the ratio test
_RATIO_TOL = 1e-6
#: how many extra cells an interval may get beyond its current count
MAX_EXTRA_CELLS = 12
#: re-spaced intervals per axis at most (each one changes its neighbours'
#: context, so the intervals are re-evaluated after every change)
MAX_SWEEPS = 400


def _ratios(cells: np.ndarray) -> np.ndarray:
    return np.maximum(cells[1:] / cells[:-1], cells[:-1] / cells[1:])


def graded_cells(
    gap: float,
    n: int,
    left: float | None,
    right: float | None,
    ratio: float,
    max_cell: float,
    floor: float,
) -> np.ndarray | None:
    """``n`` cells filling ``gap``, graded against the outer cells, or None.

    ``left`` / ``right`` are the cells just outside the interval (None at a
    domain end).  Every cell lies within ``[floor, max_cell]``, neighbours
    (including the outer cells) differ by at most ``ratio``.  The cells are a
    blend of the largest and the smallest admissible sequence; both obey the
    ratio, so the blend does too.
    """
    if n < 1 or gap <= 0.0:
        return None
    i = np.arange(1, n + 1, dtype=float)
    upper = np.full(n, float(max_cell))
    lower = np.full(n, float(floor))
    if left:
        upper = np.minimum(upper, float(left) * ratio**i)
        lower = np.maximum(lower, float(left) / ratio**i)
    if right:
        k = n + 1 - i
        upper = np.minimum(upper, float(right) * ratio**k)
        lower = np.maximum(lower, float(right) / ratio**k)
    if np.any(lower > upper * (1.0 + 1e-12)):
        return None
    lo_sum, hi_sum = float(lower.sum()), float(upper.sum())
    if gap < lo_sum * (1.0 - 1e-9) or gap > hi_sum * (1.0 + 1e-9):
        return None
    t = 0.0 if hi_sum - lo_sum <= 0.0 else (gap - lo_sum) / (hi_sum - lo_sum)
    t = min(1.0, max(0.0, t))
    cells = lower + t * (upper - lower)
    return cells * (gap / float(cells.sum()))


def _violates(cells: np.ndarray, left: float | None, right: float | None, ratio: float) -> bool:
    limit = ratio * (1.0 + _RATIO_TOL)
    seq = list(cells)
    if left:
        seq.insert(0, float(left))
    if right:
        seq.append(float(right))
    arr = np.asarray(seq, dtype=float)
    return arr.size >= 2 and float(_ratios(arr).max()) > limit


def _anchor_mask(arr: np.ndarray, fix: np.ndarray, edg: np.ndarray) -> tuple[np.ndarray, set[int]]:
    """Lines that may not move, and the cells (by left index) holding an off-grid edge."""
    is_fixed = np.zeros(arr.size, dtype=bool)
    locked: set[int] = set()
    for vals, bracket in ((fix, False), (edg, True)):
        if not vals.size:
            continue
        k = np.clip(np.searchsorted(arr, vals), 1, arr.size - 1)
        tol = _SAME_REL_TOL * np.maximum(1.0, np.abs(vals))
        on_lo = np.abs(vals - arr[k - 1]) <= tol
        on_hi = np.abs(arr[k] - vals) <= tol
        is_fixed[k[on_lo] - 1] = True
        is_fixed[k[on_hi]] = True
        if bracket:
            off = ~(on_lo | on_hi)
            is_fixed[k[off] - 1] = True
            is_fixed[k[off]] = True
            locked |= {int(v) for v in k[off] - 1}
    is_fixed[0] = is_fixed[-1] = True
    return is_fixed, locked


def _merge_split_runs(
    arr: np.ndarray, fix: np.ndarray, edg: np.ndarray, ratio: float, max_cell: float
) -> tuple[np.ndarray, set[tuple[float, float]]]:
    """Drop the lone automatic line of fixed-to-fixed intervals that need none.

    A row of fixed lines closer than the max cell (the steps of a corrugated
    horn wall, every 0.12 mm) needs no line in between.  When some of those
    intervals still hold one automatic line, the row alternates between whole
    and halved cells, and no re-spacing can grade that: there is no room for a
    transition cell between two fixed lines.  A run of adjacent such intervals
    is merged back to one cell each - only when the run takes part in a
    grading violation and the merged cells grade against the cells on either
    side.  Merging only enlarges cells, so the time step cannot get worse.
    """
    merged: set[tuple[float, float]] = set()
    if arr.size < 4:
        return arr, merged
    limit = ratio * (1.0 + _RATIO_TOL)
    is_fixed, _locked = _anchor_mask(arr, fix, edg)
    anchors = np.nonzero(is_fixed)[0]
    cells = np.diff(arr)
    cand = [
        (int(a), int(b))
        for a, b in zip(anchors[:-1], anchors[1:])
        if b - a == 2 and float(arr[b] - arr[a]) <= max_cell
    ]
    runs: list[list[tuple[int, int]]] = []
    for a, b in cand:
        if runs and runs[-1][-1][1] == a:
            runs[-1].append((a, b))
        else:
            runs.append([(a, b)])
    drop: list[int] = []
    for run in runs:
        a0, b1 = run[0][0], run[-1][1]
        left = float(cells[a0 - 1]) if a0 > 0 else None
        right = float(cells[b1]) if b1 < cells.size else None
        now = ([left] if left else []) + list(cells[a0:b1]) + ([right] if right else [])
        if float(_ratios(np.asarray(now)).max()) <= limit:
            continue  # this run breaks nothing
        after = (
            ([left] if left else [])
            + [float(arr[b] - arr[a]) for a, b in run]
            + ([right] if right else [])
        )
        if len(after) >= 2 and float(_ratios(np.asarray(after)).max()) > limit:
            continue  # merging would not grade either
        drop.extend(a + 1 for a, _b in run)
        merged |= {(round(float(arr[a]), 9), round(float(arr[b]), 9)) for a, b in run}
    if drop:
        arr = np.delete(arr, drop)
    return arr, merged


def regrade_between_fixed(
    lines: Sequence[float],
    fixed: Iterable[float],
    ratio: float,
    max_cell: float,
    floor: float | None = None,
    edges: Iterable[float] | None = None,
) -> tuple[np.ndarray, int]:
    """Re-space the automatic lines of the intervals that break the grading.

    Returns ``(lines, n_intervals_changed)``.  ``floor`` defaults to the
    smallest cell on the axis, so the time step cannot get worse.

    ``fixed`` are the authored coordinates: one that is on the grid anchors
    its line.  ``edges`` (default: ``fixed``) are the coordinates whose
    position the grid must keep even when they are *not* on it - an edge
    easyMesh represents by the lines around it (the 1/3-2/3 rule at a metal
    edge): both lines around it are anchored and that cell is never
    re-spaced.  Vertices of imported solids are left out by the caller: their
    flat faces are on the grid already, the rest is a staircase.
    """
    from app.meshing.stl_planes import dedupe_lines

    arr = dedupe_lines(lines)
    if arr.size < 3 or ratio <= 1.0 or max_cell <= 0.0:
        return arr, 0
    fix = np.unique(np.asarray([float(v) for v in fixed], dtype=float))
    fix = fix[(fix > arr[0]) & (fix < arr[-1])]
    edg = fix if edges is None else np.unique(np.asarray([float(v) for v in edges], dtype=float))
    edg = edg[(edg > arr[0]) & (edg < arr[-1])]
    if floor is None:
        floor = float(np.diff(arr).min())
    changed: set[tuple[float, float]] = set()

    arr, merged = _merge_split_runs(arr, fix, edg, ratio, max_cell)
    changed |= merged

    for _ in range(MAX_SWEEPS):
        is_fixed, locked = _anchor_mask(arr, fix, edg)
        anchors = np.nonzero(is_fixed)[0]
        cells = np.diff(arr)

        # worst violating interval first
        todo: list[tuple[float, int, int]] = []
        for a, b in zip(anchors[:-1], anchors[1:]):
            if b - a == 1 and int(a) in locked:
                continue
            inner = cells[a:b]
            left = float(cells[a - 1]) if a > 0 else None
            right = float(cells[b]) if b < cells.size else None
            if not _violates(inner, left, right, ratio):
                continue
            seq = ([left] if left else []) + list(inner) + ([right] if right else [])
            todo.append((float(_ratios(np.asarray(seq)).max()), int(a), int(b)))
        if not todo:
            break
        todo.sort(reverse=True)
        progress = False
        for _worst, a, b in todo:
            inner = cells[a:b]
            left = float(cells[a - 1]) if a > 0 else None
            right = float(cells[b]) if b < cells.size else None
            gap = float(arr[b] - arr[a])
            n0 = int(b - a)
            for n in range(n0, n0 + MAX_EXTRA_CELLS + 1):
                new = graded_cells(gap, n, left, right, ratio, max_cell, floor)
                if new is not None:
                    break
            else:
                continue
            if n == n0 and np.allclose(new, inner, rtol=1e-9, atol=0.0):
                continue
            interior = float(arr[a]) + np.cumsum(new)[:-1]
            arr = np.unique(
                np.concatenate([arr[: a + 1], interior, arr[b:]])
            )
            changed.add((round(float(arr[a]), 9), round(float(arr[a + n]), 9)))
            progress = True
            break  # indices moved: recompute the intervals
        if not progress:
            break
    return arr, len(changed)


def apply_final_grading(
    CSX,
    mesh: Any,
    targets: Any,
    fixed: Mapping[str, Iterable[float]],
    edges: Mapping[str, Iterable[float]] | None = None,
) -> dict[str, int]:
    """Run :func:`regrade_between_fixed` on every axis; ``{axis: n_intervals}``."""
    try:
        ratio = float(mesh.effective_max_grading_ratio())
    except Exception:  # noqa: BLE001
        ratio = 1.5
    max_cell = float(getattr(targets, "max_cell_units", 0.0) or 0.0)
    # aim a hair inside both limits: the grid is stored as float32
    ratio *= 1.0 - 1e-5
    max_cell *= 1.0 - 1e-6
    grid = CSX.GetGrid()
    out: dict[str, int] = {}
    for i, ax in enumerate(_AXES):
        lines = np.unique(np.asarray(grid.GetLines(i), dtype=float))
        if lines.size < 3:
            continue
        new, n = regrade_between_fixed(
            lines,
            fixed.get(ax) or [],
            ratio,
            max_cell,
            edges=None if edges is None else (edges.get(ax) or []),
        )
        if n:
            grid.SetLines(i, new)
            out[ax] = n
    return out
