"""Smoke: Mesh Viewer -> Coarsen PEC interiors -> stored rules -> clear.

Runs offscreen.  Uses a hand-built CSX grid (no easyMesh) so the test is fast
and deterministic; the mesh-repair planner itself is covered in
``test_pec_interior.py``.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from app.models.project import MaterialDef, Project  # noqa: E402


def _project() -> Project:
    p = Project.new_default("pec interior smoke")
    p.materials = [MaterialDef(name="pec", kind="pec")]
    p.primitives = [
        {"name": "wall_y_min", "kind": "box", "material": "pec",
         "start": [-70.0, -2.0, -2.0], "stop": [70.0, 0.0, 9.8994]},
        {"name": "wall_y_max", "kind": "box", "material": "pec",
         "start": [-70.0, 15.7988, -2.0], "stop": [70.0, 17.7988, 9.8994]},
        {"name": "wall_z_min", "kind": "box", "material": "pec",
         "start": [-70.0, -2.0, -2.0], "stop": [70.0, 17.7988, 0.0]},
        {"name": "wall_z_max", "kind": "box", "material": "pec",
         "start": [-70.0, -2.0, 7.8994], "stop": [70.0, 17.7988, 9.8994]},
    ]
    p.mesh.drawing_unit = "mm"
    p.mesh.start_frequency = 9.5e9
    p.mesh.stop_frequency = 11.5e9
    p.mesh.target_frequency = 10e9
    p.mesh.max_cellsize = 1.0
    p.mesh.max_grading_ratio = 1.5
    return p


def _csx(project: Project):
    from CSXCAD import ContinuousStructure

    csx = ContinuousStructure()
    grid = csx.GetGrid()
    grid.SetDeltaUnit(1e-3)
    y = (
        list(np.arange(-2.0, 0.0, 0.25))
        + [0.0]
        + list(np.linspace(0.0, 15.7988, 26)[1:-1])
        + [15.7988, 16.7988, 17.7988]
    )
    z = (
        list(np.arange(-2.0, 0.0, 0.5))
        + [0.0]
        + list(np.linspace(0.0, 7.8994, 26)[1:-1])
        + [7.8994, 8.3994, 8.8994, 9.3994, 9.8994]
    )
    grid.SetLines(0, list(np.linspace(-70.0, 70.0, 141)))
    grid.SetLines(1, y)
    grid.SetLines(2, z)
    return csx


def main() -> int:
    from app.ui.mesh_viewer import MeshGeometryViewer

    app = QApplication.instance() or QApplication(sys.argv)
    project = _project()
    csx = _csx(project)
    viewer = MeshGeometryViewer()
    viewer.set_project_context(
        project=project, primitives=project.primitives, ports=[], nf2ff=None
    )
    viewer.set_csx(csx)

    with patch(
        "app.ui.repair_dialog.RepairDialog.exec",
        return_value=QDialog.DialogCode.Accepted,
    ):
        viewer.coarsen_pec_interiors()

    rules = [r for r in (project.mesh.mesh_repairs or []) if r.get("kind") == "pec_interior"]
    assert rules, project.mesh.mesh_repairs
    assert any(r["axis"] == "y" and r["lo"] == -2.0 and r["hi"] == 0.0 for r in rules), rules
    y = [round(float(v), 6) for v in viewer._axis_grid_lines("y") if -2.0 <= v <= 0.0]
    assert y == [-2.0, -1.0, 0.0], y
    z = [round(float(v), 6) for v in viewer._axis_grid_lines("z") if -2.0 <= v <= 0.0]
    assert z == [-2.0, -1.0, 0.0], z
    print("  apply PEC interior rules to the viewer grid: OK")

    removed = viewer.clear_pec_interior_rules()
    assert removed == len(rules), (removed, rules)
    assert not [r for r in (project.mesh.mesh_repairs or []) if r.get("kind") == "pec_interior"]
    print("  clear PEC interior rules: OK")
    print("PEC INTERIOR SMOKE PASS")
    viewer.deleteLater()
    app.processEvents()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
