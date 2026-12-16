"""End-to-end stdio smoke test for the Phase-0 MCP server."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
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

TOOLS = {
    "voems_template_list",
    "voems_project_create",
    "voems_project_open",
    "voems_project_get",
    "voems_project_patch",
    "voems_geometry_import",
    "voems_mesh_validate",
    "voems_mesh_refine",
    "voems_simulation_run",
    "voems_sweep_run",
    "voems_solidcraft_sweep",
    "voems_job_status",
    "voems_job_cancel",
    "voems_bridge_status",
    "voems_knowledge_search",
    "voems_results_summary",
    "voems_results_export",
    "voems_diagnose_run",
}


def _payload(result) -> dict:
    if result.structuredContent is not None:
        return result.structuredContent
    if result.content and result.content[0].type == "text":
        return json.loads(result.content[0].text)
    return {}


def test_mcp_gate_fails_closed(monkeypatch) -> None:
    from app.mcp import __main__ as cli
    from app.settings import AppSettings

    class _Settings:
        mcp_enabled = False

    monkeypatch.setattr(
        AppSettings, "load", classmethod(lambda cls, path=None: _Settings())
    )
    assert cli.mcp_enabled_in_settings() is False
    _Settings.mcp_enabled = True
    assert cli.mcp_enabled_in_settings() is True

    def _broken(cls, path=None):
        raise OSError("settings unavailable")

    monkeypatch.setattr(AppSettings, "load", classmethod(_broken))
    assert cli.mcp_enabled_in_settings() is False


def test_stdio_roundtrip(tmp_path: Path) -> None:
    async def run() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "app.mcp",
                "--allow-root",
                str(tmp_path),
                "--job-dir",
                str(tmp_path / "jobs"),
                "--force",
            ],
            cwd=str(REPO),
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await asyncio.wait_for(session.initialize(), 20)
                listed = await asyncio.wait_for(session.list_tools(), 20)
                assert TOOLS <= {item.name for item in listed.tools}

                bridge = await asyncio.wait_for(
                    session.call_tool("voems_bridge_status", {}), 30
                )
                bridge_data = _payload(bridge)
                assert bridge_data["ok"], bridge_data
                assert "connected" in bridge_data["data"]

                created = await asyncio.wait_for(
                    session.call_tool(
                        "voems_project_create",
                        {"project_dir": str(tmp_path / "proj"), "template": "blank"},
                    ),
                    30,
                )
                created_data = _payload(created)
                assert created_data["ok"], created_data
                revision = created_data["revision"]
                project_path = created_data["data"]["project_path"]

                got = await asyncio.wait_for(
                    session.call_tool(
                        "voems_project_get", {"sections": ["meta", "mesh"]}
                    ),
                    30,
                )
                got_data = _payload(got)
                assert got_data["ok"], got_data
                assert got_data["revision"] == revision

                patched = await asyncio.wait_for(
                    session.call_tool(
                        "voems_project_patch",
                        {
                            "operations": [
                                {
                                    "op": "add_material",
                                    "fields": {
                                        "name": "from_mcp",
                                        "kind": "dielectric",
                                        "epsilon": 2.2,
                                    },
                                }
                            ],
                            "base_revision": revision,
                            "dry_run": True,
                        },
                    ),
                    30,
                )
                patched_data = _payload(patched)
                assert patched_data["ok"], patched_data
                assert patched_data["data"]["applied"] is False
                assert patched_data["data"]["diff"]

                mesh = await asyncio.wait_for(
                    session.call_tool("voems_mesh_validate", {"level": "structural"}),
                    30,
                )
                mesh_data = _payload(mesh)
                assert mesh_data["ok"], mesh_data
                assert "preflight" in mesh_data["data"]

                opened = await asyncio.wait_for(
                    session.call_tool(
                        "voems_project_open", {"path": project_path, "set_active": True}
                    ),
                    30,
                )
                opened_data = _payload(opened)
                assert opened_data["ok"], opened_data

                stl = tmp_path / "tetra.stl"
                stl.write_text(STL, encoding="utf-8")
                imported = await asyncio.wait_for(
                    session.call_tool(
                        "voems_geometry_import",
                        {
                            "source_path": str(stl),
                            "path": project_path,
                            "dry_run": True,
                        },
                    ),
                    30,
                )
                imported_data = _payload(imported)
                assert imported_data["ok"], imported_data
                assert len(imported_data["data"]["imported_objects"]) == 1

                refined = await asyncio.wait_for(
                    session.call_tool(
                        "voems_mesh_refine",
                        {
                            "path": project_path,
                            "mode": "manual",
                            "lines": {"x": [1.0]},
                            "dry_run": True,
                        },
                    ),
                    30,
                )
                refined_data = _payload(refined)
                assert refined_data["ok"], refined_data
                assert refined_data["data"]["added"] == 1

                no_results = await asyncio.wait_for(
                    session.call_tool("voems_results_summary", {}),
                    30,
                )
                no_results_data = _payload(no_results)
                assert no_results_data["ok"] is False
                assert no_results_data["error"]["code"] == "E_NO_RESULTS"

                export = await asyncio.wait_for(
                    session.call_tool("voems_results_export", {"format": "csv"}),
                    30,
                )
                export_data = _payload(export)
                assert export_data["ok"] is False
                assert export_data["error"]["code"] == "E_NO_RESULTS"

                unconfirmed_sweep = await asyncio.wait_for(
                    session.call_tool(
                        "voems_sweep_run",
                        {"confirm": False, "target": "L", "values": [1.0]},
                    ),
                    30,
                )
                sweep_data = _payload(unconfirmed_sweep)
                assert sweep_data["ok"] is False
                assert sweep_data["error"]["code"] == "E_CONFIRMATION_REQUIRED"

                diagnosis = await asyncio.wait_for(
                    session.call_tool("voems_diagnose_run", {}),
                    30,
                )
                diagnosis_data = _payload(diagnosis)
                assert diagnosis_data["ok"], diagnosis_data
                assert diagnosis_data["data"]["verdict"] == "unknown"

                missing_job = await asyncio.wait_for(
                    session.call_tool("voems_job_status", {"job_id": "job-missing"}),
                    30,
                )
                missing_job_data = _payload(missing_job)
                assert missing_job_data["ok"] is False
                assert missing_job_data["error"]["code"] == "E_JOB_NOT_FOUND"

    asyncio.run(run())
