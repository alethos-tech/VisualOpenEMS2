"""Face-plane sheets: metal CSXCAD invents on the face of a solid with a hole.

When a grid line lies exactly on a flat face of an STL/polyhedron solid, and that
face has an opening (a waveguide through a plate, say), CSXCAD can classify the
points of the opening *on that plane* as metal: on the plane a point is as far
from the opening's rim as from its wall, and the tie is broken the wrong way.
Every field edge in that plane inside the opening then becomes PEC - a sheet
across the guide that the CAD does not contain. Nothing warns about it; the run
returns a wrong answer (measured on a dog-bone socket section: S11 -0.6 dB and
S21 -9 dB instead of -28 dB and 0.00 dB). Which faces are hit depends on the
tie-break: of the two plates there, only the antenna plate's top face was.

The test is direct and local. For every flat face plane of a solid that carries
a grid line, points of the plane are sampled through CSXCAD and compared with
the same points a quarter cell either side: metal on the plane but open on both
sides is the phantom sheet. The fix moves that one line off the face by a
thousandth of the local cell, re-tests, and only if neither side cures it removes
the line. The nudge keeps the face where the CAD has it (a 0.1 mm gap stays a
0.1 mm gap); removal would move it by up to half a cell, which the log states.

Pure apart from the callables it is given, so the tests run without CSXCAD.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Iterable, Sequence

import numpy as np

_AXES = ("x", "y", "z")
#: A grid line within this fraction of the local cell sits on the plane.
MATCH_FRACTION = 1e-3
#: Offset of the side samples, as a fraction of the smaller neighbouring cell.
SIDE_FRACTION = 0.25
#: How far a line is moved off the face, as a fraction of the local cell.
NUDGE_FRACTION = 1e-3
#: Upper bound on sampled points per plane (keeps the check below a second).
MAX_SAMPLES = 2500
#: A coordinate shared by this many vertices is a flat face plane.
MIN_FACE_VERTICES = 3


@dataclass
class FacePlane:
    """A flat face plane of one solid, with the solid's transverse extent."""

    axis: int
    value: float
    name: str
    lo: tuple[float, float]
    hi: tuple[float, float]


@dataclass
class PhantomSheet:
    """A grid line on a face plane where CSXCAD invents metal."""

    axis: int
    value: float
    names: list[str]
    sampled: int
    phantom: int
    action: str = ""  # "nudged", "removed" or "" (left)
    new_value: float | None = None
    reason: str = ""  # why a line was left in place

    def describe(self, unit: str = "mm") -> str:
        ax = _AXES[self.axis]
        head = (
            f"face-plane sheet: {ax} = {self.value:.6g} {unit} "
            f"({', '.join(self.names)}): {self.phantom}/{self.sampled} sampled points "
            "are metal on the plane but open on both sides"
        )
        if self.action == "nudged":
            return head + f" - grid line moved to {self.new_value:.9g} {unit}"
        if self.action == "removed":
            return head + (
                " - grid line REMOVED (nudging did not cure it); a metal/air "
                "step on this plane now sits up to half a cell away"
            )
        if self.reason:
            return head + f" - line left as it is ({self.reason})"
        return head + " - line left as it is"


@dataclass
class SheetReport:
    planes: list[FacePlane] = field(default_factory=list)
    sheets: list[PhantomSheet] = field(default_factory=list)


def face_planes(
    solids: Iterable[tuple[str, Sequence[float], Sequence[float], Sequence[Sequence[float]]]],
    tol: float = 1e-9,
) -> list[FacePlane]:
    """Flat face planes of each solid: its box faces and shared vertex levels.

    ``solids`` are ``(name, lo, hi, vertices)``; ``vertices`` may be empty, then
    only the six box faces are candidates. A primitive flat along an axis (a
    sheet) is skipped on that axis: a metal sheet on a plane is real.
    """
    out: list[FacePlane] = []
    for name, lo, hi, verts in solids:
        lo_a, hi_a = np.asarray(lo, float), np.asarray(hi, float)
        pts = np.asarray(verts, float).reshape(-1, 3) if len(verts) else np.zeros((0, 3))
        for ax in range(3):
            if hi_a[ax] - lo_a[ax] <= tol * max(1.0, abs(hi_a[ax])):
                continue
            levels = {float(lo_a[ax]), float(hi_a[ax])}
            if pts.size:
                counts = Counter(np.round(pts[:, ax], 9).tolist())
                levels.update(float(v) for v, n in counts.items() if n >= MIN_FACE_VERTICES)
            u, v = (ax + 1) % 3, (ax + 2) % 3
            for value in sorted(levels):
                out.append(
                    FacePlane(
                        ax, value, str(name),
                        (float(lo_a[u]), float(lo_a[v])),
                        (float(hi_a[u]), float(hi_a[v])),
                    )
                )
    return out


