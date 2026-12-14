"""Unit tests for the Phase-0 VisualopenEMS MCP tool service."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.mcp.service import McpService
from app.mcp.session import SessionManager


@pytest.fixture()
def service(tmp_path: Path) -> McpService:
    return McpService(SessionManager([tmp_path]))


def _create(service: McpService, tmp_path: Path, **kwargs) -> dict:
    result = service.project_create(project_dir=str(tmp_path / "proj"), **kwargs)
    assert result["ok"], result
    return result


def test_template_list(service: McpService) -> None:
    result = service.template_list()
    assert result["ok"]
    ids = {item["id"] for item in result["data"]["templates"]}
    assert {"patch", "yagi", "pcb_filter", "wr62"} <= ids
    patch = next(item for item in result["data"]["templates"] if item["id"] == "patch")
    names = {param["name"] for param in patch["parameters"]}
    assert {"f0", "eps_r", "thickness"} <= names


def test_create_and_get_blank(service: McpService, tmp_path: Path) -> None:
    created = _create(service, tmp_path)
    assert created["data"]["template"] == "blank"
    assert created["data"]["project_path"].endswith("proj.fcsim.json")
    revision = created["revision"]

    got = service.project_get(sections=["meta", "mesh", "materials"])
    assert got["ok"]
    assert got["revision"] == revision
    assert got["data"]["meta"]["name"] == "proj"
    assert got["data"]["meta"]["counts"]["materials"] >= 1
    assert "mesh" in got["data"]


def test_create_rejects_existing_project(service: McpService, tmp_path: Path) -> None:
    _create(service, tmp_path)
    second = service.project_create(project_dir=str(tmp_path / "proj"))
    assert not second["ok"]
    assert second["error"]["code"] == "E_PROJECT_EXISTS"


def test_create_applies_overrides(service: McpService, tmp_path: Path) -> None:
    result = service.project_create(
        project_dir=str(tmp_path / "with_overrides"),
        overrides=[{"op": "set", "path": "notes", "value": "created over MCP"}],
    )
    assert result["ok"], result
    got = service.project_get(sections=["notes"])
    assert got["ok"]
    assert got["data"]["notes"] == "created over MCP"


def test_create_rejects_unknown_template(service: McpService, tmp_path: Path) -> None:
    result = service.project_create(
        project_dir=str(tmp_path / "bad"), template="does_not_exist"
    )
    assert not result["ok"]
    assert result["error"]["code"] == "E_TEMPLATE"


def test_patch_dry_run_does_not_touch_the_file(
    service: McpService, tmp_path: Path
) -> None:
    created = _create(service, tmp_path)
    project_file = Path(created["data"]["project_path"])
    before = project_file.read_bytes()

    result = service.project_patch(
        operations=[
            {
                "op": "add_material",
                "fields": {"name": "testmat", "kind": "dielectric", "epsilon": 2.2},
            }
        ],
        base_revision=created["revision"],
        dry_run=True,
    )
    assert result["ok"]
    assert result["data"]["applied"] is False
    assert result["data"]["dry_run"] is True
    assert result["data"]["diff"]
    assert project_file.read_bytes() == before

    # The preview is accurate: applying it now changes the revision.
    applied = service.project_patch(
        operations=[
            {
                "op": "add_material",
                "fields": {"name": "testmat", "kind": "dielectric", "epsilon": 2.2},
            }
        ],
        base_revision=created["revision"],
        dry_run=False,
    )
    assert applied["ok"]
    assert applied["data"]["applied"] is True
    assert applied["revision"] == result["data"]["revision_after"]
    assert applied["revision"] != created["revision"]
    data = json.loads(project_file.read_text(encoding="utf-8"))
    assert any(item["name"] == "testmat" for item in data["materials"])


def test_patch_conflict_is_detected(service: McpService, tmp_path: Path) -> None:
    created = _create(service, tmp_path)
    first = service.project_patch(
        operations=[
            {
                "op": "add_material",
                "fields": {"name": "first", "kind": "dielectric", "epsilon": 2.0},
            }
        ],
        dry_run=False,
    )
    assert first["ok"]
    stale = service.project_patch(
        operations=[
            {
                "op": "add_material",
                "fields": {"name": "second", "kind": "dielectric", "epsilon": 2.0},
            }
        ],
        base_revision=created["revision"],
        dry_run=True,
    )
    assert not stale["ok"]
    assert stale["error"]["code"] == "E_CONFLICT"
    assert stale["error"]["details"]["current_revision"] == first["revision"]


def test_patch_rejects_invalid_operation(service: McpService, tmp_path: Path) -> None:
    _create(service, tmp_path)
    result = service.project_patch(
        operations=[{"op": "set", "path": "no.such.field", "value": 1}],
        dry_run=True,
    )
    assert not result["ok"]
    assert result["error"]["code"] == "E_VALIDATION"


def test_save_false_is_unsupported(service: McpService, tmp_path: Path) -> None:
    _create(service, tmp_path)
    result = service.project_patch(
        operations=[
            {
                "op": "add_material",
                "fields": {"name": "x", "kind": "dielectric", "epsilon": 2.0},
            }
        ],
        dry_run=False,
        save=False,
    )
    assert not result["ok"]
    assert result["error"]["code"] == "E_UNSUPPORTED"


def test_revision_is_stable_without_project_id(
    service: McpService, tmp_path: Path
) -> None:
    from app.mcp.serialization import revision_for_path

    created = _create(service, tmp_path)
    project_file = Path(created["data"]["project_path"])
    data = json.loads(project_file.read_text(encoding="utf-8"))
    data.pop("project_id", None)
    project_file.write_text(json.dumps(data, indent=2), encoding="utf-8")

    # Legacy files get a fresh random project_id on every load; the content
    # revision must still be stable.
    first = revision_for_path(project_file)
    second = revision_for_path(project_file)
    assert first == second


def test_path_sandbox_rejects_outside_path(
    service: McpService, tmp_path: Path
) -> None:
    outside = tmp_path.parent / "outside.fcsim.json"
    result = service.project_get(path=str(outside))
    assert not result["ok"]
    assert result["error"]["code"] == "E_PATH_OUTSIDE_ROOT"


def test_unknown_section_is_rejected(service: McpService, tmp_path: Path) -> None:
    _create(service, tmp_path)
    result = service.project_get(sections=["does_not_exist"])
    assert not result["ok"]
    assert result["error"]["code"] == "E_SCHEMA"


def test_structural_mesh_validate(service: McpService, tmp_path: Path) -> None:
    _create(service, tmp_path)
    result = service.mesh_validate(level="structural")
    assert result["ok"]
    assert "preflight" in result["data"]
    assert "mesh" in result["data"]
    assert result["data"]["suggestions"] == []


def test_template_patch_project(service: McpService, tmp_path: Path) -> None:
    pytest.importorskip("openEMS")
    pytest.importorskip("CSXCAD")
    result = service.project_create(
        project_dir=str(tmp_path / "patch"),
        template="patch",
        parameters={"f0": 2.45, "eps_r": 4.4, "thickness": 1.6},
    )
    assert result["ok"], result
    assert result["data"]["template"] == "patch"
    got = service.project_get(sections=["meta", "ports", "primitives"])
    assert got["ok"]
    assert got["data"]["meta"]["counts"]["ports"] >= 1
    assert got["data"]["meta"]["counts"]["primitives"] >= 1


def test_build_mesh_validate(service: McpService, tmp_path: Path) -> None:
    pytest.importorskip("openEMS")
    pytest.importorskip("CSXCAD")
    created = service.project_create(
        project_dir=str(tmp_path / "patch"),
        template="patch",
        parameters={"f0": 2.45},
    )
    assert created["ok"], created
    result = service.mesh_validate(level="build")
    if not result["ok"] and result["error"]["code"] == "E_ENGINE":
        pytest.skip(result["error"]["message"])
    assert result["ok"], result
    assert result["data"]["mesh"]["cells_total"] > 0
    assert result["data"]["report_lines"]
