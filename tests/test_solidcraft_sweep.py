"""Tests for the Solidcraft parameter-sweep bridge (no solver, no Qt)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from app.freecad_io import solidcraft_sweep
from app.freecad_io.solidcraft_sweep import (
    expand_parameter_grid,
    load_points_file,
    parse_parameter_values,
    plan_solidcraft_sweep,
    prepare_solidcraft_point,
    run_solidcraft_sweep,
)
from app.mcp.jobs import JobManager
from app.mcp.service import McpService
from app.mcp.session import SessionManager
from app.models.project import Project
from app.settings import AppSettings


def _box_snapshot(length: float) -> dict:
    vertices = [
        [0, 0, 0],
        [length, 0, 0],
        [length, 5, 0],
        [0, 5, 0],
        [0, 0, 2],
        [length, 0, 2],
        [length, 5, 2],
        [0, 5, 2],
    ]
    faces = [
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
    ]
    return {
        "schema": 1,
        "unit": "mm",
        "bodies": [
            {
                "name": "Plate",
                "material": "Aluminum",
                "closed": True,
                "positions": vertices,
                "faces": [{"triangles": faces}],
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
                    "size": [length, 5, 2],
                },
                "creates": ["Plate"],
                "bodies": ["Plate"],
            }
        ],
    }


def _manifest(design: Path) -> dict:
    return {
        "format": "solidcraft-openems-v1",
        "schema_version": 1,
        "source": {
            "design": str(design),
            "import_id": "sweep-1",
            "snapshot_schema": 1,
        },
        "units": {"geometry": "mm", "frequency": "Hz"},
        "materials": [{"name": "PEC", "source": ["Aluminum"], "kind": "pec"}],
        "geometry": {"mode": "snapshot", "snapshot": "model.json"},
        "bodies": [
            {
                "name": "Plate",
                "material": "PEC",
                "representation": "solid",
            }
        ],
        "ports": [
            {
                "name": "p1",
                "type": "lumped",
                "start": [5.0, 2.5, 0.0],
                "stop": [5.0, 2.5, 2.0],
                "direction": "z",
                "resistance": 50.0,
                "excite": True,
            }
        ],
        "frequency": {"start_hz": 1e9, "stop_hz": 3e9},
        "mesh": {"preset": "medium", "target_frequency": 2.4e9},
    }


def _package(tmp_path: Path, length: float = 10.0) -> Path:
    root = tmp_path / "package"
    root.mkdir()
    design = tmp_path / "part.sc"
    design.write_text("// dummy design\n", encoding="utf-8")
    (root / "model.json").write_text(
        json.dumps(_box_snapshot(length)), encoding="utf-8"
    )
    (root / "solidcraft_openems.json").write_text(
        json.dumps(_manifest(design)), encoding="utf-8"
    )
    return root


def _install_fake_export(monkeypatch, calls: list[dict[str, float]] | None = None):
    def fake_export(cli, design, out_path, values, *, tolerance=0.0005):
        if calls is not None:
            calls.append(dict(values))
        length = float(values.get("L", 10.0))
        target = Path(out_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(_box_snapshot(length)), encoding="utf-8")
        return target

    monkeypatch.setattr(solidcraft_sweep, "export_solidcraft_snapshot", fake_export)


class FakeRunner:
    calls = 0

    def __init__(self, settings, app_root=None):
        self.settings = settings

    def start(self, script_path, log_cb=None):
        FakeRunner.calls += 1
        work = Path(script_path).parent
        point = Project.load(work / "point_project.json")
        length = float(point.primitives[0]["stop"][0])
        freq = [2.0e9, 2.4e9, 2.8e9]
        sparams = {
            "freq": freq,
            "S11": {
                "real": [0.5, 10.0 ** (-(20.0 + length) / 20.0), 0.5],
                "imag": [0.0, 0.0, 0.0],
            },
            "S21": {
                "real": [0.1, 0.9 - length * 0.02, 0.1],
                "imag": [0.0, 0.0, 0.0],
            },
        }
        (work / "sparams").mkdir(parents=True, exist_ok=True)
        (work / "sparams" / "sparams.json").write_text(
            json.dumps(sparams), encoding="utf-8"
        )

    def wait(self, timeout=None):
        return 0

    def abort(self):
        pass

    def kill(self):
        pass


def test_parse_values_grid_and_points_file(tmp_path):
    assert parse_parameter_values("1,2,3") == [1.0, 2.0, 3.0]
    assert parse_parameter_values("1:3:1") == [1.0, 2.0, 3.0]
    assert parse_parameter_values("3:1:-1") == [3.0, 2.0, 1.0]
    grid = expand_parameter_grid({"L": [10, 12], "W": [5]})
    assert grid == [
        {"L": 10.0, "W": 5.0},
        {"L": 12.0, "W": 5.0},
    ]
    points = tmp_path / "points.csv"
    points.write_text("L,W\n10,5\n12,5\n", encoding="utf-8")
    loaded = load_points_file(points)
    assert loaded[0][0] == {"L": 10.0, "W": 5.0}
    assert loaded[1][0] == {"L": 12.0, "W": 5.0}

    json_points = tmp_path / "points.json"
    json_points.write_text(
        json.dumps([{"L": 10, "W": 5}, {"values": {"L": 12}, "label": "wide"}]),
        encoding="utf-8",
    )
    loaded = load_points_file(json_points)
    assert loaded[0][0] == {"L": 10.0, "W": 5.0}
    assert loaded[1][1] == "wide"


def test_plan_requires_snapshot_package(tmp_path):
    root = _package(tmp_path)
    manifest = json.loads((root / "solidcraft_openems.json").read_text())
    manifest["geometry"] = {"mode": "primitive"}
    (root / "solidcraft_openems.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="snapshot"):
        plan_solidcraft_sweep(root, tmp_path / "out", [{"L": 10}])


def test_prepare_point_exports_imports_and_scripts(tmp_path, monkeypatch):
    root = _package(tmp_path)
    calls: list[dict[str, float]] = []
    _install_fake_export(monkeypatch, calls)
    plan = plan_solidcraft_sweep(
        root,
        tmp_path / "out",
        [{"L": 10}, {"L": 12}],
    )
    base = Project.new_default("base")
    for point, expected in zip(plan.points, (10.0, 12.0)):
        script = prepare_solidcraft_point(plan, point, base_project=base)
        assert script.is_file()
        project = Project.load(point.project_path)
        assert float(project.primitives[0]["stop"][0]) == expected
        assert calls[point.index]["L"] == expected
    assert len(calls) == 2


def test_full_sweep_writes_results_and_resumes(tmp_path, monkeypatch):
    root = _package(tmp_path)
    calls: list[dict[str, float]] = []
    _install_fake_export(monkeypatch, calls)
    out = tmp_path / "out"
    base = Project.new_default("base")
    points = [({"L": 10}, "L=10"), ({"L": 12}, "L=12")]
    plan = plan_solidcraft_sweep(root, out, points)
    FakeRunner.calls = 0
    result = run_solidcraft_sweep(
        plan, base, AppSettings(), runner_factory=FakeRunner
    )
    assert result["status"] == "complete", result
    assert FakeRunner.calls == 2
    assert (out / "sweep.json").is_file()
    assert (out / "sweep.csv").is_file()
    assert (out / "sweep.png").is_file()
    assert (out / "sweep_summary.json").is_file()
    assert (out / "sweep_report.txt").is_file()
    csv_text = (out / "sweep.csv").read_text(encoding="utf-8")
    assert "S11_min_db" in csv_text
    assert "L=12" in csv_text

    export_calls = len(calls)
    resumed = plan_solidcraft_sweep(root, out, points, resume=True)
    assert resumed.resumed == [0, 1]
    before = FakeRunner.calls
    result = run_solidcraft_sweep(
        resumed, base, AppSettings(), runner_factory=FakeRunner
    )
    assert result["status"] == "complete"
    assert len(calls) == export_calls
    assert FakeRunner.calls == before


def test_failed_point_is_not_upgraded_by_partial_sparams(tmp_path, monkeypatch):
    root = _package(tmp_path)
    _install_fake_export(monkeypatch)
    plan = plan_solidcraft_sweep(root, tmp_path / "out", [{"L": 10}])

    class FailingRunner(FakeRunner):
        def wait(self, timeout=None):
            return 1

    result = run_solidcraft_sweep(
        plan, Project.new_default("base"), AppSettings(), runner_factory=FailingRunner
    )
    assert result["status"] == "failed"
    payload = json.loads((tmp_path / "out" / "sweep.json").read_text())
    assert payload["points"][0]["status"] == "failed"
    assert payload["points"][0]["error"] == "exit code 1"
    assert payload["points"][0]["sparams"]


def test_resume_refuses_different_values(tmp_path, monkeypatch):
    root = _package(tmp_path)
    _install_fake_export(monkeypatch)
    out = tmp_path / "out"
    plan = plan_solidcraft_sweep(root, out, [{"L": 10}])
    run_solidcraft_sweep(
        plan, Project.new_default("base"), AppSettings(), runner_factory=FakeRunner
    )
    with pytest.raises(ValueError, match="different parameter values"):
        plan_solidcraft_sweep(root, out, [{"L": 12}], resume=True)


def test_mcp_solidcraft_sweep_plan_and_job(tmp_path, monkeypatch):
    root = _package(tmp_path)
    _install_fake_export(monkeypatch)
    project_path = tmp_path / "sweep.fcsim.json"
    Project.new_default("sweep").save(project_path)
    monkeypatch.setattr(
        AppSettings,
        "load",
        classmethod(
            lambda cls, path=None: AppSettings(simulation_python=sys.executable)
        ),
    )
    service = McpService(SessionManager([tmp_path]))
    state_dir = tmp_path / "job-state"
    service.jobs = JobManager(
        runner_factory=FakeRunner, state_dir=state_dir
    )
    service.manager.active_path = project_path

    planned = service.solidcraft_sweep(
        confirm=False,
        package=str(root),
        path=str(project_path),
        parameters={"L": [10.0, 12.0]},
    )
    assert planned["ok"], planned
    assert planned["data"]["requires_confirmation"] is True
    assert planned["data"]["point_count"] == 2

    started = service.solidcraft_sweep(
        confirm=True,
        package=str(root),
        path=str(project_path),
        parameters={"L": [10.0, 12.0]},
    )
    assert started["ok"], started
    job = service.jobs.get(started["data"]["job_id"])
    assert job.done_event.wait(60.0)
    assert job.state == "done", job.error
    assert job.run_dir is not None
    for name in ("sweep.json", "sweep.csv", "sweep_summary.json"):
        assert (job.run_dir / name).is_file()

    summary = service.results_summary(job_id=job.job_id)
    assert summary["ok"], summary
    points = summary["data"]["sweep"]["points"]
    assert len(points) == 2
    assert all(point["status"] == "complete" for point in points)
    assert points[0]["metrics"]
    assert "sweep.csv" in summary["data"]["artifacts"]
    assert "sweep.png" in summary["data"]["artifacts"]

    restarted = JobManager(state_dir=state_dir)
    persisted = restarted.get(job.job_id)
    assert persisted.state == "done"
    assert len(persisted.status_dict()["points"]) == 2
