"""Offscreen smoke test for the Qt live-bridge server.

Run it directly with the desktop Python (not inside pytest; importing PySide6
inside pytest crashes this environment):

    python tests\\gui_bridge_smoke.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QObject  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.gui_bridge import GuiBridgeClient, read_discovery  # noqa: E402
from app.ui.gui_bridge import GuiBridgeServer  # noqa: E402


class _Project:
    project_id = "test-project"
    name = "test"

    def to_dict(self):
        return {"name": self.name, "project_id": self.project_id}


class _Runner:
    running = False

    def is_running(self) -> bool:
        return self.running


class _Window(QObject):
    def __init__(self) -> None:
        super().__init__()
        self.project = _Project()
        self.primitives: list[dict] = []
        self._current_file_path: Path | None = None
        self._staged_run_dir = None
        self._mesh_building = False
        self.runner = _Runner()
        self.dirty = False
        self.opened: list[str] = []
        self.logs: list[str] = []
        self.sparam_tab_index = -1
        self.mesh_builds = 0
        self.runs = 0
        self.shown_mesh = False
        self.shown_results = False

    def _sync_project_from_form(self) -> None:
        pass

    def _replace_project_from_bridge(self, project_data, primitives) -> None:
        project = _Project()
        project.name = str(project_data.get("name") or "test")
        self.project = project
        self.primitives = [dict(item) for item in primitives]
        self.dirty = True

    def _on_build_mesh(self) -> None:
        self.mesh_builds += 1
        self._mesh_building = True

    def _on_run(self) -> None:
        self.runs += 1
        self.runner.running = True

    def _commit_staged_run(self):
        if self._staged_run_dir is None:
            return None
        return Path(self._staged_run_dir) / "run"

    def _show_mesh_viewer(self) -> None:
        self.shown_mesh = True

    def _on_show_sparams(self) -> None:
        self.shown_results = True

    def _has_unsaved_project_changes(self) -> bool:
        return self.dirty

    def _open_project_path(self, path) -> None:
        self._current_file_path = Path(path)
        self.dirty = False
        self.opened.append(str(path))

    def windowTitle(self) -> str:
        return "VisualopenEMS - test"

    def _log(self, message: str) -> None:
        self.logs.append(str(message))


def _call(app: QApplication, fn):
    result: dict = {}

    def worker() -> None:
        try:
            result["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - re-raised below
            result["error"] = exc

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    deadline = time.monotonic() + 5.0
    while thread.is_alive() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)
    thread.join(1.0)
    app.processEvents()
    if "error" in result:
        raise result["error"]
    if "value" not in result:
        raise TimeoutError("GUI bridge did not answer")
    return result["value"]


def main() -> int:
    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory(prefix="voems_bridge_smoke_") as tmp:
        root = Path(tmp)
        project = root / "demo.fcsim.json"
        project.write_text("{}", encoding="utf-8")
        other = root / "other.fcsim.json"
        other.write_text("{}", encoding="utf-8")
        window = _Window()
        window._current_file_path = project
        discovery = root / "bridge.json"
        server = GuiBridgeServer(window, discovery_file=discovery)
        assert server.start(), server.error
        client = GuiBridgeClient(discovery, timeout=2.0)
        try:
            assert read_discovery(discovery) is not None
            status = _call(app, client.status)
            assert status["connected"] is True
            assert status["active_project"] == str(project)
            assert status["dirty"] is False
            assert status["busy"] == ""

            snapshot = _call(app, client.snapshot)
            assert snapshot["available"] is True
            assert snapshot["path"] == str(project)
            assert snapshot["project"]["name"] == "test"
            assert snapshot["signature"]

            patched = dict(snapshot["project"])
            patched["name"] = "live"
            applied = _call(
                app,
                lambda: client.apply_project(
                    patched, [], snapshot["signature"]
                ),
            )
            assert applied["applied"] is True
            assert window.dirty is True
            assert window.project.name == "live"
            stale = _call(
                app,
                lambda: client.apply_project(
                    patched, [], snapshot["signature"]
                ),
            )
            assert stale["applied"] is False
            assert stale["reason"] == "changed"

            window.dirty = True
            refused = _call(app, lambda: client.reload_project(project))
            assert refused["reloaded"] is False
            assert refused["reason"] == "unsaved_changes"

            window.dirty = False
            reloaded = _call(app, lambda: client.reload_project(project))
            assert reloaded["reloaded"] is True
            assert window.opened[-1] == str(project)

            window.runner.running = True
            busy = _call(app, lambda: client.reload_project(project))
            assert busy["reloaded"] is False
            assert busy["reason"] == "busy"
            assert busy["busy"] == "simulation"
            window.runner.running = False

            opened = _call(app, lambda: client.open_project(other))
            assert opened["opened"] is True
            assert window._current_file_path == other

            built = _call(app, client.build_mesh)
            assert built["started"] is True and window.mesh_builds == 1
            window._mesh_building = False
            ran = _call(app, client.run_simulation)
            assert ran["started"] is True and window.runs == 1
            window.runner.running = False

            window._staged_run_dir = root / "staging"
            window._staged_run_status = "complete"
            committed = _call(app, client.commit_run)
            assert committed["committed"] is True
            assert committed["run_id"] == "run"
            assert _call(app, client.show_mesh)["shown"] is True
            assert window.shown_mesh is True
            assert _call(app, client.show_results)["shown"] is True
            assert window.shown_results is True

            window._staged_run_dir = root / "staging"
            staged = _call(app, lambda: client.reload_project(other))
            assert staged["reloaded"] is False
            assert staged["reason"] == "staged_results"
        finally:
            server.stop()
        assert read_discovery(discovery) is None
    print("GUI bridge smoke OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
