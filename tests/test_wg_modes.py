"""The 2-D port mode solver (``app/simulation/wg_modes.py``) against closed forms."""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("scipy")

from app.simulation import wg_modes as wg  # noqa: E402 - after the skip guard

C0 = wg.C0
UNIT = 1e-3  # drawing unit: mm


def _fc_rect(a: float, b: float, m: int, n: int) -> float:
    return C0 / 2 * math.hypot(m / (a * UNIT), n / (b * UNIT))


def _rect_lookup(a: float, b: float, cx: float = 0.0, cy: float = 0.0):
    """Metal everywhere but an a x b opening (guide along z)."""

    def lookup(c):
        inside = abs(c[0] - cx) < a / 2 and abs(c[1] - cy) < b / 2
        return (not inside), 1.0

    return lookup


def test_rectangular_guide_modes_are_found_in_cut_off_order_with_te_and_tm():
    a, b = 3.0, 1.2
    cs = wg.sample_cross_section(_rect_lookup(a, b), "z", [-a / 2, -b / 2, 0], [a / 2, b / 2, 1])
    modes = wg.solve_modes(cs, n_modes=5)
    got = [(m.kind, m.fc_hz(UNIT)) for m in modes]
    expected = [
        ("TE", _fc_rect(a, b, 1, 0)),
        ("TE", _fc_rect(a, b, 2, 0)),
        ("TE", _fc_rect(a, b, 0, 1)),
    ]
    for (kind, fc), (ekind, efc) in zip(got, expected):
        assert kind == ekind
        assert fc == pytest.approx(efc, rel=3e-3)
    # TE11 and TM11 share a cut-off: both must be there, one of each kind.
    fc11 = _fc_rect(a, b, 1, 1)
    assert sorted(k for k, _ in got[3:5]) == ["TE", "TM"]
    for _, fc in got[3:5]:
        assert fc == pytest.approx(fc11, rel=5e-3)


def test_te10_field_is_a_half_sine_across_the_broad_wall_and_h_is_z_cross_e():
    a, b = 3.0988, 1.5494  # WR-12
    cs = wg.sample_cross_section(_rect_lookup(a, b), "z", [-a / 2, -b / 2, 0], [a / 2, b / 2, 1])
    te10 = wg.solve_modes(cs, n_modes=1)[0]
    assert te10.fc_hz(UNIT) == pytest.approx(C0 / (2 * a * UNIT), rel=2e-3)
    inner = cs.open
    assert np.max(np.abs(te10.eu[inner])) < 1e-6  # E across the narrow wall only
    j = cs.v.size // 2
    expected = np.sin(math.pi * (cs.u[1:-1] + a / 2) / a)
    assert np.allclose(te10.ev[1:-1, j], expected, atol=0.02)
    assert np.allclose(te10.hu, -te10.ev) and np.allclose(te10.hv, te10.eu)


def test_a_port_face_larger_than_the_opening_finds_the_opening_like_cst():
    a, b = 3.0, 1.2
    exact = C0 / (2 * a * UNIT)
    lookup = _rect_lookup(a, b, cx=0.7, cy=-0.3)
    # The face spans 6 x 4 mm of mostly metal around an off-centre opening.
    cs = wg.sample_cross_section(lookup, "z", [-3, -2, 5], [3, 2, 6], target_cells=60_000)
    assert cs.n_regions() == 1
    te10 = wg.solve_modes(cs, n_modes=1)[0]
    assert te10.fc_hz(UNIT) == pytest.approx(exact, rel=6e-3)
    peak = np.unravel_index(np.argmax(np.abs(te10.ev)), te10.ev.shape)
    assert cs.u[peak[0]] == pytest.approx(0.7, abs=0.1)


def test_circular_guide_te11_pair_is_aligned_and_tm01_follows():
    r = 1.5

    def lookup(c):
        return (math.hypot(c[0], c[1]) >= r), 1.0

    cs = wg.sample_cross_section(lookup, "z", [-r, -r, 0], [r, r, 1], target_cells=60_000)
    modes = wg.solve_modes(cs, n_modes=3)
    fc11 = 1.8412 * C0 / (2 * math.pi * r * UNIT)
    fc01 = 2.4048 * C0 / (2 * math.pi * r * UNIT)
    assert [m.kind for m in modes] == ["TE", "TE", "TM"]
    assert modes[0].fc_hz(UNIT) == pytest.approx(fc11, rel=0.01)
    assert modes[2].fc_hz(UNIT) == pytest.approx(fc01, rel=0.01)
    # The degenerate TE11 pair comes out u-polarised, then v-polarised.
    assert (modes[0].label, modes[1].label) == ("pol. u", "pol. v")
    assert np.sum(modes[0].eu**2) > 20 * np.sum(modes[0].ev**2)
    assert np.sum(modes[1].ev**2) > 20 * np.sum(modes[1].eu**2)


@pytest.mark.parametrize("axis", ["x", "y"])
def test_the_face_follows_the_propagation_axis(axis):
    a, b = 3.0, 1.2
    ax = "xyz".index(axis)
    ua, va = (ax + 1) % 3, (ax + 2) % 3

    def lookup(c):
        return not (abs(c[ua]) < a / 2 and abs(c[va]) < b / 2), 1.0

    start, stop = [0.0] * 3, [0.0] * 3
    start[ua], stop[ua] = -a / 2, a / 2
    start[va], stop[va] = -b / 2, b / 2
    stop[ax] = 1.0
    cs = wg.sample_cross_section(lookup, axis, start, stop)
    assert (cs.u_axis, cs.v_axis) == (ua, va)
    assert wg.solve_modes(cs, 1)[0].fc_hz(UNIT) == pytest.approx(
        C0 / (2 * a * UNIT), rel=3e-3
    )


