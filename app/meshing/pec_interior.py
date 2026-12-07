"""Coarsen the interior of solid PEC boxes (Phase 1: axis-aligned boxes).

An FDTD grid is global per axis: a line at ``y = c`` is used at every x/z.
A line inside a PEC box may therefore only be removed when that box spans the
*full* simulation domain in the other two axes.  Then the whole transverse
plane at that line is PEC and no field needs the line.  This holds for the
common case of a hollow-waveguide wall, a metal enclosure wall or a solid PEC
block that fills the domain cross-section.

Boxes that only fill part of the transverse plane are skipped: removing a line
there would coarsen the air beside the box.  That is a fundamental property of
a rectilinear FDTD grid, not a missing feature of this pass.

The actual re-spacing is done by :func:`app.meshing.repair.repair_axis`
(merge cells below the floor, keep protected authored lines, re-grade, and
respect the hard ``lambda/10`` cell limit).  The result is stored as a normal
``mesh_repairs`` rule with ``kind="pec_interior"``, so the preview, the current
mesh and the generated solver script build the same grid.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

import numpy as np

from app.meshing.bounds import cartesian_primitive_bbox
from app.meshing.repair import AxisRepair, repair_axis, unit_label

_AXES = ("x", "y", "z")


@dataclass(frozen=True)
class PecInterval:
    """One eligible PEC interior interval along one axis."""

    axis: str
    lo: float
    hi: float
    name: str

    @property
    def length(self) -> float:
        return float(self.hi) - float(self.lo)


@dataclass
class PecScan:
    """Eligible intervals plus the PEC boxes that cannot be coarsened."""

    intervals: list[PecInterval] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    domain: dict[str, tuple[float, float]] = field(default_factory=dict)
    lines: dict[str, np.ndarray] = field(default_factory=dict)


@dataclass
class PecPlan:
    """A planned coarsening: intervals, repairs and the resulting grid."""

    scan: PecScan
    floor: float
    entries: list[tuple[PecInterval, AxisRepair]] = field(default_factory=list)
    lines_after: dict[str, np.ndarray] = field(default_factory=dict)

    @property
    def repairs(self) -> list[AxisRepair]:
        return [rep for _interval, rep in self.entries]

    @property
    def changed(self) -> bool:
        return bool(self.entries)

    def rule_specs(self) -> list[dict[str, Any]]:
        """``MeshSpec.mesh_repairs`` entries, one per changed interval."""
        out: list[dict[str, Any]] = []
        for interval, rep in self.entries:
            out.append(
                {
                    "kind": "pec_interior",
                    "axis": interval.axis,
                    "lo": float(interval.lo),
                    "hi": float(interval.hi),
                    "floor": float(rep.floor),
                    "expand": 0,
                }
            )
        return out


def _get(prim: Any, key: str, default: Any = None) -> Any:
    if isinstance(prim, Mapping):
        return prim.get(key, default)
    return getattr(prim, key, default)


def _material_kind(project: Any, prim: Any) -> str | None:
    """Material kind of one primitive, mirroring the CSX builder fallback."""
    mat_name = str(_get(prim, "material", "copper") or "copper")
    wanted = mat_name.strip().lower()
    for mat in getattr(project, "materials", None) or []:
        name = str(_get(mat, "name", "") or "").strip().lower()
        if name == wanted:
            return str(_get(mat, "kind", "") or "").lower()
    # ``build_task._prop_for`` treats unnamed copper/pec as metal.
    if wanted in ("copper", "pec") or "copper" in wanted:
        return "pec"
    return None


def _is_pec_box(project: Any, prim: Any) -> bool:
    return (
        str(_get(prim, "kind", "box") or "box").lower() == "box"
        and _material_kind(project, prim) == "pec"
    )


def _domain_and_lines(
    lines: Mapping[str, Iterable[float]],
) -> tuple[dict[str, tuple[float, float]], dict[str, np.ndarray]]:
    domain: dict[str, tuple[float, float]] = {}
    arrays: dict[str, np.ndarray] = {}
    for ax in _AXES:
        arr = np.sort(np.asarray([float(v) for v in (lines.get(ax) or [])], float))
        arrays[ax] = arr
        if arr.size >= 2:
            domain[ax] = (float(arr[0]), float(arr[-1]))
    return domain, arrays


def scan_pec_intervals(
    project: Any,
    primitives: Sequence[Any] | None,
    lines: Mapping[str, Iterable[float]],
) -> PecScan:
    """Find PEC boxes that cover the full cross-section in two axes.

    A box is eligible along axis ``a`` when:

    * its extent along ``a`` is a proper sub-interval of the domain,
    * it covers the whole domain along the other two axes,
    * at least one current mesh line lies strictly inside that interval.
    """
    domain, arrays = _domain_and_lines(lines)
    scan = PecScan(domain=domain, lines=arrays)
    if len(domain) < 3:
        return scan
    spans = [domain[ax][1] - domain[ax][0] for ax in _AXES]
    tol = 1e-6 * max(1.0, max(spans))

    found: list[PecInterval] = []
    for prim in primitives or []:
        name = str(_get(prim, "name", "?") or "?")
        if not _is_pec_box(project, prim):
            continue
        bbox = cartesian_primitive_bbox(prim)
        if bbox is None:
            scan.skipped.append((name, "no usable bounding box"))
            continue
        lo, hi = bbox
        box: list[tuple[float, float]] = []
        for i in range(3):
            box.append((float(lo[i]), float(hi[i])))

        axis_ok: list[bool] = []
        axis_reasons: list[str] = []
        for i, ax in enumerate(_AXES):
            others = [j for j in range(3) if j != i]
            covers = all(
                box[j][0] <= domain[_AXES[j]][0] + tol
                and box[j][1] >= domain[_AXES[j]][1] - tol
                for j in others
            )
            if not covers:
                axis_ok.append(False)
                axis_reasons.append(
                    "does not span the full "
                    + "/".join(_AXES[j] for j in others)
                    + " domain"
                )
                continue
            a_lo = max(box[i][0], domain[ax][0])
            a_hi = min(box[i][1], domain[ax][1])
            if a_hi - a_lo <= tol:
                axis_ok.append(False)
                axis_reasons.append(f"zero thickness on {ax}")
                continue
            if a_lo <= domain[ax][0] + tol and a_hi >= domain[ax][1] - tol:
                axis_ok.append(False)
                axis_reasons.append(f"fills the full {ax} axis")
                continue
            interior = arrays[ax][(arrays[ax] > a_lo + tol) & (arrays[ax] < a_hi - tol)]
            if interior.size == 0:
                axis_ok.append(False)
                axis_reasons.append(f"no interior {ax} lines")
                continue
            axis_ok.append(True)
            found.append(PecInterval(ax, a_lo, a_hi, name))

        if not any(axis_ok):
            reason = axis_reasons[0] if axis_reasons else "not eligible"
            scan.skipped.append((name, reason))

    # Merge touching/overlapping intervals per axis: they are one continuous
    # PEC region along that axis.  Protected authored lines still split them
    # later in repair_axis().
    merged: list[PecInterval] = []
    for ax in _AXES:
        group = sorted((iv for iv in found if iv.axis == ax), key=lambda iv: iv.lo)
        for iv in group:
            if merged and merged[-1].axis == ax and iv.lo <= merged[-1].hi + tol:
                prev = merged[-1]
                names = [n for n in (prev.name, iv.name) if n]
                merged[-1] = PecInterval(
                    ax,
                    min(prev.lo, iv.lo),
                    max(prev.hi, iv.hi),
                    " + ".join(dict.fromkeys(names)),
                )
            else:
                merged.append(iv)

    # Drop intervals that no longer have an interior line after merging.
    scan.intervals = [
        iv
        for iv in merged
        if np.any((arrays[iv.axis] > iv.lo + tol) & (arrays[iv.axis] < iv.hi - tol))
    ]
    return scan


def default_floor(mesh: Any, targets: Any) -> float:
    """User-facing default: the project Max cell size, capped at lambda/10."""
    max_floor = float(getattr(targets, "max_cell_units", 0.0) or 0.0)
    if max_floor <= 0.0:
        return 0.0
    user = getattr(mesh, "max_cellsize", None)
    try:
        value = float(user) if user else max_floor
    except (TypeError, ValueError):
        value = max_floor
    return max(0.0, min(value, max_floor))


def plan_pec_interior_repairs(
    lines: Mapping[str, Iterable[float]],
    project: Any,
    primitives: Sequence[Any] | None,
    *,
    floor: float,
    ratio: float = 2.0,
    max_cell: float = 0.0,
    protected: Mapping[str, Sequence[float]] | None = None,
) -> PecPlan:
    """Plan the coarsening of every eligible PEC interval.

    ``floor`` is the minimum cell the interior may keep (raise it to coarsen
    further).  It is capped at ``max_cell`` (the hard lambda/10 limit the mesh
    validator enforces), so this pass never creates an invalid oversized cell.
    """
    scan = scan_pec_intervals(project, primitives, lines)
    current = {ax: np.sort(np.asarray(scan.lines[ax], float)) for ax in _AXES}
    plan = PecPlan(scan=scan, floor=0.0, lines_after=current)
    try:
        wanted = float(floor)
    except (TypeError, ValueError):
        wanted = 0.0
    if max_cell and max_cell > 0.0:
        wanted = min(wanted, float(max_cell))
    if wanted <= 0.0:
        return plan
    plan.floor = wanted
    prot = {ax: list((protected or {}).get(ax, ()) or ()) for ax in _AXES}
    for interval in scan.intervals:
        rep = repair_axis(
            current[interval.axis],
            interval.axis,
            interval.lo,
            interval.hi,
            floor=wanted,
            ratio=float(ratio),
            max_cell=float(max_cell or 0.0),
            protected=prot[interval.axis],
            expand=0,
        )
        if rep is None or not rep.changed:
            continue
        if len(rep.after) >= len(rep.before):
            # A re-spacing that keeps (or adds) lines is not a coarsening.
            continue
        rep.kind = "pec_interior"
        current[interval.axis] = np.asarray(rep.after, dtype=float)
        plan.entries.append((interval, rep))
    plan.lines_after = current
    return plan


def format_scan(scan: PecScan, unit_m: float = 0.001) -> str:
    """Human-readable eligible/skipped list for the preview dialog."""
    u = unit_label(unit_m)
    out: list[str] = []
    if scan.intervals:
        out.append("Eligible solid PEC interiors (full cross-section):")
        for iv in scan.intervals:
            out.append(
                f"  {iv.axis} = {iv.lo:.6g} … {iv.hi:.6g} {u}  ({iv.name})"
            )
    else:
        out.append("No eligible solid PEC interior found.")
    if scan.skipped:
        out.append("")
        out.append("Not eligible (grid lines are shared with air/material):")
        for name, reason in scan.skipped[:12]:
            out.append(f"  {name}: {reason}")
        if len(scan.skipped) > 12:
            out.append(f"  … {len(scan.skipped) - 12} more")
    return "\n".join(out)


def clear_pec_interior_rules(mesh: Any) -> int:
    """Remove every stored ``kind=pec_interior`` rule; return the count."""
    rules = [dict(r) for r in (getattr(mesh, "mesh_repairs", None) or [])]
    kept = [r for r in rules if str(r.get("kind", "") or "") != "pec_interior"]
    removed = len(rules) - len(kept)
    mesh.mesh_repairs = kept or None
    return removed
