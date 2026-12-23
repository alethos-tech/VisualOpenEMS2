"""Pre-run checks for simulation settings (Qt-free).

The openEMS engine prints the warnings that matter for an antenna pattern only
after the run has already started:

* ``max_timesteps`` below the mesh/sweep recommendation,
* fewer than three excitation periods,
* an NF2FF box in the reactive near field or off its own centre.

By then the staged folder exists and the user has already paid the setup cost.
This module evaluates the same conditions beforehand so the GUI can ask, repair
or abort.  Checking never changes the project: :func:`repair_plan` only
describes the safe, non-structural fixes, and :func:`apply_repairs` applies
exactly that plan after the dialog confirmed it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

#: Values stored in ``SimSpec.run_check_mode``.
RUN_CHECK_MODES: tuple[str, ...] = ("ask", "abort", "warn", "ignore")
DEFAULT_RUN_CHECK_MODE = "ask"
#: Lower bound used when no built-mesh timing is available.
DEFAULT_RECOMMENDED_TS = 150_000
#: ``Simulation Parameters -> Max timesteps`` upper bound.
MAX_TIMESTEPS = 20_000_000


def normalize_run_check_mode(value: object) -> str:
    """Map stored/unknown values to a known mode (default: ``ask``)."""
    text = str(value or "").strip().lower()
    return text if text in RUN_CHECK_MODES else DEFAULT_RUN_CHECK_MODE


def run_check_mode_label(mode: object) -> str:
    labels = {
        "ask": "Ask before starting",
        "abort": "Abort on problems",
        "warn": "Warn in log and continue",
        "ignore": "Ignore (no pre-check)",
    }
    return labels[normalize_run_check_mode(mode)]


@dataclass
class RunIssue:
    """One condition that can spoil a run or its far-field result."""

    code: str
    severity: str  # "error" | "warning"
    title: str
    detail: str
    fixable: bool = False
    fix_label: str = ""


@dataclass
class RunCheckResult:
    """Outcome of :func:`check_run`."""

    issues: list[RunIssue] = field(default_factory=list)
    recommended_timesteps: int = DEFAULT_RECOMMENDED_TS
    recommended_reason: str = ""
    excitation_hz: float = 0.0
    excitation_required_ts: int = 0

    @property
    def has_issues(self) -> bool:
        return bool(self.issues)

    @property
    def can_repair(self) -> bool:
        return any(issue.fixable for issue in self.issues)

    @property
    def codes(self) -> set[str]:
        return {issue.code for issue in self.issues}


def excitation_frequency_hz(project: Any) -> float:
    """Highest frequency the excitation meaningfully drives (Hz).

    openEMS uses this for its "three times the excitation" warning.  Gauss is
    centred at f0 with corner fc, a sinus at f0, and the broadband step/dirac
    waveforms at the band's upper edge.
    """
    from app.simulation.excitation import normalize_kind

    mesh = project.mesh
    f0 = float(getattr(mesh, "target_frequency", 0.0) or 0.0)
    if f0 <= 0.0:
        f0 = 0.5 * (
            float(getattr(mesh, "start_frequency", 0.0) or 0.0)
            + float(getattr(mesh, "stop_frequency", 0.0) or 0.0)
        )
    fc = max(
        1.0e6,
        0.5
        * abs(
            float(getattr(mesh, "stop_frequency", 0.0) or 0.0)
            - float(getattr(mesh, "start_frequency", 0.0) or 0.0)
        ),
    )
    kind = normalize_kind(getattr(mesh, "excitation", "gauss"))
    if kind == "sinus":
        return max(f0, 1.0)
    if kind in {"step", "dirac"}:
        return max(
            float(getattr(mesh, "start_frequency", 0.0) or 0.0),
            float(getattr(mesh, "stop_frequency", 0.0) or 0.0),
            f0,
            1.0,
        )
    return max(f0 + fc, 1.0)


def recommended_timesteps(
    project: Any,
    timing: Any | None = None,
) -> tuple[int, str]:
    """Recommend NrTS from the built mesh, with a conservative floor.

    ``timing`` is the :class:`app.meshing.timing.MeshTiming` of the last mesh
    build.  Without it the historical 150,000 floor is used; the run remains
    valid, it is just not tailored to the mesh/sweep.
    """
    recommended = DEFAULT_RECOMMENDED_TS
    reason = "minimum recommendation (build the mesh for a tailored value)"
    if timing is not None:
        try:
            from app.meshing.timing import suggested_nr_ts

            n, why = suggested_nr_ts(timing)
            if int(n) > recommended:
                recommended = int(n)
                reason = why
        except Exception:  # noqa: BLE001 - advice must not block a run
            pass
    dt = _timestep_seconds(timing)
    f_exc = excitation_frequency_hz(project)
    if dt > 0.0:
        n_exc = int(math.ceil(3.0 / f_exc / dt))
        if n_exc > recommended:
            recommended = n_exc
            reason = (
                f"three excitation periods at {f_exc / 1e9:.4g} GHz "
                f"(dt={dt * 1e12:.4g} ps)"
            )
    recommended = int(math.ceil(max(1, recommended) / 10_000.0) * 10_000)
    return min(max(recommended, 1_000), MAX_TIMESTEPS), reason


def required_excitation_timesteps(project: Any, timing: Any | None = None) -> int:
    """NrTS that covers three periods of the excitation (0 if unknown)."""
    dt = _timestep_seconds(timing)
    if dt <= 0.0:
        return 0
    return max(1, int(math.ceil(3.0 / excitation_frequency_hz(project) / dt)))


def _timestep_seconds(timing: Any | None) -> float:
    if timing is None:
        return 0.0
    try:
        return float(
            getattr(timing, "dt_dielectric_s", 0.0)
            or getattr(timing, "dt_courant_s", 0.0)
            or 0.0
        )
    except (TypeError, ValueError):
        return 0.0


def check_run(
    project: Any,
    primitives: list[dict] | None = None,
    timing: Any | None = None,
) -> RunCheckResult:
    """Collect the warnings that would otherwise appear after the run started."""
    result = RunCheckResult()
    mesh = project.mesh
    sim = project.sim
    unit_m = float(getattr(mesh, "unit_to_meters", lambda: 0.001)())
    unit = _unit_name(unit_m)

    recommended, why = recommended_timesteps(project, timing)
    result.recommended_timesteps = recommended
    result.recommended_reason = why
    result.excitation_hz = excitation_frequency_hz(project)
    result.excitation_required_ts = required_excitation_timesteps(project, timing)

    user_ts = int(getattr(sim, "max_timesteps", 0) or 0)
    if user_ts <= 0 or user_ts < recommended:
        result.issues.append(
            RunIssue(
                code="max_timesteps_low",
                severity="warning",
                title=f"Too few timesteps ({user_ts:,})",
                detail=(
                    f"max_timesteps={user_ts:,} is below the recommendation of "
                    f"{recommended:,} ({why}). The solver can stop before the "
                    "antenna pattern settles; the far-field plot may be missing "
                    "or unreliable."
                ),
                fixable=True,
                fix_label=f"Raise max_timesteps to {recommended:,}",
            )
        )

    dt = _timestep_seconds(timing)
    if dt > 0.0 and user_ts > 0:
        needed = result.excitation_required_ts
        if needed and user_ts < needed:
            covered_ns = user_ts * dt * 1e9
            required_ns = needed * dt * 1e9
            result.issues.append(
                RunIssue(
                    code="excitation_window_short",
                    severity="warning",
                    title="Shorter than three excitation periods",
                    detail=(
                        f"max_timesteps={user_ts:,} covers {covered_ns:.3g} ns, "
                        f"but {required_ns:.3g} ns (three periods at "
                        f"{result.excitation_hz / 1e9:.3g} GHz) are needed. "
                        "openEMS warns that the excitation is cut off; the run "
                        "may not converge and the pattern can stay invisible."
                    ),
                    fixable=True,
                    fix_label=f"Raise max_timesteps to {recommended:,}",
                )
            )

    _check_nf2ff(project, primitives or [], result, unit, unit_m)
    return result


def _check_nf2ff(
    project: Any,
    primitives: list[dict],
    result: RunCheckResult,
    unit: str,
    unit_m: float,
) -> None:
    sim = project.sim
    nf = project.nf2ff
    mesh = project.mesh
    if not (
        bool(getattr(sim, "nf2ff_enabled", False))
        and bool(getattr(nf, "enabled", False))
    ):
        return
    if str(getattr(mesh, "coord_system", "cartesian") or "cartesian") == "cylindrical":
        return
    try:
        start = [float(v) for v in nf.start]
        stop = [float(v) for v in nf.stop]
    except (TypeError, ValueError, IndexError):
        result.issues.append(
            RunIssue(
                code="nf2ff_box_invalid",
                severity="error",
                title="NF2FF box is invalid",
                detail=(
                    "The NF2FF start/stop coordinates are missing or not "
                    "numeric. openEMS cannot record a far-field surface."
                ),
                fixable=True,
                fix_label="Fit the NF2FF box to the geometry",
            )
        )
        return
    if any(stop[i] <= start[i] for i in range(3)):
        result.issues.append(
            RunIssue(
                code="nf2ff_box_invalid",
                severity="error",
                title="NF2FF box has no volume",
                detail=(
                    f"NF2FF box {start} -> {stop} collapses on at least one "
                    "axis. The far-field cannot be recorded."
                ),
                fixable=True,
                fix_label="Fit the NF2FF box to the geometry",
            )
        )
        return

    from app.meshing.bounds import (
        nf2ff_box_clearance_units,
        nf2ff_center_offset,
    )
    from app.meshing.rules import compute_targets

    center = [float(v) for v in (getattr(nf, "center", None) or [0.0, 0.0, 0.0])]
    offset = nf2ff_center_offset(start, stop, center)
    if offset > 1e-6:
        result.issues.append(
            RunIssue(
                code="nf2ff_center_offset",
                severity="warning",
                title="NF2FF centre is off the box centre",
                detail=(
                    f"nf2ff.center differs from the box centre by {offset:.4g} "
                    f"{unit}. The far field is expanded around that point, so "
                    "an off-centre reference distorts the pattern; the run "
                    "script would snap it back to the box centre."
                ),
                fixable=True,
                fix_label="Set NF2FF centre to the box centre",
            )
        )

    clearance, face = nf2ff_box_clearance_units(primitives, start, stop)
    if math.isfinite(clearance):
        targets = compute_targets(mesh)
        from app.meshing.bounds import (
            NF2FF_RECOMMENDED_CLEARANCE_LAMBDA,
            nf2ff_air_margin_advice,
        )

        lambda_min = float(targets.lambda_min_units)
        quarter = NF2FF_RECOMMENDED_CLEARANCE_LAMBDA * lambda_min
        if clearance <= 0.0:
            # The box cuts into the structure (or only touches it).  Fitting
            # the box to the geometry margin is safe: it changes no mesh line.
            result.issues.append(
                RunIssue(
                    code="nf2ff_box_cuts_geometry",
                    severity="warning",
                    title="NF2FF box cuts into the geometry",
                    detail=(
                        f"The box overlaps the geometry on {face} "
                        f"(clearance {clearance:.4g} {unit}). The far-field "
                        "surface must enclose the structure with a positive "
                        "stand-off, otherwise the pattern is invalid. Fit the "
                        "box to the geometry; this changes only the NF2FF "
                        "box, not the mesh."
                    ),
                    fixable=True,
                    fix_label="Fit the NF2FF box to the geometry",
                )
            )
        elif clearance < quarter:
            advice = nf2ff_air_margin_advice(mesh, sim, targets)
            result.issues.append(
                RunIssue(
                    code="nf2ff_clearance_low",
                    severity="warning",
                    title="NF2FF box is in the reactive near field",
                    detail=(
                        f"The box is only {clearance:.4g} {unit} from the "
                        f"geometry on {face} (< lambda/4 = {quarter:.4g} "
                        f"{unit}). The reactive near field can overestimate "
                        "Prad/efficiency and distort the pattern. The fit "
                        "keeps lambda/4 + 2 cells between the box and the "
                        "PML, so a box this close means the air margin is "
                        "too small: it needs about "
                        f"{advice['air_margin']:.4g} {unit}. Fix: "
                        f"{advice['text']}."
                    ),
                    fixable=False,
                )
            )


@dataclass
class RepairPlan:
    """Safe changes ``apply_repairs`` will make, with user-facing text."""

    max_timesteps: int = 0
    nf2ff_center: list[float] | None = None
    nf2ff_box: tuple[list[float], list[float]] | None = None
    changes: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.changes)


def _fitted_nf2ff_box(
    project: Any, primitives: list[dict] | None
) -> tuple[list[float], list[float]] | None:
    """Compute the automatic NF2FF box without touching the project."""
    if not primitives:
        return None
    from app.meshing.bounds import nf2ff_auto_fit
    from app.meshing.rules import compute_targets

    try:
        targets = compute_targets(project.mesh)
        return nf2ff_auto_fit(
            primitives,
            project.mesh,
            project.sim,
            project.boundary,
            targets,
        )
    except Exception:  # noqa: BLE001 - advice must not crash the run
        return None


def _vec(values: list[float]) -> str:
    return "[" + ", ".join(f"{float(v):.6g}" for v in values) + "]"


def _unit_m(project: Any) -> float:
    try:
        return float(getattr(project.mesh, "unit_to_meters", lambda: 0.001)())
    except (TypeError, ValueError):
        return 0.001


def _planned_repairs(
    project: Any,
    primitives: list[dict] | None,
    result: RunCheckResult,
) -> RepairPlan:
    """Work out the concrete safe changes for the issues in ``result``.

    This is pure: it reads the project but changes nothing, so the dialog can
    show the exact plan before the user confirms it.
    """
    plan = RepairPlan()
    codes = result.codes
    if {"max_timesteps_low", "excitation_window_short"} & codes:
        old = int(getattr(project.sim, "max_timesteps", 0) or 0)
        new = min(int(result.recommended_timesteps), MAX_TIMESTEPS)
        if new > old:
            plan.max_timesteps = new
            plan.changes.append(f"max_timesteps {old:,} -> {new:,}")

    unit = _unit_name(_unit_m(project))
    fit_codes = {"nf2ff_box_invalid", "nf2ff_box_cuts_geometry"}
    if fit_codes & codes:
        fitted = _fitted_nf2ff_box(project, primitives)
        if fitted is not None:
            start, stop = fitted
            try:
                old_start = [float(v) for v in project.nf2ff.start]
                old_stop = [float(v) for v in project.nf2ff.stop]
            except (TypeError, ValueError, IndexError):
                old_start, old_stop = [], []
            new_start = [float(v) for v in start]
            new_stop = [float(v) for v in stop]
            if old_start != new_start or old_stop != new_stop:
                plan.nf2ff_box = (new_start, new_stop)
                old_text = (
                    f"{_vec(old_start)} .. {_vec(old_stop)} {unit}"
                    if old_start
                    else "missing"
                )
                plan.changes.append(
                    f"NF2FF box {old_text} -> "
                    f"{_vec(new_start)} .. {_vec(new_stop)} {unit}"
                )

    # A fitted box already gets its centre from its own bounds; a separate
    # centre repair would describe a change that the fit supersedes.
    if "nf2ff_center_offset" in codes and plan.nf2ff_box is None:
        from app.meshing.bounds import nf2ff_box_center

        try:
            center = nf2ff_box_center(
                [float(v) for v in project.nf2ff.start],
                [float(v) for v in project.nf2ff.stop],
            )
            old = [float(v) for v in (project.nf2ff.center or [0.0, 0.0, 0.0])]
            if any(abs(center[i] - old[i]) > 1e-12 for i in range(3)):
                plan.nf2ff_center = center
                plan.changes.append(
                    f"NF2FF centre {_vec(old)} -> {_vec(center)} {unit}"
                )
        except (TypeError, ValueError, IndexError):
            pass

    return plan


def repair_plan(
    project: Any,
    primitives: list[dict] | None,
    result: RunCheckResult,
) -> list[str]:
    """Describe the changes ``apply_repairs`` would make (no mutation)."""
    return _planned_repairs(project, primitives, result).changes


def apply_repairs(
    project: Any,
    primitives: list[dict] | None,
    result: RunCheckResult,
) -> list[str]:
    """Apply exactly the changes ``repair_plan`` announced.

    A mesh rebuild is never triggered here: raising NrTS, centring the NF2FF
    box and fitting it to the geometry margin do not change the grid.  A low
    NF2FF clearance needs a larger domain and is therefore reported, not
    silently applied.
    """
    plan = _planned_repairs(project, primitives, result)
    if plan.max_timesteps:
        project.sim.max_timesteps = plan.max_timesteps
    if plan.nf2ff_center is not None:
        project.nf2ff.center = list(plan.nf2ff_center)
    if plan.nf2ff_box is not None:
        start, stop = plan.nf2ff_box
        project.nf2ff.start = list(start)
        project.nf2ff.stop = list(stop)
        project.nf2ff.center = [
            0.5 * (float(start[i]) + float(stop[i])) for i in range(3)
        ]
        project.nf2ff.box_mode = "auto"
    return list(plan.changes)


def _unit_name(unit_m: float) -> str:
    return {0.001: "mm", 1e-6: "um", 1.0: "m"}.get(
        round(float(unit_m), 12), "units"
    )


def issue_summary(result: RunCheckResult) -> str:
    """Plain-text summary for logs and message boxes."""
    if not result.issues:
        return "No problems found."
    lines = []
    for issue in result.issues:
        lines.append(f"[{issue.severity.upper()}] {issue.title}: {issue.detail}")
    return "\n".join(lines)
