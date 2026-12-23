"""Asynchronous openEMS jobs and persistent job records for the MCP server."""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from app.mcp.runs import (
    load_report_for_run,
    project_work_dir,
    result_record,
    summarize_run,
)
from app.freecad_io.solidcraft_import import SolidcraftImportOptions
from app.freecad_io.solidcraft_sweep import (
    SolidcraftSweepPlan,
    finish_solidcraft_sweep,
    prepare_solidcraft_point,
)
from app.mcp.serialization import jsonable
from app.mcp.session import SessionError
from app.models.project import Project
from app.models.sweep import SweepSpec
from app.settings import AppSettings
from app.simulation.progress import EngineProgress
from app.simulation.report import RunReport
from app.simulation.runner import SimulationRunner
from app.simulation.sweep import SweepPoint, SweepStep, finish_sweep
from app.storage.run_store import ProjectStore

APP_ROOT = Path(__file__).resolve().parents[2]

RunnerFactory = Callable[..., Any]

_ACTIVE_STATES = ("queued", "running", "cancelling")
_JOB_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_JOB_RECORD_SCHEMA = 1
_MAX_JOB_RECORDS = 200


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _recover_committed_run(
    project_path: Path, run_id: str
) -> dict[str, Any] | None:
    """Describe a run that was committed before its job record was finalized."""
    if not _JOB_ID_RE.fullmatch(str(run_id)):
        return None
    run_dir = project_work_dir(project_path) / "runs" / str(run_id)
    manifest_path = run_dir / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(manifest, dict):
        return None
    if str(manifest.get("mcp_job_id") or "") != str(run_id):
        return None
    status = str(manifest.get("status") or "")
    kind = str(manifest.get("run_kind") or "single")
    sweep_status = ""
    if kind == "sweep":
        sweep = manifest.get("sweep")
        if isinstance(sweep, dict):
            sweep_status = str(sweep.get("status") or "")
        if status == "complete":
            state, error = "done", ""
        elif status == "partial":
            state, error = "failed", "Sweep status: partial"
        else:
            return None
    elif kind == "single":
        if status != "complete":
            return None
        state, error = "done", ""
        try:
            payload = json.loads(
                (run_dir / "report.json").read_text(encoding="utf-8")
            )
            report = payload.get("report")
            verdict = (
                str(report.get("verdict") or "")
                if isinstance(report, dict)
                else ""
            )
        except (OSError, ValueError):
            verdict = ""
        if verdict == "error":
            state, error = "failed", "Report verdict: error"
    else:
        return None
    return {
        "state": state,
        "error": error,
        "run_dir": str(run_dir),
        "exit_code": manifest.get("exit_code"),
        "sweep_status": sweep_status,
    }


