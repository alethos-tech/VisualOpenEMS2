"""Waveguide-port boxes are not slots: opt-in skip in mesh_small_gaps().

A rectangular/circular waveguide port is a box (e.g. 2 mm thick along the
propagation axis).  easyMesh's small-gap pass used to fill that thickness with
min-cell lines and then grade from the fine band into the feed/PML region.
The opt-in flag keeps only the port planes on the grid.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
_EASY = ROOT / "third_party" / "easyMesh4openEMS"
if _EASY.is_dir() and str(_EASY) not in sys.path:
    sys.path.insert(0, str(_EASY))

import openEMS  # noqa: E402
from CSXCAD import ContinuousStructure  # noqa: E402
from easyMesh import meshingUtils  # noqa: E402

from app.meshing.timing import courant_timestep  # noqa: E402
from app.models.project import BoundarySpec, MeshSpec  # noqa: E402


class _FakeWG(openEMS.ports.WaveguidePort):
    """Minimal WaveguidePort instance (only isinstance() is used)."""

    priority = 1

    def __init__(self):  # noqa: D401 - deliberately bypass the port setup
        pass

    def GetProperty(self):
        return None


class _Prim:
    def __init__(self, prop):
        self._prop = prop

    def GetProperty(self):
        return self._prop


def _automesher(skip: bool) -> SimpleNamespace:
    return SimpleNamespace(
        global_mesh_setup={
            "min_cellsize": 0.25,
            "smooth_metal_edge": "one_third_two_thirds",
            "skip_waveguide_port_gaps": skip,
        },
        min_cellsize=0.25,
        max_res=0.3125,
        mesh_res=2.0,
        num_lines=5,
        mesh_res_compare=3.0,
        max_res_compare=0.625,
        min_cellsize_z=0.25,
        max_res_z=0.3125,
        mesh_res_z=2.0,
    )


def _lines_between(lines, lo: float, hi: float) -> list[float]:
    return [float(v) for v in lines if lo < float(v) < hi]


def test_port_box_gap_is_skipped_only_with_the_option():
    p1, p2 = _FakeWG(), _FakeWG()
    edges = [
        (-50.0, -2.0, 17.8, p1, False),
        (-48.0, -2.0, 17.8, p2, False),
    ]
    lines = [-50.0, -48.0]
    meshingUtils.mesh_small_gaps(
        _automesher(skip=False), list(edges), [lines, [], []], "x"
    )
    assert _lines_between(lines, -50.0, -48.0), lines

    lines = [-50.0, -48.0]
    meshingUtils.mesh_small_gaps(
        _automesher(skip=True), list(edges), [lines, [], []], "x"
    )
    assert not _lines_between(lines, -50.0, -48.0), lines


def test_option_does_not_skip_a_real_metal_gap():
    pec = ContinuousStructure().AddMetal("pec")
    a, b = _Prim(pec), _Prim(pec)
    edges = [(0.0, -5.0, 5.0, a, False), (2.0, -5.0, 5.0, b, False)]
    lines = [0.0, 2.0]
    meshingUtils.mesh_small_gaps(
        _automesher(skip=True), list(edges), [lines, [], []], "x"
    )
    assert _lines_between(lines, 0.0, 2.0), "a real 2 mm slot must still be refined"


def test_option_is_forwarded_to_easymesh_and_off_by_default():
    mesh = MeshSpec(drawing_unit="mm")
    boundary = BoundarySpec()
    assert mesh.global_setup(boundary)["skip_waveguide_port_gaps"] is False
    mesh.skip_waveguide_port_gaps = True
    assert mesh.global_setup(boundary)["skip_waveguide_port_gaps"] is True


def test_wr62_port_planes_stay_and_dt_improves():
    from app.csxcad_builder.primitives import wr62_waveguide_primitives
    from app.meshing.build_task import build_mesh_and_validate

    def build(skip: bool):
        p, prims = wr62_waveguide_primitives(f0=10.0e9, length=100.0, excite="in")
        p.mesh.skip_waveguide_port_gaps = skip
        work = Path(tempfile.mkdtemp(prefix="wg_port_gap_"))
        res = build_mesh_and_validate(p, prims, work, log=None)
        x = np.asarray(res.csx.GetGrid().GetLines("x"), float)
        lines = {"x": x, "y": np.asarray(res.csx.GetGrid().GetLines("y"), float),
                 "z": np.asarray(res.csx.GetGrid().GetLines("z"), float)}
        return p, x, lines

    p_off, x_off, lines_off = build(False)
    p_on, x_on, lines_on = build(True)
    min_off = float(np.min(np.diff(x_off)))
    min_on = float(np.min(np.diff(x_on)))
    # Without the option the port gap is refined (0.33 mm before the final
    # grading pass re-spaced it, 0.45 mm since); with it the cells stay >= 0.5.
    assert min_off < 0.5, min_off
    assert min_on > 0.5, min_on
    assert min_on > min_off * 1.2, (min_off, min_on)
    assert len(x_on) < len(x_off), (len(x_off), len(x_on))
    # The port planes themselves must stay on the grid.
    for value in (-50.0, -48.0):
        assert np.isclose(x_on, value, atol=1e-6).any(), (value, x_on.tolist())
        assert np.isclose(x_off, value, atol=1e-6).any(), (value, x_off.tolist())
    dt_off = courant_timestep(lines_off, p_off.mesh.unit_to_meters())
    dt_on = courant_timestep(lines_on, p_on.mesh.unit_to_meters())
    assert dt_on > dt_off * 1.02, (dt_off, dt_on)