def _centres(lines: np.ndarray, lo: float, hi: float) -> np.ndarray:
    if lines.size < 2:
        return np.zeros(0)
    c = 0.5 * (lines[1:] + lines[:-1])
    return c[(c > lo) & (c < hi)]


def _local_cell(arr: np.ndarray, k: int) -> float:
    cells = np.diff(arr)
    left = cells[k - 1] if k > 0 else np.inf
    right = cells[k] if k < cells.size else np.inf
    return float(min(left, right))


def _count_phantom(
    value: float,
    axis: int,
    cu: np.ndarray,
    cv: np.ndarray,
    side: float,
    is_wall: Callable[[Sequence[float]], bool],
) -> tuple[int, int]:
    u, v = (axis + 1) % 3, (axis + 2) % 3
    sampled = phantom = 0
    for a in cu:
        for b in cv:
            pt = [0.0, 0.0, 0.0]
            pt[u], pt[v], pt[axis] = float(a), float(b), float(value)
            sampled += 1
            if not is_wall(pt):
                continue
            pt[axis] = value - side
            if is_wall(pt):
                continue
            pt[axis] = value + side
            if not is_wall(pt):
                phantom += 1
    return sampled, phantom


def _samples(grid, plane: FacePlane, max_samples: int):
    u, v = (plane.axis + 1) % 3, (plane.axis + 2) % 3
    cu = _centres(grid[_AXES[u]], plane.lo[0], plane.hi[0])
    cv = _centres(grid[_AXES[v]], plane.lo[1], plane.hi[1])
    if cu.size and cv.size:
        step = max(1, int(np.ceil(np.sqrt(cu.size * cv.size / float(max_samples)))))
        cu, cv = cu[::step], cv[::step]
    return cu, cv


def find_phantom_sheets(
    lines: dict[str, Sequence[float]],
    planes: Iterable[FacePlane],
    is_wall: Callable[[Sequence[float]], bool],
    max_samples: int = MAX_SAMPLES,
) -> list[PhantomSheet]:
    """Test every face plane that carries an inner grid line for a phantom sheet."""
    grid = {ax: np.asarray(sorted(lines.get(ax) or []), float) for ax in _AXES}
    by_line: dict[tuple[int, int], PhantomSheet] = {}
    for plane in planes:
        arr = grid[_AXES[plane.axis]]
        if arr.size < 3:
            continue
        k = int(np.argmin(np.abs(arr - plane.value)))
        local = _local_cell(arr, k)
        if not np.isfinite(local) or abs(arr[k] - plane.value) > MATCH_FRACTION * local:
            continue  # no grid line on the plane: nothing samples it
        if k == 0 or k == arr.size - 1:
            continue  # a domain face is never moved
        key = (plane.axis, k)
        if key in by_line:
            by_line[key].names.append(plane.name)
            continue
        cu, cv = _samples(grid, plane, max_samples)
        if cu.size == 0 or cv.size == 0:
            continue
        sampled, phantom = _count_phantom(
            float(arr[k]), plane.axis, cu, cv, SIDE_FRACTION * local, is_wall
        )
        if phantom:
            by_line[key] = PhantomSheet(plane.axis, float(arr[k]), [plane.name], sampled, phantom)
    return list(by_line.values())


