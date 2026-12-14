"""The Mesh Viewer's domain outline includes the PML cells easyMesh appends."""

import pytest

from app.meshing.bounds import domain_box_units
from app.meshing.rules import air_margin_units, compute_targets
from app.models.project import Project


def _project():
    p = Project()
    p.mesh.drawing_unit = "mm"
    p.mesh.start_frequency = 9e9
    p.mesh.stop_frequency = 11e9
    p.boundary.air_margin = [5.0] * 6
    p.boundary.zmin = "PEC"
    return p


def test_pml_faces_get_the_pml_cells_and_a_wall_does_not():
    p = _project()
    prims = [{"kind": "box", "name": "b", "start": [0, 0, 0], "stop": [10, 10, 10]}]
    lo, hi = domain_box_units(p, prims)
    targets = compute_targets(p.effective_mesh())
    air = air_margin_units(p.mesh, list(p.boundary.air_margin), compute_targets(p.mesh))
    pml = p.boundary.pml_size * targets.max_cell_units
    assert hi[0] == pytest.approx(10 + air[1] + pml)
    assert lo[1] == pytest.approx(-air[2] - pml)
    assert lo[2] == pytest.approx(-air[4])  # PEC wall: no PML cells
