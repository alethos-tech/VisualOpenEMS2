"""Face-plane sheets: metal CSXCAD invents on the face of a solid with a hole.

The fake classifier models the measured failure on the dog-bone socket section:
a guide runs through a plate, and every point *on* the plate's top face plane
reads as metal although the guide is open above and below.
"""

from __future__ import annotations

from app.meshing.face_plane_sheets import cure_sheets, face_planes, find_phantom_sheets

PLATE = ("antenna", (-2.0, -2.0, -1.5), (2.0, 2.0, 0.0), [])
SHEET = ("strip", (-2.0, -2.0, 0.0), (2.0, 2.0, 0.0), [])
LINES = {
    "x": [-2.0 + 0.25 * i for i in range(17)],
    "y": [-2.0 + 0.25 * i for i in range(17)],
    "z": [-1.5, -1.0, -0.5, -0.1, 0.0, 0.1, 0.5, 1.0, 1.2],
}


def _in_guide(p) -> bool:
    return abs(p[0]) < 0.9 and abs(p[1]) < 0.55


def _plate(p) -> bool:
    return -1.5 <= p[2] <= 0.0 and not _in_guide(p)


def _broken(p) -> bool:
    """The plate, plus the tie-break failure exactly on its top face."""
    return p[2] == 0.0 or _plate(p)


def _stubborn(p) -> bool:
    """A failure wider than any nudge: only removing the line cures it."""
    return abs(p[2]) < 0.01 or _plate(p)


def _planes():
    return face_planes([PLATE])


def test_face_planes_skip_a_flat_sheet():
    axes = {p.axis for p in face_planes([SHEET])}
    assert 2 not in axes


def test_vertex_levels_become_face_planes():
    verts = [(x, y, -0.7) for x, y in ((0, 0), (1, 0), (0, 1))]
    plate = ("p", (-2.0, -2.0, -1.5), (2.0, 2.0, 0.0), verts)
    assert any(p.axis == 2 and p.value == -0.7 for p in face_planes([plate]))


def test_phantom_sheet_is_found_inside_the_opening_only():
    sheets = find_phantom_sheets(LINES, _planes(), _broken)
    assert len(sheets) == 1
    assert sheets[0].axis == 2 and sheets[0].value == 0.0
    # the 8 x 4 cell centres inside the 1.8 x 1.1 guide
    assert sheets[0].phantom == 32


def test_healthy_model_reports_nothing():
    assert find_phantom_sheets(LINES, _planes(), _plate) == []


def test_no_grid_line_on_the_plane_means_nothing_to_sample():
    lines = dict(LINES, z=[-1.5, -1.0, -0.5, -0.05, 0.05, 0.5, 1.0, 1.2])
    assert find_phantom_sheets(lines, _planes(), _broken) == []


def test_the_line_is_nudged_off_the_face_not_removed():
    sheets = find_phantom_sheets(LINES, _planes(), _broken)
    new = cure_sheets(LINES, sheets, _planes(), _broken)
    assert sheets[0].action == "nudged"
    assert len(new["z"]) == len(LINES["z"])
    moved = [v for v in new["z"] if abs(v) < 0.05]
    assert len(moved) == 1 and 0 < abs(moved[0]) <= 1e-3 * 0.1 + 1e-12
    assert find_phantom_sheets(new, _planes(), _broken) == []
    assert new["x"] == LINES["x"] and new["y"] == LINES["y"]


def test_the_line_is_removed_when_no_nudge_cures_it():
    sheets = find_phantom_sheets(LINES, _planes(), _stubborn)
    new = cure_sheets(LINES, sheets, _planes(), _stubborn)
    assert sheets[0].action == "removed"
    assert new["z"] == [-1.5, -1.0, -0.5, -0.1, 0.1, 0.5, 1.0, 1.2]


def test_the_line_is_left_when_removal_would_exceed_the_max_cell():
    # removing z = 0 would merge -0.1..0.1 into a 0.2 cell, above 0.15
    sheets = find_phantom_sheets(LINES, _planes(), _stubborn)
    new = cure_sheets(LINES, sheets, _planes(), _stubborn, max_cell=0.15)
    assert sheets[0].action == ""
    assert "above" in sheets[0].reason
    assert new["z"] == LINES["z"]
    assert "left as it is" in sheets[0].describe()


def test_the_line_is_removed_when_the_merged_cell_stays_within_the_max():
    sheets = find_phantom_sheets(LINES, _planes(), _stubborn)
    new = cure_sheets(LINES, sheets, _planes(), _stubborn, max_cell=0.25)
    assert sheets[0].action == "removed"
    assert 0.0 not in new["z"]


def test_a_domain_face_is_never_moved():
    lines = dict(LINES, z=[-1.5, -1.0, -0.5, -0.1, 0.0])
    assert find_phantom_sheets(lines, _planes(), _broken) == []