def default_job_state_dir() -> Path:
    """Folder for persistent MCP job records (server state, not project data).

    Override with ``VISUALOPENEMS_MCP_JOB_DIR`` or the server's ``--job-dir``.
    On Windows the default is ``%LOCALAPPDATA%\\VisualOpenEMS\\mcp-jobs``.
    """
    override = os.environ.get("VISUALOPENEMS_MCP_JOB_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local) / "VisualOpenEMS" / "mcp-jobs"
    return Path.home() / ".local" / "state" / "visualopenems" / "mcp-jobs"


@dataclass
class Job:
    job_id: str
    project_path: Path
    project: Project
    work_dir: Path
    staging: Path
    script_path: Path
    settings: AppSettings
    label: str
    commit: bool
    run_id: str
    project_revision: str
    runner_factory: RunnerFactory | None = None
    state: str = "queued"
    started_at: str = ""
    finished_at: str = ""
    exit_code: int | None = None
    error: str = ""
    run_dir: Path | None = None
    summary: dict[str, Any] | None = None
    report: RunReport | None = None
    report_text: str = ""
    progress: EngineProgress = field(default_factory=EngineProgress)
    log_tail: list[str] = field(default_factory=list)
    cancel_requested: bool = False
    done_event: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)
    runner: Any = None
    started_monotonic: float = 0.0
    persist_cb: Callable[[Any], None] | None = None
    changed_cb: Callable[[Path], None] | None = None

    def __post_init__(self) -> None:
        criteria = float(self.project.sim.end_criteria or 0.0)
        if criteria > 0.0:
            self.progress.target_db = -10.0 * math.log10(criteria)

    def _persist_state(self) -> None:
        callback = self.persist_cb
        if callback is None:
            return
        try:
            callback(self)
        except Exception:  # noqa: BLE001 - persistence must not kill a job
            pass

    # ------------------------------------------------------------------ start
    def start(self) -> None:
        thread = threading.Thread(
            target=self._run,
            name=f"voems-mcp-{self.job_id}",
            daemon=True,
        )
        thread.start()

    def _run(self) -> None:
        try:
            if self.cancel_requested:
                self._finish_cancelled()
                return
            self.state = "running"
            self.started_at = _now()
            self.started_monotonic = time.monotonic()
            self._persist_state()
            factory = self.runner_factory or SimulationRunner
            self.runner = factory(self.settings, app_root=APP_ROOT)
            self.runner.start(self.script_path, log_cb=self._on_log)
            self.exit_code = self.runner.wait()
            self._finish()
        except Exception as exc:  # noqa: BLE001 - a job failure must not kill the server
            self._fail(f"{type(exc).__name__}: {exc}")

    # ------------------------------------------------------------------- log
    def _on_log(self, line: str) -> None:
        with self.lock:
            self.log_tail.append(str(line))
            if len(self.log_tail) > 200:
                del self.log_tail[:-200]
            self.progress.feed(str(line))

    # ---------------------------------------------------------------- finish
    def _write_report_files(self, directory: Path | None = None) -> None:
        if self.report is None:
            return
        target = Path(directory or self.staging)
        try:
            payload = {
                "exit_code": self.exit_code,
                "report": jsonable(asdict(self.report)),
                "text": self.report_text,
            }
            (target / "report.json").write_text(
                json.dumps(payload, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            (target / "report.txt").write_text(
                self.report_text, encoding="utf-8"
            )
        except OSError:
            pass

    def _metadata(self) -> dict[str, Any]:
        return {
            "project_id": str(self.project.project_id or ""),
            "project_name": str(self.project.name or ""),
            "status": "complete" if self.exit_code == 0 else "failed",
            "source": str(self.staging),
            "run_kind": "single",
            "exit_code": self.exit_code,
            "mcp_job_id": self.job_id,
            "label": self.label,
            "project_revision": self.project_revision,
        }

    def _update_project_results(self) -> None:
        assert self.run_dir is not None
        fresh = Project.load(self.project_path)
        fresh.results = result_record(self.work_dir, self.run_dir, status="complete")
        fresh.save(self.project_path)
        callback = self.changed_cb
        if callback is not None:
            try:
                callback(self.project_path)
            except Exception:  # noqa: BLE001 - live sync is best effort
                pass

    def _finish(self) -> None:
        if self.cancel_requested:
            self._finish_cancelled()
            return

        try:
            report, text, exit_code, _run_project = load_report_for_run(
                self.project, self.staging
            )
            self.report = report
            self.report_text = text
            if exit_code is not None:
                self.exit_code = exit_code
            self._write_report_files()
        except Exception as exc:  # noqa: BLE001 - report failure is not fatal
            self.error = f"Report failed: {exc}"

        if self.exit_code == 0 and self.commit:
            try:
                store = ProjectStore(self.work_dir)
                self.run_dir = store.commit(
                    self.staging,
                    kind="run",
                    metadata=self._metadata(),
                    run_id=self.run_id,
                )
            except Exception as exc:  # noqa: BLE001 - keep staging for inspection
                self.error = f"Commit failed: {exc}"
            else:
                try:
                    self._update_project_results()
                except Exception as exc:  # noqa: BLE001 - run itself is valid
                    self.error = f"Run committed but project results not saved: {exc}"
                if self.run_dir != self.staging:
                    # The pre-commit report pointed at the staging log; rebuild
                    # it against the committed folder so report.txt is accurate.
                    try:
                        report, text, exit_code, _run_project = load_report_for_run(
                            self.project, self.run_dir
                        )
                        self.report = report
                        self.report_text = text
                        if exit_code is not None:
                            self.exit_code = exit_code
                        self._write_report_files(self.run_dir)
                    except Exception:  # noqa: BLE001 - keep the staging report
                        pass

        if self.run_dir is None:
            self.run_dir = self.staging
        if (
            self.exit_code == 0
            and self.report is not None
            and self.report.verdict != "error"
        ):
            self.state = "done"
        else:
            self.state = "failed"
            if self.exit_code not in (0, None) and not self.error:
                self.error = f"Solver exited with code {self.exit_code}"

        try:
            self.summary = summarize_run(self.project, self.run_dir, include_nf2ff=True)
            if self.summary is not None:
                self.summary["run_id"] = self.run_id
        except Exception as exc:  # noqa: BLE001 - result summary is best effort
            self.summary = None
            if not self.error:
                self.error = f"Result summary failed: {exc}"
        self.finished_at = _now()
        self._persist_state()
        self.done_event.set()

    def _finish_cancelled(self) -> None:
        try:
            ProjectStore(self.work_dir).discard(self.staging)
        except Exception:  # noqa: BLE001 - cancellation must not raise
            pass
        self.state = "cancelled"
        self.run_dir = None
        self.finished_at = _now()
        self._persist_state()
        self.done_event.set()

    def _fail(self, message: str) -> None:
        self.error = message
        self.state = "failed"
        self.finished_at = _now()
        self._persist_state()
        self.done_event.set()

    # ---------------------------------------------------------------- cancel
    def cancel(self, grace_s: float = 5.0) -> None:
        with self.lock:
            self.cancel_requested = True
            if self.state in ("queued", "running"):
                self.state = "cancelling"
        self._persist_state()
        runner = self.runner
        if runner is None:
            # The worker thread may not have reached runner.start() yet; it
            # checks cancel_requested before doing so.
            self.done_event.wait(0.5)
            return
        try:
            runner.abort()
        except Exception:  # noqa: BLE001 - already gone
            pass
        if not self.done_event.wait(max(0.0, float(grace_s))):
            try:
                runner.kill()
            except Exception:  # noqa: BLE001 - already gone
                pass
            self.done_event.wait(2.0)

    # ---------------------------------------------------------------- status
    def status_dict(self, *, include_log: bool = False, log_lines: int = 40) -> dict[str, Any]:
        with self.lock:
            state = self.state
            elapsed = (
                time.monotonic() - self.started_monotonic
                if self.started_monotonic
                else 0.0
            )
            finished = state in ("done", "failed", "cancelled")
            progress = {
                "percent": 100 if finished else self.progress.percent,
                "energy_percent": 100 if finished else self.progress.energy_percent,
                "timestep": self.progress.timestep,
                "total_timesteps": self.progress.max_timesteps,
                "energy_db": self.progress.energy_db,
                "elapsed_s": round(elapsed, 1) if elapsed else 0.0,
                "eta_s": 0.0 if finished else self.progress.eta_seconds(),
                # realistic: until the energy end criterion at the current
                # decay rate (None while the energy is not yet decaying)
                "eta_converge_s": (
                    0.0 if finished else self.progress.converge_eta_seconds()
                ),
            }
            log = list(self.log_tail[-max(1, int(log_lines)) :]) if include_log else []
            summary = (
                self.summary
                if state in ("done", "failed", "cancelled")
                else None
            )
            return {
                "job_id": self.job_id,
                "project_id": str(self.project.project_id or ""),
                "project_revision": self.project_revision,
                "state": state,
                "run_id": self.run_id,
                "progress": progress,
                "result": summary,
                "error": self.error,
                "exit_code": self.exit_code,
                "run_dir": str(self.run_dir) if self.run_dir else "",
                "log_tail": log,
            }


@dataclass
class SweepJob:
    """A variable/phase sweep: one job, several FDTD runs."""

    job_id: str
    project_path: Path
    project: Project
    work_dir: Path
    staging: Path
    settings: AppSettings
    spec: SweepSpec
    points: list[SweepPoint]
    steps: list[SweepStep]
    label: str
    commit: bool
    run_id: str
    project_revision: str
    runner_factory: RunnerFactory | None = None
    state: str = "queued"
    started_at: str = ""
    finished_at: str = ""
    exit_code: int | None = None
    error: str = ""
    run_dir: Path | None = None
    sweep_status: str = ""
    summary: dict[str, Any] | None = None
    progress: EngineProgress = field(default_factory=EngineProgress)
    log_tail: list[str] = field(default_factory=list)
    current_step: int = 0
    current_label: str = ""
    completed_steps: int = 0
    cancel_requested: bool = False
    done_event: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)
    runner: Any = None
    started_monotonic: float = 0.0
    persist_cb: Callable[[Any], None] | None = None
    changed_cb: Callable[[Path], None] | None = None

    def __post_init__(self) -> None:
        criteria = float(self.project.sim.end_criteria or 0.0)
        if criteria > 0.0:
            self.progress.target_db = -10.0 * math.log10(criteria)

    def _persist_state(self) -> None:
        callback = self.persist_cb
        if callback is None:
            return
        try:
            callback(self)
        except Exception:  # noqa: BLE001 - persistence must not kill a job
            pass

    def start(self) -> None:
        thread = threading.Thread(
            target=self._run,
            name=f"voems-mcp-{self.job_id}",
            daemon=True,
        )
        thread.start()

    def _run(self) -> None:
        try:
            if self.cancel_requested:
                self._finish_cancelled()
                return
            self.state = "running"
            self.started_at = _now()
            self.started_monotonic = time.monotonic()
            self._persist_state()
            for index, step in enumerate(self.steps, start=1):
                if self.cancel_requested:
                    self._finish_cancelled()
                    return
                self.current_step = index
                self.current_label = str(step.label or "")
                point = (
                    self.points[int(step.point_index)]
                    if 0 <= int(step.point_index) < len(self.points)
                    else None
                )
                if point is not None:
                    point.status = "preparing"
                try:
                    self._prepare_step(index - 1, step)
                except Exception as exc:  # noqa: BLE001 - report one point
                    if point is not None:
                        point.status = "failed"
                        point.error = f"prepare: {exc}"
                    self.completed_steps = index
                    if self.spec.stop_on_error:
                        self.error = (
                            f"Sweep stopped while preparing {step.label}: {exc}"
                        )
                        break
                    continue
                if point is not None:
                    point.status = "running"
                self.progress.reset()
                criteria = float(self.project.sim.end_criteria or 0.0)
                if criteria > 0.0:
                    self.progress.target_db = -10.0 * math.log10(criteria)
                factory = self.runner_factory or SimulationRunner
                self.runner = factory(self.settings, app_root=APP_ROOT)
                self.runner.start(step.script_path, log_cb=self._on_log)
                code = self.runner.wait()
                self.exit_code = code
                self.completed_steps = index
                if code not in (0, None) and point is not None:
                    point.status = "failed"
                    point.error = f"exit code {code}"
                if code not in (0, None) and self.spec.stop_on_error:
                    self.error = (
                        f"Sweep stopped after exit code {code} at {step.label}"
                    )
                    break
            self._finish()
        except Exception as exc:  # noqa: BLE001 - a job failure must not kill the server
            self._fail(f"{type(exc).__name__}: {exc}")

    def _prepare_step(self, index: int, step: SweepStep) -> None:
        """Hook for jobs whose run script is generated just before it runs."""
        return None

    def _collect_results(self) -> dict[str, Any]:
        return finish_sweep(self.staging, self.points, self.spec)

    def _on_log(self, line: str) -> None:
        with self.lock:
            self.log_tail.append(str(line))
            if len(self.log_tail) > 200:
                del self.log_tail[:-200]
            self.progress.feed(str(line))

    def _write_sweep_report(self) -> None:
        lines = [
            "SWEEP STATUS",
            "=" * 40,
            f"Spec: {self.spec.summary()}",
            f"Status: {self.sweep_status or 'unknown'}",
            f"Runs: {self.completed_steps}/{len(self.steps)}",
        ]
        for point in self.points:
            line = (
                f"Point {point.index + 1}/{len(self.points)} | {point.label} | "
                f"{point.status}"
            )
            if point.error:
                line += f" | {point.error}"
            lines.append(line)
        text = "\n".join(lines) + "\n"
        try:
            (self.staging / "sweep_report.txt").write_text(text, encoding="utf-8")
        except OSError:
            pass

    def _metadata(self) -> dict[str, Any]:
        return {
            "project_id": str(self.project.project_id or ""),
            "project_name": str(self.project.name or ""),
            "status": "complete" if self.sweep_status == "complete" else "partial",
            "source": str(self.staging),
            "run_kind": "sweep",
            "exit_code": self.exit_code,
            "mcp_job_id": self.job_id,
            "label": self.label,
            "project_revision": self.project_revision,
            "sweep": {
                "target": self.spec.target_name(),
                "target_kind": self.spec.target_kind,
                "values": list(self.spec.values),
                "status": self.sweep_status,
            },
        }

    def _update_project_results(self) -> None:
        assert self.run_dir is not None
        fresh = Project.load(self.project_path)
        fresh.results = result_record(self.work_dir, self.run_dir, status="complete")
        fresh.save(self.project_path)
        callback = self.changed_cb
        if callback is not None:
            try:
                callback(self.project_path)
            except Exception:  # noqa: BLE001 - live sync is best effort
                pass

    def _finish(self) -> None:
        if self.cancel_requested:
            self._finish_cancelled()
            return
        try:
            result = self._collect_results()
            self.sweep_status = str(result.get("status") or "failed")
        except Exception as exc:  # noqa: BLE001 - one bad point must not hide others
            self.sweep_status = "failed"
            self.error = f"Sweep result collection failed: {exc}"
        self._write_sweep_report()

        if self.commit and self.sweep_status in ("complete", "partial"):
            try:
                store = ProjectStore(self.work_dir)
                self.run_dir = store.commit(
                    self.staging,
                    kind="run",
                    metadata=self._metadata(),
                    run_id=self.run_id,
                )
            except Exception as exc:  # noqa: BLE001 - keep staging
                self.error = f"Commit failed: {exc}"
            else:
                try:
                    self._update_project_results()
                except Exception as exc:  # noqa: BLE001
                    self.error = f"Run committed but project results not saved: {exc}"

        if self.run_dir is None:
            self.run_dir = self.staging
        if self.sweep_status == "complete":
            self.state = "done"
        else:
            self.state = "failed"
            if not self.error:
                self.error = f"Sweep status: {self.sweep_status or 'failed'}"
        try:
            self.summary = summarize_run(self.project, self.run_dir, include_nf2ff=True)
            if self.summary is not None:
                self.summary["run_id"] = self.run_id
        except Exception as exc:  # noqa: BLE001
            self.summary = None
            if not self.error:
                self.error = f"Result summary failed: {exc}"
        self.finished_at = _now()
        self._persist_state()
        self.done_event.set()

    def _finish_cancelled(self) -> None:
        try:
            ProjectStore(self.work_dir).discard(self.staging)
        except Exception:  # noqa: BLE001
            pass
        self.state = "cancelled"
        self.run_dir = None
        self.finished_at = _now()
        self._persist_state()
        self.done_event.set()

    def _fail(self, message: str) -> None:
        self.error = message
        self.state = "failed"
        self.finished_at = _now()
        self._persist_state()
        self.done_event.set()

    def cancel(self, grace_s: float = 5.0) -> None:
        with self.lock:
            self.cancel_requested = True
            if self.state in ("queued", "running"):
                self.state = "cancelling"
        self._persist_state()
        runner = self.runner
        if runner is None:
            self.done_event.wait(0.5)
            return
        try:
            runner.abort()
        except Exception:  # noqa: BLE001
            pass
        if not self.done_event.wait(max(0.0, float(grace_s))):
            try:
                runner.kill()
            except Exception:  # noqa: BLE001
                pass
            self.done_event.wait(2.0)

    def status_dict(self, *, include_log: bool = False, log_lines: int = 40) -> dict[str, Any]:
        with self.lock:
            state = self.state
            elapsed = (
                time.monotonic() - self.started_monotonic
                if self.started_monotonic
                else 0.0
            )
            total = max(1, len(self.steps))
            finished = state in ("done", "failed", "cancelled")
            current_fraction = self.progress.percent / 100.0
            overall = (
                100.0
                if finished
                else (self.completed_steps + current_fraction) / total * 100.0
            )
            progress = {
                "percent": round(overall, 1),
                "energy_percent": 100 if finished else self.progress.energy_percent,
                "current_step": self.current_step,
                "total_steps": total,
                "completed_steps": self.completed_steps,
                "current_label": self.current_label,
                "timestep": self.progress.timestep,
                "total_timesteps": self.progress.max_timesteps,
                "energy_db": self.progress.energy_db,
                "elapsed_s": round(elapsed, 1) if elapsed else 0.0,
                "eta_s": 0.0 if finished else self.progress.eta_seconds(),
                # realistic: until the energy end criterion at the current
                # decay rate (None while the energy is not yet decaying)
                "eta_converge_s": (
                    0.0 if finished else self.progress.converge_eta_seconds()
                ),
            }
            points = [
                {
                    "index": point.index,
                    "label": point.label,
                    "values": dict(point.values),
                    "status": point.status,
                    "error": point.error,
                }
                for point in self.points
            ]
            log = list(self.log_tail[-max(1, int(log_lines)) :]) if include_log else []
            summary = self.summary if state in ("done", "failed", "cancelled") else None
            return {
                "job_id": self.job_id,
                "project_id": str(self.project.project_id or ""),
                "project_revision": self.project_revision,
                "state": state,
                "run_id": self.run_id,
                "sweep_status": self.sweep_status,
                "progress": progress,
                "points": points,
                "result": summary,
                "error": self.error,
                "exit_code": self.exit_code,
                "run_dir": str(self.run_dir) if self.run_dir else "",
                "log_tail": log,
            }


@dataclass
class SolidcraftSweepJob(SweepJob):
    """A Solidcraft parameter sweep: one re-export/import per point."""

    plan: SolidcraftSweepPlan | None = None
    import_options: SolidcraftImportOptions | None = None
    freecad_cmd: str = ""
    solidcraft_warnings: list[str] = field(default_factory=list)

    def _prepare_step(self, index: int, step: SweepStep) -> None:
        if self.plan is None:
            raise RuntimeError("Solidcraft sweep plan is missing")
        if not 0 <= int(index) < len(self.points):
            raise RuntimeError(f"invalid sweep point index {index}")
        point = self.points[int(index)]
        script = prepare_solidcraft_point(
            self.plan,
            point,
            base_project=self.project,
            import_options=self.import_options,
            freecad_cmd=self.freecad_cmd,
        )
        step.script_path = Path(script)
        step.work_dir = Path(point.work_dir)
        point.project_path = Path(point.work_dir) / "point_project.json"

    def _collect_results(self) -> dict[str, Any]:
        result = finish_solidcraft_sweep(
            self.staging,
            self.points,
            self.spec,
            self.project,
        )
        self.solidcraft_warnings.extend(result.get("warnings") or [])
        return result

    def _write_sweep_report(self) -> None:
        # finish_solidcraft_sweep wrote the detailed parameter report already.
        return None

    def _metadata(self) -> dict[str, Any]:
        payload = super()._metadata()
        if self.plan is not None:
            payload["solidcraft"] = {
                "design": str(self.plan.design),
                "package": str(self.plan.package),
                "point_count": len(self.points),
                "parameters": dict(self.spec.parameters),
            }
        return payload


@dataclass
class PersistedJob:
    """A finished job restored from disk; there is no live solver process."""

    job_id: str
    project_path: Path
    status: dict[str, Any]
    done_event: threading.Event = field(default_factory=threading.Event)

    def __post_init__(self) -> None:
        self.done_event.set()

    @property
    def state(self) -> str:
        return str(self.status.get("state") or "failed")

    @property
    def run_id(self) -> str:
        return str(self.status.get("run_id") or "")

    @property
    def run_dir(self) -> Path | None:
        raw = str(self.status.get("run_dir") or "").strip()
        return Path(raw) if raw else None

    @property
    def summary(self) -> Any:
        return self.status.get("result")

    @property
    def project_id(self) -> str:
        return str(self.status.get("project_id") or "")

    def status_dict(
        self, *, include_log: bool = False, log_lines: int = 40
    ) -> dict[str, Any]:
        data = jsonable(self.status)
        log = list(data.get("log_tail") or [])
        data["log_tail"] = log[-max(1, int(log_lines)) :] if include_log else []
        return data

    def cancel(self, grace_s: float = 5.0) -> None:
        raise SessionError(
            "E_JOB_FINISHED",
            f"Job is already {self.state}.",
            details={"state": self.state},
        )


class JobManager:
    """Job registry with optional on-disk persistence for finished jobs."""

    def __init__(
        self,
        runner_factory: RunnerFactory | None = None,
        state_dir: Path | str | None = None,
        on_project_changed: Callable[[Path], None] | None = None,
    ) -> None:
        self._jobs: dict[str, Job | SweepJob | PersistedJob] = {}
        self._lock = threading.Lock()
        self._runner_factory = runner_factory
        self.on_project_changed = on_project_changed
        text = str(state_dir).strip() if state_dir is not None else ""
        self._state_dir = Path(text).expanduser() if text else None
        if self._state_dir is not None:
            self._load_persisted()

    def start(
        self,
        *,
        project_path: Path,
        project: Project,
        work_dir: Path,
        staging: Path,
        script_path: Path,
        settings: AppSettings,
        label: str,
        commit: bool,
        project_revision: str,
    ) -> Job:
        with self._lock:
            for existing in self._jobs.values():
                if (
                    existing.project_path == project_path
                    and existing.state in ("queued", "running", "cancelling")
                ):
                    raise SessionError(
                        "E_BUSY",
                        "A simulation is already running for this project.",
                        hint="Wait for the job or cancel it first.",
                        details={"job_id": existing.job_id},
                    )
            job_id = (
                f"job-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
            )
            job = Job(
                job_id=job_id,
                project_path=Path(project_path),
                project=project,
                work_dir=Path(work_dir),
                staging=Path(staging),
                script_path=Path(script_path),
                settings=settings,
                label=label,
                commit=bool(commit),
                run_id=job_id,
                project_revision=project_revision,
                runner_factory=self._runner_factory,
            )
            job.started_at = _now()
            job.persist_cb = self._persist_job
            job.changed_cb = self.on_project_changed
            self._jobs[job_id] = job
            self._persist_job(job)
        job.start()
        return job

    def start_sweep(
        self,
        *,
        project_path: Path,
        project: Project,
        work_dir: Path,
        staging: Path,
        settings: AppSettings,
        spec: SweepSpec,
        points: list[SweepPoint],
        steps: list[SweepStep],
        label: str,
        commit: bool,
        project_revision: str,
    ) -> SweepJob:
        with self._lock:
            for existing in self._jobs.values():
                if (
                    existing.project_path == project_path
                    and existing.state in ("queued", "running", "cancelling")
                ):
                    raise SessionError(
                        "E_BUSY",
                        "A simulation is already running for this project.",
                        hint="Wait for the job or cancel it first.",
                        details={"job_id": existing.job_id},
                    )
            job_id = (
                f"job-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
            )
            job = SweepJob(
                job_id=job_id,
                project_path=Path(project_path),
                project=project,
                work_dir=Path(work_dir),
                staging=Path(staging),
                settings=settings,
                spec=spec,
                points=list(points),
                steps=list(steps),
                label=label,
                commit=bool(commit),
                run_id=job_id,
                project_revision=project_revision,
                runner_factory=self._runner_factory,
            )
            job.started_at = _now()
            job.persist_cb = self._persist_job
            job.changed_cb = self.on_project_changed
            self._jobs[job_id] = job
            self._persist_job(job)
        job.start()
        return job

    def start_solidcraft_sweep(
        self,
        *,
        project_path: Path,
        project: Project,
        work_dir: Path,
        staging: Path,
        settings: AppSettings,
        spec: Any,
        points: list[SweepPoint],
        steps: list[SweepStep],
        plan: SolidcraftSweepPlan,
        import_options: SolidcraftImportOptions | None,
        freecad_cmd: str,
        label: str,
        commit: bool,
        project_revision: str,
    ) -> SolidcraftSweepJob:
        with self._lock:
            for existing in self._jobs.values():
                if (
                    existing.project_path == project_path
                    and existing.state in ("queued", "running", "cancelling")
                ):
                    raise SessionError(
                        "E_BUSY",
                        "A simulation is already running for this project.",
                        hint="Wait for the job or cancel it first.",
                        details={"job_id": existing.job_id},
                    )
            job_id = (
                f"job-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
            )
            job = SolidcraftSweepJob(
                job_id=job_id,
                project_path=Path(project_path),
                project=project,
                work_dir=Path(work_dir),
                staging=Path(staging),
                settings=settings,
                spec=spec,
                points=list(points),
                steps=list(steps),
                label=label,
                commit=bool(commit),
                run_id=job_id,
                project_revision=project_revision,
                runner_factory=self._runner_factory,
                plan=plan,
                import_options=import_options,
                freecad_cmd=freecad_cmd,
            )
            job.started_at = _now()
            job.persist_cb = self._persist_job
            job.changed_cb = self.on_project_changed
            self._jobs[job_id] = job
            self._persist_job(job)
        job.start()
        return job

    def busy_for(self, project_path: Path | str) -> Job | SweepJob | None:
        target = Path(project_path)
        with self._lock:
            for job in self._jobs.values():
                if (
                    job.project_path == target
                    and job.state in ("queued", "running", "cancelling")
                ):
                    return job
        return None

    def get(self, job_id: str) -> Job | SweepJob | PersistedJob:
        key = str(job_id)
        with self._lock:
            job = self._jobs.get(key)
        if job is None and self._state_dir is not None:
            job = self._read_record(key)
            if job is not None:
                with self._lock:
                    job = self._jobs.setdefault(key, job)
        if job is None:
            raise SessionError(
                "E_JOB_NOT_FOUND",
                f"Unknown job: {job_id}",
                hint=(
                    "Use voems_job_status with a job ID from this or an earlier "
                    "server session, or voems_results_summary with a run_id."
                ),
            )
        return job

    # ------------------------------------------------------------ persistence
    def _load_persisted(self) -> None:
        if self._state_dir is None:
            return
        try:
            files = sorted(self._state_dir.glob("*.json"))
        except OSError:
            return
        for path in files:
            job = self._read_record(path.stem)
            if job is not None:
                self._jobs[job.job_id] = job
        self._prune_records()

    def _read_record(self, job_id: str) -> PersistedJob | None:
        if self._state_dir is None:
            return None
        key = str(job_id)
        if not _JOB_ID_RE.fullmatch(key):
            return None
        path = self._state_dir / f"{key}.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        status = payload.get("status")
        if not isinstance(status, dict):
            return None
        if str(status.get("job_id") or "") != key:
            return None
        project_path = str(payload.get("project_path") or "").strip()
        if not project_path:
            return None

        # A record still marked active belongs to a server that stopped before
        # the solver finished.  If the run was committed just before the crash,
        # recover it from the run folder; otherwise mark it interrupted.
        if str(status.get("state") or "") not in ("done", "failed", "cancelled"):
            recovered = _recover_committed_run(
                Path(project_path), str(status.get("run_id") or key)
            )
            if recovered is not None:
                status["state"] = str(recovered["state"])
                status["error"] = str(recovered["error"])
                status["run_dir"] = str(recovered["run_dir"])
                status["exit_code"] = recovered.get("exit_code")
                status["result"] = None
                if "sweep_status" in status:
                    status["sweep_status"] = str(
                        recovered.get("sweep_status") or ""
                    )
            else:
                status["state"] = "failed"
                message = (
                    "Server restarted before the job finished; the solver was "
                    "not resumed."
                )
                previous = str(status.get("error") or "").strip()
                status["error"] = (
                    f"{previous} | {message}" if previous else message
                )
                status["result"] = None
            progress = status.get("progress")
            if isinstance(progress, dict):
                progress["percent"] = 100
                progress["energy_percent"] = 100
                progress["eta_s"] = 0.0
            payload["status"] = status
            self._write_record_payload(key, payload)

        return PersistedJob(
            job_id=key,
            project_path=Path(project_path),
            status=status,
        )

    def _persist_job(self, job: Any) -> None:
        if self._state_dir is None:
            return
        try:
            status = job.status_dict(include_log=True, log_lines=200)
        except Exception:  # noqa: BLE001 - a status snapshot must not fail a job
            return
        payload = {
            "schema": _JOB_RECORD_SCHEMA,
            "kind": "sweep" if isinstance(job, SweepJob) else "single",
            "job_id": str(job.job_id),
            "project_path": str(job.project_path),
            "status": status,
            "saved_at": _now(),
        }
        self._write_record_payload(str(job.job_id), payload)
        self._prune_records()

    def _write_record_payload(self, job_id: str, payload: dict[str, Any]) -> None:
        if self._state_dir is None:
            return
        key = str(job_id)
        if not _JOB_ID_RE.fullmatch(key):
            return
        try:
            self._state_dir.mkdir(parents=True, exist_ok=True)
            target = self._state_dir / f"{key}.json"
            tmp = target.with_name(target.name + ".tmp")
            tmp.write_text(
                json.dumps(jsonable(payload), indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(tmp, target)
        except OSError:
            return

    def _prune_records(self) -> None:
        if self._state_dir is None:
            return
        try:
            files = sorted(
                self._state_dir.glob("*.json"),
                key=lambda path: path.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            return
        for path in files[_MAX_JOB_RECORDS:]:
            try:
                path.unlink()
            except OSError:
                pass
