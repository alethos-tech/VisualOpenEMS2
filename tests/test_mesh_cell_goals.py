"""Cell-size goals: lambda_min/N and max/N (CST-style mesh definition)."""

from __future__ import annotations

import pytest

from app.meshing.rules import compute_targets
from app.models.project import MeshSpec, Project

C0 = 299792458.0


def _mesh(**goals) -> MeshSpec:
    m = MeshSpec(drawing_unit="mm", start_frequency=75e9, stop_frequency=82e9)
    m.cell_goals = goals or None
    return m


def test_lambda_min_uses_the_highest_frequency():
    m = _mesh()
    assert m.lambda_min_units() == pytest.approx(C0 / 82e9 * 1e3)
    m.target_frequency = 90e9
    assert m.lambda_min_units() == pytest.approx(C0 / 90e9 * 1e3)


def test_max_cell_as_lambda_fraction():
    m = _mesh(max_cellsize={"mode": "lambda", "n": 20})
    lam = C0 / 82e9 * 1e3  # 3.656 mm
    assert m.resolved_cell_goals().max_cellsize == pytest.approx(lam / 20)
    # the mesher-facing targets agree (cap is min(lambda/10, goal))
    assert compute_targets(m).max_cell_units == pytest.approx(lam / 20)


def test_min_and_refined_as_fraction_of_max_or_lambda():
    m = _mesh(
        max_cellsize={"mode": "lambda", "n": 20},
        refined_cellsize={"mode": "lambda", "n": 40},
        min_cellsize={"mode": "max_ratio", "n": 10},
    )
    lam = C0 / 82e9 * 1e3
    r = m.resolved_cell_goals()
    assert r.refined_cellsize == pytest.approx(lam / 40)
    assert r.min_cellsize == pytest.approx(lam / 200)
    assert r.min_cellsize_z is None  # untouched field stays automatic


def test_max_ratio_with_automatic_max_uses_the_lambda_over_10_cap():
    m = _mesh(min_cellsize={"mode": "max_ratio", "n": 4})
    assert m.resolved_cell_goals().min_cellsize == pytest.approx(
        C0 / 82e9 * 1e3 / 10 / 4
    )


def test_goal_follows_a_frequency_change():
    m = _mesh(max_cellsize={"mode": "lambda", "n": 20})
    before = m.resolved_cell_goals().max_cellsize
    m.stop_frequency = 164e9
    assert m.resolved_cell_goals().max_cellsize == pytest.approx(before / 2)


@pytest.mark.parametrize(
    "goal",
    [
        {"mode": "lambda", "n": 0},
        {"mode": "lambda", "n": -3},
        {"mode": "bogus", "n": 5},
        {"mode": "max_ratio", "n": 5},  # max cannot be a fraction of itself
    ],
)
def test_invalid_goals_are_ignored(goal):
    m = _mesh(max_cellsize=goal)
    m.max_cellsize = 0.5
    assert m.resolved_cell_goals() is m
    assert m.resolved_cell_goals().max_cellsize == 0.5


def test_old_projects_without_goals_are_unchanged_and_round_trip():
    p = Project.new_default("goals")
    assert p.effective_mesh() is p.mesh  # no goals, no antenna mode
    p.mesh.start_frequency, p.mesh.stop_frequency = 75e9, 82e9
    p.mesh.cell_goals = {"max_cellsize": {"mode": "lambda", "n": 25}}
    eff = p.effective_mesh()
    assert eff.max_cellsize == pytest.approx(p.mesh.lambda_min_units() / 25)
    assert p.mesh.max_cellsize is None  # the stored project is not mutated
    again = Project.from_dict(p.to_dict())
    assert again.mesh.cell_goals == p.mesh.cell_goals


def test_antenna_mode_only_tightens_a_goal():
    p = Project.new_default("goals")
    p.mesh.start_frequency, p.mesh.stop_frequency = 75e9, 82e9
    p.mesh.cell_goals = {"max_cellsize": {"mode": "lambda", "n": 40}}
    p.sim.antenna_mode = True
    p.sim.antenna_cells_per_wavelength = 20.0
    lam = p.mesh.lambda_min_units()
    assert p.effective_mesh().max_cellsize == pytest.approx(lam / 40)
