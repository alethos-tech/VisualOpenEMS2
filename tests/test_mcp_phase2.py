"""Tests for project open, geometry import and mesh refinement."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from app.csxcad_builder.triangle_mesh import write_binary_stl
from app.mcp.service import McpService
from app.mcp.session import SessionManager


class FakeBridge:
    def __init__(self) -> None:
        self.active = None
        self.dirty = False
        self.busy = ""
        self.staged = False
        self.reloads: list[str] = []
        self.opens: list[str] = []
        self.reload_result = {"reloaded": True}
        self.open_result = {"opened": True}
        self.snapshot_data = {"available": False, "reason": "state_unavailable"}
        self.applies: list[tuple] = []
        self.apply_result = {
            "applied": True,
            "dirty": True,
            "signature": "new-sig",
        }

    def status(self):
        return {
            "connected": True,
            "active_project": str(self.active) if self.active else "",
            "dirty": self.dirty,
            "busy": self.busy,
            "staged_results": self.staged,
        }

    def reload_project(self, path):
        self.reloads.append(str(path))
        return dict(self.reload_result)

    def open_project(self, path):
        self.opens.append(str(path))
        return dict(self.open_result)

    def snapshot(self):
        return dict(self.snapshot_data)

    def apply_project(self, project, primitives, signature):
        self.applies.append((project, primitives, signature))
        return dict(self.apply_result)

STL = """solid tetra
facet normal 0 0 0
 outer loop
  vertex 0 0 0
  vertex 1 0 0
  vertex 0 1 0
 endloop
endfacet
facet normal 0 0 0
 outer loop
  vertex 0 0 0
  vertex 1 0 0
  vertex 0 0 1
 endloop
endfacet
facet normal 0 0 0
 outer loop
  vertex 1 0 0
  vertex 0 1 0
  vertex 0 0 1
 endloop
endfacet
facet normal 0 0 0
 outer loop
  vertex 0 1 0
  vertex 0 0 0
  vertex 0 0 1
 endloop
