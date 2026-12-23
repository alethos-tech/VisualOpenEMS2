"""The light VTK loader (``app/vtk_lite.py``) must cover the app without ``import vtk``.

A full ``import vtk`` loads every VTK DLL and froze the GUI for minutes on
Windows, so the viewers and the field export load only a subset. These tests
keep that subset complete as the code grows.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("vtkmodules")

ROOT = Path(__file__).resolve().parents[1]

#: Classes looked up by name (``getattr(vtk, cls)``), invisible to the scan below.
DYNAMIC_NAMES = {
    "vtkXMLRectilinearGridReader",
    "vtkXMLImageDataReader",
    "vtkXMLUnstructuredGridReader",
    "vtkXMLPolyDataReader",
    "vtkXMLStructuredGridReader",
    "vtkGenericDataObjectReader",
    "vtkXMLGenericDataObjectReader",
}


def _names_used_in_app() -> set[str]:
    pattern = re.compile(r"\bvtk\.(vtk\w+|VTK_\w+)")
    names: set[str] = set()
    for path in (ROOT / "app").rglob("*.py"):
        names.update(pattern.findall(path.read_text(encoding="utf-8")))
    return names | DYNAMIC_NAMES


def test_every_vtk_name_used_by_the_app_is_in_the_light_set():
    from app.vtk_lite import load

    namespace = load()
    used = _names_used_in_app()
    assert len(used) > 30  # the scan really found the viewer's classes
    # vars() only sees what load() put there, never the full-import fallback.
    missing = sorted(used - set(vars(namespace)))
    assert not missing, f"add the module providing {missing} to app/vtk_lite.py"


def test_the_viewer_and_export_modules_never_import_the_full_vtk_package():
    # A fresh interpreter, so no earlier test has imported vtk already.
    code = (
        "import sys\n"
        "import app.postproc.vtk_export\n"
        "import app.ui.vtk_viewer as viewer\n"
        "vtk = viewer._vtk()\n"
        "vtk.vtkActor(); vtk.vtkXMLRectilinearGridWriter()\n"
        "from vtkmodules.util import numpy_support\n"
        "assert 'vtk' not in sys.modules, 'full vtk package was imported'\n"
        "assert 'vtkmodules.all' not in sys.modules\n"
        "print('ok')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert result.returncode == 0, result.stderr
    assert "ok" in result.stdout