def test_inhomogeneous_and_closed_faces_are_reported():
    def half_filled(c):
        return False, (2.2 if c[0] > 0 else 1.0)

    cs = wg.sample_cross_section(half_filled, "z", [-1, -1, 0], [1, 1, 1], target_cells=900)
    assert cs.notes and "inhomogeneous" in cs.notes[0]

    cs = wg.sample_cross_section(lambda c: (True, 1.0), "z", [-1, -1, 0], [1, 1, 1], target_cells=900)
    with pytest.raises(ValueError, match="no opening"):
        wg.solve_modes(cs)

    with pytest.raises(ValueError, match="non-zero extent"):
        wg.sample_cross_section(half_filled, "z", [0, -1, 0], [0, 1, 1])


def test_mode_table_flags_the_band():
    a, b = 3.0, 1.2
    cs = wg.sample_cross_section(_rect_lookup(a, b), "z", [-a / 2, -b / 2, 0], [a / 2, b / 2, 1],
                                 target_cells=4000)
    modes = wg.solve_modes(cs, 2)
    rows = wg.mode_table(modes, UNIT, 1.0, 75e9, 110e9)
    assert rows[0]["state"] == "propagates in the whole band"
    assert rows[1]["state"] == "cut-off inside the band"  # TE20 at ~100 GHz


def test_mode_files_round_trip(tmp_path):
    h5py = pytest.importorskip("h5py")
    a, b = 3.0, 1.2
    cs = wg.sample_cross_section(_rect_lookup(a, b), "z", [-a / 2, -b / 2, 0], [a / 2, b / 2, 1],
                                 target_cells=2000)
    mode = wg.solve_modes(cs, 1)[0]
    e_file, h_file = wg.write_mode_files(cs, mode, tmp_path / "p1_mode1")
    with h5py.File(e_file) as f:
        assert f.attrs["Version"] == 1.0
        assert f["Vx"].shape == (cs.u.size, cs.v.size)
        assert np.allclose(f["x"][()], cs.u)
        # a node on the wall line sees the field just inside, not zero
        assert np.max(np.abs(f["Vy"][0, :])) > 0.0
    with h5py.File(h_file) as f:
        assert np.allclose(f["Vx"][1:-1, 1:-1], -mode.ev[1:-1, 1:-1])


def test_opening_walls_are_found_exactly_for_the_mesher():
    # off-centre rectangle in a larger face: four exact walls
    lookup = _rect_lookup(3.0, 1.2, cx=0.7, cy=-0.3)
    cs = wg.sample_cross_section(lookup, "z", [-3, -2, 5], [3, 2, 6], target_cells=5000)
    edges = wg.opening_edges(lookup, cs)
    assert edges["x"] == pytest.approx([-0.8, 2.2], abs=1e-6)
    assert edges["y"] == pytest.approx([-0.9, 0.3], abs=1e-6)

    # a stepped (ridge-like) opening keeps every distinct wall
    def stepped(c):
        wide = abs(c[0]) < 1.5 and abs(c[1]) < 0.3
        tall = abs(c[0]) < 0.5 and abs(c[1]) < 0.8
        return not (wide or tall), 1.0

    cs = wg.sample_cross_section(stepped, "z", [-2, -1, 0], [2, 1, 1], target_cells=8000)
    edges = wg.opening_edges(stepped, cs)
    assert edges["x"] == pytest.approx([-1.5, -0.5, 0.5, 1.5], abs=1e-6)
    assert edges["y"] == pytest.approx([-0.8, -0.3, 0.3, 0.8], abs=1e-6)

    # a curved opening falls back to its outermost walls
    def circle(c):
        return (math.hypot(c[0], c[1]) >= 1.0), 1.0

    cs = wg.sample_cross_section(circle, "z", [-1.2, -1.2, 0], [1.2, 1.2, 1], target_cells=8000)
    edges = wg.opening_edges(circle, cs)
    assert edges["x"] == pytest.approx([-1.0, 1.0], abs=1e-3)


def test_the_openems_port_box_shrinks_to_the_opening():
    lookup = _rect_lookup(3.0, 1.2, cx=0.7, cy=-0.3)
    start, stop = [-3, 2, 5], [3, -2, 6]  # Stop below Start in y on purpose
    cs = wg.sample_cross_section(lookup, "z", start, stop, target_cells=5000)
    edges = wg.opening_edges(lookup, cs)
    new_start, new_stop = wg.opening_box(start, stop, "z", edges)
    assert new_start == pytest.approx([-0.8, 0.3, 5], abs=1e-6)
    assert new_stop == pytest.approx([2.2, -0.9, 6], abs=1e-6)

    # an opening that fills its face ends at the face edge
    def everywhere_open(c):
        return False, 1.0

    cs = wg.sample_cross_section(everywhere_open, "z", [0, 0, 0], [2, 1, 1], target_cells=2000)
    edges = wg.opening_edges(everywhere_open, cs)
    assert edges["x"] == pytest.approx([0.0, 2.0], abs=1e-9)
    assert edges["y"] == pytest.approx([0.0, 1.0], abs=1e-9)