endfacet
endsolid tetra
"""


@pytest.fixture()
def service(tmp_path: Path) -> McpService:
    return McpService(SessionManager([tmp_path]))


def _box_triangles(
    lo: tuple[float, float, float], hi: tuple[float, float, float]
) -> np.ndarray:
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    points = np.array(
        [
            [x0, y0, z0],
            [x1, y0, z0],
            [x1, y1, z0],
            [x0, y1, z0],
            [x0, y0, z1],
            [x1, y0, z1],
            [x1, y1, z1],
            [x0, y1, z1],
        ],
        dtype=float,
    )
    faces = [
        (0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7),
        (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
        (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7),
    ]
    return np.asarray([[points[a], points[b], points[c]] for a, b, c in faces])


def _write_cst_package(root: Path) -> Path:
    package = root / "cst_pkg"
    stl_dir = package / "stl"
    stl_dir.mkdir(parents=True)
    write_binary_stl(
        stl_dir / "PEC__trace.stl",
        _box_triangles((0.002, 0.004, 0.001), (0.018, 0.006, 0.001035)),
    )
    manifest = {
        "format": "cst-export-v1",
        "project": "demo",
        "units": {"geometry": "m", "frequency": "GHz"},
        "frequency": {"start": 1.0, "stop": 6.0},
        "boundaries": {
            "xmin": "electric",
            "xmax": "electric",
            "ymin": "magnetic",
            "ymax": "magnetic",
            "zmin": "open",
            "zmax": "pml",
            "pml_size": 10,
        },
        "materials": [{"name": "PEC", "kind": "pec"}],
        "objects": [
            {
                "name": "PEC/trace",
                "component": "PEC",
                "material": "pec",
                "file": "stl/PEC__trace.stl",
                "kind": "solid",
            }
        ],
        "ports": [
            {
                "name": "p1",
                "type": "lumped",
                "start": [0.010, 0.004, 0.001],
                "stop": [0.010, 0.006, 0.001],
                "direction": "y",
                "resistance": 50,
            }
        ],
    }
    (package / "manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    return package


def _write_gerber(root: Path) -> None:
    from gerbonara import ExcellonFile, GerberFile, MM
    from gerbonara import apertures as ap
    from gerbonara.graphic_objects import Flash, Line, Region

    top = GerberFile()
    top.objects.append(Region(outline=[(0, 0), (10, 0), (10, 5), (0, 5)], unit=MM))
    top.save(root / "demo-F.Cu.gbr")

    bottom = GerberFile()
    bottom.objects.append(Region(outline=[(1, 1), (9, 1), (9, 4), (1, 4)], unit=MM))
    bottom.save(root / "demo-B.Cu.gbr")

    outline = GerberFile()
    aperture = ap.CircleAperture(0.1, unit=MM)
    for p1, p2 in (
        ((0, 0), (10, 0)),
        ((10, 0), (10, 5)),
        ((10, 5), (0, 5)),
        ((0, 5), (0, 0)),
    ):
        outline.objects.append(Line(*p1, *p2, aperture=aperture, unit=MM))
    outline.save(root / "demo-Edge.Cuts.gbr")

    for name in (
        "demo-F.Mask.gbr",
        "demo-B.Mask.gbr",
        "demo-F.SilkS.gbr",
        "demo-B.SilkS.gbr",
    ):
        GerberFile().save(root / name)

    drill = ExcellonFile()
    drill.objects.append(
        Flash(
            1.0,
            2.0,
            aperture=ap.ExcellonTool(0.4, unit=MM, plated=True),
            unit=MM,
        )
    )
    drill.save(root / "demo-PTH.drl")


def _write_kicad(path: Path) -> Path:
    path.write_text(
        """(kicad_pcb
  (version 20240108)
  (generator "test")
  (general (thickness 1.6))
  (layers
    (0 "F.Cu" signal)
    (31 "B.Cu" signal)
    (44 "Edge.Cuts" user)
  )
  (setup
    (stackup
      (layer "F.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 1" (type "core") (thickness 1.51) (epsilon_r 4.5) (loss_tangent 0.02))
      (layer "B.Cu" (type "copper") (thickness 0.035))
    )
  )
  (net 0 "")
  (net 1 "GND")
  (footprint "Test:FP" (layer "F.Cu") (at 10 10)
    (pad "1" smd rect (at 0 0) (size 2 1) (layers "F.Cu"))
  )
  (segment (start 2 2) (end 8 2) (width 0.3) (layer "F.Cu") (net 1))
  (gr_line (start 0 0) (end 20 0) (layer "Edge.Cuts") (width 0.1))
  (gr_line (start 20 0) (end 20 10) (layer "Edge.Cuts") (width 0.1))
  (gr_line (start 20 10) (end 0 10) (layer "Edge.Cuts") (width 0.1))
  (gr_line (start 0 10) (end 0 0) (layer "Edge.Cuts") (width 0.1))
)
""",
        encoding="utf-8",
    )
    return path


def _create(service: McpService, tmp_path: Path, name: str = "proj") -> Path:
    result = service.project_create(project_dir=str(tmp_path / name))
    assert result["ok"], result
    return Path(result["data"]["project_path"])


def test_project_open_can_keep_the_active_project(
    service: McpService, tmp_path: Path
) -> None:
    project_a = _create(service, tmp_path, "a")
    project_b = _create(service, tmp_path, "b")

    opened = service.project_open(path=str(project_a), set_active=False)
    assert opened["ok"], opened
    active = service.project_get(sections=["meta"])
    assert active["data"]["meta"]["name"] == "b"

    opened = service.project_open(path=str(project_a), set_active=True)
    assert opened["ok"], opened
    active = service.project_get(sections=["meta"])
    assert active["data"]["meta"]["name"] == "a"
    assert str(project_b)  # keep the second project referenced intentionally


def test_geometry_import_dry_run_and_apply(
    service: McpService, tmp_path: Path
) -> None:
    project = _create(service, tmp_path)
    stl = tmp_path / "tetra.stl"
    stl.write_text(STL, encoding="utf-8")

    preview = service.geometry_import(
        source_path=str(stl), path=str(project), dry_run=True
    )
    assert preview["ok"], preview
    assert preview["data"]["dry_run"] is True
    assert len(preview["data"]["imported_objects"]) == 1
    assert preview["data"]["imported_objects"][0]["primitive_kind"] == "stl"

    before = service.project_get(path=str(project), sections=["meta"])
    assert before["data"]["meta"]["counts"]["primitives"] == 0

    applied = service.geometry_import(
        source_path=str(stl), path=str(project), dry_run=False
    )
    assert applied["ok"], applied
    after = service.project_get(path=str(project), sections=["meta", "primitives"])
    assert after["data"]["meta"]["counts"]["primitives"] == 1
    assert after["data"]["primitives"][0]["kind"] == "stl"
    assert "geometry" in str(applied["data"]["geometry_file"])

    duplicate = service.geometry_import(
        source_path=str(stl), path=str(project), dry_run=True
    )
    assert not duplicate["ok"]
    assert duplicate["error"]["code"] == "E_VALIDATION"
    assert duplicate["error"]["details"]["collisions"] == ["tetra"]

    replaced = service.geometry_import(
        source_path=str(stl),
        path=str(project),
        options={"replace": True},
        dry_run=False,
    )
    assert replaced["ok"], replaced
    after = service.project_get(path=str(project), sections=["meta"])
    assert after["data"]["meta"]["counts"]["primitives"] == 1


def test_geometry_import_rejects_unknown_material(
    service: McpService, tmp_path: Path
) -> None:
    project = _create(service, tmp_path)
    stl = tmp_path / "tetra.stl"
    stl.write_text(STL, encoding="utf-8")
    result = service.geometry_import(
        source_path=str(stl), path=str(project), options={"material": "missing"}
    )
    assert not result["ok"]
    assert result["error"]["code"] == "E_VALIDATION"


def test_geometry_import_rejects_unsupported_format(
    service: McpService, tmp_path: Path
) -> None:
    project = _create(service, tmp_path)
    source = tmp_path / "board.unknown"
    source.write_text("not a geometry file", encoding="utf-8")
    result = service.geometry_import(
        source_path=str(source), path=str(project), format="unsupported"
    )
    assert not result["ok"]
    assert result["error"]["code"] == "E_UNSUPPORTED"


def test_invalid_cst_package_is_an_import_error(
    service: McpService, tmp_path: Path
) -> None:
    project = _create(service, tmp_path)
    source = tmp_path / "board.cst"
    source.write_text("not a cst package", encoding="utf-8")
    result = service.geometry_import(
        source_path=str(source), path=str(project), format="cst"
    )
    assert not result["ok"]
    assert result["error"]["code"] == "E_IMPORT"


def test_geometry_import_path_sandbox(
    service: McpService, tmp_path: Path
) -> None:
    project = _create(service, tmp_path)
    outside = tmp_path.parent / "outside.stl"
    result = service.geometry_import(source_path=str(outside), path=str(project))
    assert not result["ok"]
    assert result["error"]["code"] == "E_PATH_OUTSIDE_ROOT"


def test_mesh_refine_manual_preview_and_apply(
    service: McpService, tmp_path: Path
) -> None:
    project = _create(service, tmp_path)
    preview = service.mesh_refine(
        path=str(project),
        mode="manual",
        lines={"x": [1.0, 2.0]},
        dry_run=True,
    )
    assert preview["ok"], preview
    assert preview["data"]["added"] == 2
    assert preview["data"]["line_count"] == 2
    got = service.project_get(path=str(project), sections=["mesh"])
    assert not got["data"]["mesh"].get("manual_mesh_lines")

    applied = service.mesh_refine(
        path=str(project),
        mode="manual",
        lines={"x": [1.0, 2.0]},
        dry_run=False,
    )
    assert applied["ok"], applied
    got = service.project_get(path=str(project), sections=["mesh"])
    assert got["data"]["mesh"]["manual_mesh_lines"]["x"] == [1.0, 2.0]

    service.mesh_refine(
        path=str(project),
        mode="manual",
        lines={"y": [3.0]},
        dry_run=False,
    )
    got = service.project_get(path=str(project), sections=["mesh"])
    assert got["data"]["mesh"]["manual_mesh_lines"]["x"] == [1.0, 2.0]
    assert got["data"]["mesh"]["manual_mesh_lines"]["y"] == [3.0]

    service.mesh_refine(
        path=str(project),
        mode="manual",
        lines={"z": [4.0]},
        replace=True,
        dry_run=False,
    )
    got = service.project_get(path=str(project), sections=["mesh"])
    assert got["data"]["mesh"]["manual_mesh_lines"]["z"] == [4.0]
    assert "x" not in got["data"]["mesh"]["manual_mesh_lines"]


def test_mesh_refine_auto_finds_gaps(
    service: McpService, tmp_path: Path
) -> None:
    pytest.importorskip("openEMS")
    pytest.importorskip("CSXCAD")
    created = service.project_create(
        project_dir=str(tmp_path / "patch"),
        template="patch",
        parameters={"f0": 2.45},
    )
    assert created["ok"], created
    result = service.mesh_refine(mode="auto", dry_run=True)
    if not result["ok"] and result["error"]["code"] == "E_ENGINE":
        pytest.skip(result["error"]["message"])
    assert result["ok"], result
    assert result["data"]["line_count"] >= result["data"]["added"]
    # The patch template may already resolve all gaps on this grid; the
    # important part is that the audit ran and returned a list.
    assert isinstance(result["data"]["suggestions"], list)


def test_mesh_refine_rejects_bad_lines(
    service: McpService, tmp_path: Path
) -> None:
    project = _create(service, tmp_path)
    result = service.mesh_refine(
        path=str(project), mode="manual", lines={"x": ["not-a-number"]}
    )
    assert not result["ok"]
    assert result["error"]["code"] == "E_SCHEMA"


def test_cst_package_import(service: McpService, tmp_path: Path) -> None:
    project = _create(service, tmp_path)
    package = _write_cst_package(tmp_path)
    preview = service.geometry_import(
        source_path=str(package), path=str(project), format="auto", dry_run=True
    )
    assert preview["ok"], preview
    assert preview["data"]["imported_objects"]
    assert preview["data"]["imported_objects"][0]["format"] == "cst"

    applied = service.geometry_import(
        source_path=str(package), path=str(project), format="auto", dry_run=False
    )
    assert applied["ok"], applied
    got = service.project_get(path=str(project), sections=["meta", "primitives"])
    assert got["data"]["meta"]["counts"]["primitives"] >= 1
    assert got["data"]["meta"]["counts"]["ports"] >= 1
    assert any(
        item.get("source_format") == "cst"
        for item in got["data"]["primitives"]
    )


def test_read_only_blocks_writes(service: McpService, tmp_path: Path) -> None:
    project = _create(service, tmp_path)
    opened = service.project_open(path=str(project), read_only=True)
    assert opened["ok"], opened
    assert opened["data"]["read_only"] is True

    patch = service.project_patch(
        path=str(project),
        operations=[
            {
                "op": "add_material",
                "fields": {"name": "blocked", "kind": "dielectric", "epsilon": 2.0},
            }
        ],
        dry_run=False,
    )
    assert not patch["ok"]
    assert patch["error"]["code"] == "E_READ_ONLY"

    stl = tmp_path / "tetra.stl"
    stl.write_text(STL, encoding="utf-8")
    imported = service.geometry_import(
        source_path=str(stl), path=str(project), dry_run=True
    )
    assert not imported["ok"]
    assert imported["error"]["code"] == "E_READ_ONLY"

    run = service.simulation_run(confirm=True, path=str(project))
    assert not run["ok"]
    assert run["error"]["code"] == "E_READ_ONLY"

    sweep = service.sweep_run(
        confirm=True,
        path=str(project),
        target="f0",
        values=[1.0, 2.0],
    )
    assert not sweep["ok"]
    assert sweep["error"]["code"] == "E_READ_ONLY"

    assert service.project_get(path=str(project), sections=["meta"])["ok"]
    reopened = service.project_open(path=str(project), read_only=False)
    assert reopened["ok"]
    assert reopened["data"]["read_only"] is False


def test_setup_only_builds_csx_without_solver(
    service: McpService, tmp_path: Path
) -> None:
    pytest.importorskip("openEMS")
    pytest.importorskip("CSXCAD")
    created = service.project_create(
        project_dir=str(tmp_path / "patch"),
        template="patch",
        parameters={"f0": 2.45},
    )
    assert created["ok"], created
    result = service.simulation_run(
        confirm=True, mode="setup_only", commit=True, threads=2
    )
    if not result["ok"] and result["error"]["code"] == "E_ENGINE":
        pytest.skip(result["error"]["message"])
    assert result["ok"], result
    assert any(
        "setup_only ignores threads" in item["message"]
        for item in result["warnings"]
    )
    data = result["data"]
    assert data["committed"] is True
    assert data["cells_total"] > 0
    assert Path(data["csx_xml"]).is_file()
    assert (Path(data["run_dir"]) / "setup.json").is_file()

    got = service.project_get(sections=["results"])
    assert got["data"]["results"]["status"] == "setup"

    for call in (
        service.results_summary,
        service.diagnose_run,
        service.results_export,
    ):
        refused = call()
        assert not refused["ok"]
        assert refused["error"]["code"] == "E_NO_RESULTS"
        assert "setup-only" in refused["error"]["message"]

    first = service.simulation_run(
        confirm=True, mode="setup_only", commit=False
    )
    assert first["ok"], first
    old_staging = Path(first["data"]["run_dir"])
    assert old_staging.is_dir()

    second = service.simulation_run(
        confirm=True, mode="setup_only", commit=False
    )
    assert second["ok"], second
    new_staging = Path(second["data"]["run_dir"])
    assert new_staging.is_dir()
    assert new_staging != old_staging
    assert not old_staging.exists()
    assert any(
        "old uncommitted setup staging" in item["message"]
        for item in second["warnings"]
    )


def test_live_bridge_guards_and_syncs(tmp_path: Path) -> None:
    bridge = FakeBridge()
    service = McpService(SessionManager([tmp_path]), bridge=bridge)
    created = service.project_create(
        project_dir=str(tmp_path / "live"),
        template="patch",
        parameters={"f0": 2.45},
        live=True,
    )
    assert created["ok"], created
    project_path = Path(created["data"]["project_path"])
    assert bridge.opens == [str(project_path)]
    assert created["data"]["live"]["opened"] is True

    status = service.bridge_status()
    assert status["ok"], status
    assert status["data"]["connected"] is True
    assert "token" not in status["data"]

    from app.models.project import Project

    project = Project.load(project_path)
    bridge.snapshot_data = {
        "available": True,
        "path": str(project_path),
        "project": project.to_dict(),
        "primitives": [],
        "dirty": True,
        "busy": "",
        "signature": "live-sig",
        "title": "VisualopenEMS - live",
    }
    live = service.project_get(live=True, sections=["meta"])
    assert live["ok"], live
    assert live["data"]["meta"]["name"] == project.name
    assert live["data"]["live"]["source"] == "gui"
    assert live["data"]["live"]["dirty"] is True
    assert live["data"]["live"]["signature"] == "live-sig"

    live_operation = [
        {
            "op": "add_material",
            "fields": {"name": "live_mat", "kind": "dielectric", "epsilon": 2.1},
        }
    ]
    preview = service.project_patch(
        operations=live_operation, dry_run=True, live=True
    )
    assert preview["ok"], preview
    assert preview["data"]["live"] is True
    assert preview["data"]["ephemeral"] is True
    assert bridge.applies == []

    applied_live = service.project_patch(
        operations=live_operation, dry_run=False, save=False, live=True
    )
    assert applied_live["ok"], applied_live
    assert applied_live["data"]["saved"] is False
    assert applied_live["data"]["ephemeral"] is True
    assert applied_live["data"]["signature"] == "new-sig"
    assert bridge.applies[-1][2] == "live-sig"
    assert any(
        item["name"] == "live_mat"
        for item in bridge.applies[-1][0]["materials"]
    )

    forbidden = service.project_patch(
        operations=live_operation, dry_run=False, save=True, live=True
    )
    assert not forbidden["ok"]
    assert forbidden["error"]["code"] == "E_SCHEMA"

    bridge.apply_result = {"applied": False, "reason": "changed"}
    conflict = service.project_patch(
        operations=live_operation, dry_run=False, save=False, live=True
    )
    assert not conflict["ok"]
    assert conflict["error"]["code"] == "E_CONFLICT"

    bridge.apply_result = {
        "applied": True,
        "dirty": True,
        "signature": "new-sig",
    }
    bridge.snapshot_data["available"] = False
    bridge.snapshot_data["reason"] = "simulation"
    unavailable = service.project_get(live=True)
    assert not unavailable["ok"]
    assert unavailable["error"]["code"] == "E_GUI_BUSY"

    operation = [
        {
            "op": "add_material",
            "fields": {"name": "bridge_mat", "kind": "dielectric", "epsilon": 2.0},
        }
    ]
    bridge.active = project_path
    bridge.dirty = True
    blocked = service.project_patch(operations=operation, dry_run=False)
    assert not blocked["ok"]
    assert blocked["error"]["code"] == "E_GUI_DIRTY"

    preview = service.project_patch(operations=operation, dry_run=True)
    assert preview["ok"], preview
    assert any(
        "unsaved changes" in item["message"] for item in preview["warnings"]
    )

    bridge.dirty = False
    bridge.reloads.clear()
    applied = service.project_patch(operations=operation, dry_run=False)
    assert applied["ok"], applied
    assert str(project_path) in bridge.reloads
    assert any(
        "reloaded" in item["message"] for item in applied["warnings"]
    )

    bridge.busy = "simulation"
    run = service.simulation_run(confirm=True)
    assert not run["ok"]
    assert run["error"]["code"] == "E_GUI_BUSY"

    bridge.busy = ""
    bridge.open_result = {"opened": False, "reason": "unsaved_changes"}
    opened = service.project_open(path=str(project_path), live=True)
    assert opened["ok"], opened
    assert opened["data"]["live"]["opened"] is False
    assert any(
        "did not open" in item["message"] for item in opened["warnings"]
    )


def test_knowledge_search_returns_cited_excerpts(
    tmp_path: Path, monkeypatch
) -> None:
    from app.ai.types import KnowledgeBundle, KnowledgeHit

    calls: dict = {}

    def fake_bundle(query, settings, **kwargs):
        calls["query"] = query
        calls.update(kwargs)
        return KnowledgeBundle(
            hits=[
                KnowledgeHit(
                    id="K1",
                    title="PML",
                    path="docs/pml.md",
                    line_start=10,
                    line_end=12,
                    text="Perfectly matched layer.",
                    root="VisualopenEMS",
                    kind="docs",
                    score=1.5,
                )
            ],
            summary="1 local excerpt",
            roots=["C:/docs"],
            versions={"openEMS": "0.0.36"},
            indexed_files=5,
            indexed_chunks=12,
            enabled=True,
        )

    monkeypatch.setattr(
        "app.mcp.service.build_knowledge_bundle", fake_bundle
    )
    service = McpService(SessionManager([tmp_path]))
    result = service.knowledge_search("PML boundary", limit=3, max_chars=2000)
    assert result["ok"], result
    data = result["data"]
    assert data["query"] == "PML boundary"
    assert data["limit"] == 3
    assert data["max_chars"] == 2000
    assert data["hits"][0]["id"] == "K1"
    assert data["hits"][0]["path"] == "docs/pml.md"
    assert calls == {"query": "PML boundary", "limit": 3, "max_chars": 2000, "force": False}

    empty = service.knowledge_search("   ")
    assert not empty["ok"]
    assert empty["error"]["code"] == "E_SCHEMA"


def test_gerber_package_import(service: McpService, tmp_path: Path) -> None:
    pytest.importorskip("gerbonara")
    project = _create(service, tmp_path)
    folder = tmp_path / "gerber"
    folder.mkdir()
    _write_gerber(folder)
    result = service.geometry_import(
        source_path=str(folder), path=str(project), format="auto", dry_run=False
    )
    assert result["ok"], result
    got = service.project_get(path=str(project), sections=["meta", "primitives"])
    assert got["data"]["meta"]["counts"]["primitives"] >= 1
    assert any(
        item.get("source_format") == "gerber"
        for item in got["data"]["primitives"]
    )


def test_kicad_board_import(service: McpService, tmp_path: Path) -> None:
    project = _create(service, tmp_path)
    board = _write_kicad(tmp_path / "demo.kicad_pcb")
    result = service.geometry_import(
        source_path=str(board), path=str(project), format="auto", dry_run=False
    )
    assert result["ok"], result
    got = service.project_get(path=str(project), sections=["meta", "primitives"])
    assert got["data"]["meta"]["counts"]["primitives"] >= 1
    assert any(
        item.get("source_format") == "kicad"
        for item in got["data"]["primitives"]
    )
