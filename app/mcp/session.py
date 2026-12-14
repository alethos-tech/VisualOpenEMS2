"""Project sessions, path sandbox and atomic project creation for MCP."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.ai.preflight import PreflightReport, preflight
from app.ai.project_patch import apply_project_patch, parse_project_patch
from app.ai.templates import build_template
from app.models.project import Project

_INVALID_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class SessionError(Exception):
    """A tool-level error with a stable code, hint and optional details."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.hint = hint
        self.details = details


@dataclass
class CreatedProject:
    path: Path
    project: Project
    primitives: list[dict]
    template: str
    parameters: dict[str, Any]
    notes: list[str]
    summary: str
    preflight: PreflightReport


def _safe_filename(name: str) -> str:
    text = _INVALID_FILENAME.sub("_", str(name)).strip(" .")
    low = text.lower()
    if low.endswith(".fcsim.json"):
        text = text[: -len(".fcsim.json")]
    elif low.endswith(".json"):
        text = text[: -len(".json")]
    return text or "project"


class SessionManager:
    """Resolve projects inside allowed roots and load/save them.

    The manager is deliberately stateless apart from the active project path:
    every tool call reloads the project from disk.  This makes external edits
    visible immediately and keeps the revision check meaningful.
    """

    def __init__(self, allowed_roots: list[Path | str] | None = None) -> None:
        roots = list(allowed_roots or [Path.cwd()])
        self.allowed_roots = [Path(root).expanduser().resolve() for root in roots]
        self.active_path: Path | None = None
        self.read_only_paths: set[Path] = set()

    # ------------------------------------------------------------------ paths
    def _within(self, path: Path) -> bool:
        return any(path == root or root in path.parents for root in self.allowed_roots)

    def resolve(self, raw: str | Path) -> Path:
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = Path.cwd() / candidate
        try:
            resolved = candidate.resolve(strict=False)
        except OSError:
            resolved = candidate.absolute()
        if not self._within(resolved):
            raise SessionError(
                "E_PATH_OUTSIDE_ROOT",
                f"Path is outside the allowed roots: {resolved}",
                hint="Pass --allow-root for the project folder when starting the server.",
                details={"allowed_roots": [str(root) for root in self.allowed_roots]},
            )
        return resolved

    def project_file(self, raw: str | Path) -> Path:
        path = self.resolve(raw)
        if path.is_dir():
            candidates = sorted(path.glob("*.fcsim.json"))
            if not candidates:
                raise SessionError(
                    "E_PROJECT_NOT_FOUND",
                    f"No .fcsim.json project found in {path}",
                    hint="Pass the project file or a folder that contains exactly one project.",
                )
            if len(candidates) > 1:
                raise SessionError(
                    "E_PROJECT_AMBIGUOUS",
                    f"Several .fcsim.json files found in {path}",
                    hint="Pass the project file explicitly.",
                    details={"candidates": [str(item) for item in candidates]},
                )
            return candidates[0]
        if path.suffix.lower() != ".json":
            raise SessionError(
                "E_PROJECT_INVALID",
                f"Not a project file: {path}",
                hint="A VisualopenEMS project is a .fcsim.json file.",
            )
        if not path.is_file():
            raise SessionError(
                "E_PROJECT_NOT_FOUND",
                f"Project file not found: {path}",
            )
        return path

    # ------------------------------------------------------------------ load
    def load(
        self,
        raw: str | Path | None = None,
        *,
        set_active: bool = True,
        read_only: bool | None = None,
    ) -> tuple[Path, Project]:
        if raw is None:
            if self.active_path is None:
                raise SessionError(
                    "E_PROJECT_NOT_FOUND",
                    "No active project.",
                    hint="Call voems_project_get with a path or voems_project_create first.",
                )
            path = self.active_path
        else:
            path = self.project_file(raw)
        try:
            project = Project.load(path)
        except Exception as exc:  # noqa: BLE001 - report the file as invalid
            raise SessionError(
                "E_PROJECT_INVALID",
                f"Could not load {path}: {exc}",
                hint="Check the project JSON and keep a backup.",
            ) from exc
        if raw is not None and read_only is not None:
            if read_only:
                self.read_only_paths.add(path.resolve())
            else:
                self.read_only_paths.discard(path.resolve())
        if raw is not None and set_active:
            self.active_path = path
        return path, project

    def is_read_only(self, path: str | Path) -> bool:
        return Path(path).resolve() in self.read_only_paths

    def require_writable(self, path: str | Path) -> None:
        if self.is_read_only(path):
            raise SessionError(
                "E_READ_ONLY",
                f"Project is open read-only: {path}",
                hint="Open it with read_only=false before changing it.",
            )

    # ----------------------------------------------------------------- create
    def create(
        self,
        project_dir: str | Path,
        *,
        name: str | None = None,
        template: str = "blank",
        parameters: dict[str, Any] | None = None,
        overrides: list[dict[str, Any]] | None = None,
        set_active: bool = True,
    ) -> CreatedProject:
        folder = self.resolve(project_dir)
        if folder.exists() and not folder.is_dir():
            raise SessionError(
                "E_PROJECT_EXISTS",
                f"Target exists and is not a directory: {folder}",
            )
        if folder.exists() and any(folder.glob("*.fcsim.json")):
            raise SessionError(
                "E_PROJECT_EXISTS",
                f"Target already contains a project: {folder}",
                hint="Choose a new directory; existing projects are never overwritten.",
            )

        project_name = str(name or folder.name or "project").strip() or "project"
        template_id = str(template or "blank").strip() or "blank"
        params = dict(parameters or {})
        if template_id == "blank":
            if params:
                raise SessionError(
                    "E_TEMPLATE",
                    "A blank project does not take template parameters.",
                    hint="Use template='patch', 'yagi', ... or pass no parameters.",
                )
            project = Project.new_default(project_name)
            primitives: list[dict] = []
            applied: dict[str, Any] = {}
            notes: list[str] = []
            summary = f"Blank VisualopenEMS project '{project_name}'."
        else:
            try:
                generated = build_template(template_id, params)
            except (ValueError, TypeError) as exc:
                raise SessionError(
                    "E_TEMPLATE",
                    str(exc),
                    hint="Use voems_template_list to inspect template parameters and units.",
                ) from exc
            except (ImportError, OSError) as exc:
                raise SessionError(
                    "E_ENGINE",
                    f"Template engine unavailable: {exc}",
                    hint="Check the openEMS/CSXCAD installation and the DLL path.",
                ) from exc
            project = generated.project
            primitives = list(generated.primitives)
            project.primitives = primitives
            project.name = project_name
            applied = dict(generated.parameters)
            notes = list(generated.notes)
            summary = generated.summary()

        if overrides:
            if not isinstance(overrides, list):
                raise SessionError("E_SCHEMA", "'overrides' must be a list of operations.")
            patch, errors = parse_project_patch(
                {
                    "title": "MCP project creation overrides",
                    "summary": "Overrides applied after the template.",
                    "operations": overrides,
                }
            )
            if patch is None:
                raise SessionError(
                    "E_SCHEMA",
                    "The overrides are not a valid patch.",
                    details={"errors": errors},
                )
            project, primitives, errors = apply_project_patch(
                project, primitives, patch, allow_full_set=True
            )
            if errors:
                raise SessionError(
                    "E_VALIDATION",
                    "The overrides were rejected.",
                    details={"errors": errors},
                )
            project.primitives = primitives

        report = preflight(project, primitives)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{_safe_filename(project_name)}.fcsim.json"
        if path.exists():
            raise SessionError(
                "E_PROJECT_EXISTS",
                f"Project file already exists: {path}",
            )
        try:
            project.save(path)
        except Exception as exc:  # noqa: BLE001 - surface the write failure
            raise SessionError(
                "E_PROJECT_INVALID",
                f"Could not save {path}: {exc}",
            ) from exc
        self.read_only_paths.discard(path.resolve())
        if set_active:
            self.active_path = path
        return CreatedProject(
            path=path,
            project=project,
            primitives=primitives,
            template=template_id,
            parameters=applied,
            notes=notes,
            summary=summary,
            preflight=report,
        )
