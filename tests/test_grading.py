"""Final grading pass: re-space the automatic lines between fixed lines."""

import numpy as np

from app.meshing.grading import graded_cells, regrade_between_fixed


def _worst(lines):
    d = np.diff(np.asarray(lines, dtype=float))
    return float(np.max(np.maximum(d[1:] / d[:-1], d[:-1] / d[1:])))


def test_graded_cells_meet_every_limit():
    cells = graded_cells(0.3, 3, 0.1, 0.098, 1.35, 0.192, 0.096)
    assert cells is not None
    assert np.isclose(cells.sum(), 0.3)
    seq = np.concatenate([[0.1], cells, [0.098]])
    assert np.max(np.maximum(seq[1:] / seq[:-1], seq[:-1] / seq[1:])) <= 1.35 + 1e-9
    assert cells.min() >= 0.096 - 1e-12 and cells.max() <= 0.192 + 1e-12


def test_graded_cells_reports_an_impossible_gap():
    # two cells cannot fill 0.3 next to 0.1 cells at ratio 1.35
    assert graded_cells(0.3, 2, 0.1, 0.098, 1.35, 0.192, 0.096) is None


def test_corrugation_gap_is_re_spaced_instead_of_kept_at_2_to_1():
    """Measured on a corrugated horn: slot faces at 2.4 and 2.7 (fixed), one
    automatic line at 2.514, 0.098 cells after 2.7."""
    lines = [2.1, 2.2, 2.3, 2.4, 2.514, 2.7, 2.798, 2.896, 2.994, 3.1]
    fixed = [2.1, 2.4, 2.7, 3.1]
    out, n = regrade_between_fixed(lines, fixed, 1.35, 0.192)
    assert n >= 1
    for v in fixed:
        assert np.min(np.abs(out - v)) < 1e-12
    assert _worst(out) <= 1.35 + 1e-6
    assert np.diff(out).min() >= np.diff(lines).min() - 1e-12  # same time step


def test_an_interval_never_loses_cells():
    lines = [0.0, 0.05, 0.1, 0.15, 0.6, 1.0]
    out, _ = regrade_between_fixed(lines, [0.0, 1.0], 1.5, 0.3)
    assert out.size >= len(lines)
    assert _worst(out) <= 1.5 + 1e-6


def test_a_good_grid_is_left_alone():
    lines = np.linspace(0.0, 2.0, 11)
    out, n = regrade_between_fixed(lines, [0.0, 1.0, 2.0], 1.35, 0.2)
    assert n == 0
    assert np.allclose(out, lines)


def test_a_cell_between_two_fixed_lines_that_cannot_be_graded_is_kept():
    # 0.121 between two fixed lines next to 0.0605 cells: splitting it would
    # need cells below the axis minimum
    lines = [2.531, 2.652, 2.773, 2.833, 2.893]
    fixed = [2.531, 2.652, 2.773, 2.893]
    out, n = regrade_between_fixed(lines, fixed, 1.35, 0.192, floor=0.06)
    assert np.diff(out).min() >= 0.06 - 1e-12
    for v in fixed:
        assert np.min(np.abs(out - v)) < 1e-12


def test_lines_around_an_off_grid_edge_stay_put():
    """easyMesh's 1/3-2/3 rule puts a metal edge (1.1) between two lines on
    purpose; re-spacing them would shift the effective edge."""
    lines = [0.0, 0.2, 0.4, 0.6, 0.8, 1.0333, 1.1667, 1.3, 1.9, 2.0]
    out, _ = regrade_between_fixed(lines, [0.0, 1.1, 2.0], 1.35, 0.3)
    for v in (1.0333, 1.1667):
        assert np.min(np.abs(out - v)) < 1e-12
    assert not np.any((out > 1.0333 + 1e-9) & (out < 1.1667 - 1e-9))


def test_duplicate_lines_from_easymesh_are_merged():
    lines = [0.0, 0.1, 0.2, 0.2 + 4e-16, 0.3, 0.6]
    out, _ = regrade_between_fixed(lines, [0.0, 0.6], 1.35, 0.2)
    assert np.diff(out).min() > 0.05


def test_a_row_of_close_fixed_lines_is_not_left_half_split():
    """Corrugated-horn wall steps every 0.12 mm: four of the intervals hold
    one automatic line each (0.06 cells), the rest do not - two 2:1 jumps no
    re-spacing can fix.  The lone lines go; the row becomes even."""
    fixed = [2.04, 2.16, 2.28, 2.40, 2.52, 2.64, 2.76, 2.88, 3.00]
    lines = [1.92, 2.04, 2.16, 2.28, 2.34, 2.40, 2.464, 2.52,
             2.58, 2.64, 2.70, 2.76, 2.88, 3.00, 3.15]
    out, n = regrade_between_fixed(lines, fixed, 1.35, 0.19)
    assert n >= 4
    assert _worst(out) <= 1.35 + 1e-6
    for v in fixed:
        assert np.min(np.abs(out - v)) < 1e-12
    assert np.diff(out).min() > 0.1


def test_a_half_split_row_that_grades_is_kept():
    """Halved cells that already grade against their neighbours are refinement,
    not a defect: leave them."""
    fixed = [0.0, 0.12, 0.24, 0.36]
    lines = [0.0, 0.06, 0.12, 0.18, 0.24, 0.30, 0.36, 0.44]
    out, n = regrade_between_fixed(lines, fixed, 1.35, 0.19)
    assert n == 0
    assert np.allclose(out, lines)
