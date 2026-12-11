"""Symmetry planes: domain cut, wall boundary, checks and the NF2FF mirror.

The FDTD side was verified on a straight dog-bone guide (quarter model with
PMC at x = 0 and PEC at y = 0 against the full model: S21 0.00 dB in both, S11
within the -30 dB mesh floor). These tests pin the pieces that make it work.
"""

from __future__ import annotations

import pytest

from app.meshing import symmetry as sym
from app.models.project import BoundarySpec, PortDef, Project


def _quarter() -> BoundarySpec:
    b = BoundarySpec()
    b.symmetry = {"x": "PMC", "y": "PEC", "z": "none"}
    return b


def test_the_plane_face_takes_the_wall_kind():
    kinds = _quarter().as_openems_list()
    assert kinds == ["PMC", "PML_8", "PEC", "PML_8", "PML_8", "PML_8"]
    assert BoundarySpec().as_openems_list() == ["PML_8"] * 6
    assert sym.power_fraction(_quarter()) == 0.25
    assert "1/4" in sym.describe(_quarter())


def test_the_axis_starts_exactly_on_the_plane():
    lines = [-1.0, -0.5, -0.05, 0.05, 0.5, 1.0]
    assert sym.cut_lines(lines, 0.0) == [0.0, 0.05, 0.5, 1.0]
    # a line a hair above the plane merges into it rather than leave a sliver
    assert sym.cut_lines([-1.0, 1e-5, 0.1, 0.2], 0.0) == [0.0, 0.1, 0.2]
    with pytest.raises(ValueError):
        sym.cut_lines([-2.0, -1.0], 0.0)


def test_the_domain_box_is_clipped_to_the_kept_side():
    lo, hi = sym.clip_box([-2.0, -1.5, -1.0], [2.0, 1.5, 1.0], _quarter())
    assert lo == [0.0, 0.0, -1.0] and hi == [2.0, 1.5, 1.0]


def test_a_mirror_symmetric_geometry_passes_and_an_offset_one_fails():
    lines = {a: [i * 0.1 - 1.0 for i in range(21)] for a in "xyz"}

    def centred(p):  # metal outside |x| < 0.45, |y| < 0.3
        return (abs(p[0]) > 0.45 or abs(p[1]) > 0.3, 1.0)

    def offset(p):  # the same opening shifted 0.2 in x
        return (abs(p[0] - 0.2) > 0.45 or abs(p[1]) > 0.3, 1.0)

    ok = sym.check_geometry(centred, lines, _quarter())
    assert not ok.warnings and ok.sampled["x"] > 0 and ok.mismatched["x"] == 0
    bad = sym.check_geometry(offset, lines, _quarter())
    assert bad.fraction("x") > sym.MISMATCH_LIMIT
    assert any("x = 0" in w for w in bad.warnings)
    assert bad.mismatched["y"] == 0  # still symmetric about y = 0


def test_ports_in_the_removed_half_or_cut_lumped_ports_are_reported():
    wg = PortDef(name="wg", type="waveguide", start=[-1, -0.5, 0], stop=[1, 0.5, 0.1])
    lost = PortDef(name="lost", type="lumped", start=[-1, 0.1, 0], stop=[-0.5, 0.2, 0])
    cut = PortDef(name="cut", type="lumped", start=[-0.1, 0.1, 0], stop=[0.1, 0.2, 0])
    msgs = sym.check_ports([wg, lost, cut], _quarter())
    assert not any("'wg'" in m for m in msgs)
    assert any("'lost'" in m and "removed half" in m for m in msgs)
    assert any("'cut'" in m and "impedance" in m for m in msgs)


def test_the_nf2ff_box_is_halved_and_mirrored():
    s, e, dirs, mirror, centre = sym.nf2ff_faces(_quarter(), [-5, -5, -5], [5, 5, 5])
    assert s == [0.0, 0.0, -5.0] and e == [5.0, 5.0, 5.0]
    assert dirs == [False, True, False, True, True, True]
    assert mirror == [2, 0, 1, 0, 0, 0]  # PMC on xmin, PEC on ymin
    assert centre == [0.0, 0.0, None]


def test_symmetry_survives_a_project_round_trip_and_old_files_load():
    p = Project()
    p.boundary = _quarter()
    p.boundary.symmetry_plane = [0.0, 0.25, 0.0]
    q = Project.from_dict(p.to_dict())
    assert q.boundary.symmetry_kind("x") == "PMC"
    assert q.boundary.symmetry_plane == [0.0, 0.25, 0.0]
    d = p.to_dict()
    d["boundary"].pop("symmetry")
    d["boundary"].pop("symmetry_plane")
    assert Project.from_dict(d).boundary.symmetry_kind("x") is None


def test_the_port_mode_decides_pec_or_pmc():
    """TE10 of a centred 2:1 guide: E along v, so u = 0 is PMC and v = 0 PEC.

    The wrong choice (PEC on x = 0 of the dog-bone guide) cut the mode off and
    gave S11 = 0 dB; the run must refuse it before the FDTD solve.
    """
    import numpy as np

    from app.simulation.wg_modes import cross_section_from_mask, solve_modes

    nu, nv, h = 40, 20, 0.05
    cs = cross_section_from_mask(np.ones((nu, nv), dtype=bool), h, origin=(-nu * h / 2, -nv * h / 2))
    te10 = solve_modes(cs, n_modes=1)[0]
    assert sym.mode_wall(cs, te10, "x", 0.0) == "PMC"
    assert sym.mode_wall(cs, te10, "y", 0.0) == "PEC"
    assert sym.mode_wall(cs, te10, "z", 0.0) is None  # along the propagation axis
    assert sym.mode_wall(cs, te10, "x", 0.3) is None  # off-centre plane

    wrong = BoundarySpec()
    wrong.symmetry = {"x": "PEC", "y": "none", "z": "none"}
    errors = sym.check_port_mode(cs, te10, wrong, "p1")
    assert len(errors) == 1 and "needs PMC" in errors[0]
    assert sym.check_port_mode(cs, te10, _quarter(), "p1") == []


def test_a_padded_box_is_pinned_back_onto_the_planes_and_mirrored():
    # The W-band horn quarter model: the auto box crosses x = 0 and y = 0, the
    # run script shrinks it 1 unit inside the cut domain [0, 7.4] -> its min
    # faces landed at x = y = 1.0, nf2ff_faces mirrored nothing and the far
    # field came from a face cutting through the horn (Dmax 14.1 -> 9.0 dBi).
    original = ([-4.83, -4.75, -10.72], [4.83, 4.75, 9.72])
    # what the run script's clamp_box_into_domain (pad = 1) made of it
    clamped = ([1.0, 1.0, -10.72], [4.83, 4.75, 9.72])
    s, e = sym.pin_to_planes(_quarter(), *original, *clamped)
    assert s == pytest.approx([0.0, 0.0, -10.72])
    assert e == pytest.approx([4.83, 4.75, 9.72])
    _s, _e, dirs, mirror, centre = sym.nf2ff_faces(_quarter(), s, e)
    assert mirror == [2, 0, 1, 0, 0, 0]  # PMC on x = 0, PEC on y = 0
    assert dirs == [False, True, False, True, True, True]
    assert centre == [0.0, 0.0, None]


def test_pinning_leaves_a_box_that_does_not_reach_the_plane():
    s, e = sym.pin_to_planes(
        _quarter(), [0.5, 0.5, -1.0], [2.0, 2.0, 1.0], [0.5, 0.5, -1.0], [2.0, 2.0, 1.0]
    )
    assert s == [0.5, 0.5, -1.0] and e == [2.0, 2.0, 1.0]
