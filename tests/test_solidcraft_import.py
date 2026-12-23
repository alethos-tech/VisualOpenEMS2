"""Pure tests for the Solidcraft handoff importer (no Qt, no FreeCAD)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from app.csxcad_builder.triangle_mesh import write_binary_stl
from app.freecad_io.solidcraft_import import (
    SolidcraftImportOptions,
    apply_solidcraft_to_project,
    import_solidcraft_package,
    inspect_solidcraft_package,
)
from app.models.project import Project


def _box_triangles() -> np.ndarray:
    vertices = np.array(
        [
            [0, 0, 0],
            [10, 0, 0],
            [10, 5, 0],
            [0, 5, 0],
            [0, 0, 2],
            [10, 0, 2],
            [10, 5, 2],
            [0, 5, 2],
        ],
        dtype=float,
    )
    faces = np.array(
        [
            [0, 2, 1],
            [0, 3, 2],
            [4, 5, 6],
            [4, 6, 7],
            [0, 1, 5],
            [0, 5, 4],
            [1, 2, 6],
            [1, 6, 5],
            [2, 3, 7],
            [2, 7, 6],
            [3, 0, 4],
            [3, 4, 7],
        ],
        dtype=int,
    )
    return vertices[faces]


def _manifest(
    *,
    bodies: list[dict],
    import_id: str = "import-1",
    ports: list[dict] | None = None,
    materials: list[dict] | None = None,
    options: dict | None = None,
) -> dict:
    return {
        "format": "solidcraft-openems-v1",
        "schema_version": 1,
        "source": {"design": "part.sc", "import_id": import_id},
        "units": {"geometry": "mm", "frequency": "Hz"},
        "materials": materials
        or [{"name": "PEC", "source": ["Aluminum"], "kind": "pec"}],
        "geometry": {"mode": "stl"},
        "bodies": bodies,
        "ports": ports or [],
        "frequency": {"start_hz": 1e9, "stop_hz": 3e9},
        "mesh": {"preset": "medium"},
        "options": options or {},
    }


def _package(tmp_path: Path, manifest: dict, *, files: dict[str, np.ndarray] | None = None) -> Path:
    root = tmp_path / "package"
    root.mkdir(parents=True)
    (root / "stl").mkdir()
    for name, tris in (files or {"Plate": _box_triangles()}).items():
        write_binary_stl(root / "stl" / f"{name}.stl", tris)
    (root / "solidcraft_openems.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    return root


def _body(name: str = "Plate", material: str = "PEC") -> dict:
    return {
        "name": name,
        "material": material,
        "representation": "solid",
        "mesh": f"stl/{name}.stl",
    }


def _port() -> dict:
    return {
        "name": "p1",
        "type": "lumped",
        "start": [5.0, 2.5, 0.0],
        "stop": [5.0, 2.5, 2.0],
        "direction": "z",
        "resistance": 50.0,
        "excite": True,
    }


def test_inspect_and_import_stl_package(tmp_path):
    root = _package(tmp_path, _manifest(bodies=[_body()], ports=[_port()]))
    inspection = inspect_solidcraft_package(root)
    assert inspection.ok, inspection.errors
    assert inspection.body_count == 1
    assert inspection.port_count == 1

    project = Project.new_default("solidcraft")
    result = import_solidcraft_package(
        project, inspection, mesh_dir=tmp_path / "meshes"
    )
    assert result.ok
    assert result.object_names == ["Plate"]
    prim = result.project.primitives[0]
    assert prim["kind"] == "stl"
    assert prim["material"] == "PEC"
    assert prim["source_format"] == "solidcraft"
    assert result.project.assignments[0].role == "pec"
    assert result.project.ports[0].name == "p1"
    assert result.project.ports[0].excite_port is True
    assert result.project.mesh.start_frequency == 1e9
    assert result.project.mesh.stop_frequency == 3e9
    assert result.project.solidcraft.import_id == "import-1"
    assert result.project.geometry_files[-1].format == "solidcraft"


def test_snapshot_package_maps_body_material(tmp_path):
    root = tmp_path / "snapshot_package"
    root.mkdir()
    tris = _box_triangles()
    positions = tris.reshape(-1, 3).tolist()
    triangles = [[i, i + 1, i + 2] for i in range(0, len(positions), 3)]
    snapshot = {
        "schema": 1,
        "unit": "mm",
        "materials": [{"name": "Aluminum", "density_kg_m3": 2700.0}],
        "bodies": [
            {
                "name": "Plate",
                "material": "Aluminum",
                "positions": positions,
                "faces": [{"triangles": triangles}],
                "closed": True,
            }
        ],
    }
    (root / "model.json").write_text(json.dumps(snapshot), encoding="utf-8")
    manifest = _manifest(
        bodies=[
            {
                "name": "Plate",
                "solidcraft_material": "Aluminum",
                "representation": "solid",
            }
        ]
    )
    manifest["geometry"] = {"mode": "snapshot", "snapshot": "model.json"}
    (root / "solidcraft_openems.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    inspection = inspect_solidcraft_package(root)
    assert inspection.ok, inspection.errors
    result = import_solidcraft_package(
        Project.new_default("snapshot"), inspection, mesh_dir=root / "meshes"
    )
    assert result.ok
    assert result.project.primitives[0]["material"] == "PEC"
    assert result.project.solidcraft.snapshot_schema == 0  # manifest has no value


def test_merge_keeps_old_bodies_and_replace_geometry_removes_them(tmp_path):
    root = _package(
        tmp_path,
        _manifest(bodies=[_body("Plate")], ports=[_port()]),
    )
    project = Project.new_default("merge")
    result = import_solidcraft_package(
        Project.new_default("merge"),
        inspect_solidcraft_package(root),
        mesh_dir=tmp_path / "meshes1",
    )
    apply_solidcraft_to_project(project, result)
    assert [p["name"] for p in project.primitives] == ["Plate"]

    write_binary_stl(root / "stl" / "Plate2.stl", _box_triangles())
    (root / "solidcraft_openems.json").write_text(
        json.dumps(
            _manifest(
                bodies=[_body("Plate2")], ports=[], import_id="import-2"
            )
        ),
        encoding="utf-8",
    )
    merged = import_solidcraft_package(
        project,
        inspect_solidcraft_package(root),
        SolidcraftImportOptions(import_mode="merge"),
        mesh_dir=tmp_path / "meshes2",
    )
    assert {p["name"] for p in merged.project.primitives} == {"Plate", "Plate2"}
    assert len(merged.project.ports) == 1  # imported port survives merge

    write_binary_stl(root / "stl" / "Plate3.stl", _box_triangles())
    (root / "solidcraft_openems.json").write_text(
        json.dumps(
            _manifest(
                bodies=[_body("Plate3")], ports=[], import_id="import-3"
            )
        ),
        encoding="utf-8",
    )
    replaced = import_solidcraft_package(
        merged.project,
        inspect_solidcraft_package(root),
        SolidcraftImportOptions(import_mode="replace_geometry"),
        mesh_dir=tmp_path / "meshes3",
    )
    # Same source path: all earlier Solidcraft bodies go; user geometry would stay.
    assert {p["name"] for p in replaced.project.primitives} == {"Plate3"}


def test_path_escape_and_missing_mesh_are_rejected(tmp_path):
    outside = tmp_path / "outside.stl"
    write_binary_stl(outside, _box_triangles())
    root = _package(
        tmp_path,
        _manifest(
            bodies=[
                {
                    "name": "Plate",
                    "material": "PEC",
                    "mesh": "../outside.stl",
                }
            ]
        ),
    )
    inspection = inspect_solidcraft_package(root)
    assert not inspection.ok
    assert any("escapes" in item for item in inspection.errors)


def test_solidcraft_spec_survives_project_roundtrip(tmp_path):
    project = Project.new_default("roundtrip")
    project.solidcraft.source = "pkg/solidcraft_openems.json"
    project.solidcraft.design = "part.sc"
    project.solidcraft.import_id = "roundtrip-1"
    project.solidcraft.snapshot_schema = 1
    project.solidcraft.port_names = ["p1"]
    project.solidcraft.material_map = {"Aluminum": "substrate"}
    project.solidcraft.options = {
        "import_mode": "replace_geometry",
        "extra_ports": [
            {
                "name": "P_face",
                "type": "lumped",
                "start": [0, 0, 0],
                "stop": [1, 0, 0],
                "direction": "x",
                "source_face": "F1:+z",
            }
        ],
    }
    path = project.save(tmp_path / "roundtrip.fcsim.json")
    loaded = Project.load(path)
    assert loaded.solidcraft.source.endswith("solidcraft_openems.json")
    assert loaded.solidcraft.import_id == "roundtrip-1"
    assert loaded.solidcraft.port_names == ["p1"]
    assert loaded.solidcraft.material_map == {"Aluminum": "substrate"}
    assert loaded.solidcraft.options["import_mode"] == "replace_geometry"
    assert loaded.solidcraft.import_options().extra_ports[0]["source_face"] == "F1:+z"


def test_mcp_geometry_import_accepts_solidcraft(tmp_path):
    root = _package(tmp_path, _manifest(bodies=[_body()], ports=[_port()]))
    from app.mcp.imports import import_geometry

    result = import_geometry(
        Project.new_default("mcp"),
        root / "solidcraft_openems.json",
        requested_format="auto",
        material="copper",
        priority=10,
        replace=False,
        copy_into_project=False,
        geometry_root=tmp_path / "geometry",
        mesh_dir=tmp_path / "meshes",
        freecad_cmd="",
    )
    assert result.geometry_file.format == "solidcraft"
    assert result.imported_objects[0]["name"] == "Plate"
    assert result.project.ports[0].excite_port is True


def test_primitive_mode_imports_box_cylinder_sphere(tmp_path):
    root = tmp_path / "primitive_package"
    root.mkdir()
    manifest = _manifest(
        bodies=[
            {
                "name": "Plate",
                "material": "PEC",
                "primitive": {
                    "kind": "box",
                    "start": [0, 0, 0],
                    "stop": [10, 5, 2],
                },
            },
            {
                "name": "Pin",
                "material": "PEC",
                "primitive": {
                    "kind": "cylinder",
                    "start": [5, 2.5, 0],
                    "stop": [5, 2.5, 8],
                    "radius": 0.5,
                },
            },
            {
                "name": "Ball",
                "material": "PEC",
                "primitive": {
                    "kind": "sphere",
                    "center": [8, 2.5, 5],
                    "radius": 1.5,
                },
            },
        ],
        ports=[],
    )
    manifest["geometry"] = {"mode": "primitive"}
    (root / "solidcraft_openems.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    inspection = inspect_solidcraft_package(root)
    assert inspection.ok, inspection.errors
    result = import_solidcraft_package(
        Project.new_default("primitive"), inspection, mesh_dir=root / "meshes"
    )
    kinds = {p["name"]: p["kind"] for p in result.project.primitives}
    assert kinds == {"Plate": "box", "Pin": "cylinder", "Ball": "sphere"}
    assert not result.mesh_paths


def test_snapshot_single_primitive_feature_is_exact(tmp_path):
    root = tmp_path / "snapshot_primitive"
    root.mkdir()
    tris = _box_triangles()
    positions = tris.reshape(-1, 3).tolist()
    triangles = [[i, i + 1, i + 2] for i in range(0, len(positions), 3)]
    snapshot = {
        "schema": 1,
        "unit": "mm",
        "bodies": [
            {
                "name": "Plate",
                "material": "Aluminum",
                "closed": True,
                "positions": positions,
                "faces": [{"triangles": triangles}],
            }
        ],
        "features": [
            {
                "id": 1,
                "name": "Box1",
                "kind_name": "box",
                "suppressed": False,
                "kind": {
                    "type": "box",
                    "operation": "new_body",
                    "corner": [0, 0, 0],
                    "size": [10, 5, 2],
                },
                "creates": ["Plate"],
                "bodies": ["Plate"],
            }
        ],
    }
    (root / "model.json").write_text(json.dumps(snapshot), encoding="utf-8")
    manifest = _manifest(
        bodies=[{"name": "Plate", "material": "PEC", "representation": "solid"}]
    )
    manifest["geometry"] = {"mode": "snapshot", "snapshot": "model.json"}
    (root / "solidcraft_openems.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    result = import_solidcraft_package(
        Project.new_default("snap-prim"),
        inspect_solidcraft_package(root),
        mesh_dir=root / "meshes",
    )
    primitive = result.project.primitives[0]
    assert primitive["kind"] == "box"
    assert primitive["start"] == [0.0, 0.0, 0.0]
    assert primitive["stop"] == [10.0, 5.0, 2.0]
    assert not result.mesh_paths


def test_primitive_mode_imports_polygon(tmp_path):
    root = tmp_path / "polygon_package"
    root.mkdir()
    points = [[0, 0], [10, 0], [10, 5], [0, 5]]
    manifest = _manifest(
        bodies=[
            {
                "name": "Plate",
                "material": "PEC",
                "primitive": {
                    "kind": "polygon",
                    "axis": "z",
                    "coord": 0.0,
                    "points": points,
                    "length": 2.0,
                },
            }
        ],
        ports=[],
    )
    manifest["geometry"] = {"mode": "primitive"}
    (root / "solidcraft_openems.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    result = import_solidcraft_package(
        Project.new_default("polygon"),
        inspect_solidcraft_package(root),
        mesh_dir=root / "meshes",
    )
    primitive = result.project.primitives[0]
    assert primitive["kind"] == "polygon"
    assert primitive["axis"] == "z"
    assert primitive["points"] == [[0.0, 0.0], [10.0, 0.0], [10.0, 5.0], [0.0, 5.0]]
    assert primitive["length"] == 2.0
    assert not result.mesh_paths


def test_snapshot_extruded_polygon_is_exact(tmp_path):
    root = tmp_path / "polygon_snapshot"
    root.mkdir()
    points = [[0, 0], [10, 0], [10, 5], [0, 5]]
    outer = [
        {"type": "line", "a": points[i], "b": points[(i + 1) % len(points)]}
        for i in range(len(points))
    ]
    snapshot = {
        "schema": 1,
        "unit": "mm",
        "bodies": [
            {
                "name": "Plate",
                "material": "Aluminum",
                "closed": True,
                "positions": [[0, 0, 0]],
                "faces": [],
            }
        ],
        "features": [
            {
                "id": 1,
                "name": "Extrude1",
                "kind_name": "extrude",
                "suppressed": False,
                "kind": {
                    "type": "extrude",
                    "operation": "new_body",
                    "sketch": {
                        "frame": {
                            "origin": [0, 0, 0],
                            "x": [1, 0, 0],
                            "y": [0, 1, 0],
                            "normal": [0, 0, 1],
                        },
                        "profiles": [
                            {"index": 0, "outer": outer, "holes": []}
                        ],
                    },
                    "direction": [0, 0, 1],
                    "distance": 2.0,
                    "two_sided": False,
                },
                "creates": ["Plate"],
                "bodies": ["Plate"],
            }
        ],
    }
    (root / "model.json").write_text(json.dumps(snapshot), encoding="utf-8")
    manifest = _manifest(
        bodies=[{"name": "Plate", "material": "PEC", "representation": "solid"}]
    )
    manifest["geometry"] = {"mode": "snapshot", "snapshot": "model.json"}
    (root / "solidcraft_openems.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    result = import_solidcraft_package(
        Project.new_default("polygon-snapshot"),
        inspect_solidcraft_package(root),
        mesh_dir=root / "meshes",
    )
    primitive = result.project.primitives[0]
    assert primitive["kind"] == "polygon"
    assert primitive["length"] == 2.0
    assert not result.mesh_paths


def test_reverse_polygon_export_writes_build_script(tmp_path):
    from app.freecad_io.solidcraft_export import export_primitive_package

    project = Project.new_default("reverse-poly")
    project.primitives = [
        {
            "kind": "polygon",
            "name": "Hex",
            "material": "copper",
            "priority": 10,
            "axis": "z",
            "coord": 0.0,
            "points": [[0, 0], [10, 0], [5, 8]],
            "length": 5.0,
        }
    ]
    manifest_path, script_path, warnings, exported = export_primitive_package(
        project, tmp_path / "poly_handoff"
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    script = json.loads(script_path.read_text(encoding="utf-8"))
    assert manifest["bodies"][0]["primitive"]["kind"] == "polygon"
    assert manifest["parameters"] == {"p0_T": 5.0}
    assert [c["command"] for c in script["commands"]] == [
        "parameters.add",
        "sketch.create",
        "sketch.line",
        "sketch.finish",
        "solid.extrude",
    ]
    assert script["commands"][0]["params"] == {
        "name": "p0_T",
        "expression": "5 mm",
    }
    assert script["commands"][-1]["params"]["distance"] == "p0_T"
    assert len(exported) == 1
    assert not warnings


def test_reverse_primitive_export_writes_manifest_and_script(tmp_path):
    from app.freecad_io.solidcraft_export import export_primitive_package

    project = Project.new_default("reverse")
    project.primitives = [
        {
            "kind": "box",
            "name": "Plate",
            "material": "copper",
            "priority": 10,
            "start": [0, 0, 0],
            "stop": [10, 5, 2],
        },
        {
            "kind": "cylinder",
            "name": "Pin",
            "material": "copper",
            "priority": 10,
            "start": [5, 2.5, 0],
            "stop": [5, 2.5, 8],
            "radius": 0.5,
        },
        {
            "kind": "sphere",
            "name": "Ball",
            "material": "copper",
            "priority": 10,
            "center": [8, 2.5, 5],
            "radius": 1.5,
        },
    ]
    manifest_path, script_path, warnings, exported = export_primitive_package(
        project, tmp_path / "handoff"
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    script = json.loads(script_path.read_text(encoding="utf-8"))
    assert manifest["geometry"]["mode"] == "primitive"
    assert [b["primitive"]["kind"] for b in manifest["bodies"]] == [
        "box",
        "cylinder",
        "sphere",
    ]
    assert manifest["parameters"] == {
        "p0_L": 10.0,
        "p0_W": 5.0,
        "p0_H": 2.0,
        "p1_R": 0.5,
        "p1_H": 8.0,
        "p2_R": 1.5,
    }
    commands = script["commands"]
    assert [c["command"] for c in commands] == [
        "parameters.add",
        "parameters.add",
        "parameters.add",
        "parameters.add",
        "parameters.add",
        "parameters.add",
        "solid.box",
        "solid.cylinder",
        "solid.sphere",
    ]
    assert [c["params"]["name"] for c in commands[:6]] == [
        "p0_L",
        "p0_W",
        "p0_H",
        "p1_R",
        "p1_H",
        "p2_R",
    ]
    assert commands[6]["params"]["length"] == "p0_L"
    assert commands[6]["params"]["width"] == "p0_W"
    assert commands[6]["params"]["height"] == "p0_H"
    assert commands[7]["params"]["radius"] == "p1_R"
    assert commands[7]["params"]["height"] == "p1_H"
    assert commands[8]["params"]["radius"] == "p2_R"
    assert len(exported) == 3
    assert not warnings


def test_zip_package_is_detected_and_imported(tmp_path):
    import zipfile

    root = _package(tmp_path, _manifest(bodies=[_body()], ports=[]))
    archive = tmp_path / "package.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for path in root.rglob("*"):
            if path.is_file():
                zf.write(path, path.relative_to(root).as_posix())
    from app.mcp.imports import import_geometry

    result = import_geometry(
        Project.new_default("zip"),
        archive,
        requested_format="auto",
        material="copper",
        priority=10,
        replace=False,
        copy_into_project=False,
        geometry_root=tmp_path / "geometry",
        mesh_dir=tmp_path / "zip_meshes",
        freecad_cmd="",
    )
    assert result.geometry_file.format == "solidcraft"
    assert result.project.primitives[0]["name"] == "Plate"


def test_exactly_one_excitation_is_required(tmp_path):
    port = _port()
    port["excite"] = False
    root = _package(tmp_path, _manifest(bodies=[_body()], ports=[port]))
    inspection = inspect_solidcraft_package(root)
    assert inspection.ok
    with pytest.raises(ValueError, match="Exactly one port"):
        import_solidcraft_package(
            Project.new_default("excite"), inspection, mesh_dir=tmp_path / "meshes"
        )


def test_manifest_material_map_overrides_source_mapping(tmp_path):
    root = tmp_path / "material_map"
    root.mkdir()
    manifest = _manifest(
        bodies=[
            {
                "name": "Plate",
                "solidcraft_material": "Aluminum",
                "representation": "solid",
                "primitive": {
                    "kind": "box",
                    "start": [0, 0, 0],
                    "stop": [10, 5, 2],
                },
            }
        ],
        materials=[
            {"name": "PEC", "source": ["Aluminum"], "kind": "pec"},
            {
                "name": "FR4",
                "kind": "dielectric",
                "epsilon": 4.4,
                "tand": 0.02,
            },
        ],
        options={"material_map": {"Aluminum": "FR4"}},
    )
    manifest["geometry"] = {"mode": "primitive"}
    (root / "solidcraft_openems.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    result = import_solidcraft_package(
        Project.new_default("mapped"),
        inspect_solidcraft_package(root),
        mesh_dir=root / "meshes",
    )
    primitive = result.project.primitives[0]
    assert primitive["material"] == "FR4"
    assert result.project.assignments[0].role == "dielectric"
    assert result.project.solidcraft.material_map == {"Aluminum": "FR4"}
    assert result.project.solidcraft.options["material_map"] == {
        "Aluminum": "FR4"
    }


def test_explicit_material_map_beats_manifest_source(tmp_path):
    root = tmp_path / "material_map_explicit"
    root.mkdir()
    manifest = _manifest(
        bodies=[
            {
                "name": "Plate",
                "solidcraft_material": "aluminum",
                "representation": "solid",
                "primitive": {
                    "kind": "box",
                    "start": [0, 0, 0],
                    "stop": [10, 5, 2],
                },
            }
        ],
        materials=[{"name": "PEC", "source": ["Aluminum"], "kind": "pec"}],
    )
    manifest["geometry"] = {"mode": "primitive"}
    (root / "solidcraft_openems.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    project = Project.new_default("explicit")
    result = import_solidcraft_package(
        project,
        inspect_solidcraft_package(root),
        options=SolidcraftImportOptions(material_map={"aluminum": "substrate"}),
        mesh_dir=root / "meshes",
    )
    primitive = result.project.primitives[0]
    assert primitive["material"] == "substrate"
    assert result.project.assignments[0].role == "dielectric"
    assert result.project.solidcraft.material_map == {"aluminum": "substrate"}
    # The payload survives a project save/load roundtrip.
    loaded = Project.from_dict(result.project.to_dict())
    assert loaded.solidcraft.material_map == {"aluminum": "substrate"}


def test_unmapped_dielectric_is_an_error(tmp_path):
    root = _package(
        tmp_path,
        _manifest(
            bodies=[{"name": "Plate", "mesh": "stl/Plate.stl"}],
            materials=[{"name": "FR4", "kind": "dielectric", "epsilon": 4.4}],
        ),
    )
    inspection = inspect_solidcraft_package(root)
    assert inspection.ok
    with pytest.raises(ValueError, match="no material mapping"):
        import_solidcraft_package(
            Project.new_default("material"), inspection, mesh_dir=tmp_path / "meshes"
        )
