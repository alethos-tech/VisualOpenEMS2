"""Field dumps are fitted into the computed grid (symmetry models included)."""

from __future__ import annotations

import pytest

from app.meshing.bounds import fit_dump_box_to_grid

# A quarter model: x >= 0 (PMC wall at x = 0), y >= 0 (PEC wall at y = 0).
LINES = [[0.0, 0.1, 0.25, 7.4], [0.0, 0.09, 0.2, 7.3], [-13.4, -10.0, 0.0, 10.0, 12.3]]


def test_plane_on_a_symmetry_wall_moves_one_cell_inside_and_is_clipped_to_the_quarter() -> None:
    lo, hi, notes = fit_dump_box_to_grid([0.0, -6.0, -10.0], [0.0, 6.0, 10.0], LINES)
    assert lo == pytest.approx([0.1, 0.0, -10.0])
    assert hi == pytest.approx([0.1, 6.0, 10.0])
    assert any("xmin" in n and "moved one cell inside" in n for n in notes)
    assert any(n.startswith("y clipped") for n in notes)


def test_plane_on_the_max_face_moves_inward_and_a_fitting_box_is_left_alone() -> None:
    lo, hi, notes = fit_dump_box_to_grid([1.0, 1.0, 12.3], [5.0, 5.0, 12.3], LINES)
    assert lo[2] == hi[2] == pytest.approx(10.0) and notes
    lo, hi, notes = fit_dump_box_to_grid([0.5, 0.5, -5.0], [3.0, 3.0, 5.0], LINES)
    assert (lo, hi, notes) == ([0.5, 0.5, -5.0], [3.0, 3.0, 5.0], [])


def test_a_dump_that_misses_the_domain_is_reported_as_such() -> None:
    assert fit_dump_box_to_grid([-3.0, 1.0, 0.0], [-1.0, 2.0, 0.0], LINES) is None
