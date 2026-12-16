"""Tests for ports stored in Solidcraft metadata or PORT_* marker bodies."""

from __future__ import annotations

import pytest

from app.freecad_io.solidcraft_ports_meta import (
    PORTS_METADATA_KEY,
    is_port_marker_name,
    marker_port_name,
    merge_ports,
    metadata_has_ports,
    ports_from_marker_bodies,
    ports_from_metadata,
)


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

    def face(index, name, indices, normal, point):
        return {
            "index": index,
            "name": name,
            "surface": {"type": "plane", "point": point, "normal": normal},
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
                "closed": True,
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


def _faces(snapshot: dict) -> list[dict]:
    from app.freecad_io.solidcraft_faces import snapshot_faces

    return snapshot_faces(snapshot)


def test_metadata_ports_resolve_faces_and_overrides():
    snapshot = _box_snapshot()
    faces = _faces(snapshot)
    metadata = {
        PORTS_METADATA_KEY: {
            "format": "visualopenems-ports-v1",
            "ports": [
                {
                    "name": "p1",
                    "type": "lumped",
                    "faces": [{"body": "Plate", "name": "F1:+z"}],
                    "resistance": 73.0,
                    "excite": True,
                    "reverse": True,
                },
                {
                    "name": "p2",
                    "type": "lumped",
                    "faces": ["Plate|F1:+z", "Plate|F1:-z"],
                },
            ],
        }
    }
    ports, warnings = ports_from_metadata(metadata, faces)
    assert not warnings
    by_name = {port["name"]: port for port in ports}
    assert by_name["p1"]["source_face"] == "F1:+z"
    assert by_name["p1"]["resistance"] == 73.0
    assert by_name["p1"]["excite"] is True
    assert by_name["p1"]["reverse"] is True
    assert by_name["p2"]["source_face"] == "F1:+z|F1:-z"
    assert by_name["p2"]["direction"] == "z"
    assert metadata_has_ports(metadata)


def test_metadata_ports_explicit_start_stop_and_warnings():
    faces = _faces(_box_snapshot())
    metadata = {
        PORTS_METADATA_KEY: {
            "ports": [
                {
                    "name": "p1",
                    "type": "lumped",
                    "start": [0, 0, 0],
                    "stop": [0, 0, 3],
                },
                {
                    "name": "missing",
                    "type": "lumped",
                    "faces": ["Plate|F9:+z"],
                },
            ]
        }
    }
    ports, warnings = ports_from_metadata(metadata, faces)
    assert [port["name"] for port in ports] == ["p1"]
    assert ports[0]["direction"] == "z"
    assert any("F9:+z" in warning for warning in warnings)


def test_marker_names_and_solid_markers():
    assert is_port_marker_name("PORT_p1")
    assert is_port_marker_name("PORT_p1_lumped")
    assert is_port_marker_name("PORT_feed_msl")
    assert is_port_marker_name("PORT_p1_lumped_ex")
    assert marker_port_name("PORT_p1_rect") == ("p1", "rect_waveguide")
    assert marker_port_name("PORT_p1") == ("p1", "lumped")
    assert marker_port_name("PORT_p1_lumped_ex") == ("p1", "lumped")
    assert not is_port_marker_name("Plate")

    snapshot = _box_snapshot()
    snapshot["bodies"].append(
        {
            "name": "PORT_p1_lumped_ex",
            "closed": True,
            "positions": [
                [2, 2, 0],
                [2.2, 2, 0],
                [2.2, 2.2, 0],
                [2, 2.2, 0],
                [2, 2, 2],
                [2.2, 2, 2],
                [2.2, 2.2, 2],
                [2, 2.2, 2],
            ],
            "faces": [],
        }
    )
    snapshot["bodies"].append(
        {
            "name": "PORT_p2_rect_waveguide",
            "closed": True,
            "positions": [
                [0, 0, 0],
                [0, 5, 0],
                [0, 5, 2],
                [0, 0, 2],
                [0.2, 0, 0],
                [0.2, 5, 0],
                [0.2, 5, 2],
                [0.2, 0, 2],
            ],
            "faces": [],
        }
    )
    ports, excluded, warnings = ports_from_marker_bodies(
        snapshot, _faces(_box_snapshot())
    )
    assert not warnings
    by_name = {port["name"]: port for port in ports}
    assert by_name["p1"]["direction"] == "z"
    assert by_name["p1"]["excite"] is True
    assert by_name["p1"]["source_body"] == "PORT_p1_lumped_ex"
    assert by_name["p2"]["direction"] == "x"
    assert by_name["p2"]["wg_a"] == pytest.approx(5.0)
    assert by_name["p2"]["wg_b"] == pytest.approx(2.0)
    assert "port_p1_lumped_ex" in excluded
    assert "port_p2_rect_waveguide" in excluded


def test_surface_marker_uses_its_planar_face():
    snapshot = _box_snapshot()
    marker = {
        "name": "PORT_p3_rect",
        "closed": False,
        "positions": [
            [2, 2, 2],
            [4, 2, 2],
            [4, 3, 2],
            [2, 3, 2],
        ],
        "faces": [
            {
                "index": 0,
                "name": "PortFace",
                "surface": {
                    "type": "plane",
                    "point": [2, 2, 2],
                    "normal": [0, 0, 1],
                },
                "triangles": [[0, 1, 2], [0, 2, 3]],
            }
        ],
    }
    snapshot["bodies"].append(marker)
    ports, excluded, warnings = ports_from_marker_bodies(
        snapshot, _faces(snapshot)
    )
    assert not warnings
    port = next(item for item in ports if item["name"] == "p3")
    assert port["type"] == "rect_waveguide"
    assert port["direction"] == "z"
    assert port["wg_a"] == pytest.approx(2.0)
    assert port["wg_b"] == pytest.approx(1.0)
    assert "port_p3_rect" in excluded


def test_merge_ports_keeps_first_name():
    ports, warnings = merge_ports(
        [{"name": "p1", "type": "lumped"}],
        [{"name": "P1", "type": "msl"}, {"name": "p2", "type": "lumped"}],
    )
    assert [port["name"] for port in ports] == ["p1", "p2"]
    assert any("duplicate port" in warning for warning in warnings)
