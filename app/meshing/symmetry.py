"""Symmetry planes: simulate a half or a quarter of a symmetric structure.

CST calls these symmetry planes; in openEMS they are a domain cut plus a wall
boundary on the cut face. A plane normal to an axis is

* an **electric wall (PEC)** where the electric field is normal to it (the
  tangential E vanishes), or
* a **magnetic wall (PMC)** where the electric field lies in it (the
  tangential H vanishes).

For a guide whose mode has E along y (TE10-like, the dog-bone guide), the
plane x = 0 is PMC and y = 0 is PEC; using both keeps a quarter of the cells.
The structure *and* its excitation must be mirror-symmetric about every plane
used - a symmetric guide then only couples to modes of the same symmetry,
which is exactly what the full model does.

Only the side at coordinate >= the plane is simulated; its lower face takes the
wall (:meth:`BoundarySpec.as_openems_list`). S-parameters need no correction:
every port loses the same fraction of its power, voltage and current, so the
wave ratios and the port impedance are unchanged. A waveguide port's mode is
solved on the full opening and openEMS samples it inside the cut domain.
Port powers, however, are those of the simulated part (1/2 or 1/4 of the full
structure) - see :func:`power_fraction`.

Verified against the full model on a straight dog-bone guide (openEMS 0.37):
S21 0.00 dB in both, S11 within the -30 dB mesh floor, 3.8x fewer cells.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

import numpy as np

AXES = "xyz"
#: A grid line closer to the plane than this fraction of the next cell is
#: dropped (the plane itself becomes the first line).
SNAP_FRACTION = 0.3
#: Share of mirrored sample points allowed to differ before the geometry is
#: reported as not symmetric (tessellation noise at walls stays below it).
MISMATCH_LIMIT = 0.01


def planes(boundary: Any) -> dict[str, tuple[str, float]]:
    """``{axis: (kind, coordinate)}`` for every axis with a symmetry plane."""
    out: dict[str, tuple[str, float]] = {}
    if boundary is None or not hasattr(boundary, "symmetry_kind"):
        return out
    coords = list(getattr(boundary, "symmetry_plane", None) or [0.0, 0.0, 0.0])
    coords += [0.0] * (3 - len(coords))
    for i, ax in enumerate(AXES):
        kind = boundary.symmetry_kind(ax)
        if kind:
            out[ax] = (kind, float(coords[i] or 0.0))
    return out


def power_fraction(boundary: Any) -> float:
    """Fraction of the full structure that is simulated (1, 1/2, 1/4, 1/8)."""
    return 0.5 ** len(planes(boundary))


def describe(boundary: Any) -> str:
    """One line for the run log, e.g. ``x = 0 PMC, y = 0 PEC (1/4 of the structure)``."""
    pl = planes(boundary)
    if not pl:
        return "none"
    parts = [f"{ax} = {c:g} {k}" for ax, (k, c) in pl.items()]
    return ", ".join(parts) + f" (1/{2 ** len(pl)} of the structure)"


def cut_lines(lines: Sequence[float], plane: float) -> list[float]:
    """Keep the lines above *plane* and start the axis exactly on it.

    Raises ``ValueError`` when the domain does not reach beyond the plane.
    """
    arr = np.unique(np.asarray(lines, dtype=float))
    if arr.size < 2 or arr[-1] <= plane:
        raise ValueError(
            f"the symmetry plane at {plane:g} is not inside the domain "
            f"({arr[0]:g} .. {arr[-1]:g}): nothing would be left to simulate"
        )
    above = arr[arr > plane]
    below = arr[arr <= plane]
    if above.size >= 2:
        first, second = above[0], above[1]
        # compare with the finer of the next cell and the cell the plane cuts,
        # so only a genuine sliver merges into the plane
        ref = second - first
        if below.size:
            ref = min(ref, first - below[-1])
        if first - plane < SNAP_FRACTION * ref:
            above = above[1:]
    return [float(plane)] + [float(v) for v in above]


def cut_grid(csx: Any, boundary: Any, log: Callable[[str], None] = print) -> dict:
    """Cut the CSX grid at every symmetry plane; return a report per axis."""
    report: dict[str, dict] = {}
    grid = csx.GetGrid()
    for ax, (kind, plane) in planes(boundary).items():
        i = AXES.index(ax)
        old = np.asarray(grid.GetLines(i), dtype=float)
        new = cut_lines(old, plane)
        grid.SetLines(i, new)
        report[ax] = {"kind": kind, "plane": plane, "lines_before": int(old.size),
                      "lines_after": len(new)}
        log(
            f"  symmetry: {ax} >= {plane:g} ({kind} wall on the {ax}min face), "
            f"{old.size} -> {len(new)} lines"
        )
    return report


def clip_box(lo: Sequence[float], hi: Sequence[float], boundary: Any) -> tuple[list[float], list[float]]:
    """Clip a domain box ``(lo, hi)`` to the simulated side of every plane."""
    lo2, hi2 = [float(v) for v in lo], [float(v) for v in hi]
    for ax, (_kind, plane) in planes(boundary).items():
        i = AXES.index(ax)
        if lo2[i] < plane < hi2[i]:
            lo2[i] = plane
    return lo2, hi2


# --------------------------------------------------------------------------- checks
@dataclass
class SymmetryCheck:
    """Mirror test of the geometry and the ports about the symmetry planes."""

    sampled: dict[str, int] = field(default_factory=dict)
    mismatched: dict[str, int] = field(default_factory=dict)
    example: dict[str, list[float]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def fraction(self, axis: str) -> float:
        n = self.sampled.get(axis, 0)
        return self.mismatched.get(axis, 0) / n if n else 0.0


def _cell_centres(lines: np.ndarray, count: int) -> np.ndarray:
    centres = 0.5 * (lines[1:] + lines[:-1])
    if centres.size <= count:
        return centres
    idx = np.unique(np.linspace(0, centres.size - 1, count).round().astype(int))
    return centres[idx]


def check_geometry(
    lookup: Callable[[Sequence[float]], tuple[bool, float]],
    lines: dict[str, np.ndarray],
    boundary: Any,
    per_axis: int = 14,
) -> SymmetryCheck:
    """Compare the material at sample points with their mirror images.

    *lookup* is :func:`app.simulation.wg_modes.csx_lookup`; *lines* the full
    grid before the cut. Sample points are cell centres, so walls that sit on
    grid lines do not flip the result.
    """
    res = SymmetryCheck()
    for ax, (_kind, plane) in planes(boundary).items():
        i = AXES.index(ax)
        axes_pts = []
        for j, other in enumerate(AXES):
            arr = np.unique(np.asarray(lines.get(other, []), dtype=float))
            if arr.size < 2:
                axes_pts.append(np.asarray([]))
                continue
            pts = _cell_centres(arr, per_axis)
            if j == i:
                pts = pts[pts > plane]
                pts = pts[(2.0 * plane - pts) > arr[0]]  # mirror inside the domain
            axes_pts.append(pts)
        n = bad = 0
        for px in axes_pts[0]:
            for py in axes_pts[1]:
                for pz in axes_pts[2]:
                    p = [float(px), float(py), float(pz)]
                    q = list(p)
                    q[i] = 2.0 * plane - q[i]
                    a, b = lookup(p), lookup(q)
                    n += 1
                    same = a[0] == b[0] and (a[0] or abs(a[1] - b[1]) < 1e-6)
                    if not same:
                        bad += 1
                        res.example.setdefault(ax, p)
        res.sampled[ax] = n
        res.mismatched[ax] = bad
        if n and bad / n > MISMATCH_LIMIT:
            ex = res.example.get(ax)
            res.warnings.append(
                f"the geometry is not mirror-symmetric about {ax} = {plane:g}: "
                f"{bad}/{n} sample points differ from their mirror image "
                f"(e.g. at {', '.join(f'{v:.4g}' for v in ex or [])}) - "
                "the symmetric model would not match the full structure"
            )
    return res


def check_ports(ports: Sequence[Any], boundary: Any) -> list[str]:
    """Warn about ports the cut removes or halves in a way that changes them."""
    out: list[str] = []
    pl = planes(boundary)
    if not pl:
        return out
    for port in ports or []:
        try:
            start = [float(v) for v in port.start]
            stop = [float(v) for v in port.stop]
        except (AttributeError, TypeError, ValueError):
            continue
        name = str(getattr(port, "name", "") or "port")
        kind = str(getattr(port, "type", "") or "")
        for ax, (_k, plane) in pl.items():
            i = AXES.index(ax)
            lo, hi = min(start[i], stop[i]), max(start[i], stop[i])
            tol = 1e-9 * max(1.0, abs(hi - lo))
            if hi < plane - tol:
                out.append(
                    f"port '{name}' lies entirely in the removed half ({ax} < {plane:g}): "
                    "it is not simulated - move it or drop this symmetry plane"
                )
            elif lo < plane - tol < plane + tol < hi:
                centred = abs((lo + hi) - 2.0 * plane) <= 1e-6 * max(1.0, hi - lo)
                if not centred:
                    out.append(
                        f"port '{name}' crosses {ax} = {plane:g} off-centre "
                        f"({lo:g} .. {hi:g}): the structure is not symmetric there"
                    )
                elif kind in ("rect_waveguide", "circ_waveguide"):
                    out.append(
                        f"port '{name}' ({kind}) is cut by {ax} = {plane:g}: the "
                        "analytic mode is not verified with symmetry - use the "
                        "mode-solver 'waveguide' port, which is"
                    )
                elif kind not in ("waveguide", "probe"):
                    out.append(
                        f"port '{name}' ({kind or 'lumped'}) is cut in half by "
                        f"{ax} = {plane:g}: a lumped port's impedance changes with "
                        "the cut (half the width: twice the resistance on a PMC "
                        "plane) - check its definition"
                    )
    return out


def pin_to_planes(
    boundary: Any,
    original_start: Sequence[float],
    original_stop: Sequence[float],
    start: Sequence[float],
    stop: Sequence[float],
) -> tuple[list[float], list[float]]:
    """Put back on each symmetry plane the box face that crossed it.

    The run script shrinks the NF2FF box into the FDTD domain with a pad; on a
    cut axis the domain starts at the plane, so the pad pushes the face that
    belongs on the plane off it, :func:`nf2ff_faces` no longer sees it there
    and nothing is mirrored - the quarter-model far field then comes from a
    face cutting through the structure.  ``original_*`` is the box before the
    shrink, ``start``/``stop`` after it; the result is the shrunk box with
    every face that crossed a plane pinned onto that plane.
    """
    s, e = [float(v) for v in start], [float(v) for v in stop]
    for ax, (_kind, plane) in planes(boundary).items():
        i = AXES.index(ax)
        if min(float(original_start[i]), float(original_stop[i])) <= plane + 1e-12:
            if s[i] <= e[i]:
                s[i] = plane
            else:
                e[i] = plane
    return s, e


def nf2ff_faces(boundary: Any, start: Sequence[float], stop: Sequence[float]):
    """Directions/mirror lists for an NF2FF box cut by the symmetry planes.

    Returns ``(start, stop, directions, mirror, centre)``: the face on a plane
    is not recorded but mirrored (openEMS: 1 = PEC, 2 = PMC); *centre* holds
    the plane coordinate on a mirrored axis and ``None`` elsewhere.
    """
    s, e = [float(v) for v in start], [float(v) for v in stop]
    directions = [True] * 6
    mirror = [0] * 6
    centre: list[float | None] = [None, None, None]
    for ax, (kind, plane) in planes(boundary).items():
        i = AXES.index(ax)
        lo_is_start = s[i] <= e[i]
        lo = min(s[i], e[i])
        if lo <= plane + 1e-12:
            if lo_is_start:
                s[i] = plane
            else:
                e[i] = plane
            directions[2 * i] = False
            mirror[2 * i] = 1 if kind == "PEC" else 2
            centre[i] = plane
    return s, e, directions, mirror, centre


# --------------------------------------------------------------------------- port modes
#: Relative residual below which a mode counts as even/odd about a plane.
PARITY_TOL = 0.05


def _mirror_rows(values: np.ndarray, centres: np.ndarray, plane: float) -> np.ndarray:
    """Sample *values* (axis 0 along *centres*) at the mirror image of each centre."""
    target = 2.0 * plane - centres
    out = np.zeros_like(values)
    for j in range(values.shape[1]):
        out[:, j] = np.interp(target, centres, values[:, j], left=0.0, right=0.0)
    return out


def mode_wall(cs: Any, mode: Any, axis: str, plane: float) -> str | None:
    """The wall a solved port mode allows on the plane normal to *axis*.

    ``"PEC"`` when its tangential E is odd and its normal E even about the
    plane (E is normal to it), ``"PMC"`` for the opposite parity (E lies in
    it), ``None`` when the mode has neither symmetry there (an off-centre
    plane, or a plane along the propagation axis, which is not checked).
    *cs* / *mode* are :class:`app.simulation.wg_modes.CrossSection` /
    :class:`~app.simulation.wg_modes.PortMode`.
    """
    a = AXES.index(axis)
    if a == cs.u_axis:
        normal, tangential, centres = mode.eu, mode.ev, cs.u
    elif a == cs.v_axis:
        normal, tangential, centres = mode.ev.T, mode.eu.T, cs.v
    else:
        return None
    n = np.asarray(normal, dtype=float)
    t = np.asarray(tangential, dtype=float)
    n_m = _mirror_rows(n, centres, plane)
    t_m = _mirror_rows(t, centres, plane)
    total = 2.0 * float(np.sum(n**2) + np.sum(t**2))
    if total <= 0.0:
        return None
    pec = float(np.sum((t + t_m) ** 2) + np.sum((n - n_m) ** 2)) / total
    pmc = float(np.sum((t - t_m) ** 2) + np.sum((n + n_m) ** 2)) / total
    if pec < PARITY_TOL and pec < pmc:
        return "PEC"
    if pmc < PARITY_TOL and pmc < pec:
        return "PMC"
    return None


def check_port_mode(cs: Any, mode: Any, boundary: Any, name: str) -> list[str]:
    """Errors for symmetry walls that contradict a port's solved mode."""
    errors: list[str] = []
    for ax, (kind, plane) in planes(boundary).items():
        if AXES.index(ax) == cs.axis:
            continue
        lo, hi = float(cs.u[0] if AXES.index(ax) == cs.u_axis else cs.v[0]), float(
            cs.u[-1] if AXES.index(ax) == cs.u_axis else cs.v[-1]
        )
        if not lo < plane < hi:
            continue  # the plane misses this port face
        wall = mode_wall(cs, mode, ax, plane)
        if wall is None:
            errors.append(
                f"port '{name}': its mode is neither even nor odd about {ax} = "
                f"{plane:g} - the port is not symmetric about this plane, so a "
                "symmetry plane there gives a wrong result"
            )
        elif wall != kind:
            what = "lies in" if wall == "PMC" else "is normal to"
            errors.append(
                f"port '{name}': the {ax} = {plane:g} symmetry plane is {kind}, but "
                f"the port mode's E-field {what} that plane, which needs {wall} - "
                f"with {kind} the mode cannot exist in the half guide (total "
                f"reflection). Set {ax} to {wall} in Simulation parameters -> "
                "Symmetry planes"
            )
    return errors
