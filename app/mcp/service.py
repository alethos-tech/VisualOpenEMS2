"""Tool implementations for the VisualopenEMS MCP server.

The functions here are plain Python and are unit-testable without the MCP
transport.  ``server.py`` wraps them in FastMCP tools.
"""

from __future__ import annotations

import copy
import functools
import json
import logging
import math
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable

from app.ai.diagnosis import diagnose_run as build_diagnosis
from app.ai.knowledge import (
    DEFAULT_LIMIT,
    DEFAULT_MAX_CHARS,
    MAX_MAX_CHARS,
    MIN_MAX_CHARS,
    build_knowledge_bundle,
)
from app.ai.preflight import PreflightReport, preflight
from app.ai.project_patch import apply_project_patch, parse_project_patch
from app.ai.templates import templates
from app.freecad_io.solidcraft_sweep import (
    expand_parameter_grid,
    plan_solidcraft_sweep,
    prepare_solidcraft_point,
)
from app.gui_bridge import BridgeError, GuiBridgeClient, same_path
from app.mcp.exports import (
    safe_basename,
    write_sparams_csv,
    write_sparams_json,
    z0_from_project,
    z0_from_sparams_file,
)
from app.mcp.imports import import_geometry
from app.mcp.jobs import JobManager
from app.mcp.runs import (
    _within,
    load_report_for_run,
    load_run_project,
    load_sparams_for_run,
    project_work_dir,
    resolve_run_dir,
    result_record,
    serialize_diagnosis,
    summarize_run,
    summarize_sweep,
)
from app.postproc.sparams import plot_sparams, write_touchstone
from app.mcp.serialization import fail, jsonable, ok, revision_for_project
from app.mcp.session import CreatedProject, SessionError, SessionManager
from app.models.project import Project
from app.models.sweep import SweepSpec
from app.settings import AppSettings
from app.simulation.script_gen import generate_run_script
from app.simulation.sweep import plan_sweep_runs
from app.storage.run_store import ProjectStore

logger = logging.getLogger(__name__)

_DEFAULT_SECTIONS = ["meta", "variables", "ports", "mesh", "sim", "results"]
_ALLOWED_SECTIONS = {
    "meta",
    "variables",
    "materials",
    "primitives",
    "assignments",
    "ports",
    "dumps",
    "nf2ff",
    "mesh",
    "boundary",
    "sim",
    "sweep",
    "results",
    "notes",
}
_REBUILD_OPS = {
    "set_variable",
    "remove_variable",
    "set_port",
    "add_port",
    "remove_port",
    "add_primitive",
    "update_primitive",
    "remove_primitive",
    "add_material",
    "update_material",
    "set_mesh",
    "set_nf2ff",
    "set_boundary",
}


