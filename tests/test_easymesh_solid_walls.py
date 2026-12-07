"""Opt-in easyMesh fix for solid metal wall gaps.

A hollow-waveguide wall is one metal box with two faces 2 mm apart.  easyMesh's
``mesh_small_gaps()`` treats a 1.5..3 mm distance between *adjacent* metal edge
records as a slot and fills it with lines.  On one wall the adjacent pair is
``box -> box`` (it refines); on the opposite wall the pair starts on a waveguide
port outline at the same coordinate (the port is not ``CSPropMetal`` and not an
``MSLPort``), so the fallback is skipped and only that wall stays coarse.

``skip_solid_metal_wall_gaps=True`` groups the edges by coordinate: faces that
belong to the same metal primitive are a wall thickness, not a slot, and a metal
box edge wins over a coincident port outline.  With the switch off the old
behaviour is unchanged.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
_EASY = ROOT / "third_party" / "easyMesh4openEMS"
if _EASY.is_dir() and str(_EASY) not in sys.path:
    sys.path.insert(0, str(_EASY))

from CSXCAD import ContinuousStructure  # noqa: E402
from easyMesh import meshingUtils  # noqa: E402

from app.models.project import BoundarySpec, MeshSpec  # noqa: E402


class _Prim:
    """Minimal primitive wrapper: only GetProperty() is used by the mesher."""

    def __init__(self, prop):
        self._prop = prop

    def GetProperty(self):
        return self._prop


class _PortOutline:
    """Rectangular-waveguide port: priority, no CSPropMetal, not an MSLPort."""

    priority = 1

    def GetProperty(self):
        return None


def _automesher(skip: bool) -> SimpleNamespace:
    return SimpleNamespace(
        global_mesh_setup={
            "min_cellsize": 0.25,
            "smooth_metal_edge": "one_third_two_thirds",
            "skip_solid_metal_wall_gaps": skip,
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


def _wall_edges():
    """Left wall -2..0 (box/box) and right wall 15.7988..17.7988 (port/box)."""
    pec = ContinuousStructure().AddMetal("pec")
    left = _Prim(pec)
    right = _Prim(pec)
    port = _PortOutline()
    return [
        (-2.0, -70.0, 70.0, left, False),
        (0.0, 70.0, -70.0, left, False),
        (0.0, -50.0, -48.0, port, False),  # coincident port outline
        (15.7988, -70.0, 70.0, right, False),
        (15.7988, -48.0, -50.0, port, False),  # sorts after the box edge
        (17.7988, 70.0, -70.0, right, False),
    ]


def _between(lines, lo: float, hi: float) -> list[float]:
    return [float(v) for v in lines if lo < float(v) < hi]


def test_old_behaviour_refines_only_the_box_box_wall():
    edges = _wall_edges()
    lines = [-2.0, 0.0, 15.7988, 17.7988]
    meshingUtils.mesh_small_gaps(
        _automesher(skip=False), edges, [[], lines, []], "y"
    )
    assert _between(lines, -2.0, 0.0), "left wall should be refined (box -> box)"
    assert not _between(lines, 15.7988, 17.7988), (
        "right wall must stay coarse (port -> box): " + repr(lines)
    )


def test_option_skips_both_solid_walls():
    edges = _wall_edges()
    lines = [-2.0, 0.0, 15.7988, 17.7988]
    meshingUtils.mesh_small_gaps(
        _automesher(skip=True), edges, [[], lines, []], "y"
    )
    assert not _between(lines, -2.0, 0.0), lines
    assert not _between(lines, 15.7988, 17.7988), lines


def test_option_keeps_a_real_gap_between_two_metals():
    """Only faces of the *same* metal primitive are a wall thickness."""
    pec = ContinuousStructure().AddMetal("pec")
    a, b = _Prim(pec), _Prim(pec)
    edges = [
        (5.0, -10.0, 10.0, a, False),
        (7.0, -10.0, 10.0, b, False),
    ]
    lines = [5.0, 7.0]
    meshingUtils.mesh_small_gaps(
        _automesher(skip=True), edges, [[], lines, []], "y"
    )
    assert _between(lines, 5.0, 7.0), "a real 2 mm slot must still be refined"


def test_option_is_forwarded_to_easymesh():
    mesh = MeshSpec(drawing_unit="mm")
    boundary = BoundarySpec()
    assert mesh.global_setup(boundary)["skip_solid_metal_wall_gaps"] is False
    mesh.skip_solid_metal_wall_gaps = True
    assert mesh.global_setup(boundary)["skip_solid_metal_wall_gaps"] is True


def test_old_projects_load_with_the_option_off():
    from app.models.project import Project

    project = Project.from_dict({"name": "old project"})
    assert project.mesh.skip_solid_metal_wall_gaps is False
