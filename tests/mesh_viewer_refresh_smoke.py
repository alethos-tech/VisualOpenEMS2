"""Smoke: replacing the project updates an already-open Mesh Viewer.

Regression: loading a preset or project while the Mesh Viewer tab was current
cleared the viewer, and the new geometry only appeared after switching to
another tab and back (the tab-change handler was the only refresh path).
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from app.models.project import MaterialDef, Project  # noqa: E402
from app.settings import AppSettings  # noqa: E402


def _box_project(name: str, half_x: float) -> Project:
    p = Project.new_default(name)
    p.materials = [MaterialDef(name="pec", kind="pec")]
    p.primitives = [
        {
            "name": "box",
            "kind": "box",
            "material": "pec",
            "start": [-half_x, -5.0, -5.0],
            "stop": [half_x, 5.0, 5.0],
        }
    ]
    p.mesh.start_frequency = 9.5e9
    p.mesh.stop_frequency = 11.5e9
    p.mesh.target_frequency = 10e9
    p.mesh.max_cellsize = 1.0
    p.mesh.min_cellsize = 0.5
    p.boundary.air_margin = [0.0] * 6
    return p


def _wait_for(predicate, timeout_s: float = 20.0) -> bool:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        QTest.qWait(50)
        if predicate():
            return True
    return False


def _x_span(viewer) -> tuple[float, float] | None:
    lines = viewer._axis_grid_lines("x")
    if len(lines) < 2:
        return None
    return float(lines[0]), float(lines[-1])


def main() -> int:
    from app.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication(sys.argv)
    tmp = Path(tempfile.mkdtemp(prefix="mesh_refresh_"))
    w = MainWindow(AppSettings(work_dir=str(tmp)))
    w.show()

    project_a = _box_project("refresh_a", 10.0)
    w.project = project_a
    w.primitives = list(project_a.primitives)
    w._current_file_path = None
    w._sync_form_from_project()
    w._update_window_title()
    w.tabs.setCurrentIndex(w.mesh_viewer_tab_index)
    assert _wait_for(lambda: w.mesh_viewer._csx is not None), "initial mesh did not build"
    span_a = _x_span(w.mesh_viewer)
    assert span_a is not None and abs(span_a[0] + 10.0) < 1e-6, span_a
    csx_a = w.mesh_viewer._csx
    print("  initial mesh in open viewer: OK")

    # Replace the project *without* leaving the Mesh Viewer tab (preset path).
    project_b = _box_project("refresh_b", 15.0)
    w.project = project_b
    w.primitives = list(project_b.primitives)
    w.project.primitives = list(project_b.primitives)
    w._prepare_preset_project("refresh smoke")
    assert w.tabs.currentIndex() == w.mesh_viewer_tab_index
    assert _wait_for(
        lambda: w.mesh_viewer._csx is not None and w.mesh_viewer._csx is not csx_a
    ), "viewer did not refresh after the preset replacement"
    span_b = _x_span(w.mesh_viewer)
    assert span_b is not None and abs(span_b[0] + 15.0) < 1e-6, span_b
    print("  preset replacement refreshes the open viewer: OK")

    # Load an old project while the viewer is current (File -> Open path).
    path_b = tmp / "refresh_b.fcsim.json"
    project_b.save(path_b)
    project_c = _box_project("refresh_c", 20.0)
    w.project = project_c
    w.primitives = list(project_c.primitives)
    w._current_file_path = None
    w._prepare_preset_project("refresh smoke 2")
    assert _wait_for(
        lambda: (_x_span(w.mesh_viewer) or (0.0, 0.0))[0] == -20.0
    ), "intermediate project did not show"
    w._open_project_path(path_b)
    assert _wait_for(
        lambda: w.mesh_viewer._csx is not None
        and (_x_span(w.mesh_viewer) or (0.0, 0.0))[0] == -15.0
    ), "viewer did not refresh after opening an old project"
    print("  old-project load refreshes the open viewer: OK")
    print("MESH VIEWER REFRESH SMOKE PASS")

    w.close()
    app.processEvents()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