def _serialized(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """Serialize project writes; MCP clients may issue concurrent tool calls."""

    @functools.wraps(fn)
    def wrapper(self: "McpService", *args: Any, **kwargs: Any) -> dict[str, Any]:
        with self._write_lock:
            return fn(self, *args, **kwargs)

    return wrapper


def _handle_errors(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    @functools.wraps(fn)
    def wrapper(self: "McpService", *args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return fn(self, *args, **kwargs)
        except SessionError as exc:
            return fail(exc.code, str(exc), hint=exc.hint, details=exc.details)
        except Exception as exc:  # noqa: BLE001 - never crash the transport
            logger.exception("Unhandled MCP tool error")
            return fail(
                "E_INTERNAL",
                f"{type(exc).__name__}: {exc}",
                hint="This is a bug in the MCP prototype; check the server log.",
            )

    return wrapper


def _preflight_dict(report: PreflightReport) -> dict[str, Any]:
    return {
        "ok": report.ok,
        "errors": [
            {"code": issue.code, "message": issue.message} for issue in report.errors
        ],
        "warnings": [
            {"code": issue.code, "message": issue.message}
            for issue in report.warnings
        ],
        "notes": list(report.notes),
    }


def _preflight_warnings(report: PreflightReport) -> list[dict[str, str]]:
    return [
        {"code": issue.code, "message": issue.message} for issue in report.warnings
    ]


def _mesh_summary(project: Project, target_frequency_hz: float | None) -> dict[str, Any]:
    mesh = project.mesh
    return {
        "preset": mesh.preset,
        "start_frequency_hz": mesh.start_frequency,
        "stop_frequency_hz": mesh.stop_frequency,
        "target_frequency_hz": (
            float(target_frequency_hz)
            if target_frequency_hz is not None
            else mesh.target_frequency
        ),
        "min_cellsize_mm": mesh.min_cellsize,
        "max_cellsize_mm": mesh.max_cellsize,
        "min_cellsize_z_mm": mesh.min_cellsize_z,
        "cells_per_wavelength": mesh.cells_per_wavelength,
        "dirs": mesh.dirs,
        "coord_system": mesh.coord_system,
        "manual_mesh_lines": mesh.manual_mesh_lines,
    }


def _requires_rebuild(operations: list[dict[str, Any]]) -> bool:
    for operation in operations:
        name = str(operation.get("op") or "")
        if name in _REBUILD_OPS:
            return True
        if name == "set":
            path = str(operation.get("path") or "")
            if path.startswith(
                ("mesh.", "boundary.", "nf2ff.", "ports.", "materials.", "primitives.")
            ):
                return True
    return False


def _normalize_manual(lines: Any) -> dict[str, list[float]]:
    if lines is None:
        return {}
    if not isinstance(lines, dict):
        raise SessionError("E_SCHEMA", "manual mesh lines must be an object.")
    out: dict[str, list[float]] = {}
    for axis in "xyz":
        raw = lines.get(axis)
        if raw is None:
            continue
        if not isinstance(raw, (list, tuple)):
            raise SessionError(
                "E_SCHEMA", f"manual mesh lines for {axis} must be a list."
            )
        values: list[float] = []
        for item in raw:
            try:
                value = float(item)
            except (TypeError, ValueError) as exc:
                raise SessionError(
                    "E_SCHEMA", f"manual mesh line for {axis} is not numeric: {item!r}"
                ) from exc
            if not math.isfinite(value):
                raise SessionError(
                    "E_SCHEMA", f"manual mesh line for {axis} is not finite."
                )
            values.append(value)
        if values:
            out[axis] = sorted(set(values))
    return out


def _trim_report_lines(lines: list[str], limit: int = 120) -> tuple[list[str], bool]:
    cleaned: list[str] = []
    for line in lines:
        text = str(line)
        if text.startswith("Mesh setup:"):
            continue
        if len(text) > 2000:
            text = text[:2000] + " ..."
        cleaned.append(text)
    if len(cleaned) > limit:
        return cleaned[:limit] + ["[... report truncated ...]"], True
    return cleaned, False


def _cleanup_setup_staging(store: ProjectStore) -> int:
    """Delete old uncommitted ``setup-*`` staging folders of one project."""
    removed = 0
    try:
        folders = store.list_staging()
    except OSError:
        return 0
    for path in folders:
        if not path.name.startswith("setup-"):
            continue
        try:
            store.discard(path)
            removed += 1
        except (OSError, ValueError):
            continue
    return removed


def _discard_setup_staging(store: ProjectStore, staging: Path) -> None:
    try:
        store.discard(staging)
    except (OSError, ValueError):
        pass


def _require_solver_run(run_dir: Path | str | None) -> None:
    """Refuse result tools for a setup-only run (CSX/mesh, no solver output)."""
    if run_dir is None:
        return
    manifest_path = Path(run_dir) / "manifest.json"
    if not manifest_path.is_file():
        return
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if (
        str(manifest.get("run_kind") or "") == "setup_only"
        or str(manifest.get("status") or "") == "setup"
    ):
        raise SessionError(
            "E_NO_RESULTS",
            "This run was built setup-only; the solver was not started.",
            hint=(
                "Run voems_simulation_run without mode='setup_only' to produce "
                "S-parameters, or read <run_dir>/setup_report.txt."
            ),
            details={
                "run_id": Path(run_dir).name,
                "status": "setup",
                "setup_report": str(Path(run_dir) / "setup_report.txt"),
            },
        )


class McpService:
    """Project, geometry import, mesh, solver/sweep jobs, result/export and diagnosis tools."""

    def __init__(
        self,
        manager: SessionManager,
        jobs: JobManager | None = None,
        bridge: GuiBridgeClient | None = None,
    ) -> None:
        self.manager = manager
        self._write_lock = threading.RLock()
        self._setup_lock = threading.Lock()
        self.bridge = bridge
        self.jobs = jobs or JobManager()
        self.jobs.on_project_changed = self._notify_bridge_from_job

    # --------------------------------------------------------------- live GUI
    def _bridge_status(self) -> dict[str, Any]:
        if self.bridge is None:
            return {"connected": False, "reason": "bridge disabled"}
        try:
            return self.bridge.status()
        except BridgeError as exc:
            return {
                "connected": False,
                "reason": str(exc),
                "code": exc.code,
            }
        except Exception as exc:  # noqa: BLE001 - status must not fail a tool
            return {
                "connected": False,
                "reason": f"{type(exc).__name__}: {exc}",
                "code": "E_BRIDGE",
            }

    def _bridge_guard(
        self,
        project_path: Path,
        warnings: list[str],
        *,
        writing: bool,
    ) -> None:
        status = self._bridge_status()
        if not status.get("connected"):
            return
        if not same_path(status.get("active_project"), project_path):
            return
        if status.get("dirty") is None:
            status["busy"] = str(status.get("busy") or "state_unavailable")
        busy = str(status.get("busy") or "")
        if busy:
            if writing:
                raise SessionError(
                    "E_GUI_BUSY",
                    f"The GUI is busy ({busy}) with this project.",
                    hint=(
                        "Finish or cancel the GUI operation, then retry. "
                        "Use dry_run=true for a preview."
                    ),
                    details={"gui": status},
                )
            warnings.append(
                f"GUI is busy ({busy}); this preview uses the saved file."
            )
        if bool(status.get("dirty")):
            if writing:
                raise SessionError(
                    "E_GUI_DIRTY",
                    "The GUI has unsaved changes for this project.",
                    hint=(
                        "Save or discard the changes in the GUI, then retry. "
                        "Use dry_run=true for a preview."
                    ),
                    details={"gui": status},
                )
            warnings.append(
                "GUI has unsaved changes; this preview uses the saved file."
            )
        if bool(status.get("staged_results")):
            warnings.append(
                "GUI has staged results; live reload will be skipped until "
                "they are committed or discarded."
            )

    def _bridge_reload(
        self,
        project_path: Path,
        warnings: list[str] | None = None,
    ) -> None:
        if self.bridge is None:
            return
        try:
            result = self.bridge.reload_project(project_path)
        except BridgeError:
            return
        except Exception as exc:  # noqa: BLE001
            logger.info("GUI bridge reload failed: %s", exc)
            return
        if result.get("reloaded"):
            if warnings is not None:
                warnings.append("GUI reloaded the saved project from disk.")
            return
        reason = str(result.get("reason") or "unknown")
        if reason == "not_active":
            return
        message = f"GUI did not reload: {reason}."
        if warnings is not None:
            warnings.append(message)
        else:
            logger.info(message)

    def _notify_bridge_from_job(self, project_path: Path) -> None:
        self._bridge_reload(Path(project_path))

    def _bridge_snapshot(self, path: str | Path | None = None) -> dict[str, Any]:
        if self.bridge is None:
            raise SessionError(
                "E_BRIDGE_UNAVAILABLE",
                "The live bridge is not configured.",
                hint="Start the GUI or remove --no-gui-bridge on the server.",
            )
        try:
            snapshot = self.bridge.snapshot()
        except BridgeError as exc:
            raise SessionError(
                exc.code,
                str(exc),
                hint="Open the project in the running GUI, then retry.",
            ) from exc
        if not snapshot.get("available"):
            reason = str(snapshot.get("reason") or "unavailable")
            code = "E_GUI_BUSY" if reason in {
                "simulation", "mesh_build", "modal_dialog"
            } else "E_BRIDGE"
            raise SessionError(
                code,
                f"GUI snapshot unavailable: {reason}.",
                details={"gui": snapshot},
            )
        active = str(snapshot.get("path") or "").strip()
        if not active:
            raise SessionError(
                "E_GUI_PROJECT",
                "The GUI has no saved project open.",
                hint="Save the project in the GUI, then retry with live=true.",
            )
        self.manager.resolve(active)
        if path is not None and not same_path(path, active):
            raise SessionError(
                "E_GUI_PROJECT",
                f"The GUI has a different project open: {active}",
                hint="Open the requested project in the GUI or omit live=true.",
                details={"active_project": active},
            )
        return snapshot

    def _bridge_open(
        self,
        project_path: Path,
        data: dict[str, Any],
        warnings: list[str],
    ) -> None:
        if self.bridge is None:
            warnings.append(
                "Live bridge is not configured; the project was opened headlessly."
            )
            return
        try:
            result = self.bridge.open_project(project_path)
        except BridgeError as exc:
            warnings.append(f"Live bridge unavailable: {exc}")
            return
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Live bridge failed: {type(exc).__name__}: {exc}")
            return
        data["live"] = result
        if not result.get("opened"):
            reason = str(result.get("reason") or "unknown")
            warnings.append(f"GUI did not open the project: {reason}.")

    @_handle_errors
    def bridge_status(self) -> dict[str, Any]:
        data = self._bridge_status()
        if data.get("connected"):
            # Never expose the discovery token or socket details to clients.
            public = {
                key: value
                for key, value in data.items()
                if key not in {"token", "port"}
            }
            return ok(public, next_actions=["voems_project_get"])
        return ok(
            {"connected": False, "reason": str(data.get("reason") or "")},
            next_actions=["voems_project_get"],
        )

    @_handle_errors
    def knowledge_search(
        self,
        query: str,
        limit: int = DEFAULT_LIMIT,
        max_chars: int = DEFAULT_MAX_CHARS,
        refresh: bool = False,
    ) -> dict[str, Any]:
        text = str(query or "").strip()
        if not text:
            raise SessionError(
                "E_SCHEMA",
                "query must not be empty.",
                hint="Pass a question or a few domain terms, e.g. 'lumped port PML'.",
            )
        if len(text) > 2000:
            raise SessionError(
                "E_SCHEMA",
                "query is too long (maximum 2000 characters).",
            )
        try:
            count = max(1, min(10, int(limit or DEFAULT_LIMIT)))
            chars = max(
                MIN_MAX_CHARS,
                min(MAX_MAX_CHARS, int(max_chars or DEFAULT_MAX_CHARS)),
            )
        except (TypeError, ValueError) as exc:
            raise SessionError(
                "E_SCHEMA", "limit and max_chars must be integers."
            ) from exc
        try:
            settings = AppSettings.load()
        except Exception:  # noqa: BLE001 - discovery still has sensible defaults
            settings = None
        try:
            bundle = build_knowledge_bundle(
                text,
                settings,
                max_chars=chars,
                limit=count,
                force=bool(refresh),
            )
        except Exception as exc:  # noqa: BLE001 - report a stable tool error
            raise SessionError(
                "E_KNOWLEDGE",
                f"Local knowledge search failed: {exc}",
                hint="Check the AI knowledge paths and openEMS installation.",
            ) from exc
        data = {
            "query": text,
            "enabled": bool(bundle.enabled),
            "summary": str(bundle.summary or ""),
            "hits": jsonable(list(bundle.hits)),
            "roots": list(bundle.roots),
            "versions": dict(bundle.versions),
            "indexed_files": int(bundle.indexed_files),
            "indexed_chunks": int(bundle.indexed_chunks),
            "limit": count,
            "max_chars": chars,
        }
        return ok(
            data,
            next_actions=["voems_diagnose_run", "voems_template_list"],
        )

    # ------------------------------------------------------------------ tools
    @_handle_errors
    def template_list(self) -> dict[str, Any]:
        items = []
        for tpl in templates():
            items.append(
                {
                    "id": tpl.id,
                    "title": tpl.title,
                    "description": tpl.description,
                    "parameters": [
                        {
                            "name": param.key,
                            "label": param.label,
                            "unit": param.unit,
                            "default": param.default,
                            "min": param.minimum,
                            "max": param.maximum,
                            "kind": param.kind,
                            "choices": list(param.choices),
                            "help": param.help,
                        }
                        for param in tpl.parameters
                    ],
                }
            )
        return ok(
            {"templates": items},
            next_actions=["voems_project_create"],
        )

    @_handle_errors
    @_serialized
    def project_create(
        self,
        project_dir: str,
        name: str | None = None,
        template: str = "blank",
        parameters: dict[str, Any] | None = None,
        overrides: list[dict[str, Any]] | None = None,
        set_active: bool = True,
        live: bool = False,
    ) -> dict[str, Any]:
        created: CreatedProject = self.manager.create(
            project_dir,
            name=name,
            template=template,
            parameters=parameters,
            overrides=overrides,
            set_active=set_active,
        )
        revision = revision_for_project(created.project, created.path)
        data = {
            "project_path": str(created.path),
            "template": created.template,
            "applied_parameters": created.parameters,
            "notes": created.notes,
            "summary": created.summary,
            "preflight": _preflight_dict(created.preflight),
        }
        warnings = _preflight_warnings(created.preflight)
        if live:
            self._bridge_open(created.path, data, warnings)
        return ok(
            data,
            project_id=created.project.project_id,
            revision=revision,
            warnings=warnings,
            next_actions=["voems_project_get", "voems_mesh_validate"],
        )

    @_handle_errors
    def project_open(
        self,
        path: str,
        set_active: bool = True,
        read_only: bool = False,
        live: bool = False,
    ) -> dict[str, Any]:
        project_path, project = self.manager.load(
            path,
            set_active=bool(set_active),
            read_only=bool(read_only),
        )
        revision = revision_for_project(project, project_path)
        data = {
            "project_path": str(project_path),
            "project_id": project.project_id,
            "name": project.name,
            "revision": revision,
            "counts": {
                "variables": len(project.variables),
                "materials": len(project.materials),
                "ports": len(project.ports),
                "primitives": len(project.primitives or []),
                "dumps": len(project.dumps),
            },
            "results_available": bool(project.results),
            "read_only": self.manager.is_read_only(project_path),
        }
        warnings: list[str] = []
        if live:
            self._bridge_open(project_path, data, warnings)
        return ok(
            data,
            project_id=project.project_id,
            revision=revision,
            warnings=warnings,
            next_actions=["voems_project_get"],
        )

    @_handle_errors
    def project_get(
        self,
        path: str | None = None,
        sections: list[str] | None = None,
        primitive_names: list[str] | None = None,
        max_primitives: int = 500,
        live: bool = False,
    ) -> dict[str, Any]:
        live_meta: dict[str, Any] | None = None
        if live:
            snapshot = self._bridge_snapshot(path)
            project_path = Path(str(snapshot["path"]))
            project = Project.from_dict(dict(snapshot.get("project") or {}))
            project.primitives = list(snapshot.get("primitives") or [])
            revision = revision_for_project(project, project_path)
            live_meta = {
                "source": "gui",
                "dirty": bool(snapshot.get("dirty")),
                "busy": str(snapshot.get("busy") or ""),
                "signature": str(snapshot.get("signature") or ""),
                "title": str(snapshot.get("title") or ""),
            }
        else:
            project_path, project = self.manager.load(path)
            revision = revision_for_project(project, project_path)
        selected = list(sections or _DEFAULT_SECTIONS)
        unknown = sorted(set(selected) - _ALLOWED_SECTIONS)
        if unknown:
            raise SessionError(
                "E_SCHEMA",
                f"Unknown project section(s): {', '.join(unknown)}",
                hint=f"Allowed sections: {', '.join(sorted(_ALLOWED_SECTIONS))}",
            )

        full = jsonable(project.to_dict())
        data: dict[str, Any] = {}
        for section in selected:
            if section == "meta":
                data["meta"] = {
                    "name": project.name,
                    "version": project.version,
                    "project_id": project.project_id,
                    "storage_layout": project.storage_layout,
                    "path": str(project_path),
                    "revision": revision,
                    "notes": project.notes,
                    "counts": {
                        "variables": len(project.variables),
                        "materials": len(project.materials),
                        "assignments": len(project.assignments),
                        "ports": len(project.ports),
                        "dumps": len(project.dumps),
                        "primitives": len(project.primitives or []),
                    },
                    "results_available": bool(project.results),
                }
            elif section == "primitives":
                primitives = list(project.primitives or [])
                if primitive_names:
                    wanted = {str(item).casefold() for item in primitive_names}
                    primitives = [
                        item
                        for item in primitives
                        if str(item.get("name") or "").casefold() in wanted
                    ]
                total = len(primitives)
                limit = max(1, int(max_primitives))
                truncated = total > limit
                if truncated:
                    primitives = primitives[:limit]
                data["primitives"] = jsonable(primitives)
                data["primitives_total"] = total
                data["primitives_truncated"] = truncated
            elif section == "results":
                results = dict(full.get("results") or {})
                if results.get("run_id"):
                    # Project.load resolves every results entry except "time"
                    # as a path; expose the folder name for run_id lookups.
                    results["run_id"] = Path(str(results["run_id"])).name
                data["results"] = jsonable(results)
            else:
                data[section] = full.get(section)

        if live_meta is not None:
            data["live"] = live_meta
        return ok(
            data,
            project_id=project.project_id,
            revision=revision,
            next_actions=["voems_project_patch", "voems_mesh_validate"],
        )

    @_handle_errors
    @_serialized
    def project_patch(
        self,
        operations: list[dict[str, Any]],
        path: str | None = None,
        base_revision: str | None = None,
        dry_run: bool = True,
        title: str = "MCP project change",
        summary: str = "",
        assumptions: list[str] | None = None,
        risk: str = "medium",
        save: bool = True,
        live: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(operations, list) or not operations:
            raise SessionError(
                "E_SCHEMA",
                "'operations' must be a non-empty list.",
            )
        if not dry_run and not save and not live:
            raise SessionError(
                "E_UNSUPPORTED",
                "save=false is only supported for live GUI patches.",
                hint="Use dry_run=true, save the change, or set live=true.",
            )

        bridge_warnings: list[str] = []
        snapshot: dict[str, Any] | None = None
        if live:
            snapshot = self._bridge_snapshot(path)
            if snapshot.get("busy") or snapshot.get("staged_results"):
                raise SessionError(
                    "E_GUI_BUSY",
                    "The GUI is busy or has staged results.",
                    hint="Finish the GUI work and retry.",
                    details={"gui": snapshot},
                )
            project_path = Path(str(snapshot["path"]))
            project = Project.from_dict(dict(snapshot.get("project") or {}))
            project.primitives = list(snapshot.get("primitives") or [])
            self.manager.require_writable(project_path)
            bridge_warnings.append(
                "Live mode: changes apply to the GUI memory, not to the file."
            )
        else:
            project_path, project = self.manager.load(path)
            self.manager.require_writable(project_path)
            self._bridge_guard(
                project_path, bridge_warnings, writing=not dry_run
            )
        revision_before = revision_for_project(project, project_path)
        if base_revision and str(base_revision) != revision_before:
            raise SessionError(
                "E_CONFLICT",
                "base_revision does not match the current project.",
                hint="Call voems_project_get again and rebuild the patch.",
                details={"current_revision": revision_before},
            )

        patch, errors = parse_project_patch(
            {
                "title": title,
                "summary": summary,
                "assumptions": assumptions or [],
                "risk": risk,
                "operations": operations,
            }
        )
        if patch is None:
            raise SessionError(
                "E_SCHEMA",
                "The patch is not valid.",
                details={"errors": errors},
            )

        patched, primitives, errors = apply_project_patch(
            project, project.primitives, patch, allow_full_set=False
        )
        if errors:
            raise SessionError(
                "E_VALIDATION",
                "The patch was rejected; no operation was applied.",
                details={"errors": errors},
            )
        patched.primitives = primitives
        revision_after = revision_for_project(patched, project_path)
        report = preflight(patched, primitives)
        requires_rebuild = _requires_rebuild(operations)

        data = {
            "applied": not dry_run,
            "dry_run": dry_run,
            "revision_before": revision_before,
            "revision_after": revision_after,
            "diff": patch.diff_text(project, project.primitives).splitlines(),
            "preflight": _preflight_dict(report),
            "requires_rebuild": requires_rebuild,
            "requires_rerun": True,
            "operation_count": len(operations),
        }

        if dry_run:
            if live:
                data["live"] = True
                data["saved"] = False
                data["ephemeral"] = True
            return ok(
                data,
                project_id=patched.project_id,
                revision=revision_before,
                warnings=_preflight_warnings(report) + bridge_warnings,
                next_actions=["voems_project_patch"],
            )

        if live:
            if save:
                raise SessionError(
                    "E_SCHEMA",
                    "live=true applies the patch to the GUI memory only.",
                    hint="Pass save=false and save the project in the GUI.",
                )
            assert snapshot is not None
            try:
                result = self.bridge.apply_project(
                    jsonable(patched.to_dict()),
                    jsonable(primitives),
                    str(snapshot.get("signature") or ""),
                )
            except BridgeError as exc:
                raise SessionError(
                    exc.code,
                    str(exc),
                    hint="The GUI may have closed; retry after it reconnects.",
                ) from exc
            if not result.get("applied"):
                reason = str(result.get("reason") or "unknown")
                if reason == "changed":
                    raise SessionError(
                        "E_CONFLICT",
                        "The GUI project changed while the patch was prepared.",
                        hint="Read the live project again and rebuild the patch.",
                    )
                code = "E_GUI_BUSY" if reason in {
                    "busy", "staged_results", "modal_dialog"
                } else "E_BRIDGE"
                raise SessionError(
                    code,
                    f"The GUI did not apply the patch: {reason}.",
                    details={"gui": result},
                )
            self.manager.active_path = project_path
            data.update(
                {
                    "saved": False,
                    "ephemeral": True,
                    "live": True,
                    "signature": str(result.get("signature") or ""),
                    "project_path": str(project_path),
                }
            )
            bridge_warnings.append(
                "The patch is unsaved in the GUI; save the project there to persist it."
            )
            return ok(
                data,
                project_id=patched.project_id,
                revision=revision_after,
                warnings=_preflight_warnings(report) + bridge_warnings,
                next_actions=["voems_project_get"],
            )

        try:
            patched.save(project_path)
        except Exception as exc:  # noqa: BLE001 - report the write failure
            raise SessionError(
                "E_PROJECT_INVALID",
                f"Could not save {project_path}: {exc}",
            ) from exc
        self.manager.active_path = project_path
        data["saved"] = True
        data["project_path"] = str(project_path)
        self._bridge_reload(project_path, bridge_warnings)
        return ok(
            data,
            project_id=patched.project_id,
            revision=revision_after,
            warnings=_preflight_warnings(report) + bridge_warnings,
            next_actions=(
                ["voems_mesh_validate"] if requires_rebuild else ["voems_project_get"]
            ),
        )

    @_handle_errors
    def geometry_import(
        self,
        source_path: str,
        path: str | None = None,
        format: str = "auto",
        options: dict[str, Any] | None = None,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        project_path, project = self.manager.load(path)
        self.manager.require_writable(project_path)
        bridge_warnings: list[str] = []
        self._bridge_guard(
            project_path, bridge_warnings, writing=not dry_run
        )
        source = self.manager.resolve(source_path)
        if not source.exists():
            raise SessionError(
                "E_IMPORT", f"Geometry source not found: {source}"
            )
        opts = dict(options or {})
        material = str(opts.get("material") or "copper")
        try:
            priority = int(opts.get("priority", 10))
            linear_deflection = float(opts.get("linear_deflection", 0.15))
        except (TypeError, ValueError) as exc:
            raise SessionError(
                "E_SCHEMA", "priority/linear_deflection must be numeric."
            ) from exc
        replace = bool(opts.get("replace", False))
        copy_into_project = bool(opts.get("copy_into_project", True))

        warnings: list[str] = list(bridge_warnings)
        ignored = sorted(
            set(opts)
            - {
                "material",
                "priority",
                "replace",
                "copy_into_project",
                "linear_deflection",
                "unit",
                "flip_y",
                "include_materials",
                "include_ports",
                "suggest_ports",
                "import_mode",
                "replace_ports",
                "unmapped_material",
                "infer_materials",
                "allow_missing_bodies",
                "require_excitation",
                "max_triangles_per_body",
                "sheet_thickness_mm",
                "use_primitives",
                "material_map",
                "extra_ports",
                "copy_geometry_into_project",
            }
        )
        for key in ignored:
            warnings.append(f"Option '{key}' is not implemented and was ignored.")
        for key in ("unit", "flip_y", "include_materials", "include_ports", "suggest_ports"):
            if key in opts:
                warnings.append(f"Option '{key}' is not implemented and was ignored.")

        try:
            settings = AppSettings.load()
        except Exception:  # noqa: BLE001 - STL/OBJ do not need FreeCAD
            settings = None
        freecad_cmd = str(getattr(settings, "freecad_cmd", "") or "")

        work_dir = project_work_dir(project_path)
        work_dir.mkdir(parents=True, exist_ok=True)
        stem = source.stem or source.name or "geometry"
        if dry_run:
            mesh_dir = Path(tempfile.mkdtemp(prefix="voems_import_"))
            copy_flag = False
        else:
            mesh_dir = work_dir / "geometry" / f"{stem}_meshes"
            mesh_dir.mkdir(parents=True, exist_ok=True)
            copy_flag = copy_into_project

        solidcraft_options = {
            key: opts[key]
            for key in (
                "import_mode",
                "replace_ports",
                "unmapped_material",
                "infer_materials",
                "allow_missing_bodies",
                "require_excitation",
                "max_triangles_per_body",
                "sheet_thickness_mm",
                "use_primitives",
                "material_map",
                "extra_ports",
                "copy_geometry_into_project",
            )
            if key in opts
        }
        try:
            result = import_geometry(
                project,
                source,
                requested_format=format,
                material=material,
                priority=priority,
                replace=replace,
                copy_into_project=copy_flag,
                geometry_root=work_dir / "geometry",
                mesh_dir=mesh_dir,
                freecad_cmd=freecad_cmd,
                linear_deflection=linear_deflection,
                solidcraft_options=solidcraft_options,
            )
        finally:
            if dry_run:
                shutil.rmtree(mesh_dir, ignore_errors=True)

        report = preflight(result.project, result.primitives)
        revision_before = revision_for_project(project, project_path)
        revision_after = revision_for_project(result.project, project_path)
        warnings.extend(result.warnings)
        data = {
            "imported_objects": result.imported_objects,
            "geometry_file": str(result.geometry_file.path),
            "mesh_paths": list(result.mesh_paths),
            "revision_before": revision_before,
            "revision_after": revision_after,
            "preflight": _preflight_dict(report),
            "dry_run": bool(dry_run),
            "source": str(source),
        }
        if dry_run:
            return ok(
                data,
                project_id=result.project.project_id,
                revision=revision_before,
                warnings=warnings,
                next_actions=["voems_geometry_import"],
            )

        try:
            result.project.save(project_path)
        except Exception as exc:  # noqa: BLE001
            raise SessionError(
                "E_PROJECT_INVALID",
                f"Could not save {project_path}: {exc}",
            ) from exc
        self.manager.active_path = project_path
        data["saved"] = True
        self._bridge_reload(project_path, warnings)
        return ok(
            data,
            project_id=result.project.project_id,
            revision=revision_after,
            warnings=warnings,
            next_actions=["voems_mesh_validate", "voems_project_get"],
        )

    @_handle_errors
    def mesh_validate(
        self,
        path: str | None = None,
        level: str = "structural",
        include_suggestions: bool = True,
        target_frequency_hz: float | None = None,
    ) -> dict[str, Any]:
        level = str(level or "structural").strip().lower()
        if level not in {"structural", "build"}:
            raise SessionError(
                "E_SCHEMA",
                f"Unknown mesh validation level: {level}",
                hint="Use 'structural' or 'build'.",
            )
        project_path, project = self.manager.load(path)
        revision = revision_for_project(project, project_path)
        primitives = list(project.primitives or [])
        report = preflight(project, primitives)
        data: dict[str, Any] = {
            "preflight": _preflight_dict(report),
            "mesh": _mesh_summary(project, target_frequency_hz),
            "suggestions": [],
        }

        if level == "structural":
            data["notes"] = [
                "Structural check only. Use level='build' for easyMesh and "
                "critical-cell suggestions."
            ]
            return ok(
                data,
                project_id=project.project_id,
                revision=revision,
                warnings=_preflight_warnings(report),
                next_actions=["voems_project_patch"],
            )

        build_project = copy.deepcopy(project)
        if target_frequency_hz is not None:
            build_project.mesh.target_frequency = float(target_frequency_hz)
        build_primitives = copy.deepcopy(primitives)
        try:
            from app.meshing.build_task import build_mesh_and_validate
        except Exception as exc:  # noqa: BLE001 - optional solver stack
            raise SessionError(
                "E_ENGINE",
                f"Mesh build is unavailable: {exc}",
                hint="Run the server in an environment with openEMS, CSXCAD and easyMesh.",
            ) from exc

        try:
            with tempfile.TemporaryDirectory(prefix="voems_mcp_mesh_") as work_dir:
                result = build_mesh_and_validate(
                    build_project,
                    build_primitives,
                    work_dir,
                    build_mesh=True,
                )
        except (ImportError, ModuleNotFoundError) as exc:
            raise SessionError(
                "E_ENGINE",
                f"Mesh build is unavailable: {exc}",
                hint="Run the server in an environment with openEMS, CSXCAD and easyMesh.",
            ) from exc
        except Exception as exc:  # noqa: BLE001 - mesh failures are expected
            raise SessionError(
                "E_MESH",
                f"Mesh build failed: {exc}",
                hint="Read the preflight errors and the mesh report.",
            ) from exc

        lines, truncated = _trim_report_lines(list(result.lines))
        timing = jsonable(result.timing)
        cells_total = getattr(result.timing, "cells_total", None)
        if cells_total is not None:
            data["mesh"]["cells_total"] = int(cells_total)
        data["mesh"]["timing"] = timing
        data["report_lines"] = lines
        data["report_truncated"] = truncated
        if include_suggestions:
            data["suggestions"] = jsonable(result.critical_cells)
        data["notes"] = [
            "easyMesh build only; no openEMS solver run was started."
        ]
        return ok(
            data,
            project_id=project.project_id,
            revision=revision,
            warnings=_preflight_warnings(report),
            next_actions=["voems_project_patch", "voems_project_get"],
        )

    @_handle_errors
    def mesh_refine(
        self,
        path: str | None = None,
        mode: str = "auto",
        lines: dict[str, list[float]] | None = None,
        replace: bool = False,
        dry_run: bool = True,
        include_ports: bool = True,
        max_gap_mm: float = 2.0,
        lines_per_gap: int = 3,
    ) -> dict[str, Any]:
        project_path, project = self.manager.load(path)
        self.manager.require_writable(project_path)
        bridge_warnings: list[str] = []
        self._bridge_guard(
            project_path, bridge_warnings, writing=not dry_run
        )
        project = copy.deepcopy(project)
        primitives = list(project.primitives or [])
        revision_before = revision_for_project(project, project_path)
        mode_text = str(mode or "auto").strip().lower()
        if mode_text not in {"auto", "manual"}:
            raise SessionError(
                "E_SCHEMA", "mode must be 'auto' or 'manual'."
            )
        if float(max_gap_mm) <= 0 or int(lines_per_gap) < 1:
            raise SessionError(
                "E_SCHEMA", "max_gap_mm must be > 0 and lines_per_gap >= 1."
            )

        existing = _normalize_manual(project.mesh.manual_mesh_lines)
        manual = {} if replace else copy.deepcopy(existing)
        suggestions = []
        added = 0

        if mode_text == "manual":
            requested = _normalize_manual(lines or {})
            for axis, values in requested.items():
                target = manual.setdefault(axis, [])
                for value in values:
                    if not any(abs(value - old) < 1e-12 for old in target):
                        target.append(value)
                        added += 1
            manual = _normalize_manual(manual)
        else:
            if replace:
                # Build the suggestions from the automatic grid, not from the
                # manual lines we are about to replace.
                project.mesh.manual_mesh_lines = None
            try:
                from app.meshing.build_task import build_mesh_and_validate
                from app.meshing.gap_refine import (
                    apply_gap_suggestions,
                    audit_metal_gaps,
                )
                from app.meshing.preview import mesh_lines_from_csx
            except Exception as exc:  # noqa: BLE001
                raise SessionError(
                    "E_ENGINE",
                    f"Mesh refinement is unavailable: {exc}",
                    hint="Run the server in an environment with openEMS, CSXCAD and easyMesh.",
                ) from exc
            try:
                with tempfile.TemporaryDirectory(prefix="voems_mcp_refine_") as tmp:
                    result = build_mesh_and_validate(
                        project, primitives, tmp, build_mesh=True
                    )
            except (ImportError, ModuleNotFoundError) as exc:
                raise SessionError(
                    "E_ENGINE",
                    f"Mesh refinement is unavailable: {exc}",
                    hint="Run the server in an environment with openEMS, CSXCAD and easyMesh.",
                ) from exc
            except Exception as exc:  # noqa: BLE001
                raise SessionError(
                    "E_MESH",
                    f"Mesh build for gap refinement failed: {exc}",
                    hint="Read the mesh report or fix the preflight errors.",
                ) from exc
            try:
                lines_map = result.auto_mesh_lines or mesh_lines_from_csx(result.csx)
                unit_m = project.mesh.unit_to_meters()
                suggestions = audit_metal_gaps(
                    result.csx,
                    lines=lines_map,
                    max_gap_units=float(max_gap_mm) * 1e-3 / unit_m,
                    lines_per_gap=int(lines_per_gap),
                    include_ports=bool(include_ports),
                )
                added = apply_gap_suggestions(manual, suggestions)
                manual = _normalize_manual(manual)
            except Exception as exc:  # noqa: BLE001
                raise SessionError(
                    "E_MESH",
                    f"Gap audit failed: {exc}",
                    hint="Inspect the mesh report or use mode='manual'.",
                ) from exc

        project.mesh.manual_mesh_lines = manual or None
        report = preflight(project, primitives)
        revision_after = revision_for_project(project, project_path)
        data = {
            "mode": mode_text,
            "added": int(added),
            "line_count": sum(len(values) for values in manual.values()),
            "manual_mesh_lines": manual,
            "suggestions": [item.to_dict() for item in suggestions],
            "revision_before": revision_before,
            "revision_after": revision_after,
            "preflight": _preflight_dict(report),
            "requires_rebuild": True,
            "dry_run": bool(dry_run),
        }
        if dry_run:
            return ok(
                data,
                project_id=project.project_id,
                revision=revision_before,
                warnings=_preflight_warnings(report) + bridge_warnings,
                next_actions=["voems_mesh_refine"],
            )

        try:
            project.save(project_path)
        except Exception as exc:  # noqa: BLE001
            raise SessionError(
                "E_PROJECT_INVALID",
                f"Could not save {project_path}: {exc}",
            ) from exc
        self.manager.active_path = project_path
        data["saved"] = True
        self._bridge_reload(project_path, bridge_warnings)
        return ok(
            data,
            project_id=project.project_id,
            revision=revision_after,
            warnings=_preflight_warnings(report) + bridge_warnings,
            next_actions=["voems_mesh_validate", "voems_project_get"],
        )

    # --------------------------------------------------------------- run tools
    def _run_setup_only(
        self,
        project_path: Path,
        project: Project,
        primitives: list[dict],
        report: PreflightReport,
        *,
        commit: bool,
        label: str,
        extra_warnings: list[str] | None = None,
    ) -> dict[str, Any]:
        work_dir = project_work_dir(project_path)
        work_dir.mkdir(parents=True, exist_ok=True)
        store = ProjectStore(work_dir)
        cleanup_warnings: list[str] = []
        live_warnings: list[str] = []
        removed = _cleanup_setup_staging(store)
        if removed:
            cleanup_warnings.append(
                f"Removed {removed} old uncommitted setup staging folder(s)."
            )
        staging = store.new_staging("setup")
        revision_before = revision_for_project(project, project_path)
        try:
            project.save(staging / "project_copy.json")
            from app.meshing.build_task import build_mesh_and_validate
        except Exception as exc:  # noqa: BLE001
            _discard_setup_staging(store, staging)
            raise SessionError(
                "E_ENGINE",
                f"Setup build is unavailable: {exc}",
                hint="Run the server in an environment with openEMS, CSXCAD and easyMesh.",
            ) from exc
        try:
            result = build_mesh_and_validate(
                project, primitives, staging, build_mesh=True
            )
        except (ImportError, ModuleNotFoundError) as exc:
            _discard_setup_staging(store, staging)
            raise SessionError(
                "E_ENGINE",
                f"Setup build is unavailable: {exc}",
                hint="Run the server in an environment with openEMS, CSXCAD and easyMesh.",
            ) from exc
        except Exception as exc:  # noqa: BLE001
            _discard_setup_staging(store, staging)
            raise SessionError(
                "E_MESH",
                f"Setup build failed: {exc}",
                hint="Read the mesh report or fix the preflight errors.",
            ) from exc

        lines, truncated = _trim_report_lines(list(result.lines))
        timing = jsonable(result.timing)
        cells_total = getattr(result.timing, "cells_total", None)
        setup_payload = {
            "kind": "setup_only",
            "cells_total": int(cells_total) if cells_total is not None else None,
            "timing": timing,
            "report_lines": lines,
            "report_truncated": truncated,
            "project_revision": revision_before,
        }
        (staging / "setup.json").write_text(
            json.dumps(setup_payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        (staging / "setup_report.txt").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )

        run_dir = staging
        revision_after = revision_before
        if commit:
            metadata = {
                "project_id": str(project.project_id or ""),
                "project_name": str(project.name or ""),
                "status": "setup",
                "source": str(staging),
                "run_kind": "setup_only",
                "label": label,
                "project_revision": revision_before,
            }
            run_dir = store.commit(staging, kind="run", metadata=metadata)
            fresh = Project.load(project_path)
            fresh.results = result_record(work_dir, run_dir, status="setup")
            fresh.save(project_path)
            revision_after = revision_for_project(fresh, project_path)
            self._bridge_reload(project_path, live_warnings)

        csx = run_dir / "csx.xml"
        return ok(
            {
                "run_id": run_dir.name,
                "run_dir": str(run_dir),
                "committed": bool(commit),
                "cells_total": setup_payload["cells_total"],
                "timing": timing,
                "report_lines": lines,
                "report_truncated": truncated,
                "csx_xml": str(csx) if csx.is_file() else "",
                "project_revision": revision_after,
            },
            project_id=project.project_id,
            revision=revision_after,
            warnings=_preflight_warnings(report)
            + list(extra_warnings or [])
            + cleanup_warnings
            + live_warnings,
            next_actions=["voems_mesh_validate", "voems_project_get"],
        )

    @_handle_errors
    def simulation_run(
        self,
        confirm: bool = False,
        path: str | None = None,
        mode: str = "full",
        threads: int = 0,
        end_criteria: float | None = None,
        max_timesteps: int | None = None,
        cleanup: bool = False,
        commit: bool = True,
        label: str = "",
        force: bool = False,
    ) -> dict[str, Any]:
        if not confirm:
            raise SessionError(
                "E_CONFIRMATION_REQUIRED",
                "Starting a solver run requires confirm=true.",
                hint="Show the user what will run, then repeat with confirm=true.",
            )
        mode_text = str(mode or "full").strip().lower()
        if mode_text not in {"full", "setup_only"}:
            raise SessionError(
                "E_SCHEMA",
                f"Unknown simulation mode: {mode_text}",
                hint="Use mode='full' or mode='setup_only'.",
            )

        project_path, project = self.manager.load(path)
        self.manager.require_writable(project_path)
        bridge_warnings: list[str] = []
        self._bridge_guard(project_path, bridge_warnings, writing=True)
        project = copy.deepcopy(project)
        if threads is not None:
            project.sim.num_threads = max(0, int(threads))
        if end_criteria is not None:
            project.sim.end_criteria = float(end_criteria)
        if max_timesteps is not None:
            project.sim.max_timesteps = int(max_timesteps)
        primitives = list(project.primitives or [])
        report = preflight(project, primitives)
        if not report.ok and not force:
            raise SessionError(
                "E_PREFLIGHT",
                "The structural preflight found errors; the run was not started.",
                hint="Fix the errors or pass force=true to override.",
                details={"preflight": _preflight_dict(report)},
            )
        if mode_text == "setup_only":
            ignored = []
            if int(threads or 0) != 0:
                ignored.append("threads")
            if end_criteria is not None:
                ignored.append("end_criteria")
            if max_timesteps is not None:
                ignored.append("max_timesteps")
            if cleanup:
                ignored.append("cleanup")
            warnings = list(bridge_warnings)
            if ignored:
                warnings.append(
                    "setup_only ignores " + ", ".join(ignored) + "."
                )
            with self._setup_lock:
                return self._run_setup_only(
                    project_path,
                    project,
                    primitives,
                    report,
                    commit=bool(commit),
                    label=str(label or ""),
                    extra_warnings=warnings,
                )

        try:
            settings = AppSettings.load()
        except Exception as exc:  # noqa: BLE001 - missing/broken settings file
            raise SessionError(
                "E_ENGINE",
                f"Could not load the application settings: {exc}",
                hint="Start the GUI once or check app_settings.json.",
            ) from exc
        python = Path(str(settings.simulation_python or "").strip())
        if not python.is_file():
            raise SessionError(
                "E_ENGINE",
                f"Simulation Python not found: {python or '(empty)'}",
                hint="Set Tools -> Settings -> Paths -> Simulation Python in the app.",
            )

        busy = self.jobs.busy_for(project_path)
        if busy is not None:
            raise SessionError(
                "E_BUSY",
                "A simulation is already running for this project.",
                hint="Wait for the job or cancel it first.",
                details={"job_id": busy.job_id},
            )

        work_dir = project_work_dir(project_path)
        work_dir.mkdir(parents=True, exist_ok=True)
        store = ProjectStore(work_dir)
        staging = store.new_staging("run")
        try:
            script = generate_run_script(project, project_path, staging, primitives)
        except Exception as exc:  # noqa: BLE001 - invalid project for a run
            try:
                store.discard(staging)
            except Exception:  # noqa: BLE001
                pass
            raise SessionError(
                "E_PREFLIGHT",
                f"Could not generate the run script: {exc}",
                hint="Check the ports, mesh and geometry.",
            ) from exc

        revision = revision_for_project(project, project_path)
        try:
            job = self.jobs.start(
                project_path=project_path,
                project=project,
                work_dir=work_dir,
                staging=staging,
                script_path=script,
                settings=settings,
                label=str(label or ""),
                commit=bool(commit),
                project_revision=revision,
            )
        except Exception:
            try:
                store.discard(staging)
            except Exception:  # noqa: BLE001 - keep the original error
                pass
            raise
        warnings = _preflight_warnings(report) + bridge_warnings
        if cleanup:
            warnings.append(
                {
                    "code": "W_IGNORED",
                    "message": "cleanup is not implemented in Phase 1; run artifacts are kept.",
                }
            )
        return ok(
            {
                "job_id": job.job_id,
                "run_id": job.run_id,
                "state": job.state,
                "project_revision": revision,
                "started_at": job.started_at,
                "preflight": _preflight_dict(report),
            },
            project_id=project.project_id,
            revision=revision,
            warnings=warnings,
            next_actions=["voems_job_status"],
        )

    @_handle_errors
    def sweep_run(
        self,
        confirm: bool = False,
        path: str | None = None,
        target_kind: str = "variable",
        target: str = "",
        values: list[float] | None = None,
        full_smatrix: bool = True,
        collect_nf2ff: bool = False,
        collect_fields: bool = False,
        stop_on_error: bool = False,
        commit: bool = True,
        label: str = "",
        force: bool = False,
    ) -> dict[str, Any]:
        if not confirm:
            raise SessionError(
                "E_CONFIRMATION_REQUIRED",
                "Starting a sweep requires confirm=true.",
                hint="Show the user what will run, then repeat with confirm=true.",
            )
        try:
            numeric_values = [float(value) for value in (values or [])]
        except (TypeError, ValueError) as exc:
            raise SessionError(
                "E_SCHEMA", "values must be a list of numbers."
            ) from exc
        if not numeric_values:
            raise SessionError("E_SCHEMA", "values must not be empty.")
        kind = str(target_kind or "variable").strip().lower()
        if kind not in {"variable", "port_phase"}:
            raise SessionError(
                "E_SCHEMA", "target_kind must be 'variable' or 'port_phase'."
            )
        name = str(target or "").strip()
        if not name:
            raise SessionError("E_SCHEMA", "target must name a variable or port.")

        project_path, project = self.manager.load(path)
        self.manager.require_writable(project_path)
        bridge_warnings: list[str] = []
        self._bridge_guard(project_path, bridge_warnings, writing=True)
        project = copy.deepcopy(project)
        spec = SweepSpec(
            enabled=True,
            target_kind=kind,
            target=name,
            values=numeric_values,
            full_smatrix=bool(full_smatrix),
            collect_nf2ff=bool(collect_nf2ff),
            collect_fields=bool(collect_fields),
            stop_on_error=bool(stop_on_error),
        )
        if kind == "port_phase" and not spec.collect_nf2ff:
            raise SessionError(
                "E_VALIDATION",
                "A port-phase sweep needs NF2FF.",
                hint="Set collect_nf2ff=true; S-parameters do not change with phase.",
            )

        primitives = list(project.primitives or [])
        report = preflight(project, primitives)
        if not report.ok and not force:
            raise SessionError(
                "E_PREFLIGHT",
                "The structural preflight found errors; the sweep was not started.",
                hint="Fix the errors or pass force=true to override.",
                details={"preflight": _preflight_dict(report)},
            )
        try:
            settings = AppSettings.load()
        except Exception as exc:  # noqa: BLE001
            raise SessionError(
                "E_ENGINE",
                f"Could not load the application settings: {exc}",
                hint="Start the GUI once or check app_settings.json.",
            ) from exc
        python = Path(str(settings.simulation_python or "").strip())
        if not python.is_file():
            raise SessionError(
                "E_ENGINE",
                f"Simulation Python not found: {python or '(empty)'}",
                hint="Set Tools -> Settings -> Paths -> Simulation Python in the app.",
            )

        busy = self.jobs.busy_for(project_path)
        if busy is not None:
            raise SessionError(
                "E_BUSY",
                "A simulation is already running for this project.",
                hint="Wait for the job or cancel it first.",
                details={"job_id": busy.job_id},
            )

        work_dir = project_work_dir(project_path)
        work_dir.mkdir(parents=True, exist_ok=True)
        store = ProjectStore(work_dir)
        staging = store.new_staging("run")
        try:
            points, steps = plan_sweep_runs(project, primitives, staging, spec)
        except Exception as exc:  # noqa: BLE001 - invalid sweep definition
            try:
                store.discard(staging)
            except Exception:  # noqa: BLE001
                pass
            raise SessionError(
                "E_VALIDATION",
                f"Sweep planning failed: {exc}",
                hint="Check the target name, values and ports.",
            ) from exc
        if not steps:
            try:
                store.discard(staging)
            except Exception:  # noqa: BLE001
                pass
            raise SessionError("E_VALIDATION", "The sweep has no run steps.")

        revision = revision_for_project(project, project_path)
        try:
            job = self.jobs.start_sweep(
                project_path=project_path,
                project=project,
                work_dir=work_dir,
                staging=staging,
                settings=settings,
                spec=spec,
                points=points,
                steps=steps,
                label=str(label or ""),
                commit=bool(commit),
                project_revision=revision,
            )
        except Exception:
            try:
                store.discard(staging)
            except Exception:  # noqa: BLE001
                pass
            raise
        return ok(
            {
                "job_id": job.job_id,
                "run_id": job.run_id,
                "state": job.state,
                "point_count": len(points),
                "step_count": len(steps),
                "spec": {
                    "target_kind": kind,
                    "target": name,
                    "values": numeric_values,
                    "full_smatrix": bool(full_smatrix),
                    "collect_nf2ff": bool(collect_nf2ff),
                    "collect_fields": bool(collect_fields),
                    "stop_on_error": bool(stop_on_error),
                },
                "project_revision": revision,
                "started_at": job.started_at,
                "preflight": _preflight_dict(report),
            },
            project_id=project.project_id,
            revision=revision,
            warnings=_preflight_warnings(report) + bridge_warnings,
            next_actions=["voems_job_status"],
        )

    @_handle_errors
    def solidcraft_sweep(
        self,
        confirm: bool = False,
        package: str = "",
        path: str | None = None,
        design: str | None = None,
        points: list[dict[str, Any]] | None = None,
        parameters: dict[str, list[float]] | None = None,
        setup_only: bool = False,
        collect_nf2ff: bool = False,
        collect_fields: bool = False,
        stop_on_error: bool = True,
        tolerance: float = 0.0005,
        label: str = "",
    ) -> dict[str, Any]:
        """Plan a Solidcraft parameter sweep; confirm=true starts the solver job."""
        package_text = str(package or "").strip()
        if not package_text:
            raise SessionError(
                "E_SCHEMA",
                "package must point to a Solidcraft snapshot handoff package.",
            )
        if points and parameters:
            raise SessionError(
                "E_SCHEMA", "pass either points or parameters, not both."
            )
        if not points and not parameters:
            raise SessionError(
                "E_SCHEMA",
                "pass points (list of parameter objects) or parameters "
                "(name -> list of values).",
            )
        package_path = self.manager.resolve(package_text)
        project_path, project = self.manager.load(path)
        self.manager.require_writable(project_path)
        bridge_warnings: list[str] = []
        self._bridge_guard(project_path, bridge_warnings, writing=True)
        project = copy.deepcopy(project)

        point_input: list[dict[str, Any]] | list[tuple[dict[str, float], str]]
        if parameters:
            try:
                grid = expand_parameter_grid(parameters)
            except (TypeError, ValueError) as exc:
                raise SessionError("E_SCHEMA", str(exc)) from exc
            point_input = [
                (
                    values,
                    ", ".join(f"{key}={value:g}" for key, value in values.items()),
                )
                for values in grid
            ]
        else:
            point_input = list(points or [])

        design_path = self.manager.resolve(design) if design else None
        nominal_out = project_work_dir(project_path) / "solidcraft-sweep-plan"
        try:
            plan = plan_solidcraft_sweep(
                package_path,
                nominal_out,
                point_input,
                design=design_path,
                tolerance=float(tolerance),
                collect_nf2ff=bool(collect_nf2ff),
                collect_fields=bool(collect_fields),
                stop_on_error=bool(stop_on_error),
            )
            plan.design = self.manager.resolve(plan.design)
        except (TypeError, ValueError) as exc:
            raise SessionError(
                "E_VALIDATION",
                f"Solidcraft sweep planning failed: {exc}",
                hint="Check the package mode (snapshot), design and points.",
            ) from exc

        point_data = [
            {
                "index": point.index,
                "label": point.label,
                "values": dict(point.values),
                "status": point.status,
            }
            for point in plan.points
        ]
        spec_data = {
            "design": str(plan.design),
            "package": str(plan.package),
            "target": plan.spec.target,
            "target_kind": plan.spec.target_kind,
            "parameters": dict(plan.spec.parameters),
            "point_count": len(plan.points),
            "collect_nf2ff": bool(collect_nf2ff),
            "collect_fields": bool(collect_fields),
            "stop_on_error": bool(stop_on_error),
        }
        if setup_only:
            work_dir = project_work_dir(project_path)
            store = ProjectStore(work_dir)
            staging = store.new_staging("setup")
            prepared = 0
            failed = 0
            items: list[dict[str, Any]] = []
            plan = plan_solidcraft_sweep(
                package_path,
                staging,
                point_input,
                design=plan.design,
                tolerance=float(tolerance),
                collect_nf2ff=bool(collect_nf2ff),
                collect_fields=bool(collect_fields),
                stop_on_error=bool(stop_on_error),
            )
            for point in plan.points:
                try:
                    script = prepare_solidcraft_point(
                        plan,
                        point,
                        base_project=project,
                        import_options=(
                            project.solidcraft.import_options()
                            if project.solidcraft.source
                            else None
                        ),
                    )
                except Exception as exc:  # noqa: BLE001 - report all points
                    point.status = "failed"
                    point.error = str(exc)
                    failed += 1
                    items.append(
                        {
                            "index": point.index,
                            "label": point.label,
                            "values": dict(point.values),
                            "status": "failed",
                            "error": str(exc),
                        }
                    )
                    continue
                prepared += 1
                items.append(
                    {
                        "index": point.index,
                        "label": point.label,
                        "values": dict(point.values),
                        "status": "prepared",
                        "script": str(script),
                        "project": str(point.project_path),
                    }
                )
            return ok(
                {
                    "planned": True,
                    "setup_only": True,
                    "staging": str(staging),
                    "prepared": prepared,
                    "failed": failed,
                    "points": items,
                    "spec": spec_data,
                },
                project_id=project.project_id,
                warnings=bridge_warnings,
                next_actions=["voems_solidcraft_sweep"],
            )

        if not confirm:
            return ok(
                {
                    "planned": True,
                    "requires_confirmation": True,
                    "point_count": len(plan.points),
                    "points": point_data,
                    "spec": spec_data,
                },
                project_id=project.project_id,
                warnings=(
                    bridge_warnings
                    + [
                        "No solver was started. Repeat with confirm=true "
                        "to run the sweep."
                    ]
                ),
                next_actions=["voems_solidcraft_sweep"],
            )

        try:
            settings = AppSettings.load()
        except Exception as exc:  # noqa: BLE001
            raise SessionError(
                "E_ENGINE",
                f"Could not load the application settings: {exc}",
                hint="Start the GUI once or check app_settings.json.",
            ) from exc
        python = Path(str(settings.simulation_python or "").strip())
        if not python.is_file():
            raise SessionError(
                "E_ENGINE",
                f"Simulation Python not found: {python or '(empty)'}",
                hint="Set Tools -> Settings -> Paths -> Simulation Python in the app.",
            )
        busy = self.jobs.busy_for(project_path)
        if busy is not None:
            raise SessionError(
                "E_BUSY",
                "A simulation is already running for this project.",
                hint="Wait for the job or cancel it first.",
                details={"job_id": busy.job_id},
            )

        work_dir = project_work_dir(project_path)
        work_dir.mkdir(parents=True, exist_ok=True)
        store = ProjectStore(work_dir)
        staging = store.new_staging("run")
        try:
            plan = plan_solidcraft_sweep(
                package_path,
                staging,
                point_input,
                design=plan.design,
                tolerance=float(tolerance),
                collect_nf2ff=bool(collect_nf2ff),
                collect_fields=bool(collect_fields),
                stop_on_error=bool(stop_on_error),
            )
            import_options = (
                project.solidcraft.import_options()
                if project.solidcraft.source
                else None
            )
            revision = revision_for_project(project, project_path)
            job = self.jobs.start_solidcraft_sweep(
                project_path=project_path,
                project=project,
                work_dir=work_dir,
                staging=staging,
                settings=settings,
                spec=plan.spec,
                points=plan.points,
                steps=plan.steps,
                plan=plan,
                import_options=import_options,
                freecad_cmd=str(settings.freecad_cmd or ""),
                label=str(label or ""),
                commit=True,
                project_revision=revision,
            )
        except SessionError:
            try:
                store.discard(staging)
            except Exception:  # noqa: BLE001
                pass
            raise
        except Exception as exc:  # noqa: BLE001
            try:
                store.discard(staging)
            except Exception:  # noqa: BLE001
                pass
            raise SessionError(
                "E_VALIDATION",
                f"Solidcraft sweep could not be started: {exc}",
            ) from exc
        return ok(
            {
                "job_id": job.job_id,
                "run_id": job.run_id,
                "state": job.state,
                "point_count": len(plan.points),
                "points": point_data,
                "spec": spec_data,
                "project_revision": revision,
                "started_at": job.started_at,
            },
            project_id=project.project_id,
            revision=revision,
            warnings=bridge_warnings,
            next_actions=["voems_job_status"],
        )

    @_handle_errors
    def job_status(
        self,
        job_id: str,
        wait_s: float = 0.0,
        include_log: bool = False,
        log_lines: int = 40,
    ) -> dict[str, Any]:
        job = self.jobs.get(job_id)
        wait = max(0.0, min(120.0, float(wait_s)))
        if wait:
            job.done_event.wait(wait)
        data = job.status_dict(include_log=include_log, log_lines=log_lines)
        state = data["state"]
        if state in ("queued", "running", "cancelling"):
            next_actions = ["voems_job_status"]
        elif state == "cancelled":
            next_actions = ["voems_simulation_run"]
        else:
            next_actions = ["voems_results_summary", "voems_diagnose_run"]
        return ok(
            data,
            project_id=data.get("project_id") or None,
            next_actions=next_actions,
        )

    @_handle_errors
    def job_cancel(self, job_id: str, grace_s: float = 5.0) -> dict[str, Any]:
        job = self.jobs.get(job_id)
        if job.state in ("done", "failed", "cancelled"):
            raise SessionError(
                "E_JOB_FINISHED",
                f"Job is already {job.state}.",
                details={"state": job.state},
            )
        job.cancel(max(0.0, min(30.0, float(grace_s))))
        data = job.status_dict()
        return ok(
            data,
            project_id=data.get("project_id") or None,
            next_actions=["voems_job_status"],
        )

    @_handle_errors
    def results_summary(
        self,
        path: str | None = None,
        job_id: str | None = None,
        run_id: str | None = None,
        frequency_range_hz: list[float] | None = None,
        ports: list[str] | None = None,
        include_nf2ff: bool = True,
        include_series: bool = False,
    ) -> dict[str, Any]:
        job = None
        if not run_id and job_id:
            job = self.jobs.get(job_id)
            if path is None:
                path = str(self.manager.project_file(job.project_path))
        project_path, project = self.manager.load(path)
        work_dir = project_work_dir(project_path)
        band: tuple[float, float] | None = None
        if frequency_range_hz is not None:
            if len(frequency_range_hz) != 2:
                raise SessionError(
                    "E_SCHEMA",
                    "frequency_range_hz must be [low_hz, high_hz].",
                )
            band = (float(frequency_range_hz[0]), float(frequency_range_hz[1]))

        run_dir: Path | None = None
        if run_id:
            run_dir = resolve_run_dir(project, work_dir, run_id)
            if run_dir is None:
                raise SessionError(
                    "E_RUN_NOT_FOUND",
                    f"Run not found: {run_id}",
                )
        elif job_id:
            assert job is not None
            if job.state in ("queued", "running", "cancelling"):
                raise SessionError(
                    "E_BUSY",
                    f"Job is still {job.state}.",
                    hint="Poll voems_job_status until the job finishes.",
                    details={"state": job.state},
                )
            run_dir = Path(job.run_dir) if job.run_dir else None
            if run_dir is None:
                raise SessionError(
                    "E_NO_RESULTS",
                    "The job has no result folder.",
                    hint="A cancelled job has no results; run the simulation again.",
                )
        else:
            run_dir = resolve_run_dir(project, work_dir, None)
            if run_dir is None:
                raise SessionError(
                    "E_NO_RESULTS",
                    "No committed run found for this project.",
                    hint="Run voems_simulation_run or pass a run_id.",
                )

        _require_solver_run(run_dir)
        data = summarize_run(
            project,
            run_dir,
            include_nf2ff=bool(include_nf2ff),
            include_series=bool(include_series),
            band_hz=band,
        )
        if job_id and not run_id and job is not None:
            data["run_id"] = job.run_id
        if ports:
            wanted = {str(port).casefold() for port in ports}

            def _filter_sparams(sparams: dict[str, Any]) -> dict[str, Any]:
                sparams["summary"] = [
                    item
                    for item in sparams.get("summary", [])
                    if str(item.get("port") or "").casefold() in wanted
                ]
                sparams["transmission"] = [
                    item
                    for item in sparams.get("transmission", [])
                    if str(item.get("from") or "").casefold() in wanted
                    or str(item.get("to") or "").casefold() in wanted
                ]
                return sparams

            if data.get("sweep"):
                for point in data["sweep"].get("points", []):
                    point["sparams"] = _filter_sparams(point.get("sparams") or {})
            else:
                data["sparams"] = _filter_sparams(data.get("sparams") or {})
        return ok(
            data,
            project_id=project.project_id,
            revision=revision_for_project(project, project_path),
            next_actions=["voems_diagnose_run"],
        )

    @_handle_errors
    def results_export(
        self,
        path: str | None = None,
        job_id: str | None = None,
        run_id: str | None = None,
        format: str = "touchstone",
        output_dir: str | None = None,
        basename: str = "sparams",
    ) -> dict[str, Any]:
        job = None
        if not run_id and job_id:
            job = self.jobs.get(job_id)
            if path is None:
                path = str(self.manager.project_file(job.project_path))
        project_path, project = self.manager.load(path)
        work_dir = project_work_dir(project_path)

        run_dir: Path | None = None
        if run_id:
            run_dir = resolve_run_dir(project, work_dir, run_id)
            if run_dir is None:
                raise SessionError("E_RUN_NOT_FOUND", f"Run not found: {run_id}")
        elif job_id:
            assert job is not None
            if job.state in ("queued", "running", "cancelling"):
                raise SessionError(
                    "E_BUSY",
                    f"Job is still {job.state}.",
                    hint="Poll voems_job_status until the job finishes.",
                )
            run_dir = Path(job.run_dir) if job.run_dir else None
            if run_dir is None:
                raise SessionError("E_NO_RESULTS", "The job has no result folder.")
        else:
            run_dir = resolve_run_dir(project, work_dir, None)
            if run_dir is None:
                raise SessionError(
                    "E_NO_RESULTS",
                    "No committed run found for this project.",
                )

        _require_solver_run(run_dir)
        fmt = str(format or "touchstone").strip().lower()
        allowed = {"touchstone", "csv", "json", "png", "report"}
        if fmt not in allowed:
            raise SessionError(
                "E_SCHEMA",
                f"Unsupported export format: {fmt}",
                hint="Use touchstone, csv, json, png or report.",
            )
        if output_dir:
            out_dir = self.manager.resolve(output_dir)
            if out_dir.exists() and not out_dir.is_dir():
                raise SessionError("E_SCHEMA", "output_dir is not a directory.")
            out_dir.mkdir(parents=True, exist_ok=True)
        else:
            out_dir = run_dir / "exports"
            out_dir.mkdir(parents=True, exist_ok=True)
        base = safe_basename(basename)
        run_project = load_run_project(project, run_dir)
        project_z0 = z0_from_project(run_project)
        warnings: list[str] = []
        files: list[str] = []
        sweep_path = run_dir / "sweep.json"

        if fmt == "report":
            for name in ("report.txt", "report.json", "sweep_report.txt", "sweep.json"):
                source = run_dir / name
                if source.is_file():
                    target = out_dir / name
                    try:
                        shutil.copy2(source, target)
                        files.append(str(target))
                    except OSError as exc:
                        warnings.append(f"Could not copy {name}: {exc}")
            if not files:
                summary = summarize_run(project, run_dir, include_nf2ff=False)
                target = out_dir / "report.txt"
                target.write_text(
                    summary.get("report_text") or "", encoding="utf-8"
                )
                files.append(str(target))
            return ok(
                {
                    "run_id": run_dir.name,
                    "format": fmt,
                    "output_dir": str(out_dir),
                    "files": files,
                    "warnings": warnings,
                },
                project_id=project.project_id,
                revision=revision_for_project(project, project_path),
                next_actions=["voems_results_summary"],
            )

        if sweep_path.is_file():
            payload = json.loads(sweep_path.read_text(encoding="utf-8"))
            for point in payload.get("points") or []:
                index = int(point.get("index", len(files)))
                point_dir = run_dir / str(point.get("work_dir") or "")
                if not _within(run_dir, point_dir):
                    point_dir = run_dir
                sparams, sp_path, _sp_format, _sp_error = load_sparams_for_run(
                    point_dir
                )
                point_z0 = z0_from_sparams_file(sp_path) or project_z0
                point_base = out_dir / f"{base}_p{index:03d}"
                if fmt == "touchstone":
                    if sparams:
                        target = write_touchstone(sparams, point_base, z0=point_z0)
                        files.append(str(target))
                    elif sp_path and Path(sp_path).suffix.lower().startswith(".s"):
                        target = out_dir / f"{base}_p{index:03d}{Path(sp_path).suffix}"
                        shutil.copy2(sp_path, target)
                        files.append(str(target))
                    else:
                        warnings.append(f"No S-parameters for point {index}.")
                elif fmt in {"json", "csv", "png"} and not sparams:
                    warnings.append(
                        f"Point {index}: S-parameters are not available as JSON."
                    )
                elif fmt == "json":
                    files.append(str(write_sparams_json(sparams, point_base.with_suffix(".json"), z0=point_z0)))
                elif fmt == "csv":
                    files.append(str(write_sparams_csv(sparams, point_base.with_suffix(".csv"))))
                elif fmt == "png":
                    target = point_base.with_suffix(".png")
                    try:
                        files.append(str(plot_sparams(sparams, target)))
                    except ImportError as exc:
                        raise SessionError(
                            "E_ENGINE",
                            f"PNG export needs matplotlib: {exc}",
                            hint="Install matplotlib in .venv-mcp.",
                        ) from exc
        else:
            sparams, sp_path, _sp_format, _sp_error = load_sparams_for_run(
                run_dir
            )
            z0 = z0_from_sparams_file(sp_path) or project_z0
            if fmt == "touchstone":
                if sparams:
                    files.append(str(write_touchstone(sparams, out_dir / base, z0=z0)))
                elif sp_path and Path(sp_path).suffix.lower().startswith(".s"):
                    target = out_dir / f"{base}{Path(sp_path).suffix}"
                    shutil.copy2(sp_path, target)
                    files.append(str(target))
                else:
                    raise SessionError(
                        "E_NO_RESULTS", "No S-parameters available for export."
                    )
            elif not sparams:
                raise SessionError(
                    "E_NO_RESULTS",
                    "S-parameters are only available as Touchstone.",
                    hint="Export as touchstone, or provide a run with sparams.json.",
                )
            elif fmt == "json":
                files.append(str(write_sparams_json(sparams, out_dir / f"{base}.json", z0=z0)))
            elif fmt == "csv":
                files.append(str(write_sparams_csv(sparams, out_dir / f"{base}.csv")))
            elif fmt == "png":
                try:
                    files.append(str(plot_sparams(sparams, out_dir / f"{base}.png")))
                except ImportError as exc:
                    raise SessionError(
                        "E_ENGINE",
                        f"PNG export needs matplotlib: {exc}",
                        hint="Install matplotlib in .venv-mcp.",
                    ) from exc

        return ok(
            {
                "run_id": run_dir.name,
                "format": fmt,
                "output_dir": str(out_dir),
                "files": files,
                "warnings": warnings,
            },
            project_id=project.project_id,
            revision=revision_for_project(project, project_path),
            next_actions=["voems_results_summary"],
        )

    @_handle_errors
    def diagnose_run(
        self,
        path: str | None = None,
        job_id: str | None = None,
        run_id: str | None = None,
        include_fixes: bool = True,
    ) -> dict[str, Any]:
        job = None
        if not run_id and job_id:
            job = self.jobs.get(job_id)
            if path is None:
                path = str(self.manager.project_file(job.project_path))
        project_path, project = self.manager.load(path)
        work_dir = project_work_dir(project_path)
        run_dir: Path | None = None
        report = None
        run_project = project

        if run_id:
            run_dir = resolve_run_dir(project, work_dir, run_id)
            if run_dir is None:
                raise SessionError(
                    "E_RUN_NOT_FOUND",
                    f"Run not found: {run_id}",
                )
        elif job_id:
            assert job is not None
            if job.state in ("queued", "running", "cancelling"):
                raise SessionError(
                    "E_BUSY",
                    f"Job is still {job.state}.",
                    hint="Poll voems_job_status until the job finishes.",
                    details={"state": job.state},
                )
            run_dir = Path(job.run_dir) if job.run_dir else None
            if run_dir is None:
                raise SessionError(
                    "E_NO_RESULTS",
                    "The job has no result folder.",
                )
            report = getattr(job, "report", None)
        else:
            run_dir = resolve_run_dir(project, work_dir, None)

        _require_solver_run(run_dir)
        if run_dir is not None and (run_dir / "sweep.json").is_file():
            sweep = summarize_sweep(project, run_dir, include_nf2ff=False)
            issues = []
            for point in sweep["sweep"]["points"]:
                if point["status"] == "complete":
                    continue
                severity = "error" if point["status"] == "failed" else "warning"
                issues.append(
                    {
                        "code": "sweep_point_failed",
                        "severity": severity,
                        "title": f"Sweep point {point['label'] or point['index']} is {point['status']}",
                        "detail": point["error"]
                        or "The point did not produce complete results.",
                        "evidence": [str(point.get("values") or {})],
                        "fixes": [],
                    }
                )
            data = {
                "verdict": sweep["verdict"],
                "headline": sweep["headline"],
                "issues": issues,
                "checked": ["sweep points"],
                "context_note": "",
                "text": sweep["report_text"],
                "run_id": run_dir.name,
            }
            if job_id and not run_id and job is not None:
                data["run_id"] = job.run_id
            return ok(
                data,
                project_id=project.project_id,
                revision=revision_for_project(project, project_path),
                next_actions=["voems_results_summary"],
            )

        if run_dir is not None:
            run_project = load_run_project(project, run_dir)
            if report is None:
                report, _text, _exit_code, run_project = load_report_for_run(
                    run_project, run_dir
                )

        diagnosis = build_diagnosis(run_project, report)
        data = serialize_diagnosis(diagnosis, include_fixes=bool(include_fixes))
        data["run_id"] = run_dir.name if run_dir is not None else ""
        if job_id and not run_id and job is not None:
            data["run_id"] = job.run_id
        has_fixes = bool(include_fixes) and any(
            issue.fixes for issue in diagnosis.issues
        )
        return ok(
            data,
            project_id=project.project_id,
            revision=revision_for_project(project, project_path),
            next_actions=(
                ["voems_project_patch"] if has_fixes else ["voems_results_summary"]
            ),
        )
