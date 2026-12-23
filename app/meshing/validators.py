"""Validate CSXCAD mesh lines against openEMS meshing rules."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from app.meshing.gap_refine import GapSuggestion, audit_metal_gaps, unit_label
from app.meshing.preview import get_sim_area, is_diagnostic_kind, iter_primitive_infos, primitives_outside_domain
from app.meshing.polar import axis_labels
from app.meshing.rules import MeshTargets
from app.models.project import PortDef

#: A port coordinate within this fraction of the local cell counts as "on the
#: mesh" (openEMS snaps the port box by that much). ``port_align`` normally puts
#: every port coordinate on an exact line; only coordinates right next to a
#: geometry face are left to the snap.
PORT_SNAP_FRACTION = 0.15


@dataclass
class Issue:
    severity: str  # "error" | "warning" | "info"
    code: str
    message: str

@dataclass
class MeshReport:
    issues: list[Issue] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    #: Feature-aware metal/port gaps with the lines that would resolve them.
    #: The Mesh Viewer turns these into manual mesh lines on demand.
    gap_suggestions: list[GapSuggestion] = field(default_factory=list)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors


def _get_lines(csx) -> dict[str, np.ndarray]:
    grid = csx.GetGrid()
    out = {}
    for d in "xyz":
        try:
            lines = grid.GetLines(d)
            out[d] = np.asarray(lines, dtype=float)
        except Exception:  # noqa: BLE001
            out[d] = np.asarray([], dtype=float)
    return out


def _axis_stats(lines: np.ndarray) -> dict[str, float]:
    if lines.size < 2:
        return {"min_cell": 0.0, "max_cell": 0.0, "worst_grading": 0.0, "n_lines": float(lines.size)}
    cells = np.diff(np.sort(lines))
    cells = cells[cells > 0]
    if cells.size == 0:
        return {"min_cell": 0.0, "max_cell": 0.0, "worst_grading": 0.0, "n_lines": float(lines.size)}
    grading = 1.0
    if cells.size > 1:
        ratios = cells[1:] / cells[:-1]
        grading = float(np.max(np.maximum(ratios, 1.0 / ratios)))
    return {
        "min_cell": float(np.min(cells)),
        "max_cell": float(np.max(cells)),
        "worst_grading": grading,
        "n_lines": float(lines.size),
    }


def _value_on_lines(lines: np.ndarray, value: float, atol: float = 1e-9) -> bool:
    if lines.size == 0:
        return False
    return bool(np.any(np.isclose(lines, value, atol=atol)))


def _line_proximity(lines: np.ndarray, value: float) -> tuple[float, float]:
    """``(distance, local_cell)`` of the grid line nearest to ``value``."""
    if lines.size == 0:
        return float("inf"), 0.0
    idx = int(np.argmin(np.abs(lines - value)))
    dist = abs(float(lines[idx]) - float(value))
    cands = []
    if idx > 0:
        cands.append(float(lines[idx] - lines[idx - 1]))
    if idx + 1 < lines.size:
        cands.append(float(lines[idx + 1] - lines[idx]))
    cell = min(cands) if cands else 0.0
    return dist, cell


def validate_mesh(
    csx,
    targets: MeshTargets,
    ports: list[PortDef] | None = None,
    max_grading: float = 2.0,
    coord_system: str = "cartesian",
    *,
    check_metal_gaps: bool = True,
    gap_max_mm: float = 2.0,
    gap_lines: int = 3,
    gap_min_spacing_um: float = 0.1,
    include_ports: bool = True,
    boundary=None,
) -> MeshReport:
    report = MeshReport()
    lines = _get_lines(csx)
    polar = coord_system == "cylindrical"
    labels = ("ρ", "φ", "z") if polar else ("x", "y", "z")
    report.stats["lambda_min_units"] = targets.lambda_min_units
    report.stats["max_cell_allowed"] = targets.max_cell_units
    report.stats["f_max_hz"] = targets.f_max_hz
    report.stats["coord_system"] = coord_system

    # Cylindrical: the alpha axis stores RADIAN steps, not lengths — convert
    # to arc length at the outer radius before comparing against lambda-based
    # cell limits, otherwise meters-unit projects flag bogus cell_too_large.
    axis_lines = dict(lines)
    if polar and lines.get("y", np.asarray([])).size >= 2:
        r_ref = float(np.max(lines.get("x", np.asarray([1.0])))) or 1.0
        axis_lines["y"] = np.sort(lines["y"]) * r_ref

    for d, arr in axis_lines.items():
        name = labels["xyz".index(d)]
        st = _axis_stats(arr)
        report.stats[f"{d}"] = st
        if arr.size < 2:
            report.issues.append(Issue("error", "empty_mesh", f"Axis {name}: no mesh lines"))
            continue
        if st["max_cell"] > targets.max_cell_units * 1.0001:
            report.issues.append(
                Issue(
                    "error",
                    "cell_too_large",
                    f"Axis {name}: max cell {st['max_cell']:.4g} > allowed {targets.max_cell_units:.4g} "
                    f"(lambda_min/10..15)",
                )
            )
        # CSXCAD stores the lines as float32: a spacing graded at exactly the
        # limit reads back a few 1e-7 above it
        if st["worst_grading"] > max_grading * (1.0 + 1e-4):
            report.issues.append(
                Issue(
                    "warning",
                    "grading_jump",
                    f"Axis {name}: worst neighbor grading {st['worst_grading']:.3g} > {max_grading}",
                )
            )
        if st["min_cell"] > 0 and st["min_cell"] < targets.max_cell_units / 500:
            report.issues.append(
                Issue(
                    "warning",
                    "very_small_cell",
                    f"Axis {name}: min cell {st['min_cell']:.4g} is extremely small; check for tiny gaps",
                )
            )
        if polar and d == "z" and st["n_lines"] - 1 < 8:
            report.issues.append(
                Issue(
                    "warning",
                    "pml_cells_low",
                    "Axis z: fewer than 8 cells — PML-8 boundaries silently reset to PEC",
                )
            )

    for p in ports or []:
        # script_gen drops switched-off ports before writing them, so they are
        # not part of the mesh openEMS sees — do not abort on their coordinates.
        if not bool(getattr(p, "active", True)):
            continue
        _check_port(report, lines, p, targets, polar=polar)

    _check_primitive_bounds(report, csx, coord_system=coord_system, boundary=boundary)

    # Feature-aware metal/port gaps (P0): report only gaps that the current
    # grid does not resolve yet, and carry the suggested lines so the Mesh
    # Viewer can add them as manual mesh lines with one click.
    if check_metal_gaps and not polar:
        unit_m = float(getattr(targets, "unit_m", 1e-3) or 1e-3)
        try:
            suggestions = audit_metal_gaps(
                csx,
                lines=lines,
                max_gap_units=float(gap_max_mm) * 1e-3 / unit_m,
                lines_per_gap=int(gap_lines),
                min_spacing_units=float(gap_min_spacing_um) * 1e-6 / unit_m,
                include_ports=bool(include_ports),
                coord_system=coord_system,
            )
        except Exception as exc:  # noqa: BLE001 — an audit must not block a run
            suggestions = []
            report.stats["metal_gap_error"] = str(exc)
        report.gap_suggestions = suggestions
        report.stats["metal_gaps"] = len(suggestions)
        report.stats["metal_gap_lines"] = sum(
            len(item.suggested_lines) for item in suggestions
        )
        label = unit_label(unit_m)
        for item in suggestions[:12]:
            report.issues.append(
                Issue("warning", "metal_gap", item.audit_message(label))
            )
        if len(suggestions) > 12:
            report.issues.append(
                Issue(
                    "info",
                    "metal_gap_summary",
                    f"{len(suggestions) - 12} further metal/port gaps need lines; "
                    "open the Mesh Viewer and use 'Refine metal gaps'.",
                )
            )

    # drawing unit sanity: geometry should not be thousands of times larger than lambda
    # (cylindrical: alpha radians are a different unit — exclude them from the span)
    span_axes = ("x", "z") if polar else tuple(lines.keys())
    vals = [lines[a] for a in span_axes if a in lines and lines[a].size]
    all_vals = np.concatenate(vals) if vals else np.array([0.0])
    span = float(np.max(all_vals) - np.min(all_vals))
    report.stats["domain_span_units"] = span
    if span > 0 and targets.lambda_min_units > 0:
        ratio = span / targets.lambda_min_units
        if ratio > 1e4:
            report.issues.append(
                Issue(
                    "error",
                    "unit_mismatch",
                    f"Domain span {span:.4g} units vs lambda_min {targets.lambda_min_units:.4g} "
                    f"— drawing unit looks wrong (span/lambda={ratio:.3g})",
                )
            )
        elif span < targets.lambda_min_units / 50:
            report.issues.append(
                Issue(
                    "warning",
                    "domain_too_small",
                    "Simulation domain is very small compared to wavelength; structure may be electrically tiny",
                )
            )
    return report


def _check_primitive_bounds(
    report: MeshReport, csx, coord_system: str = "cartesian", boundary=None
) -> None:
    """Every primitive AABB must sit inside the FDTD domain (GetSimArea).

    Material outside the domain is silently dropped by openEMS, which would
    give wrong results without any runtime error - so flag it here. The min
    face of an axis with a symmetry plane is the exception: there the removed
    half is cut off on purpose (app.meshing.symmetry).
    """
    from app.meshing.symmetry import planes as _sym_planes

    cut = set(_sym_planes(boundary)) if coord_system == "cartesian" else set()
    try:
        area = get_sim_area(csx)
        infos = iter_primitive_infos(csx, coord_system=coord_system)
    except Exception:  # noqa: BLE001
        return
    hits = primitives_outside_domain(infos, area)
    report.stats["primitives_outside_domain"] = len(hits)
    axis_names = axis_labels(coord_system)
    hits = [h for h in hits if not ("xyz"[h[1]] in cut and h[3] == "min")]
    for info, j, amount, side in hits:
        axis = axis_names[j]
        report.issues.append(
            Issue(
                "warning" if is_diagnostic_kind(info.kind) else "error",
                "primitive_outside_domain",
                f"{info.kind} '{info.name}': extends {amount:.4g} units beyond the domain "
                f"on {axis}-{side}; increase the air margin or shrink the geometry",
            )
        )


def _check_port(
    report: MeshReport,
    lines: dict[str, np.ndarray],
    port: PortDef,
    targets: MeshTargets,
    polar: bool = False,
):
    start = np.asarray(port.start, dtype=float)
    stop = np.asarray(port.stop, dtype=float)
    axes = "xyz"
    names = axis_labels("cylindrical" if polar else "cartesian")
    # Cylindrical stores lines with the same float32 rounding as phi angles;
    # allow the same relative epsilon the polar mesher uses for re-asserts.
    def _atol(v: float) -> float:
        return 1e-6 * max(1.0, abs(v)) if polar else 1e-9

    def _check(ax: str, value: float, what: str) -> None:
        """Exact line -> ok; sub-cell snap -> warning; else hard error.

        ``port_align.ensure_port_lines`` puts the port coordinates on the grid,
        so the tolerance only catches the remaining case of a port face sitting
        a few microns next to a *geometry* face: inserting its own line there
        would create a tiny cell, and openEMS' snap moves the port by a
        negligible fraction of a cell.
        """
        arr = lines[ax]
        if arr.size == 0:  # empty axis -> "empty_mesh" error already reported
            return
        if _value_on_lines(arr, value, atol=_atol(value)):
            return
        dist, cell = _line_proximity(arr, value)
        if not polar and cell > 0 and dist <= PORT_SNAP_FRACTION * cell:
            report.issues.append(
                Issue(
                    "warning",
                    "port_snapped",
                    f"Port '{port.name}': {what} — openEMS snaps the port box "
                    f"by {dist:.4g} (nearest mesh line, {100.0 * dist / cell:.0f}% "
                    "of the local cell)",
                )
            )
            return
        report.issues.append(Issue("error", "port_alignment", f"Port '{port.name}': {what}"))

    nonflat = [axes[i] for i in range(3) if abs(stop[i] - start[i]) > 1e-12]
    flat = [axes[i] for i in range(3) if abs(stop[i] - start[i]) <= 1e-12]

    for ax in flat:
        i = axes.index(ax)
        val = float(start[i])
        _check(ax, val, f"{names[i]}={val:.6g} is not on a mesh line")

    if port.type in {"lumped", "probe"} and len(nonflat) == 1:
        # 1D-like port along one axis: the two endpoints should sit on mesh lines
        ax = nonflat[0]
        i = axes.index(ax)
        for val in (float(start[i]), float(stop[i])):
            _check(ax, val, f"{names[i]}={val:.6g} endpoint not on mesh line")
    elif len(nonflat) == 2:
        # 2D port: should span exactly one mesh cell in the transverse flat axes
        for ax in flat:
            i = axes.index(ax)
            val = float(start[i])
            _check(ax, val, f"2D port face not aligned on {names[i]} mesh line")


def report_to_lines(report: MeshReport) -> list[str]:
    out = []
    for i in report.issues:
        out.append(f"[{i.severity.upper()}] {i.code}: {i.message}")
    if not out:
        out.append("[OK] Mesh checks passed")
    return out
