"""Sweep job and export tests for the MCP server."""

from __future__ import annotations

import json
from pathlib import Path

from app.mcp.jobs import JobManager
from app.mcp.runs import project_work_dir
from app.mcp.service import McpService
from app.mcp.session import SessionManager
from app.models.project import Project
from app.models.sweep import SweepSpec
from app.settings import AppSettings
from app.simulation.sweep import SweepPoint, SweepStep

SPARAMS = {
    "freq": [2.4e9, 2.45e9, 2.5e9],
    "S11": {"real": [0.1, 0.05, 0.1], "imag": [0.0, 0.0, 0.0]},
}


class FakeRunner:
    def __init__(self, settings, app_root=None):
        self.settings = settings
        self.app_root = app_root

    def start(self, script_path, log_cb=None):
        work = Path(script_path).parent
        (work / "sparams").mkdir(parents=True, exist_ok=True)
        (work / "sparams" / "sparams.json").write_text(
            json.dumps(SPARAMS), encoding="utf-8"
        )

    def wait(self, timeout=None):
        return 0

    def abort(self):
        pass

    def kill(self):
        pass


def test_sweep_run_plans_and_starts_a_job(tmp_path: Path) -> None:
    service = McpService(SessionManager([tmp_path]))
    created = service.project_create(
        project_dir=str(tmp_path / "patch"),
        template="patch",
        parameters={"f0": 2.45},
    )
    assert created["ok"], created
    patched = service.project_patch(
        operations=[{"op": "set_variable", "name": "L", "value": 1.0}],
        dry_run=False,
    )
    assert patched["ok"], patched
    service.jobs = JobManager(runner_factory=FakeRunner)

    started = service.sweep_run(
        confirm=True,
        target="L",
        values=[1.0, 2.0],
        full_smatrix=False,
        collect_nf2ff=False,
    )
    assert started["ok"], started
    job = service.jobs.get(started["data"]["job_id"])
    assert job.done_event.wait(10.0)
    assert job.state == "done", job.error

    summary = service.results_summary(job_id=job.job_id)
    assert summary["ok"], summary
    assert len(summary["data"]["sweep"]["points"]) == 2
    assert all(
        point["status"] == "complete"
        for point in summary["data"]["sweep"]["points"]
    )


def test_sweep_job_commits_summarises_and_exports(tmp_path: Path) -> None:
    project_path = tmp_path / "sweep.fcsim.json"
    project = Project.new_default("sweep")
    project.save(project_path)
    work_dir = project_work_dir(project_path)
    staging = work_dir / "staging" / "run-sweep"
    point_dir = staging / "sweep" / "point-000"
    point_dir.mkdir(parents=True)
    project.save(point_dir / "point_project.json")
    script = point_dir / "project_run.py"
    script.write_text("# fake\n", encoding="utf-8")

    point = SweepPoint(
        index=0,
        values={"L": 1.0},
        label="L=1",
        work_dir=point_dir,
        project_path=point_dir / "point_project.json",
    )
    step = SweepStep(
        label="L=1",
        script_path=script,
        work_dir=point_dir,
        point_index=0,
    )
    spec = SweepSpec(
        enabled=True,
        target="L",
        values=[1.0],
        full_smatrix=False,
    )
    manager = JobManager(
        runner_factory=FakeRunner, state_dir=tmp_path / "job-state"
    )
    job = manager.start_sweep(
        project_path=project_path,
        project=project,
        work_dir=work_dir,
        staging=staging,
        settings=AppSettings(),
        spec=spec,
        points=[point],
        steps=[step],
        label="sweep",
        commit=True,
        project_revision="sha256:test",
    )
    assert job.done_event.wait(10.0)
    assert job.state == "done", job.error
    assert job.run_dir is not None
    assert (job.run_dir / "sweep.json").is_file()
    assert (job.run_dir / "sweep_report.txt").is_file()

    reloaded = Project.load(project_path)
    assert reloaded.results is not None
    assert Path(reloaded.results["sweep"]).is_file()

    service = McpService(SessionManager([tmp_path]))
    service.jobs = manager
    summary = service.results_summary(path=str(project_path), run_id=job.run_id)
    assert summary["ok"], summary
    points = summary["data"]["sweep"]["points"]
    assert len(points) == 1
    assert points[0]["status"] == "complete"
    assert points[0]["sparams"]["available"] is True

    restarted = JobManager(state_dir=tmp_path / "job-state")
    persisted = restarted.get(job.job_id)
    assert persisted.state == "done"
    assert persisted.status_dict()["points"][0]["status"] == "complete"
    service_after_restart = McpService(SessionManager([tmp_path]), jobs=restarted)
    summary_after_restart = service_after_restart.results_summary(
        job_id=job.job_id
    )
    assert summary_after_restart["ok"], summary_after_restart
    assert len(summary_after_restart["data"]["sweep"]["points"]) == 1

    diagnosis = service.diagnose_run(path=str(project_path), run_id=job.run_id)
    assert diagnosis["ok"], diagnosis
    assert diagnosis["data"]["verdict"] == "ok"

    diagnosis_by_job = service.diagnose_run(job_id=job.job_id)
    assert diagnosis_by_job["ok"], diagnosis_by_job
    assert diagnosis_by_job["data"]["verdict"] == "ok"

    export = service.results_export(
        path=str(project_path), run_id=job.run_id, format="json"
    )
    assert export["ok"], export
    assert export["data"]["files"]
    assert Path(export["data"]["files"][0]).is_file()