def cure_sheets(
    lines: dict[str, Sequence[float]],
    sheets: Iterable[PhantomSheet],
    planes: Sequence[FacePlane],
    is_wall: Callable[[Sequence[float]], bool],
    max_samples: int = MAX_SAMPLES,
    max_cell: float | None = None,
) -> dict[str, list[float]]:
    """Move each sheet's line off the face (or remove it); return the new lines.

    ``max_cell`` caps removal: a line whose removal would merge its two cells
    into one larger than ``max_cell`` is left in place (the mesh validator
    would otherwise abort the run on a cell above the resolution limit).
    """
    out = {ax: [float(v) for v in lines.get(ax) or []] for ax in _AXES}
    for sheet in sheets:
        ax = _AXES[sheet.axis]
        arr = np.asarray(sorted(out[ax]), float)
        k = int(np.argmin(np.abs(arr - sheet.value)))
        if not 0 < k < arr.size - 1:
            continue
        local = _local_cell(arr, k)
        region = [p for p in planes if p.axis == sheet.axis and abs(p.value - sheet.value) <= MATCH_FRACTION * local]
        grid = {a: np.asarray(sorted(out[a]), float) for a in _AXES}
        cured = None
        for sign in (-1.0, 1.0):
            cand = float(arr[k] + sign * NUDGE_FRACTION * local)
            ok = True
            for plane in region:
                cu, cv = _samples(grid, plane, max_samples)
                if cu.size and cv.size:
                    _s, ph = _count_phantom(cand, sheet.axis, cu, cv, SIDE_FRACTION * local, is_wall)
                    if ph:
                        ok = False
                        break
            if ok:
                cured = cand
                break
        lst = [float(v) for v in arr]
        merged = float(arr[k + 1] - arr[k - 1])
        if cured is not None:
            lst[k] = cured
            sheet.action, sheet.new_value = "nudged", cured
        elif max_cell is not None and merged > max_cell * (1.0 + 1e-6):
            sheet.action = ""
            sheet.reason = (
                f"removing it would leave a {merged:.4g} cell, above the "
                f"{max_cell:.4g} maximum"
            )
            continue
        else:
            del lst[k]
            sheet.action = "removed"
        out[ax] = lst
    return out


def _solids(csx, is_wall_prop: Callable[[object], bool]):
    """``(name, lo, hi, vertices)`` of every wall primitive in a CSXCAD model."""
    solids = []
    for prim in csx.GetAllPrimitives():
        try:
            prop = prim.GetProperty()
            if not is_wall_prop(prop):
                continue
            bb = prim.GetBoundBox()
            lo, hi = np.asarray(bb[0], float), np.asarray(bb[1], float)
        except Exception:  # noqa: BLE001 - a primitive without a box is skipped
            continue
        if not (np.all(np.isfinite(lo)) and np.all(np.isfinite(hi))):
            continue
        verts: list[tuple[float, float, float]] = []
        try:
            n = int(prim.GetNumVertices())
            for i in range(n):
                p = prim.GetVertex(i)
                verts.append((float(p[0]), float(p[1]), float(p[2])))
        except Exception:  # noqa: BLE001 - not a polyhedron: box faces only
            verts = []
        try:
            name = f"{prop.GetName()}#{prim.GetID()}"
        except Exception:  # noqa: BLE001
            name = str(prop.GetName())
        solids.append((name, lo, hi, verts))
    return solids


def fix_face_plane_sheets(
    csx,
    log: Callable[[str], None] = print,
    unit: str = "mm",
    max_cell: float | None = None,
) -> SheetReport:
    """Find phantom sheets on the built grid of ``csx`` and cure them in place."""
    from app.simulation.wg_modes import WALL_KAPPA, csx_lookup

    metal_bit, material_bit = 4, 2

    def is_wall_prop(prop) -> bool:
        ptype = int(prop.GetType())
        if ptype & metal_bit:
            return True
        if ptype & material_bit:
            try:
                kappa = float(np.mean(np.atleast_1d(prop.GetMaterialProperty("kappa"))))
            except Exception:  # noqa: BLE001
                return False
            return kappa > WALL_KAPPA
        return False

    report = SheetReport()
    report.planes = face_planes(_solids(csx, is_wall_prop))
    if not report.planes:
        return report
    grid = csx.GetGrid()
    lines = {ax: [float(v) for v in grid.GetLines(i)] for i, ax in enumerate(_AXES)}
    lookup = csx_lookup(csx)

    def is_wall(p) -> bool:
        return bool(lookup(p)[0])

    report.sheets = find_phantom_sheets(lines, report.planes, is_wall)
    if not report.sheets:
        return report
    new = cure_sheets(lines, report.sheets, report.planes, is_wall, max_cell=max_cell)
    for i, ax in enumerate(_AXES):
        if new[ax] != lines[ax]:
            grid.SetLines(i, new[ax])
    for sheet in report.sheets:
        log("  WARNING " + sheet.describe(unit))
    return report
