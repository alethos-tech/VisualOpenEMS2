"""JSON envelopes, error objects and project revisions for the MCP server."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

from app.models.project import Project, project_to_dict_for_folder


def jsonable(value: Any) -> Any:
    """Return a JSON-safe copy of ``value`` (dataclasses, tuples, Paths, numpy)."""
    if is_dataclass(value) and not isinstance(value, type):
        return jsonable(asdict(value))
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    tolist = getattr(value, "tolist", None)
    if callable(tolist):
        try:
            return jsonable(tolist())
        except Exception:  # noqa: BLE001 - best-effort conversion only
            pass
    item = getattr(value, "item", None)
    if callable(item):
        try:
            return jsonable(item())
        except Exception:  # noqa: BLE001 - best-effort conversion only
            pass
    return str(value)


def canonical_project(project: Project, path: Path | str) -> dict[str, Any]:
    """Project dict in the on-disk form (paths relative to the project folder)."""
    path = Path(path)
    return jsonable(project_to_dict_for_folder(project, path.parent, relative=True))


def revision_for_project(project: Project, path: Path | str) -> str:
    """Stable content revision, independent of JSON formatting.

    ``project_id`` is excluded: older project files do not contain it, and
    ``Project.__post_init__`` generates a fresh UUID on every load.  The id is
    identity, not content, and must not make revisions unstable.
    """
    data = canonical_project(project, path)
    data.pop("project_id", None)
    blob = json.dumps(
        data,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]
    return f"sha256:{digest}"


def revision_for_path(path: Path | str) -> str:
    path = Path(path)
    return revision_for_project(Project.load(path), path)


def _warning(item: Any) -> dict[str, str]:
    if isinstance(item, dict):
        return {
            "code": str(item.get("code") or "W_GENERAL"),
            "message": str(item.get("message") or item),
        }
    return {"code": "W_GENERAL", "message": str(item)}


def ok(
    data: Any = None,
    *,
    project_id: str | None = None,
    revision: str | None = None,
    warnings: list[Any] | None = None,
    next_actions: list[str] | None = None,
) -> dict[str, Any]:
    """Success envelope used by every tool."""
    payload: dict[str, Any] = {"ok": True}
    if project_id:
        payload["project_id"] = str(project_id)
    if revision:
        payload["revision"] = str(revision)
    payload["data"] = jsonable(data if data is not None else {})
    payload["warnings"] = [_warning(item) for item in (warnings or [])]
    if next_actions:
        payload["next_actions"] = list(next_actions)
    return payload


def fail(
    code: str,
    message: str,
    *,
    hint: str = "",
    details: Any = None,
) -> dict[str, Any]:
    """Error envelope used by every tool."""
    error: dict[str, Any] = {"code": str(code), "message": str(message)}
    if hint:
        error["hint"] = str(hint)
    if details is not None:
        error["details"] = jsonable(details)
    return {"ok": False, "error": error}
