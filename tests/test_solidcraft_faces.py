"""Tests for Solidcraft face inventory and face-based ports (no Qt)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from app.freecad_io.solidcraft_faces import (
    build_face_pair_port,
    build_face_port,
    default_port_name,
    recommended_port_types,
    snapshot_faces,
)
from app.freecad_io.solidcraft_import import (
    SolidcraftImportOptions,
    import_solidcraft_package,
    inspect_solidcraft_package,
)
from app.models.project import Project


def _box_snapshot() -> dict:
    positions = [
        [0, 0, 0],
        [10, 0, 0],
        [10, 5, 0],
        [0, 5, 0],
        [0, 0, 2],
        [10, 0, 2],
        [10, 5, 2],
        [0, 5, 2],
    ]

    def face(index: int, name: str, indices: list[int], normal: list[float], point):
        return {
            "index": index,
            "name": name,
            "surface": {
                "type": "plane",
                "point": point,
                "normal": normal,
            },
            "triangles": [
                [indices[0], indices[1], indices[2]],
                [indices[0], indices[2], indices[3]],
            ],
        }

    return {
        "schema": 1,
        "bodies": [
            {
                "name": "Plate",
                "positions": positions,
                "faces": [
                    face(0, "F1:+z", [4, 5, 6, 7], [0, 0, 1], [0, 0, 2]),
                    face(1, "F1:-z", [0, 3, 2, 1], [0, 0, -1], [0, 0, 0]),
                    face(2, "F1:+y", [3, 7, 6, 2], [0, 1, 0], [0, 5, 0]),
                    face(3, "F1:-y", [0, 1, 5, 4], [0, -1, 0], [0, 0, 0]),
                    face(4, "F1:+x", [1, 2, 6, 5], [1, 0, 0], [10, 0, 0]),
                    face(5, "F1:-x", [0, 4, 7, 3], [-1, 0, 0], [0, 0, 0]),
                ],
            }
        ],
    }


def test_snapshot_faces_are_named_with_area_and_normal():
    faces = snapshot_faces(_box_snapshot())
    assert len(faces) == 6
    by_name = {face["name"]: face for face in faces}
    assert set(by_name) == {"F1:+z", "F1:-z", "F1:+y", "F1:-y", "F1:+x", "F1:-x"}
    top = by_name["F1:+z"]
    assert top["body"] == "Plate"
    assert top["surface_type"] == "plane"
    assert top["area"] == pytest.approx(50.0)
    assert top["center"] == pytest.approx([5.0, 2.5, 2.0])
    assert top["normal"] == pytest.approx([0.0, 0.0, 1.0])
    assert top["extent_u"] == pytest.approx(5.0)
    assert top["extent_v"] == pytest.approx(10.0)
    assert not top["circular"]
    assert "lumped" in recommended_port_types(top)
    assert "rect_waveguide" in recommended_port_types(top)
    assert "msl" not in recommended_port_types(top)
    assert "msl" in recommended_port_types(by_name["F1:+y"])


def test_single_face_ports_are_derived():
    faces = {face["name"]: face for face in snapshot_faces(_box_snapshot())}
    lumped = build_face_port(faces["F1:+z"], "lumped", "P_top")
    assert lumped["direction"] in {"x", "y"}
    axis = {"x": 0, "y": 1}[lumped["direction"]]
    assert abs(lumped["stop"][axis] - lumped["start"][axis]) > 0
    assert lumped["source_face"] == "F1:+z"
    assert lumped["source_body"] == "Plate"

    msl = build_face_port(faces["F1:+y"], "msl", "P_msl")
    assert msl["prop_direction"] == "y"
    assert msl["exc_direction"] == "z"
    assert abs(msl["stop"][2] - msl["start"][2]) > 0
    assert abs(msl["stop"][1] - msl["start"][1]) == pytest.approx(0.0)

    wg = build_face_port(faces["F1:-x"], "rect_waveguide", "P_wg")
    assert wg["direction"] == "x"
    assert wg["wg_a"] == pytest.approx(5.0)
    assert wg["wg_b"] == pytest.approx(2.0)
    assert wg["start"] == pytest.approx([0.0, 0.0, 0.0])
    assert wg["stop"] == pytest.approx([0.0, 5.0, 2.0])

    with pytest.raises(ValueError, match="propagation"):
        build_face_port(faces["F1:+z"], "msl", "P_bad")


def test_face_pair_port_connects_two_centroids():
    faces = {face["name"]: face for face in snapshot_faces(_box_snapshot())}
    port = build_face_pair_port(faces["F1:+z"], faces["F1:-z"], "P_gap")
    assert port["type"] == "lumped"
    assert port["direction"] == "z"
    assert port["start"] == pytest.approx([5.0, 2.5, 2.0])
    assert port["stop"] == pytest.approx([5.0, 2.5, 0.0])
    assert port["source_face"] == "F1:+z|F1:-z"
    assert port["source_body"] == "Plate|Plate"


def test_circular_face_recommends_circular_waveguide():
    count = 48
    positions = [
        [2.0 * math.cos(2 * math.pi * i / count), 2.0 * math.sin(2 * math.pi * i / count), 0.0]
        for i in range(count)
    ]
    triangles = [[0, i, i + 1] for i in range(1, count - 1)]
    snapshot = {
        "schema": 1,
        "bodies": [
            {
                "name": "Disc",
                "positions": positions,
                "faces": [
                    {
                        "index": 0,
                        "name": "F1:top",
                        "surface": {
                            "type": "plane",
                            "point": [0, 0, 0],
                            "normal": [0, 0, 1],
                        },
                        "triangles": triangles,
                    }
                ],
            }
        ],
    }
    faces = snapshot_faces(snapshot)
    assert len(faces) == 1
    face = faces[0]
    assert face["circular"] is True
    assert "circ_waveguide" in recommended_port_types(face)
    port = build_face_port(face, "circ_waveguide", "P_circ")
    assert port["direction"] == "z"
    assert port["wg_radius"] == pytest.approx(2.0, rel=0.02)
    assert port["wg_mode"] == "TE11"


def test_default_port_name_is_safe():
    name = default_port_name({"body": "Body 1", "name": "F1:+z"})
    assert name.startswith("P_")
    assert ":" not in name
    assert " " not in name


def test_extra_face_port_is_imported_and_remembered(tmp_path):
    snapshot = _box_snapshot()
    snapshot["unit"] = "mm"
    body = snapshot["bodies"][0]
    body["material"] = "Aluminum"
    body["closed"] = True
    (tmp_path / "model.json").write_text(
        json.dumps(snapshot), encoding="utf-8"
    )
    manifest = {
        "format": "solidcraft-openems-v1",
        "schema_version": 1,
        "source": {"design": "part.sc", "import_id": "faces-1"},
        "units": {"geometry": "mm", "frequency": "Hz"},
        "materials": [{"name": "PEC", "source": ["Aluminum"], "kind": "pec"}],
        "geometry": {"mode": "snapshot", "snapshot": "model.json"},
        "bodies": [
            {"name": "Plate", "material": "PEC", "representation": "solid"}
        ],
        "ports": [],
        "frequency": {"start_hz": 1e9, "stop_hz": 3e9},
        "mesh": {"preset": "medium"},
    }
    (tmp_path / "solidcraft_openems.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    inspection = inspect_solidcraft_package(tmp_path)
    assert inspection.ok, inspection.errors
    assert inspection.faces
    port = build_face_port(
        inspection.faces[0], "lumped", "P_face", excite=True
    )
    result = import_solidcraft_package(
        Project.new_default("face"),
        inspection,
        options=SolidcraftImportOptions(
            import_mode="replace_all", extra_ports=[port]
        ),
        mesh_dir=tmp_path / "meshes",
    )
    assert [item.name for item in result.project.ports] == ["P_face"]
    imported = result.project.ports[0]
    assert imported.options["solidcraft"]["source_face"] == "F1:+z"
    assert imported.options["solidcraft"]["source_body"] == "Plate"
    remembered = result.project.solidcraft.import_options()
    assert remembered.extra_ports[0]["source_face"] == "F1:+z"
    again = import_solidcraft_package(
        Project.new_default("again"),
        inspection,
        options=remembered,
        mesh_dir=tmp_path / "meshes-again",
    )
    assert [item.name for item in again.project.ports] == ["P_face"]
