"""AI project creation from a prompt/datasheet: prompt, patch and dialog."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.ai.generation import (  # noqa: E402
    parse_patch_suggestion,
    project_creation_prompt,
)
from app.ai.preflight import preflight  # noqa: E402
from app.ai.project_patch import apply_project_patch  # noqa: E402
from app.models.project import PortDef, Project  # noqa: E402


def _patch_payload() -> dict:
    return {
        "title": "Prompt-created patch antenna",
        "summary": "2.45 GHz probe-fed patch on the default substrate.",
        "risk": "medium",
        "assumptions": ["FR4-like default substrate", "50 ohm feed"],
        "operations": [
            {
                "op": "add_primitive",
                "fields": {
                    "kind": "box",
                    "name": "ground",
                    "material": "copper",
                    "start": [-20.0, -15.0, -1.6],
                    "stop": [20.0, 15.0, 0.0],
                },
            },
            {
                "op": "add_primitive",
                "fields": {
                    "kind": "box",
                    "name": "patch",
                    "material": "copper",
                    "start": [-8.0, -6.0, 1.524],
                    "stop": [8.0, 6.0, 1.559],
                },
            },
            {
                "op": "add_port",
                "fields": {
                    "name": "feed",
                    "type": "lumped",
                    "start": [0.0, -15.0, -1.6],
                    "stop": [0.0, -13.0, -1.6],
                    "direction": "y",
                    "excite_port": True,
                    "resistance": 50.0,
                },
            },
            {
                "op": "set_mesh",
                "fields": {
                    "start_frequency": 2.4e9,
                    "stop_frequency": 2.5e9,
                    "target_frequency": 2.45e9,
                },
            },
            {
                "op": "set_boundary",
                "fields": {
                    "xmin": "PML",
                    "xmax": "PML",
                    "ymin": "PML",
                    "ymax": "PML",
                    "zmin": "PEC",
                    "zmax": "PML",
                },
            },
        ],
    }


def test_creation_prompt_contains_description_and_schema():
    blank = Project.new_default("blank")
    prompt = project_creation_prompt(
        blank,
        "WR62 waveguide at 10 GHz",
        source_text="a = 15.7988 mm",
        attached_name="wr62.pdf",
    )
    assert "WR62 waveguide at 10 GHz" in prompt
    assert "a = 15.7988 mm" in prompt
    assert "wr62.pdf" in prompt
    assert '"op":"add_primitive"' in prompt
    assert "add_port" in prompt
    assert "set_mesh" in prompt


def test_ai_patch_builds_a_preflighted_project():
    blank = Project.new_default("blank")
    patch, errors = parse_patch_suggestion(_patch_payload())
    assert patch is not None, errors
    result, primitives, apply_errors = apply_project_patch(blank, [], patch)
    assert not apply_errors, apply_errors
    report = preflight(result, primitives)
    assert report.ok, report.text()
    assert result.name
    assert len(primitives) == 2
    assert len(result.ports) == 1
    assert result.ports[0].excite_port


def test_create_set_accepts_field_alias_and_mesh_frequency():
    blank = Project.new_default("blank")
    patch, errors = parse_patch_suggestion(
        {
            "title": "144 MHz dipole",
            "operations": [
                {"op": "set", "field": "name", "value": "144 MHz dipole"},
                {
                    "op": "set",
                    "field": "mesh.start_frequency",
                    "value": 144000000.0,
                },
                {
                    "op": "set",
                    "field": "mesh.stop_frequency",
                    "value": 150000000.0,
                },
            ],
        }
    )
    assert patch is not None, errors
    result, _primitives, apply_errors = apply_project_patch(
        blank, [], patch, allow_full_set=True
    )
    assert not apply_errors, apply_errors
    assert result.name == "144 MHz dipole"
    assert result.mesh.start_frequency == 144000000.0
    assert result.mesh.stop_frequency == 150000000.0


def test_create_mesh_accepts_common_field_aliases():
    blank = Project.new_default("blank")
    patch, errors = parse_patch_suggestion(
        {
            "title": "Alias mesh",
            "operations": [
                {
                    "op": "set_mesh",
                    "fields": {
                        "max_cell": 5.0,
                        "min_cell": 0.2,
                        "refined_cell": 0.1,
                        "cells_per_lambda": 15.0,
                    },
                },
                {
                    "op": "set_nf2ff",
                    "fields": {"enabled": True, "theta": 91, "phi": 181},
                }
            ],
        }
    )
    assert patch is not None, errors
    result, _primitives, apply_errors = apply_project_patch(
        blank, [], patch, allow_full_set=True
    )
    assert not apply_errors, apply_errors
    assert result.mesh.max_cellsize == 5.0
    assert result.mesh.min_cellsize == 0.2
    assert result.mesh.refined_cellsize == 0.1
    assert result.mesh.cells_per_wavelength == 15.0
    assert result.nf2ff.enabled
    assert result.nf2ff.theta_steps == 91
    assert result.nf2ff.phi_steps == 181


def test_set_without_path_names_the_missing_key():
    blank = Project.new_default("blank")
    patch, errors = parse_patch_suggestion(
        {"operations": [{"op": "set", "value": 123}]}
    )
    assert patch is not None, errors
    _result, _primitives, apply_errors = apply_project_patch(
        blank, [], patch, allow_full_set=True
    )
    assert apply_errors
    assert "needs a non-empty 'path'" in apply_errors[0], apply_errors


def test_preflight_requires_waveguide_dimensions():
    project = Project.new_default("waveguide")
    project.ports = [
        PortDef(
            name="wg",
            type="rect_waveguide",
            start=[0.0, 0.0, 10.0],
            stop=[2.0, 15.7988, 7.8994],
            direction="x",
            excite_port=True,
        )
    ]
    report = preflight(project, [])
    assert not report.ok
    assert any("wg_a" in issue.message for issue in report.errors), report.text()


def test_opencode_workspace_defines_no_tools_agent(tmp_path):
    import json

    from app.ai.backend import NO_TOOLS_AGENT, OpenCodeBackend

    backend = OpenCodeBackend()
    assert backend._prepare_no_tools_workspace(tmp_path)
    assert (tmp_path / ".git" / "HEAD").is_file()
    config = json.loads((tmp_path / "opencode.json").read_text(encoding="utf-8"))
    assert config["default_agent"] == NO_TOOLS_AGENT
    agent = config["agents"][NO_TOOLS_AGENT]
    assert {"action": "*", "resource": "*", "effect": "deny"} in agent[
        "permissions"
    ]
    assert config["snapshots"] is False


def test_opencode_backend_passes_attached_file(monkeypatch, tmp_path):
    import subprocess

    from app.ai.backend import OpenCodeBackend

    source = tmp_path / "datasheet.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    captured: dict = {}

    class FakeProc:
        stdout = iter(
            ['{"type":"text","part":{"type":"text","text":"ok"}}\n']
        )
        stderr = None

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

        def terminate(self):
            pass

    def fake_popen(args, **kwargs):
        captured["args"] = list(args)
        return FakeProc()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr(
        OpenCodeBackend, "resolved_command", lambda self: "opencode.exe"
    )
    reply = OpenCodeBackend().run(
        "prompt", files=[source], cwd=tmp_path, agent="visualopenems"
    )
    assert reply.text == "ok"
    args = captured["args"]
    assert "--file" in args
    assert str(source) in args
    assert "--agent" in args
    assert "visualopenems" in args
