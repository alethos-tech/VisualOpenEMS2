"""Face planes of imported (STEP/STL) solids end up on the grid."""

import numpy as np
import pytest

from app.meshing.stl_planes import (
    enforce_grading,
    face_planes,
    insert_planes,
    merge_close,
    primitive_face_planes,
    split_oversized,
)


def _box_tris(lo, hi):
    """12 triangles of an axis-aligned box."""
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    v = {
        (i, j, k): (x1 if i else x0, y1 if j else y0, z1 if k else z0)
        for i in (0, 1)
        for j in (0, 1)
        for k in (0, 1)
    }
    quads = [
        [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
        [(0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)],
        [(0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)],
        [(0, 1, 0), (1, 1, 0), (1, 1, 1), (0, 1, 1)],
        [(0, 0, 0), (0, 1, 0), (0, 1, 1), (0, 0, 1)],
        [(1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1)],
    ]
    tris = []
    for a, b, c, d in quads:
        tris.append([v[a], v[b], v[c]])
        tris.append([v[a], v[c], v[d]])
    return np.asarray(tris, dtype=float)


def _stepped_solid():
    """Two stacked boxes: a step at z = 0.6 and an inner face at x = 0.7."""
    return np.concatenate(
        [_box_tris((-1, -1, 0), (1, 1, 0.6)), _box_tris((-0.7, -1, 0.6), (0.7, 1, 1.0))]
    )


def test_face_planes_lists_every_flat_face():
    planes = face_planes(_stepped_solid())
    assert planes["z"] == pytest.approx([0.0, 0.6, 1.0])
    assert planes["x"] == pytest.approx([-1.0, -0.7, 0.7, 1.0])
    assert planes["y"] == pytest.approx([-1.0, 1.0])


def test_face_planes_are_float32_like_the_rest_of_the_geometry():
    planes = face_planes(_box_tris((0, 0, 0), (3.4, 1, 1)))
    assert planes["x"][-1] == float(np.float32(3.4))


def test_merge_close_drops_cad_slivers():
    assert merge_close([2.7679, 2.7715, 3.0], 0.03) == [2.7679, 3.0]


def test_insert_planes_puts_planes_on_a_coarse_grid_without_slivers():
    grid = np.arange(-2.0, 2.0001, 0.185)
    planes = [-0.7, 0.0, 0.6, 0.7, 1.0]
    lines, new = insert_planes(grid, planes, min_sep=0.04, max_res=0.186, ratio=1.35)
    for p in planes:
        assert np.min(np.abs(lines - p)) < 1e-9
    d = np.diff(lines)
    assert d.min() >= 0.04 - 1e-9
    assert d.max() <= 0.186 + 1e-9
    # a cell < 2x its neighbour cannot be split without a smaller cell: such
    # jumps are kept, everything else is graded
    assert np.max(np.maximum(d[1:] / d[:-1], d[:-1] / d[1:])) <= 2.0
    assert lines[0] == grid[0] and lines[-1] == grid[-1]
    assert sorted(new) == pytest.approx(planes)


def test_insert_planes_respects_protected_lines():
    grid = np.linspace(0.0, 2.0, 11)
    # a port face at 1.0 is protected: a plane 0.01 away is represented by it
    lines, new = insert_planes(
        grid, [1.01, 1.5], min_sep=0.04, max_res=0.2, ratio=1.5, protected=[1.0]
    )
    assert 1.0 in lines
    assert 1.01 not in new and 1.5 in new


def test_insert_planes_puts_an_off_grid_port_line_in_place_of_the_plane():
    """A waveguide wall that is also a port face must not leave a sliver.

    The port line is added later by the port alignment; if the plane were
    skipped here the regular line 0.038 away would survive and set the time
    step (measured on a corrugated horn: 1.5111 next to the wall at 1.5494).
    """
    grid = np.array([0.0, 0.3778, 0.7556, 1.1333, 1.3222, 1.5111, 1.7, 1.9])
    lines, new = insert_planes(
        grid, [1.5494], min_sep=0.048, max_res=0.192, ratio=1.35,
        protected=[1.54939997],
    )
    assert np.min(np.abs(lines - 1.54939997)) < 1e-9
    assert not np.any(np.abs(lines - 1.5111) < 1e-6)
    assert np.diff(lines).min() >= 0.048 - 1e-9


def test_split_oversized_touches_only_the_cells_above_the_limit():
    """Regression: one oversized cell must not halve the uniform air cells."""
    air = 3.4 + 0.192175 * np.arange(12)
    grid = np.concatenate([[3.0, 3.21], air])  # the 0.21 cell is the only one > max
    out = split_oversized(grid, 0.192175)
    d = np.diff(out)
    assert out.size == grid.size + 1  # 3.0..3.21 split once
    assert np.allclose(d[3:], 0.192175)  # every air cell untouched
    assert d.max() <= 0.192175 * (1 + 1e-9)


def test_split_oversized_ignores_float32_rounding():
    cell = float(np.float32(0.19217465)) * (1 + 3e-8)
    grid = np.cumsum([0.0] + [cell] * 5)
    assert split_oversized(grid, 0.19217465).size == grid.size


def test_insert_planes_keeps_the_air_cells_at_the_max_size():
    """Planes inside a solid must not double the air grid next to it."""
    m = 0.192175
    grid = np.concatenate([-5.0 + m * np.arange(9), [-3.4, -3.25, -3.1], 3.4 + m * np.arange(9)])
    grid = np.unique(np.concatenate([grid, np.linspace(-3.1, 3.4, 35)]))
    lines, new = insert_planes(grid, [-3.0, 0.0, 2.0], min_sep=0.048, max_res=m, ratio=1.35)
    air = np.diff(lines[lines >= 3.4 + 2 * m])
    assert np.allclose(air, m, rtol=1e-6)


def test_insert_planes_ignores_float32_duplicates():
    grid = np.array([0.0, 1.0, 2.0, float(np.float32(3.4)), 4.0])
    lines, new = insert_planes(grid, [3.4], min_sep=0.04, max_res=1.0, ratio=1.5)
    assert new == []


def test_enforce_grading_only_adds_lines_and_keeps_the_smallest_cell():
    lines = np.array([0.0, 0.05, 0.3, 0.35, 1.0])
    out = enforce_grading(lines, 1.35)
    assert set(np.round(lines, 12)) <= set(np.round(out, 12))
    d = np.diff(out)
    assert d.min() == pytest.approx(0.05)
    assert np.max(np.maximum(d[1:] / d[:-1], d[:-1] / d[1:])) <= 1.35 + 1e-6


def test_primitive_face_planes_reads_npy_meshes(tmp_path):
    path = tmp_path / "solid.npy"
    np.save(path, _stepped_solid())
    planes = primitive_face_planes(
        [{"kind": "stl", "name": "horn", "path": str(path)}, {"kind": "box"}]
    )
    assert planes["z"] == pytest.approx([0.0, 0.6, 1.0])
