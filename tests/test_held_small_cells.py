"""Cells below the requested minimum that the repair may not touch.

A manual line placed a few micrometres from another line makes a sliver cell
that the repair and the min-cell enforcement must keep (manual lines are
authored). It then sets the FDTD time step, so the build has to say so: a
gap-study run went ten times slower from exactly this.
"""

from __future__ import annotations

import numpy as np

from app.meshing.repair import apply_mesh_repairs, held_small_cells
from app.models.project import MeshSpec

UNIFORM = [round(v, 6) for v in np.arange(0.0, 1.01, 0.1)]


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


def test_sliver_between_manual_and_fixed_lines_is_named():
    y = sorted(UNIFORM + [0.4024, 0.405])
    held = held_small_cells(
        {"y": y}, {"y": 0.005}, protected={"y": [0.4]}, manual={"y": [0.4024, 0.405]}
    )
    assert [c.sources for c in held] == [("fixed", "manual"), ("manual", "manual")]
    assert held[0].width < held[1].width  # smallest first
    assert "manual" in held[0].describe()


def test_a_grid_at_or_above_the_floor_reports_nothing():
    assert held_small_cells({"x": UNIFORM}, {"x": 0.1}) == []
    assert held_small_cells({"x": UNIFORM}, {}) == []


def test_the_build_warns_about_a_manual_sliver_it_keeps():
    y = sorted(UNIFORM + [0.403])
    csx = _CSX({"x": UNIFORM, "y": y, "z": UNIFORM})
    mesh = MeshSpec()
    mesh.min_cellsize = 0.01
    mesh.enforce_min_cellsize = True
    mesh.manual_mesh_lines = {"y": [0.403]}
    logs: list[str] = []
    apply_mesh_repairs(
        csx, mesh, None, protected={"y": [0.4, 0.403]}, log=logs.append
    )
    # the enforcement kept the manual line, and the log names the cell
    assert 0.403 in csx.GetGrid().GetLines(1)
    warnings = [m for m in logs if "WARNING small cell kept" in m]
    assert warnings and "manual" in warnings[0]
    assert any("sets the FDTD time step" in m for m in logs)
