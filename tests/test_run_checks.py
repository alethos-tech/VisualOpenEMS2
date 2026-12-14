"""Unit tests for the pre-run simulation advisor (Qt-free)."""

from __future__ import annotations

import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))


class _Timing:
    """Minimal MeshTiming stand-in: enough for timestep/excitation maths."""

    dt_courant_s = 0.5e-12
    dt_dielectric_s = 0.5e-12


def _project():
    from app.models.project import Project

    p = Project.new_default("precheck")
    p.mesh.start_frequency = 2.15e9
    p.mesh.stop_frequency = 2.75e9
    p.mesh.target_frequency = 2.45e9
    p.mesh.drawing_unit = "mm"
    p.sim.nf2ff_enabled = True
    p.nf2ff.enabled = True
    return p


def _box():
    return [
        {
            "kind": "box",
            "name": "substrate",
            "start": [0.0, 0.0, 0.0],
            "stop": [10.0, 10.0, 1.6],
        }
    ]


def test_check_flags_low_timesteps_and_nf2ff_problems():
    from app.simulation.run_checks import check_run

    p = _project()
    p.sim.max_timesteps = 1_000
    p.nf2ff.start = [-10.0, -10.0, -10.0]
    p.nf2ff.stop = [20.0, 20.0, 11.6]
    p.nf2ff.center = [0.0, 0.0, 0.675]

    result = check_run(p, _box(), _Timing())

    assert "max_timesteps_low" in result.codes
    assert "excitation_window_short" in result.codes
    assert "nf2ff_center_offset" in result.codes
    assert "nf2ff_clearance_low" in result.codes
    assert result.recommended_timesteps >= 150_000
    assert result.excitation_required_ts > 1_000
    assert all(i.detail for i in result.issues)


def test_repairs_raise_timesteps_and_centre_without_touching_the_mesh():
    from app.simulation.run_checks import apply_repairs, check_run

    p = _project()
    p.sim.max_timesteps = 1_000
    p.nf2ff.start = [-10.0, -10.0, -10.0]
    p.nf2ff.stop = [20.0, 20.0, 11.6]
    p.nf2ff.center = [0.0, 0.0, 0.675]
    old_margin = list(p.boundary.air_margin)

    result = check_run(p, _box(), _Timing())
    applied = apply_repairs(p, _box(), result)

    assert p.sim.max_timesteps >= 150_000
    assert all(
        abs(p.nf2ff.center[i] - want) < 1e-12
        for i, want in enumerate([5.0, 5.0, 0.8])
    )
    assert p.boundary.air_margin == old_margin
    assert any("max_timesteps" in item for item in applied)
    assert any("NF2FF centre" in item for item in applied)


def test_cutting_nf2ff_box_is_fixable_and_the_plan_does_not_mutate():
    from app.simulation.run_checks import apply_repairs, check_run, repair_plan

    p = _project()
    assert p.nf2ff.start == [-1.0, -1.0, -1.0]
    old_start = list(p.nf2ff.start)
    old_stop = list(p.nf2ff.stop)
    old_center = list(p.nf2ff.center)
    old_margin = list(p.boundary.air_margin)

    result = check_run(p, _box(), _Timing())

    assert "nf2ff_box_cuts_geometry" in result.codes
    assert result.can_repair
    plan = repair_plan(p, _box(), result)
    assert plan
    assert any("NF2FF box" in item for item in plan)
    # Computing the plan must not change a single setting.
    assert p.nf2ff.start == old_start
    assert p.nf2ff.stop == old_stop
    assert p.nf2ff.center == old_center
    assert p.boundary.air_margin == old_margin

    applied = apply_repairs(p, _box(), result)

    assert applied == plan
    assert p.nf2ff.start != old_start
    assert p.nf2ff.box_mode == "auto"
    assert p.nf2ff.center == [
        0.5 * (p.nf2ff.start[i] + p.nf2ff.stop[i]) for i in range(3)
    ]
    assert p.boundary.air_margin == old_margin


def test_default_run_check_mode_is_ask():
    from app.models.project import Project
    from app.simulation.run_checks import DEFAULT_RUN_CHECK_MODE

    assert DEFAULT_RUN_CHECK_MODE == "ask"
    assert Project.new_default("precheck-default").sim.run_check_mode == "ask"


def test_no_issues_for_a_sane_short_run():
    from app.simulation.run_checks import check_run

    p = _project()
    p.sim.max_timesteps = 300_000
    p.nf2ff.start = [-40.0, -40.0, -40.0]
    p.nf2ff.stop = [50.0, 50.0, 41.6]
    p.nf2ff.center = [5.0, 5.0, 0.8000000000000007]

    result = check_run(p, _box(), _Timing())

    assert result.issues == []
    assert not result.can_repair


def test_unknown_modes_fall_back_to_ask():
    from app.simulation.run_checks import (
        normalize_run_check_mode,
        run_check_mode_label,
    )

    assert normalize_run_check_mode("warn") == "warn"
    assert normalize_run_check_mode("broken") == "ask"
    assert normalize_run_check_mode(None) == "ask"
    assert run_check_mode_label("abort") == "Abort on problems"


def test_project_roundtrip_stores_run_check_mode():
    import tempfile

    from app.models.project import Project

    p = Project.new_default("precheck-mode")
    p.sim.run_check_mode = "warn"
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "precheck.fcsim.json"
        p.save(path)
        q = Project.load(path)
    assert q.sim.run_check_mode == "warn"
    # old projects without the key keep the default
    assert Project.from_dict({"name": "old"}).sim.run_check_mode == "ask"
