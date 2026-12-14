"""Offscreen smoke test for applying an MCP live patch to a real MainWindow.

Run it directly with the desktop Python:

    python tests\\gui_live_patch_smoke.py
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

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.csxcad_builder.primitives import patch_antenna_primitives  # noqa: E402
from app.gui_bridge import GuiBridgeClient  # noqa: E402
from app.models.project import Project  # noqa: E402
from app.settings import AppSettings  # noqa: E402
from app.ui.gui_bridge import GuiBridgeServer  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402


def _call(app: QApplication, fn):
    result: dict = {}

    def worker() -> None:
        try:
            result["value"] = fn()
        except BaseException as exc:  # noqa: BLE001
            result["error"] = exc

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10.0
    while thread.is_alive() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    thread.join(1.0)
    app.processEvents()
    if "error" in result:
        raise result["error"]
    if "value" not in result:
        raise TimeoutError("GUI bridge did not answer")
    return result["value"]


def main() -> int:
    app = QApplication.instance() or QApplication([])
    root = Path(tempfile.mkdtemp(prefix="voems_live_patch_smoke_"))
    project_path = root / "live.fcsim.json"
    project, primitives = patch_antenna_primitives(
        f0=2.45e9,
        fc=0.3e9,
        substrate_eps=4.4,
        substrate_thickness=1.6,
        patch_width=38.0,
        patch_length=29.0,
        feed_pos=-7.0,
        feed_r=50.0,
    )
    project.name = "live"
    project.primitives = list(primitives)
    project.save(project_path)
    window = MainWindow(AppSettings(work_dir=str(root)))
    discovery = root / "bridge.json"
    server = GuiBridgeServer(window, discovery_file=discovery)
    assert server.start(), server.error
    client = GuiBridgeClient(discovery, timeout=3.0)
    try:
        window._open_project_path(project_path)
        data = Project.load(project_path).to_dict()
        data["name"] = "live-patched"
        window._replace_project_from_bridge(data, [])
        assert window.project.name == "live-patched", window.project.name
        assert window._has_unsaved_project_changes()
        assert window._current_file_path == project_path

        started = _call(app, client.build_mesh)
        assert started["started"] is True
        deadline = time.monotonic() + 120.0
        while time.monotonic() < deadline:
            app.processEvents()
            status = _call(app, client.status)
            if not status.get("mesh_building"):
                break
            time.sleep(0.05)
        else:
            raise TimeoutError("GUI mesh build did not finish")
        assert _call(app, client.show_mesh)["shown"] is True
        print("MainWindow live patch + build mesh smoke OK")
    finally:
        server.stop()
        window.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
