"""Job lifecycle tests for the MCP server, using a fake solver runner."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest

from app.mcp.jobs import JobManager
from app.mcp.runs import project_work_dir
from app.mcp.session import SessionError
from app.models.project import Project
from app.settings import AppSettings

LOG_LINES = [
    "Max. number of timesteps: 1000",
    "[@ 1s] Timestep: 1000 || Speed: 1.0 MC/s (1.0e-06 s/TS)",
    "Energy: ~1e-09 (-90.0dB)",
    "End criteria reached.",
    "[exit code 0]",
]

SPARAMS = {
    "freq": [2.4e9, 2.45e9, 2.5e9],
    "S11": {"real": [0.1, 0.05, 0.1], "imag": [0.0, 0.0, 0.0]},
    "S21": {"real": [0.9, 0.95, 0.9], "imag": [0.0, 0.0, 0.0]},
}


class FakeRunner:
    def __init__(self, settings, app_root=None):
        self.settings = settings
        self.app_root = app_root

    def start(self, script_path, log_cb=None):
        staging = Path(script_path).parent
        (staging / "sparams").mkdir(parents=True, exist_ok=True)
        (staging / "sparams" / "sparams.json").write_text(
            json.dumps(SPARAMS), encoding="utf-8"
        )
        (staging / "sim_log.txt").write_text(
            "\n".join(LOG_LINES) + "\n", encoding="utf-8"
        )
        if log_cb:
            for line in LOG_LINES:
                log_cb(line)

    def wait(self, timeout=None):
        return 0

    def abort(self):
        pass

    def kill(self):
        pass


class SlowRunner(FakeRunner):
    def __init__(self, settings, app_root=None):
        super().__init__(settings, app_root)
        self.release = threading.Event()

    def start(self, script_path, log_cb=None):
        self.script_path = script_path

    def wait(self, timeout=None):
        self.release.wait(5.0)
        return -15

    def abort(self):
        self.release.set()

    def kill(self):
        self.release.set()


def _job_args(tmp_path: Path, commit: bool = True):
    project_path = tmp_path / "jobtest.fcsim.json"
    project = Project.new_default("jobtest")
    project.save(project_path)
    work_dir = project_work_dir(project_path)
    staging = work_dir / "staging" / "run-test"
    staging.mkdir(parents=True)
    script = staging / "project_run.py"
    script.write_text("# fake\n", encoding="utf-8")
    return {
        "project_path": project_path,
        "project": project,
        "work_dir": work_dir,
        "staging": staging,
        "script_path": script,
        "settings": AppSettings(),
        "label": "test",
        "commit": commit,
        "project_revision": "sha256:test",
    }


def test_job_runs_and_commits(tmp_path: Path) -> None:
    manager = JobManager(runner_factory=FakeRunner)
    job = manager.start(**_job_args(tmp_path))
    assert job.done_event.wait(10.0)
    assert job.state == "done", job.error
    assert job.exit_code == 0
    assert job.run_dir is not None
    assert job.run_dir.is_dir()
    assert job.run_dir.name == job.run_id
    assert (job.run_dir / "sparams" / "sparams.json").is_file()
    assert (job.run_dir / "report.json").is_file()
    assert str(job.run_dir) in (job.run_dir / "report.txt").read_text(encoding="utf-8")
    assert job.summary is not None
    assert job.summary["run_id"] == job.run_id
    assert job.summary["sparams"]["summary"]

    reloaded = Project.load(job.project_path)
    assert reloaded.results is not None
    # Project.load resolves every results entry except "time" as a path, so
    # run_id comes back as the absolute run folder; compare the folder name.
    assert Path(reloaded.results["run_id"]).name == job.run_id
    assert Path(reloaded.results["active_run"]).name == job.run_id

    from app.mcp.service import McpService
    from app.mcp.session import SessionManager

    service = McpService(SessionManager([tmp_path]))
    service.jobs = manager
    summary = service.results_summary(job_id=job.job_id, include_nf2ff=False)
    assert summary["ok"], summary
    assert summary["data"]["run_id"] == job.run_id


def test_job_cancel_discards_staging(tmp_path: Path) -> None:
    manager = JobManager(runner_factory=SlowRunner)
    args = _job_args(tmp_path, commit=False)
    staging = args["staging"]
    job = manager.start(**args)
    job.cancel(grace_s=1.0)
    assert job.done_event.wait(10.0)
    assert job.state == "cancelled", job.error
    assert not staging.exists()


def test_job_status_exposes_progress_and_log(tmp_path: Path) -> None:
    manager = JobManager(runner_factory=FakeRunner)
    job = manager.start(**_job_args(tmp_path))
    assert job.done_event.wait(10.0)
    status = job.status_dict(include_log=True, log_lines=3)
    assert status["state"] == "done"
    assert status["progress"]["percent"] == 100
    assert status["log_tail"]
    assert status["result"] is not None


def test_job_persists_across_manager_restart(tmp_path: Path) -> None:
    state_dir = tmp_path / "job-state"
    manager = JobManager(runner_factory=FakeRunner, state_dir=state_dir)
    job = manager.start(**_job_args(tmp_path))
    assert job.done_event.wait(10.0)
    assert job.state == "done", job.error
    assert (state_dir / f"{job.job_id}.json").is_file()

    restarted = JobManager(state_dir=state_dir)
    loaded = restarted.get(job.job_id)
    assert loaded.state == "done"
    assert loaded.run_id == job.run_id
    assert loaded.run_dir == job.run_dir
    assert loaded.status_dict()["result"] is not None
    assert loaded.status_dict(include_log=True, log_lines=2)["log_tail"]

    from app.mcp.service import McpService
    from app.mcp.session import SessionManager

    service = McpService(SessionManager([tmp_path]), jobs=restarted)
    status = service.job_status(job.job_id)
    assert status["ok"], status
    assert status["data"]["state"] == "done"
    summary = service.results_summary(job_id=job.job_id, include_nf2ff=False)
    assert summary["ok"], summary
    assert summary["data"]["run_id"] == job.run_id
    diagnosis = service.diagnose_run(job_id=job.job_id)
    assert diagnosis["ok"], diagnosis
    export = service.results_export(
        job_id=job.job_id,
        format="json",
        output_dir=str(tmp_path / "exports"),
    )
    assert export["ok"], export
    assert Path(export["data"]["files"][0]).is_file()


def test_interrupted_job_is_marked_failed(tmp_path: Path) -> None:
    project_path = tmp_path / "interrupted.fcsim.json"
    project = Project.new_default("interrupted")
    project.save(project_path)
    state_dir = tmp_path / "job-state"
    state_dir.mkdir()
    job_id = "job-20261211-120000-abcdef"
    status = {
        "job_id": job_id,
        "project_id": project.project_id,
        "project_revision": "sha256:test",
        "state": "running",
        "run_id": job_id,
        "progress": {
            "percent": 42,
            "energy_percent": 10,
            "timestep": 10,
            "total_timesteps": 100,
            "energy_db": -5.0,
            "elapsed_s": 1.0,
            "eta_s": 2.0,
        },
        "result": None,
        "error": "",
        "exit_code": None,
        "run_dir": "",
        "log_tail": ["line"],
    }
    record = {
        "schema": 1,
        "kind": "single",
        "job_id": job_id,
        "project_path": str(project_path),
        "status": status,
        "saved_at": "2026-12-11T12:00:00",
    }
    (state_dir / f"{job_id}.json").write_text(
        json.dumps(record), encoding="utf-8"
    )

    manager = JobManager(state_dir=state_dir)
    job = manager.get(job_id)
    data = job.status_dict()
    assert data["state"] == "failed"
    assert "Server restarted" in data["error"]
    assert data["progress"]["percent"] == 100
    assert manager.busy_for(project_path) is None
    assert JobManager(state_dir=state_dir).get(job_id).state == "failed"


def test_committed_run_is_recovered_after_crash(tmp_path: Path) -> None:
    manager = JobManager(runner_factory=FakeRunner)
    job = manager.start(**_job_args(tmp_path))
    assert job.done_event.wait(10.0)
    assert job.state == "done", job.error
    assert job.run_dir is not None

    state_dir = tmp_path / "job-state"
    state_dir.mkdir()
    status = {
        "job_id": job.job_id,
        "project_id": job.project.project_id,
        "project_revision": job.project_revision,
        "state": "running",
        "run_id": job.run_id,
        "progress": {
            "percent": 80,
            "energy_percent": 50,
            "timestep": 800,
            "total_timesteps": 1000,
            "energy_db": -20.0,
            "elapsed_s": 3.0,
            "eta_s": 1.0,
        },
        "result": None,
        "error": "",
        "exit_code": None,
        "run_dir": "",
        "log_tail": ["still running"],
    }
    record = {
        "schema": 1,
        "kind": "single",
        "job_id": job.job_id,
        "project_path": str(job.project_path),
        "status": status,
        "saved_at": "2026-12-11T12:00:00",
    }
    (state_dir / f"{job.job_id}.json").write_text(
        json.dumps(record), encoding="utf-8"
    )

    restarted = JobManager(state_dir=state_dir)
    loaded = restarted.get(job.job_id)
    data = loaded.status_dict()
    assert data["state"] == "done"
    assert Path(data["run_dir"]) == job.run_dir
    assert data["result"] is None
    assert "Server restarted" not in data["error"]
    assert data["progress"]["percent"] == 100

    from app.mcp.service import McpService
    from app.mcp.session import SessionManager

    service = McpService(SessionManager([tmp_path]), jobs=restarted)
    summary = service.results_summary(job_id=job.job_id)
    assert summary["ok"], summary
    assert summary["data"]["run_id"] == job.run_id


def test_persisted_job_id_cannot_escape_state_dir(tmp_path: Path) -> None:
    state_dir = tmp_path / "job-state"
    state_dir.mkdir()
    (tmp_path / "outside.json").write_text("{}", encoding="utf-8")
    manager = JobManager(state_dir=state_dir)
    with pytest.raises(SessionError) as exc:
        manager.get("../outside")
    assert exc.value.code == "E_JOB_NOT_FOUND"


def test_cli_help_lists_job_options(capsys) -> None:
    from app.mcp.__main__ import main

    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    output = capsys.readouterr().out
    assert "--job-dir" in output
    assert "--no-job-persistence" in output
    assert "--transport" in output
    assert "--port" in output
    assert "%LOCALAPPDATA%" in output


def _last_json(text: str) -> dict:
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            return json.loads(line)
    raise AssertionError(f"no JSON output:\n{text}")


def _run_process_helper(script: Path, *args: object) -> subprocess.CompletedProcess:
    repo = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(repo)
    return subprocess.run(
        [sys.executable, str(script), *[str(arg) for arg in args]],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )


def test_job_persists_across_process_restart(tmp_path: Path) -> None:
    repo = Path(__file__).resolve().parents[1]
    state_dir = tmp_path / "job-state"
    project_path = tmp_path / "process.fcsim.json"
    job_id_file = tmp_path / "job-id.txt"
    helper = tmp_path / "job_process.py"
    helper.write_text(
        textwrap.dedent(
            '''
            import json
            import sys
            from pathlib import Path

            repo, mode, project_raw, state_raw, job_file_raw = sys.argv[1:6]
            sys.path.insert(0, repo)
            from app.mcp.jobs import JobManager
            from app.mcp.runs import project_work_dir
            from app.models.project import Project
            from app.settings import AppSettings

            LOG_LINES = [
                "Max. number of timesteps: 1000",
                "[@ 1s] Timestep: 1000 || Speed: 1.0 MC/s (1.0e-06 s/TS)",
                "Energy: ~1e-09 (-90.0dB)",
                "End criteria reached.",
                "[exit code 0]",
            ]
            SPARAMS = {
                "freq": [2.4e9, 2.45e9, 2.5e9],
                "S11": {"real": [0.1, 0.05, 0.1], "imag": [0.0, 0.0, 0.0]},
            }

            class FakeRunner:
                def __init__(self, settings, app_root=None):
                    pass

                def start(self, script_path, log_cb=None):
                    work = Path(script_path).parent
                    (work / "sparams").mkdir(parents=True, exist_ok=True)
                    (work / "sparams" / "sparams.json").write_text(
                        json.dumps(SPARAMS), encoding="utf-8"
                    )
                    (work / "sim_log.txt").write_text(
                        "\\n".join(LOG_LINES) + "\\n", encoding="utf-8"
                    )
                    if log_cb:
                        for line in LOG_LINES:
                            log_cb(line)

                def wait(self, timeout=None):
                    return 0

                def abort(self):
                    pass

                def kill(self):
                    pass

            project_path = Path(project_raw)
            state_dir = Path(state_raw)
            job_file = Path(job_file_raw)

            if mode == "start":
                project = Project.new_default("process")
                project.save(project_path)
                work_dir = project_work_dir(project_path)
                staging = work_dir / "staging" / "run-process"
                staging.mkdir(parents=True)
                script = staging / "project_run.py"
                script.write_text("# fake\\n", encoding="utf-8")
                manager = JobManager(
                    runner_factory=FakeRunner, state_dir=state_dir
                )
                job = manager.start(
                    project_path=project_path,
                    project=project,
                    work_dir=work_dir,
                    staging=staging,
                    script_path=script,
                    settings=AppSettings(),
                    label="process",
                    commit=True,
                    project_revision="sha256:process",
                )
                if not job.done_event.wait(20.0):
                    raise SystemExit("job timeout")
                if job.state != "done":
                    raise SystemExit(job.error or job.state)
                job_file.write_text(job.job_id, encoding="utf-8")
                print(json.dumps({"job_id": job.job_id, "state": job.state}))
            else:
                manager = JobManager(state_dir=state_dir)
                job = manager.get(job_file.read_text(encoding="utf-8").strip())
                data = job.status_dict()
                print(
                    json.dumps(
                        {
                            "state": data["state"],
                            "run_id": data["run_id"],
                            "run_dir": data["run_dir"],
                            "has_result": data["result"] is not None,
                        }
                    )
                )
            '''
        ),
        encoding="utf-8",
    )

    started = _run_process_helper(
        helper, repo, "start", project_path, state_dir, job_id_file
    )
    assert started.returncode == 0, started.stderr
    start_payload = _last_json(started.stdout)
    assert start_payload["state"] == "done"

    reloaded = _run_process_helper(
        helper, repo, "reload", project_path, state_dir, job_id_file
    )
    assert reloaded.returncode == 0, reloaded.stderr
    reload_payload = _last_json(reloaded.stdout)
    assert reload_payload["state"] == "done"
    assert reload_payload["run_id"] == start_payload["job_id"]
    assert reload_payload["has_result"] is True
    assert Path(reload_payload["run_dir"]).is_dir()
