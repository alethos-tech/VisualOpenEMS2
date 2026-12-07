"""PEC interior coarsening: eligibility, protection and rule round-trip."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.meshing.pec_interior import (  # noqa: E402
    clear_pec_interior_rules,
    default_floor,
    plan_pec_interior_repairs,
    scan_pec_intervals,
)
from app.models.project import MaterialDef, MeshSpec, Project  # noqa: E402


def _project() -> Project:
    project = Project.new_default("pec interior")
    project.materials = [MaterialDef(name="pec", kind="pec")]
    project.primitives = [
        {  # left waveguide wall: full x/z cross-section, 2 mm thick in y
            "name": "wall_y_min",
            "kind": "box",
            "material": "pec",
            "start": [-70.0, -2.0, -2.0],
            "stop": [70.0, 0.0, 9.8994],
        },
        {  # right waveguide wall
            "name": "wall_y_max",
            "kind": "box",
            "material": "pec",
            "start": [-70.0, 15.7988, -2.0],
            "stop": [70.0, 17.7988, 9.8994],
        },
        {  # bottom wall: full x/y cross-section, 2 mm thick in z
            "name": "wall_z_min",
            "kind": "box",
            "material": "pec",
            "start": [-70.0, -2.0, -2.0],
            "stop": [70.0, 17.7988, 0.0],
        },
        {  # top wall
            "name": "wall_z_max",
            "kind": "box",
            "material": "pec",
            "start": [-70.0, -2.0, 7.8994],
            "stop": [70.0, 17.7988, 9.8994],
        },
        {  # a partial PEC block: removing a global line would coarsen the air
            "name": "inner_block",
            "kind": "box",
            "material": "pec",
            "start": [-5.0, 5.0, 3.0],
            "stop": [5.0, 10.0, 5.0],
        },
    ]
    return project


def _lines():
    # Fine wall cells as easyMesh produces them on the WR-62 project.
    y = (
        list(np.arange(-2.0, 0.0, 0.25))
        + [0.0]
        + list(np.linspace(0.0, 15.7988, 26)[1:-1])
        + [15.7988, 16.7988, 17.7988]
    )
    z = (
        list(np.arange(-2.0, 0.0, 0.5))
        + [0.0]
        + list(np.linspace(0.0, 7.8994, 26)[1:-1])
        + [7.8994, 8.3994, 8.8994, 9.3994, 9.8994]
    )
    x = list(np.linspace(-70.0, 70.0, 141))
    return {"x": x, "y": y, "z": z}


def test_scan_finds_full_cross_section_walls_only():
    project = _project()
    scan = scan_pec_intervals(project, project.primitives, _lines())
    got = {(iv.axis, round(iv.lo, 6), round(iv.hi, 6)) for iv in scan.intervals}
    assert got == {
        ("y", -2.0, 0.0),
        ("y", 15.7988, 17.7988),
        ("z", -2.0, 0.0),
        ("z", 7.8994, 9.8994),
    }
    # The partial block cannot be coarsened: a global line is shared with air.
    assert [name for name, _reason in scan.skipped] == ["inner_block"]
    assert not any(iv.axis == "x" for iv in scan.intervals)


def test_plan_coarsens_walls_to_the_floor():
    project = _project()
    plan = plan_pec_interior_repairs(
        _lines(),
        project,
        project.primitives,
        floor=1.0,
        ratio=2.0,
        max_cell=2.6,
    )
    assert plan.changed
    assert all(rep.kind == "pec_interior" for rep in plan.repairs)
    # left y wall and both z walls change; the right y wall is already 2 x 1 mm
    axes = sorted((iv.axis, round(iv.lo, 6), round(iv.hi, 6)) for iv, _ in plan.entries)
    assert axes == [
        ("y", -2.0, 0.0),
        ("z", -2.0, 0.0),
        ("z", 7.8994, 9.8994),
    ]
    # left wall becomes two 1 mm cells
    y = [round(float(v), 6) for v in plan.lines_after["y"] if -2.0 <= v <= 0.0]
    assert y == [-2.0, -1.0, 0.0]
    # both z walls become two 1 mm cells
    for lo, hi in ((-2.0, 0.0), (7.8994, 9.8994)):
        seg = [round(float(v), 6) for v in plan.lines_after["z"] if lo <= v <= hi]
        assert len(seg) == 3, seg
        assert seg[1] == pytest.approx((lo + hi) / 2.0, abs=1e-6)


def test_protected_line_inside_a_pec_wall_stays():
    project = _project()
    plan = plan_pec_interior_repairs(
        _lines(),
        project,
        project.primitives,
        floor=1.0,
        ratio=2.0,
        max_cell=2.6,
        protected={"x": [], "y": [-0.5], "z": []},
    )
    y_left = [round(float(v), 6) for v in plan.lines_after["y"] if -2.0 <= v <= 0.0]
    assert -0.5 in y_left, y_left


def test_floor_above_max_cell_is_capped():
    project = _project()
    plan = plan_pec_interior_repairs(
        _lines(),
        project,
        project.primitives,
        floor=99.0,
        ratio=2.0,
        max_cell=2.6,
    )
    assert plan.floor == pytest.approx(2.6)
    # A 2 mm wall can no longer hold an interior line at this floor.
    y_left = [float(v) for v in plan.lines_after["y"] if -2.0 <= v <= 0.0]
    assert y_left == [-2.0, 0.0]


def test_rule_specs_round_trip_and_clear_keeps_other_rules():
    project = _project()
    plan = plan_pec_interior_repairs(
        _lines(),
        project,
        project.primitives,
        floor=1.0,
        max_cell=2.6,
    )
    specs = plan.rule_specs()
    assert specs and all(s["kind"] == "pec_interior" for s in specs)
    assert all(s["expand"] == 0 for s in specs)

    mesh = MeshSpec(drawing_unit="mm")
    mesh.mesh_repairs = [{"axis": "x", "lo": 0.0, "hi": 1.0, "floor": 0.5}, *specs]
    removed = clear_pec_interior_rules(mesh)
    assert removed == len(specs)
    assert mesh.mesh_repairs == [{"axis": "x", "lo": 0.0, "hi": 1.0, "floor": 0.5}]


def test_default_floor_uses_project_max_cell():
    project = _project()
    project.mesh.max_cellsize = 1.0
    from app.meshing.rules import compute_targets

    targets = compute_targets(project.mesh)
    assert default_floor(project.mesh, targets) == pytest.approx(1.0)
    assert default_floor(project.mesh, targets) <= targets.max_cell_units


def test_stored_rule_is_applied_by_the_normal_repair_pass():
    from CSXCAD import ContinuousStructure

    from app.meshing.repair import apply_mesh_repairs, grid_lines, repair_report
    from app.meshing.rules import compute_targets

    csx = ContinuousStructure()
    csx.GetGrid().SetDeltaUnit(1e-3)
    csx.GetGrid().SetLines(0, [-10.0, 0.0, 10.0])
    csx.GetGrid().SetLines(
        1,
        list(np.arange(-2.0, 0.0, 0.25))
        + [0.0]
        + list(np.linspace(0.0, 15.7988, 26)[1:-1])
        + [15.7988, 16.7988, 17.7988],
    )
    csx.GetGrid().SetLines(2, [-2.0, 0.0, 8.0, 10.0])
    mesh = MeshSpec(
        drawing_unit="mm",
        max_cellsize=1.0,
        mesh_repairs=[
            {
                "kind": "pec_interior",
                "axis": "y",
                "lo": -2.0,
                "hi": 0.0,
                "floor": 1.0,
                "expand": 0,
            }
        ],
    )
    applied = apply_mesh_repairs(csx, mesh, compute_targets(mesh))
    assert len(applied) == 1
    assert applied[0].kind == "pec_interior"
    y = np.asarray(grid_lines(csx)["y"], float)
    assert [round(float(v), 6) for v in y if -2.0 <= v <= 0.0] == [-2.0, -1.0, 0.0]
    assert any("PEC interior" in line for line in repair_report(applied))
