"""Which simulation a result file comes from: project, run, date and time.

S-parameter and radiation-pattern files all have the same names
(``sparams/sparams.json``, ``nf2ff/nf2ff.json``), so a list of them says
nothing.  :func:`result_identity` walks up from the file to the folder that
describes it:

* a committed run, ``<data>/runs/<run_id>/`` with its ``manifest.json``
  (project name, run id, creation time, status);
* a staged run, ``<data>/staging/run-<stamp>/`` (not saved yet);
* the project's current results, ``<data>/sparams`` or ``<data>/nf2ff``;
* any other file: its own name.

``project_copy.json`` (written with every run) adds the simulated band.
:func:`identity_labels` turns several identities into short, distinct labels:
the project name and the date and time of the run, plus the run id when two
runs of the same project share the same minute.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable

#: folders that hold a result file inside a run or data folder
_RESULT_DIRS = {"sparams", "nf2ff", "simulation", "fields"}
#: generic result file names that say nothing about the simulation
_GENERIC_STEMS = {"sparams", "nf2ff", "nf2ff_result"}
#: how many parent folders to search for the run folder
_MAX_UP = 4


@dataclass(frozen=True)
class ResultIdentity:
    """Where one result file comes from."""

    path: Path
    #: "run" (committed), "staging" (not saved yet), "current" (the project's
    #: latest results) or "file" (anything else)
    kind: str
    project: str = ""
    run_id: str = ""
    created: datetime | None = None
    status: str = ""
    band_hz: tuple[float, float] | None = None

    @property
    def when(self) -> str:
        """``2026-12-14 17:28`` in local time, or ``""``."""
        return self.created.strftime("%Y-%m-%d %H:%M") if self.created else ""

    @property
    def name(self) -> str:
        """Project name, else a name from the file itself."""
        if self.project:
            return _file_stem(Path(self.project + ".json")).removesuffix(".fcsim") or self.project
        stem = _file_stem(self.path)
        if stem.lower() in _GENERIC_STEMS:
            parent = self.path.parent
            while parent.name.lower() in _RESULT_DIRS and parent != parent.parent:
                parent = parent.parent
            return parent.name or stem
        return stem

    def tooltip(self) -> str:
        lines = [f"Project: {self.project or '(unknown)'}"]
        kind = {
            "run": "saved run",
            "staging": "staged run (not saved yet)",
            "current": "current project results",
        }.get(self.kind, "file")
        lines.append(f"Result: {kind}")
        if self.run_id:
            lines.append(f"Run: {self.run_id}")
        if self.when:
            lines.append(f"Simulated: {self.when}")
        if self.status and self.status != "complete":
            lines.append(f"Status: {self.status}")
        if self.band_hz:
            lo, hi = self.band_hz
            lines.append(f"Band: {lo / 1e9:g}-{hi / 1e9:g} GHz")
        lines.append(str(self.path))
        return "\n".join(lines)


def _file_stem(path: Path) -> str:
    name = path.name
    for suffix in (".fcsim.json", ".json"):
        if name.lower().endswith(suffix):
            return name[: -len(suffix)]
    return path.stem


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _local_time(text: str) -> datetime | None:
    """ISO time from a manifest (UTC) as naive local time."""
    try:
        stamp = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone().replace(tzinfo=None)
    return stamp


def _mtime(path: Path) -> datetime | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime)
    except OSError:
        return None


def _band(folder: Path) -> tuple[float, float] | None:
    data = _read_json(folder / "project_copy.json")
    mesh = data.get("mesh") if isinstance(data.get("mesh"), dict) else {}
    try:
        lo = float(mesh.get("start_frequency"))
        hi = float(mesh.get("stop_frequency"))
    except (TypeError, ValueError):
        return None
    return (lo, hi) if hi > lo > 0.0 else None


def result_identity(path: str | Path) -> ResultIdentity:
    """Identify the simulation ``path`` (a result file or folder) comes from."""
    path = Path(path)
    folder = path if path.is_dir() else path.parent
    for _ in range(_MAX_UP):
        manifest = folder / "manifest.json"
        if manifest.is_file():
            data = _read_json(manifest)
            if data.get("kind", "run") == "run":
                return ResultIdentity(
                    path=path,
                    kind="run",
                    project=str(data.get("project_name") or folder.parent.parent.name),
                    run_id=str(data.get("run_id") or folder.name),
                    created=_local_time(str(data.get("created") or "")) or _mtime(path),
                    status=str(data.get("status") or ""),
                    band_hz=_band(folder),
                )
        if folder.parent.name == "staging" and folder.name.startswith("run-"):
            return ResultIdentity(
                path=path,
                kind="staging",
                project=folder.parent.parent.name,
                run_id=folder.name,
                created=_mtime(path),
                status="staged",
                band_hz=_band(folder),
            )
        if folder.parent == folder:
            break
        folder = folder.parent
    parent = path.parent
    if parent.name.lower() in ("sparams", "nf2ff") and _file_stem(path).lower() in _GENERIC_STEMS:
        data_dir = parent.parent
        if data_dir.name.lower() == "simulation":  # legacy <data>/simulation/nf2ff
            data_dir = data_dir.parent
        return ResultIdentity(
            path=path, kind="current", project=data_dir.name, created=_mtime(path)
        )
    return ResultIdentity(path=path, kind="file", created=_mtime(path))


def identity_labels(identities: Iterable[ResultIdentity]) -> list[str]:
    """Short labels that tell the results apart.

    ``Project · 2026-12-14 17:28``; a project's current results get
    ``(current)``; when two results still read the same, the run id (or the
    folder) is added.
    """
    items = list(identities)
    labels: list[str] = []
    for ident in items:
        label = ident.name
        if ident.kind != "file":
            stem = _file_stem(ident.path)
            if stem.lower() not in _GENERIC_STEMS:
                label += f" · {stem}"
        if ident.when:
            label += f" · {ident.when}"
        if ident.kind == "current":
            label += " (current)"
        elif ident.kind == "staging":
            label += " (not saved)"
        labels.append(label)
    seen: dict[str, int] = {}
    for label in labels:
        seen[label] = seen.get(label, 0) + 1
    for i, ident in enumerate(items):
        if seen[labels[i]] > 1:
            tag = ident.run_id[-6:] if ident.run_id else ident.path.parent.name
            labels[i] = f"{labels[i]} [{tag}]"
    return labels


def identity_label(path: str | Path) -> str:
    """Label of one result on its own."""
    return identity_labels([result_identity(path)])[0]
