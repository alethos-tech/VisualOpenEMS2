"""Grouped mesh repair: every open critical region in one planned change.

The axis below carries two independent 0.01 mm dips in an otherwise 0.1 mm grid
(the kind of artefact easyMesh leaves at two unrelated features), plus a pair of
neighbouring dips that share grading room and so must be repaired as one region.
"""

from __future__ import annotations

import numpy as np
import pytest

from app.meshing.repair import (
    apply_mesh_repairs,
    group_regions,
    min_cell,
    plan_group_repair,
    preview,
)
from app.models.project import MeshSpec

#: 0.1 mm grid with a 0.01 mm dip at 0.3 and another at 1.3
TWO_DIPS = [round(v, 6) for v in np.arange(0.0, 2.01, 0.1)]
TWO_DIPS = sorted(TWO_DIPS + [0.31, 1.31])


class _Grid:
    def __init__(self, lines: dict[str, list[float]]) -> None:
        self._lines = {i: [float(v) for v in lines[ax]] for i, ax in enumerate("xyz")}

    def GetLines(self, i):  # noqa: N802 - CSXCAD API
        return list(self._lines[int(i)])

    def SetLines(self, i, values):  # noqa: N802 - CSXCAD API
        self._lines[int(i)] = [float(v) for v in values]


class _CSX:
    def __init__(self, lines: dict[str, list[float]]) -> None:
        self._grid = _Grid(lines)

    def GetGrid(self):  # noqa: N802 - CSXCAD API
        return self._grid


def _grid(z: list[float]) -> dict[str, list[float]]:
    return {"x": [0.0, 1.0, 2.0], "y": [0.0, 1.0, 2.0], "z": list(z)}


def test_both_dips_are_repaired_in_one_plan():
    plan = plan_group_repair(
        [("z", 0.3, 0.31), ("z", 1.3, 1.31)], _grid(TWO_DIPS), ratio=1.4
    )
    assert plan.changed
    assert len(plan.repairs) == 2 and len(plan.rules) == 2
    final = plan.repairs[-1].after
    assert min_cell(TWO_DIPS) == pytest.approx(0.01)
    assert min_cell(final) > 0.05
    # the second repair started from the grid the first one left
    assert plan.repairs[1].before == plan.repairs[0].after


def test_preview_counts_the_whole_group():
    plan = plan_group_repair(
        [("z", 0.3, 0.31), ("z", 1.3, 1.31)], _grid(TWO_DIPS), ratio=1.4
    )
    pv = preview(plan.repairs, _grid(TWO_DIPS))
    assert pv.dt_after_s > pv.dt_before_s * 3.0
    assert pv.cells_after < pv.cells_before


def test_regions_sharing_grading_room_are_merged():
    z = sorted([round(v, 6) for v in np.arange(0.0, 2.01, 0.1)] + [0.31, 0.41])
    assert group_regions([(0.4, 0.41), (0.3, 0.31)], z, expand=1) == [(0.3, 0.41)]
    # far apart: two regions
    assert len(group_regions([(0.3, 0.31), (1.3, 1.31)], TWO_DIPS, expand=1)) == 2


def test_protected_lines_survive_the_group():
    plan = plan_group_repair(
        [("z", 0.3, 0.31), ("z", 1.3, 1.31)],
        _grid(TWO_DIPS),
        ratio=1.4,
        protected={"z": [1.31]},
    )
    assert any(abs(v - 1.31) < 1e-9 for v in plan.repairs[-1].after)
    assert all(abs(v - 1.31) > 1e-9 for r in plan.repairs for v in r.removed)


def test_common_floor_applies_to_every_region():
    plan = plan_group_repair(
        [("z", 0.3, 0.31), ("z", 1.3, 1.31)], _grid(TWO_DIPS), floor=0.08, ratio=1.4
    )
    assert all(rule["floor"] == pytest.approx(0.08) for rule in plan.rules)
    assert min_cell(plan.repairs[-1].after) >= 0.08 - 1e-9


def test_stored_rules_replay_the_previewed_grid():
    plan = plan_group_repair(
        [("z", 0.3, 0.31), ("z", 1.3, 1.31)], _grid(TWO_DIPS), ratio=1.4
    )
    mesh = MeshSpec()
    mesh.mesh_repairs = list(plan.rules)
    csx = _CSX(_grid(TWO_DIPS))
    apply_mesh_repairs(csx, mesh, None, log=lambda _m: None)
    replayed = csx.GetGrid().GetLines(2)
    assert replayed == pytest.approx(plan.repairs[-1].after)


def test_axes_are_planned_independently():
    grid = {"x": list(TWO_DIPS), "y": [0.0, 1.0, 2.0], "z": list(TWO_DIPS)}
    plan = plan_group_repair([("x", 0.3, 0.31), ("z", 1.3, 1.31)], grid, ratio=1.4)
    assert sorted(r.axis for r in plan.repairs) == ["x", "z"]


def test_nothing_to_repair_is_reported_unchanged():
    uniform = [round(v, 6) for v in np.arange(0.0, 2.01, 0.1)]
    plan = plan_group_repair([("z", 0.3, 0.4)], _grid(uniform), ratio=1.4)
    assert not plan.changed
    assert plan.unchanged == [("z", 0.3, 0.4)]
