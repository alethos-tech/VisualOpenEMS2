"""NF2FF clearance advice and the symmetry-aware outside-domain test."""

from types import SimpleNamespace

import pytest

from app.meshing.bounds import (
    NF2FF_RECOMMENDED_CLEARANCE_LAMBDA,
    domain_air_margin_units,
    nf2ff_air_margin_advice,
    nf2ff_fit_margin_units,
)
from app.meshing.rules import compute_targets
from app.models.project import Project


def _antenna_project() -> Project:
    """24-26 GHz antenna mode, PML distance 0.5 λ: the fit stops short of λ/4."""
    project = Project()
    project.mesh.drawing_unit = "mm"
    project.mesh.start_frequency = 24e9
    project.mesh.stop_frequency = 26e9
    project.sim.antenna_mode = True
    project.sim.antenna_pml_lambda = 0.5
    project.sim.antenna_nf2ff_lambda = 0.5
    return project


def test_advice_factor_lets_the_fit_reach_quarter_lambda():
    project = _antenna_project()
    t = compute_targets(project.mesh)
    quarter = NF2FF_RECOMMENDED_CLEARANCE_LAMBDA * t.lambda_min_units
    before = nf2ff_fit_margin_units(project.mesh, project.sim, project.boundary, t)
    advice = nf2ff_air_margin_advice(project.mesh, project.sim, t)
    assert before < quarter
    assert advice["clearance"] == pytest.approx(quarter)
    assert "PML distance" in advice["text"]
    project.sim.antenna_pml_lambda = advice["antenna_pml_lambda"]
    assert domain_air_margin_units(
        project.mesh, project.sim, project.boundary, t
    ) >= advice["air_margin"] - 1e-9
    after = nf2ff_fit_margin_units(project.mesh, project.sim, project.boundary, t)
    assert after >= quarter - 1e-9


def test_advice_names_the_air_margin_outside_antenna_mode():
    project = _antenna_project()
    project.sim.antenna_mode = False
    t = compute_targets(project.mesh)
    advice = nf2ff_air_margin_advice(project.mesh, project.sim, t)
    assert "Air margin auto" in advice["text"]
    project.boundary.air_margin = [advice["air_margin"]] * 6
    fit = nf2ff_fit_margin_units(project.mesh, project.sim, project.boundary, t)
    assert fit >= advice["clearance"] - 1e-9


def test_outside_domain_ignores_the_half_cut_by_a_symmetry_plane():
    from app.ui.mesh_viewer import MeshGeometryViewer as MeshViewer

    project = Project()
    project.boundary.symmetry = {"x": "PMC", "y": "PEC", "z": "none"}
    project.boundary.symmetry_plane = [0.0, 0.0, 0.0]
    fake = SimpleNamespace(_project=project, _coord_system=lambda: "cartesian")
    # quarter domain x>=0, y>=0 around a structure spanning -3.4..3.4 in x and y
    lo, hi = MeshViewer._unfold_symmetry(fake, [[0.0, 0.0, -4.0], [5.4, 7.0, 11.0]])
    assert lo == [-5.4, -7.0, -4.0]
    assert hi == [5.4, 7.0, 11.0]
    project.boundary.symmetry = {"x": "none", "y": "none", "z": "none"}
    assert MeshViewer._unfold_symmetry(fake, [[0.0, 0.0, 0.0], [1.0, 1.0, 1.0]]) == [
        [0.0, 0.0, 0.0],
        [1.0, 1.0, 1.0],
    ]
