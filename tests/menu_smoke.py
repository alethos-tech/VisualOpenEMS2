"""Menu bar smoke: structure, shortcuts, action -> button delegation.

Standalone (``python tests/menu_smoke.py``): under pytest the dash plugin
stack aborts on the PySide6 import, so this is not a pytest test.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

MENUS = [
    "File",
    "Presets",
    "Geometry",
    "Mesh",
    "Simulation",
    "View",
    "Settings",
    "AI",
    "Help",
]

_APP = None
_WIN = None


def _strip(text: str) -> str:
    return text.replace("&", "")


def _find(menu, label: str):
    for a in menu.actions():
        if _strip(a.text()) == label:
            return a
    raise AssertionError(
        f"{label!r} not in menu (got {[ _strip(a.text()) for a in menu.actions() ]})"
    )


def _menu(label: str):
    for a in _WIN.menuBar().actions():
        if _strip(a.text()) == label:
            m = a.menu()
            assert m is not None, label
            return m
    raise AssertionError(f"menu {label!r} missing")


def _submenu(menu, label: str):
    act = _find(menu, label)
    sub = act.menu()
    assert sub is not None, f"{label!r} is not a submenu"
    return sub


def _labels(menu) -> list[str]:
    return [_strip(a.text()) for a in menu.actions()]


def _win():
    """One shared QApplication + MainWindow (a second window aborts Qt)."""
    global _APP, _WIN
    if _WIN is None:
        from PySide6.QtWidgets import QApplication

        from app.settings import AppSettings
        from app.ui.main_window import MainWindow

        _APP = QApplication.instance() or QApplication(sys.argv)
        _WIN = MainWindow(AppSettings.load())
    return _WIN


def test_menu_structure_and_shortcuts() -> None:
    w = _win()
    got = [_strip(a.text()) for a in w.menuBar().actions()]
    assert got == MENUS, got

    assert _find(_menu("File"), "New Project").shortcut().toString() == "Ctrl+N"
    assert _find(_menu("File"), "New from Template\u2026") is not None
    assert _find(_menu("File"), "Open\u2026").shortcut().toString() == "Ctrl+O"
    assert _find(_menu("File"), "Save").shortcut().toString() == "Ctrl+S"
    assert _find(_menu("File"), "Save As\u2026").shortcut().toString() == "Ctrl+Shift+S"
    assert _find(_menu("File"), "Exit").shortcut().toString() == "Ctrl+Q"
    file_menu = _menu("File")
    assert _labels(file_menu) == [
        "New Project",
        "New from Template\u2026",
        "Open\u2026",
        "Recent projects",
        "Save",
        "Save As\u2026",
        "",
        "Import",
        "Export",
        "",
        "Open Work Folder",
        "",
        "Exit",
    ], _labels(file_menu)
    fimport = _submenu(file_menu, "Import")
    expected_import = [
        "Geometry\u2026",
        "Gerber/Excellon\u2026",
        "KiCad PCB\u2026",
    ]
    if w._odbpp_addon_available:
        expected_import.append("ODB++\u2026")
    expected_import += [
        "CST Studio (.cst / Package)\u2026",
        "Solidcraft Package\u2026",
        "",
        "FreeCAD\u2026",
    ]
    assert _labels(fimport) == expected_import, _labels(fimport)
    fexport = _submenu(file_menu, "Export")
    assert _labels(fexport) == ["STEP\u2026", "Solidcraft Package\u2026"], _labels(fexport)
    # Geometry: creation lives in "Add", files in "Import", far field in
    # "NF2FF" - the top level only keeps the edit actions and the two windows.
    geom = _menu("Geometry")
    geom_labels = _labels(geom)
    assert geom_labels == [
        "Add",
        "Import",
        "",
        "Edit Selected\u2026",
        "Duplicate Selected",
        "Delete Selected",
        "",
        "Variables\u2026",
        "Ports / Dumps\u2026",
        "NF2FF",
    ], geom_labels
    add = _submenu(geom, "Add")
    assert _labels(add) == [
        "Box\u2026",
        "Cylinder\u2026",
        "Cylindrical Shell\u2026",
        "Sphere\u2026",
        "Spherical Shell\u2026",
        "Lumped Element (R/L/C)\u2026",
        "Polygon\u2026",
        "Extruded Polygon\u2026",
        "Wire\u2026",
        "Curve\u2026",
        "",
        "Material\u2026",
        "Assignment\u2026",
        "Port\u2026",
        "Field Dump\u2026",
    ], _labels(add)
    imp = _submenu(geom, "Import")
    assert _find(imp, "CST Studio (.cst / Package)\u2026") is not None
    assert _find(imp, "Gerber/Excellon\u2026") is not None
    assert _find(imp, "KiCad PCB\u2026") is not None
    assert _find(imp, "Ports from KiCad nets\u2026") is not None
    assert _find(imp, "Ports from Gerber\u2026") is not None
    nf2ff = _submenu(geom, "NF2FF")
    assert _labels(nf2ff) == ["Edit NF2FF Box\u2026", "Fit NF2FF to Geometry"], _labels(nf2ff)
    assert _find(_menu("Mesh"), "Build Mesh").shortcut().toString() == "Ctrl+M"
    assert _find(_menu("Mesh"), "Rebuild from scratch\u2026") is not None
    assert _find(_menu("Mesh"), "Delete Mesh\u2026") is not None
    assert _find(_menu("Mesh"), "Coarsen PEC interiors\u2026") is not None
    assert _find(_menu("Mesh"), "Clear PEC interior rules") is not None
    assert _find(_menu("Mesh"), "New Scene (no mesh)\u2026") is not None
    assert _find(_menu("Mesh"), "Export CSX XML\u2026") is not None
    assert _find(_menu("Mesh"), "Export grid (JSON)\u2026") is not None
    assert _find(_menu("Mesh"), "Open in AppCSXCAD (3D)\u2026") is not None
    mesh_actions = _menu("Mesh").actions()
    mesh_labels = [_strip(a.text()) for a in mesh_actions]
    assert mesh_labels[-2:] == ["Mesh2FreeCAD", "Mesh2FreeCAD Parameters\u2026"]
    assert mesh_actions[-3].isSeparator()
    assert _find(_menu("Simulation"), "Run Simulation").shortcut().toString() == "Ctrl+R"
    assert (
        _find(_menu("Simulation"), "Run All Ports (full S-matrix)")
        .shortcut()
        .toString()
        == "Ctrl+Shift+R"
    )
    assert _find(_menu("Simulation"), "Export field dumps to VTK\u2026") is not None
    assert _find(_menu("Simulation"), "Export field video (MP4)\u2026") is not None
    assert _find(_menu("Simulation"), "Export field animation (GIF)\u2026") is not None
    assert (
        _find(_menu("AI"), "AI Assistant").shortcut().toString()
        == "Ctrl+Shift+A"
    )
    assert _find(_menu("AI"), "Explain last run\u2026") is not None
    assert _find(_menu("AI"), "Generate project\u2026") is not None
    assert _find(_menu("AI"), "Generate from prompt / datasheet\u2026") is not None
    assert _find(_menu("AI"), "Edit project with AI\u2026") is not None
    settings_menu = _menu("Settings")
    assert _find(settings_menu, "General Settings\u2026") is not None
    viewer_menu = _submenu(settings_menu, "Viewer settings")
    assert "Viewer settings\u2026" not in _labels(viewer_menu)
    assert _find(viewer_menu, "Field Viewer\u2026") is not None
    assert _find(viewer_menu, "3D Design\u2026") is not None
    assert _find(viewer_menu, "3D Antenna Pattern\u2026") is not None
    assert _find(viewer_menu, "Mesh-Viewer\u2026") is not None
    assert _find(_menu("AI"), "AI settings\u2026") is not None
    assert _find(_menu("AI"), "Undo AI change") is not None
    assert "prompt / datasheet" in w._ai_panel.btn_create_project.text()
    assert _find(_menu("Help"), "AI assistant (error analysis)\u2026") is not None
    assert _find(_menu("Help"), "AI project generation and edits\u2026") is not None
    assert _find(_menu("Help"), "AI implementation details\u2026") is not None
    assert _find(_menu("Help"), "Project templates (user)\u2026") is not None
    assert _find(_menu("View"), "Log Panel").shortcut().toString() == "Ctrl+L"
    assert _find(_menu("View"), "Project / Geometry Panel").shortcut().toString() == "Ctrl+B"
    assert _find(_menu("Help"), "Help for Current Tab").shortcut().toString() == "F1"
    assert _find(_menu("Help"), "Mesh repair (critical cells)\u2026") is not None
    assert _find(_menu("Help"), "PEC interiors\u2026") is not None
    assert _find(_menu("Help"), "Waveguide port gaps\u2026") is not None
    assert _find(_menu("Help"), "Polarization / phase center\u2026") is not None
    assert _find(_menu("Help"), "Export / interchange (STEP, grid, VTK)\u2026") is not None
    assert _find(_menu("Geometry"), "Delete Selected").shortcut().toString() == "Del"
    assert _find(_menu("Geometry"), "Duplicate Selected").shortcut().toString() == "Ctrl+D"

    presets = [_strip(a.text()) for a in _menu("Presets").actions()]
    assert presets == [
        "Preset: Patch Antenna\u2026",
        "Preset: Yagi Antenna\u2026",
        "Preset: PCB Filter\u2026",
        "Preset: PCB Bandpass (5.6 GHz)\u2026",
        "Preset: PCB Hairpin Bandpass (2.4 GHz)\u2026",
        "Preset: GPS L1 Patch (1.57542 GHz)\u2026",
        "Preset: WR62 Waveguide (10 GHz)\u2026",
        "Preset: WR62 Waveguide, CST-style Mode-Solver Ports\u2026",
        "",
        "New project from template\u2026",
        "Save current project as template\u2026",
    ], presets
    tabs = [_strip(a.text()) for a in _menu("View").actions()]
    for name in ("Geometry", "Mesh Viewer", "S-Params"):
        assert name in tabs, tabs
    assert "Mesh" not in tabs, f"Mesh tab should be removed (Mesh Parameters window): {tabs}"
    assert "Sim Params" not in tabs, (
        f"Sim Params tab should be removed (Simulation Parameters window): {tabs}"
    )
    assert "Ports / Dumps" not in tabs, (
        f"Ports / Dumps tab should be removed (Ports / Dumps window): {tabs}"
    )
    # the new window is reachable from the Geometry menu
    act = _find(_menu("Geometry"), "Ports / Dumps\u2026")
    assert act is not None, "Geometry menu is missing Ports / Dumps…"
    assert act.shortcut().toString() == "Ctrl+Shift+D"
    print("menus:", got)
    print("MENU STRUCTURE OK")


def test_menu_action_hits_button() -> None:
    w = _win()
    before = w.btn_log_toggle.isChecked()
    _find(_menu("View"), "Log Panel").trigger()
    assert w.btn_log_toggle.isChecked() != before, "Log Panel action did not toggle the button"
    _find(_menu("View"), "Log Panel").trigger()
    assert w.btn_log_toggle.isChecked() == before

    # checkable button state is mirrored on the action
    w.btn_log_toggle.setChecked(not before)
    assert _find(_menu("View"), "Log Panel").isChecked() == w.btn_log_toggle.isChecked()
    w.btn_log_toggle.setChecked(before)

    # menu entries follow the button's enabled state
    w.btn_run.setEnabled(False)
    for m in w.menuBar().actions():
        menu = m.menu()
        if menu is not None:
            menu.aboutToShow.emit()
    assert not _find(_menu("Simulation"), "Run Simulation").isEnabled()
    w.btn_run.setEnabled(True)
    print("MENU ACTION DELEGATION OK")


def test_view_menu_switches_tabs() -> None:
    w = _win()
    for title, idx in w._tab_title_map.items():
        w.tabs.setCurrentIndex(0)
        _find(_menu("View"), title).trigger()  # triggered(bool) must not clobber idx
        assert w.tabs.currentIndex() == idx, (title, w.tabs.currentIndex(), idx)
    # checked-state sync from the live tab
    _find(_menu("View"), "Mesh Viewer").trigger()
    _menu("View").aboutToShow.emit()
    assert _find(_menu("View"), "Mesh Viewer").isChecked()
    assert not _find(_menu("View"), "Geometry").isChecked()
    print("VIEW MENU TAB SWITCH OK")


def test_mesh2freecad_params_dialog() -> None:
    w = _win()
    from app.ui.mesh2freecad_params import Mesh2FreeCADParamsDialog

    dlg = Mesh2FreeCADParamsDialog(w, w.project)
    assert dlg.chk_step.isChecked() is False
    assert dlg.cmb_type.currentData() == "mesh"
    assert dlg.chk_grid.isChecked() is True
    assert dlg.cmb_grid_mode.isEnabled() is True
    assert dlg.cmb_grid_mode.currentData() == "all"
    assert dlg.chk_sheets.isChecked() is True
    assert dlg.chk_ports.isChecked() is True
    assert dlg.chk_keep.isChecked() is False
    dlg.chk_step.setChecked(True)
    dlg.chk_grid.setChecked(False)
    assert dlg.cmb_grid_mode.isEnabled() is False
    dlg.chk_grid.setChecked(True)
    dlg.cmb_grid_mode.setCurrentIndex(dlg.cmb_grid_mode.findData("boundary"))
    dlg.chk_sheets.setChecked(False)
    dlg.chk_ports.setChecked(False)
    dlg.chk_keep.setChecked(True)
    dlg._accept()

    spec = w.project.mesh2freecad
    assert spec.export_step is True
    assert spec.fcstd_object_type == "mesh"
    assert spec.voxel_grid is True
    assert spec.voxel_grid_mode == "boundary"
    assert spec.include_sheets is False
    assert spec.export_ports is False
    assert spec.keep_temp is True

    # Restore defaults for the following tests.
    dlg2 = Mesh2FreeCADParamsDialog(w, w.project)
    dlg2._restore_defaults()
    dlg2._accept()
    assert w.project.mesh2freecad.fcstd_object_type == "mesh"
    assert w.project.mesh2freecad.voxel_grid is True
    assert w.project.mesh2freecad.voxel_grid_mode == "all"
    assert w.project.mesh2freecad.export_ports is True
    print("MESH2FREECAD PARAMS DIALOG OK")


def test_sim_params_dialog() -> None:
    w = _win()
    act = _find(_menu("Simulation"), "Simulation Parameters\u2026")
    assert act.shortcut().toString() == "Ctrl+Shift+P"
    act.trigger()
    dlg = w._sim_params_dlg
    assert dlg is not None, "dialog not created"
    from PySide6.QtWidgets import QPushButton

    from app.ui.tab_help import help_for

    assert any(
        b.text() == "Help" for b in dlg.findChildren(QPushButton)
    ), "Simulation Parameters dialog has no Help button"
    assert "SIMULATION PARAMETERS" in help_for("Simulation Parameters"), "help topic missing"
    # edit in the dialog, Apply -> project + Sim Params tab both updated
    before = int(w.project.sim.max_timesteps)
    dlg.panel.spn_max_ts.setValue(before + 7)
    dlg.btn_apply.click()
    assert w.project.sim.max_timesteps == before + 7
    assert int(w.sim_params.spn_max_ts.value()) == before + 7
    # second open reuses + re-syncs the same window
    act.trigger()
    assert w._sim_params_dlg is dlg
    # Close without Apply discards edits
    dlg.panel.spn_max_ts.setValue(1)
    dlg.close()
    assert w.project.sim.max_timesteps == before + 7
    print("SIM PARAMS DIALOG OK")


def test_mesh_params_dialog() -> None:
    w = _win()
    act = _find(_menu("Mesh"), "Mesh Parameters\u2026")
    assert act.shortcut().toString() == "Ctrl+Shift+M"
    act.trigger()
    dlg = w._mesh_params_dlg
    assert dlg is not None, "dialog not created"
    assert dlg.isVisible()
    # Help button must exist and the topic must be in TAB_HELP
    from PySide6.QtWidgets import QPushButton

    def _help_btns(widget) -> list:
        out = []
        for child in widget.findChildren(QPushButton):
            if child.text() == "Help":
                out.append(child)
        return out

    helps = _help_btns(dlg)
    assert len(helps) >= 1, "Mesh Parameters dialog has no Help button"
    from app.ui.tab_help import help_for

    assert "MESH PARAMETERS" in help_for("Mesh Parameters"), "help topic missing"
    # Field and label tooltips must explain the values (screenshot request).
    from PySide6.QtWidgets import QLabel

    _labels = {lbl.text(): lbl for lbl in dlg.findChildren(QLabel)}
    assert "Center frequency f0" in _labels, sorted(_labels)
    assert _labels["Center frequency f0"].toolTip(), "f0 label has no tooltip"
    assert _labels["Start frequency"].toolTip(), "start label has no tooltip"
    assert _labels["Stop frequency"].toolTip(), "stop label has no tooltip"
    for _wdg in (
        dlg.panel.spn_f0,
        dlg.panel.spn_fc,
        dlg.panel.spn_start_f,
        dlg.panel.spn_stop_f,
        dlg.panel.cmb_excite,
        dlg.panel.edt_excite_file,
    ):
        assert _wdg.toolTip(), f"{_wdg} has no tooltip"
    # PCB profile fills the override widgets but must not touch the project
    before_min = w.project.mesh.min_cellsize
    dlg.panel.chk_profile_pcb.setChecked(True)
    assert w.project.mesh.min_cellsize == before_min, (
        "PCB profile wrote the project before Apply"
    )
    assert dlg.panel._selected_profile == "pcb"
    assert dlg.panel.cmb_preset.currentText() == "high"
    _ref = float(dlg.panel.spn_refined.value())
    _min = float(dlg.panel.spn_min_cell.value())
    _minz = float(dlg.panel.spn_min_cell_z.value())
    _max = float(dlg.panel.spn_max_cell.value())
    assert 0.0 < _min < _ref < _max, (_min, _ref, _max)
    assert abs(_min - _minz) < 1e-12, (_min, _minz)
    assert abs(float(dlg.panel.spn_grading.value()) - 1.3) < 1e-9
    assert dlg.panel.cmb_smooth.currentText() == "one_third_two_thirds"
    assert dlg.panel.chk_graded_transitions.isChecked()
    assert not dlg.panel.chk_solid_walls.isChecked()
    dlg.panel.chk_solid_walls.setChecked(True)
    assert not dlg.panel.chk_port_gaps.isChecked()
    dlg.panel.chk_port_gaps.setChecked(True)
    dlg.btn_apply.click()
    assert w.project.mesh.mesh_profile == "pcb"
    assert w.project.mesh.skip_solid_metal_wall_gaps is True
    assert w.project.mesh.skip_waveguide_port_gaps is True
    assert abs(float(w.project.mesh.min_cellsize) - _min) < 1e-9, (
        w.project.mesh.min_cellsize,
        _min,
    )
    # edit f0 in the dialog, Apply -> project updated + hidden form mirrored.
    # f0 is the excitation-centred source; start/stop are derived as f0 +/- fc,
    # so an unchanged start spin must NOT clobber f0.
    before_f0 = float(w.project.mesh.target_frequency or 2.45e9)
    dlg.panel.spn_f0.setValue(before_f0 / 1e9 + 0.1)
    dlg.btn_apply.click()
    want_f0 = before_f0 + 1e8
    assert abs(float(w.project.mesh.target_frequency) - want_f0) < 1.0, (
        want_f0,
        w.project.mesh.target_frequency,
    )
    assert abs(float(w.spn_f0.value()) * 1e9 - want_f0) < 1.0, w.spn_f0.value()
    # second open reuses the same window
    act.trigger()
    assert w._mesh_params_dlg is dlg
    # Close discards an unapplied edit (do NOT touch combos: cmb_preset's
    # currentTextChanged triggers the main-window sync and would clobber the
    # project on its own, which is unrelated to Close)
    dlg.panel.spn_f0.setValue(want_f0 / 1e9 + 0.2)  # unapplied edit
    dlg.close()
    assert abs(float(w.project.mesh.target_frequency) - want_f0) < 1.0
    print("MESH PARAMS DIALOG OK")


def test_gerber_import_dialog_scroll() -> None:
    """Long Gerber stackup form: content scrolls, buttons stay at the bottom."""
    from PySide6.QtWidgets import QDialogButtonBox, QScrollArea

    from app.freecad_io.gerber_import import GerberInspection
    from app.ui.gerber_import_dialog import GerberStackupDialog

    import tempfile

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "demo-F_Cu.gbr").write_text("G04 top*", encoding="utf-8")
        (root / "demo-B_Cu.gbr").write_text("G04 bottom*", encoding="utf-8")
        (root / "demo-PTH.drl").write_text("M48\nM30\n", encoding="utf-8")
        (root / "demo-top-pos.csv").write_text("Ref,X,Y\nR1,1,2\n", encoding="utf-8")
        (root / "stackup.json").write_text("{}", encoding="utf-8")
        w = _win()
        dlg = GerberStackupDialog(
            w,
            project=w.project,
            inspection=GerberInspection(),
            source=td,
        )
        dlg.resize(720, 480)
        dlg.show()
        _APP.processEvents()
        scroll = dlg.findChild(QScrollArea)
        assert scroll is not None, "Gerber dialog has no QScrollArea"
        assert scroll.widget() is not None
        assert not scroll.widget().findChildren(QDialogButtonBox), (
            "OK/Cancel buttons must not scroll with the content"
        )
        assert dlg.findChild(QDialogButtonBox) is not None
        assert scroll.verticalScrollBar().maximum() > 0, (
            "Gerber dialog content does not scroll in a short window"
        )
        # The selected folder's contents are listed in the dialog.
        assert dlg.tbl_files is not None
        assert dlg.tbl_files.rowCount() == 5, dlg.tbl_files.rowCount()
        rows = {
            dlg.tbl_files.item(i, 0).text(): dlg.tbl_files.item(i, 1).text()
            for i in range(dlg.tbl_files.rowCount())
        }
        assert "Gerber" in rows["demo-F_Cu.gbr"]
        assert "Bohrungen" in rows["demo-PTH.drl"]
        assert "ignoriert" in rows["demo-top-pos.csv"]
        assert "ignoriert" in rows["stackup.json"]
        dlg.close()
    print("GERBER IMPORT DIALOG SCROLL OK")


def test_log_mesh_report_tab() -> None:
    """The log panel has a second tab that shows the same mesh report."""
    w = _win()
    assert hasattr(w, "log_tabs")
    titles = [w.log_tabs.tabText(i) for i in range(w.log_tabs.count())]
    assert "Mesh Report" in titles, titles
    idx = titles.index("Mesh Report")
    # single source: setting the report fills BOTH the Mesh tab and the log tab
    w._set_mesh_report("hello mesh report")
    assert "hello mesh report" in w.mesh_report.toPlainText()
    assert "hello mesh report" in w.log_mesh_report.toPlainText()
    w.log_tabs.setCurrentIndex(idx)
    assert w.log_tabs.currentWidget() is w.log_mesh_report
    w._set_mesh_report("")  # reset
    print("LOG MESH REPORT TAB OK")


def test_mesh_viewer_scene_info_tab() -> None:
    """The 'Mesh Viewer Scene Info' tab mirrors the Mesh Viewer's info_view."""
    w = _win()
    assert hasattr(w, "mesh_viewer_scene_info")
    titles = [w.log_tabs.tabText(i) for i in range(w.log_tabs.count())]
    assert "Mesh Viewer Scene Info" in titles, titles
    idx = titles.index("Mesh Viewer Scene Info")
    assert w.log_tabs.indexOf(w.mesh_viewer_scene_info) == idx
    w.log_tabs.setCurrentIndex(idx)
    assert w.log_tabs.currentWidget() is w.mesh_viewer_scene_info
    # mirror fills the tab from the viewer's info_text()
    w.mesh_viewer._info_text = "hello scene info"
    w._sync_scene_info()
    assert "hello scene info" in w.mesh_viewer_scene_info.toPlainText()

    # viewer still holds its own copy
    assert "hello scene info" in w.mesh_viewer.info_text()
    print("MESH VIEWER SCENE INFO TAB OK")


def test_field_viewer_axes_menu() -> None:
    """View → Axes: check states follow the viewer, changes persist."""
    w = _win()
    v = w.vtk_viewer
    axes = None
    for a in _menu("View").actions():
        if _strip(a.text()) == "Axes" and a.menu() is not None:
            axes = a.menu()
            break
    assert axes is not None, [_strip(a.text()) for a in _menu("View").actions()]
    acts = axes._axes_actions
    before = v.axes_options()
    assert acts["show"].isChecked() == before["show"]
    assert acts["corner"].isChecked() == before["corner"]
    assert acts["ruler"].isChecked() == before["ruler"]
    font_act = acts["font"].get(int(before["font"]))
    if font_act is not None:
        assert font_act.isChecked(), "label font check state out of sync"

    acts["labels"].setChecked(not before["labels"])
    assert v.axes_options()["labels"] is (not before["labels"])
    assert w.settings.field_viewer_axes["labels"] is (not before["labels"])
    from app.settings import AppSettings

    assert AppSettings.load().field_viewer_axes.get("labels") is (not before["labels"])
    acts["labels"].setChecked(before["labels"])
    assert v.axes_options()["labels"] == before["labels"]
    print("FIELD VIEWER AXES MENU OK")


def test_project_panel_toggle() -> None:
    """Left Project / Geometry pane: View action + its right-click menu."""
    from PySide6.QtCore import Qt

    w = _win()
    act = _find(_menu("View"), "Project / Geometry Panel")
    assert act.shortcut().toString() == "Ctrl+B"
    assert act.isEnabled()
    # shown by default; the pane menu selects objects / deletes, but does NOT
    # offer hiding. Hiding belongs to the left content-edge splitter handler.
    assert not w.project_panel.isHidden()
    menu = w._build_project_panel_menu()
    texts = [_strip(a.text()) for a in menu.actions() if not a.isSeparator()]
    assert "Hide Project / Geometry panel" not in texts, texts
    sub_names = [
        _strip(a.text()) for a in menu.actions() if a.menu() is not None
    ]
    assert {"Add", "Geometries", "Ports", "Fields"} <= set(sub_names), sub_names
    add_sub = next(a.menu() for a in menu.actions() if _strip(a.text()) == "Add")
    add_labels = [_strip(a.text()) for a in add_sub.actions() if not a.isSeparator()]
    assert {
        "Box\u2026",
        "Cylinder\u2026",
        "Sphere\u2026",
        "Polygon\u2026",
        "Extruded Polygon\u2026",
        "Wire\u2026",
        "Curve\u2026",
        "Port\u2026",
        "Assignment\u2026",
        "Material\u2026",
        "Field Dump\u2026",
    } <= set(add_labels), add_labels
    assert "Delete selected" in texts, texts
    geom_sub = next(a.menu() for a in menu.actions() if _strip(a.text()) == "Geometries")
    assert geom_sub.actions(), "geometry selection submenu is empty"
    edge = w._build_project_panel_edge_menu()
    edge_texts = [
        _strip(a.text()) for a in edge.actions() if not a.isSeparator()
    ]
    assert "Hide Project / Geometry panel" in edge_texts, edge_texts
    assert w.project_panel_edge.contextMenuPolicy() == (
        Qt.ContextMenuPolicy.CustomContextMenu
    )
    assert w.project_panel_edge.width() == 6
    # triggering the edge hide entry hides the pane (same state as View action)
    for a in edge.actions():
        if _strip(a.text()) == "Hide Project / Geometry panel":
            a.trigger()
    assert w.project_panel.isHidden(), "pane not hidden"
    assert not w.btn_project_toggle.isChecked()
    assert not act.isChecked()
    # View action brings it back
    act.trigger()
    assert not w.project_panel.isHidden(), "pane not restored"
    assert w.btn_project_toggle.isChecked()
    # the settings flag follows (persisted on close/toggle)
    assert w.settings.project_panel_visible is True
    w._set_project_panel_visible(False)
    assert w.project_panel.isHidden() and w.settings.project_panel_visible is False
    w._set_project_panel_visible(True)
    assert not w.project_panel.isHidden()
    print("PROJECT PANEL TOGGLE OK")


def test_mesh_menu_repair_options() -> None:
    """Mesh menu: the Critical-cells submenu mirrors the viewer's right-click."""
    w = _win()
    mesh_menu = _menu("Mesh")

    # --- the submenu exists and mirrors the viewer's action set ----------
    sub_act = next(
        (
            a
            for a in mesh_menu.actions()
            if a.menu() is not None and _strip(a.text()).startswith("Critical cells")
        ),
        None,
    )
    assert sub_act is not None, [_strip(a.text()) for a in mesh_menu.actions()]
    sub = sub_act.menu()
    texts = [_strip(a.text()) for a in sub.actions() if not a.isSeparator()]
    for want in (
        "Mark critical cells",
        "Repair the worst open region\u2026",
        "Remove the offending line\u2026",
        "Snap onto the neighbour line\u2026",
        "Accept region (do not repair)",
        "Explain\u2026",
        "Enforce min cell size (repair)",
    ):
        assert want in texts, (want, texts)

    # --- without marks: global switches on, per-mark actions off ---------
    assert _find(sub, "Enforce min cell size (repair)").isEnabled()
    assert _find(sub, "Mark critical cells").isEnabled()
    for name in (
        "Repair the worst open region\u2026",
        "Remove the offending line\u2026",
        "Snap onto the neighbour line\u2026",
        "Accept region (do not repair)",
        "Explain\u2026",
    ):
        assert not _find(sub, name).isEnabled(), name

    # --- enforcement switch writes the MeshSpec -------------------------
    act = _find(sub, "Enforce min cell size (repair)")
    assert act.isCheckable(), "enforcement entry must be checkable"
    before = bool(getattr(w.project.mesh, "enforce_min_cellsize", False))
    assert act.isChecked() == before
    act.trigger()
    assert bool(w.project.mesh.enforce_min_cellsize) is (not before)
    assert act.isChecked() is (not before)

    # --- the Mesh Parameters checkbox follows, and Apply mirrors back ----
    _find(mesh_menu, "Mesh Parameters\u2026").trigger()
    dlg = w._mesh_params_dlg
    assert dlg is not None
    assert dlg.panel.chk_enforce_min.isChecked() is (not before)
    dlg.panel.chk_enforce_min.setChecked(before)
    dlg.btn_apply.click()
    assert act.isChecked() is before
    act.trigger()  # restore the toggled state, then put it back
    assert bool(w.project.mesh.enforce_min_cellsize) is (not before)
    act.trigger()
    assert bool(w.project.mesh.enforce_min_cellsize) is before

    # --- overlay entry and the viewer stay in sync ----------------------
    overlay = _find(sub, "Mark critical cells")
    assert overlay.isCheckable()
    start = bool(w.mesh_viewer._critical_on)
    overlay.trigger()
    assert w.mesh_viewer._critical_on is (not start)
    assert overlay.isChecked() is (not start)
    w.mesh_viewer.set_critical_enabled(start)
    assert overlay.isChecked() is start
    w.mesh_viewer.set_critical_enabled(False)
    assert overlay.isChecked() is False

    # --- with one open mark: same enablement as the right-click menu -----
    from app.meshing.critical_cells import CriticalCell

    # marks only exist after a build, and a build sets the project context
    w.mesh_viewer.set_project_context(
        project=w.project,
        primitives=w.primitives,
        ports=w.project.ports,
        nf2ff=w.project.nf2ff,
    )
    mark = CriticalCell(
        "timestep_cell", 2, (0.0, 0.0, 1.6), (1.0, 1.0, 1.635),
        min_cell=0.035, cause="artifact", penalty=46.0,
    )
    w.mesh_viewer.set_critical_cells([mark])
    w._sync_critical_menu()
    assert sub_act.text().startswith("Critical cells (1 open)"), sub_act.text()
    assert _find(sub, "Repair the worst open region\u2026").isEnabled()
    assert _find(sub, "Remove the offending line\u2026").isEnabled()
    assert not _find(sub, "Snap onto the neighbour line\u2026").isEnabled()  # no grid
    assert _find(sub, "Accept region (do not repair)").isEnabled()
    assert _find(sub, "Explain\u2026").isEnabled()

    # accept from the menu stores the region and closes the finding
    before_specs = len(getattr(w.project.mesh, "accepted_cells", None) or [])
    _find(sub, "Accept region (do not repair)").trigger()
    specs = list(getattr(w.project.mesh, "accepted_cells", None) or [])
    assert len(specs) == before_specs + 1, specs
    assert specs[-1]["axis"] == "z", specs
    assert sub_act.text() == "Critical cells", sub_act.text()
    assert not _find(sub, "Repair the worst open region\u2026").isEnabled()

    # --- 'Repair the worst open region…' without marks must not crash ----
    w.mesh_viewer.set_critical_cells([])
    w._sync_critical_menu()
    _find(sub, "Repair the worst open region\u2026").trigger()
    print("MESH MENU REPAIR OPTIONS OK")


def test_new_project_starts_empty() -> None:
    """File -> New Project must not resurrect a leftover work/untitled/csx.xml."""
    w = _win()
    w._on_new()
    assert w.project.name == "untitled"
    assert not w.primitives
    assert w.mesh_viewer._csx is None
    # cached scene/domain/auto grid from the previous project must be gone too
    assert w.mesh_viewer._scene_infos == [], w.mesh_viewer._scene_infos
    assert w.mesh_viewer._scene_area is None, w.mesh_viewer._scene_area
    assert w.mesh_viewer._auto_mesh is None
    assert w.mesh_viewer.info_text() == "", w.mesh_viewer.info_text()
    assert w.mesh_viewer_scene_info.toPlainText() == ""
    assert w.antenna_viewer.data is None
    # the Mesh Viewer would load a recorded CSX from the work dir; an unsaved,
    # empty project must not (work/untitled/csx.xml can be left by a session)
    assert w._load_recorded_csx() is False
    w._show_mesh_viewer()
    assert w.mesh_viewer._csx is None, "new project must not show an old mesh"
    # the S-Param "Loaded files" list is only filled by "Scan work dir"
    assert w.sparam_viewer.file_list.count() == 0
    assert w.sparam_viewer.network is None
    assert w.project.results == {}
    assert w._allow_auto_results is False
    w._on_show_sparams()
    assert w.sparam_viewer.file_list.count() == 0, (
        "S-param file list must stay empty until 'Scan work dir'"
    )
    assert w.sparam_viewer.network is None, (
        "new project must not auto-load old S-params from work/untitled"
    )
    w._on_show_antenna()
    assert w.antenna_viewer.data is None, (
        "new project must not auto-load old NF2FF data from work/untitled"
    )
    print("NEW PROJECT STARTS EMPTY OK")


def test_pcb_hairpin_preset() -> None:
    """Presets → PCB Hairpin Bandpass loads the 2.4 GHz RT/duroid project."""
    from PySide6.QtCore import Qt

    w = _win()
    w._on_load_pcb_hairpin()
    assert w.project.name == "pcb_hairpin"
    assert len(w.project.ports) == 2
    mats = {m.name for m in w.project.materials}
    assert {"copper", "rtduroid"} <= mats, mats
    names = [str(p.get("name")) for p in w.primitives]
    assert names.count("ground") == 1 and names.count("substrate") == 1
    assert len([n for n in names if n.startswith("res")]) == 15
    assert "feed_in" in names and "feed_out" in names
    # the tree lists the objects and the project file was written
    kinds = {
        str(w.tree.item(i).data(int(Qt.UserRole)))
        for i in range(w.tree.count())
    }
    assert {"prim", "mat", "port", "dump"} <= kinds, kinds
    from app.settings import AppSettings

    saved = AppSettings.load().work_path() / "pcb_hairpin" / "pcb_hairpin.fcsim.json"
    assert saved.exists(), saved
    print("PCB HAIRPIN PRESET OK")


def test_wr62_waveguide_preset() -> None:
    """Presets → WR62 Waveguide loads the TE10 guide with E/H/J dumps."""
    w = _win()
    w._on_load_wr62()
    assert w.project.name == "wr62_waveguide"
    assert len(w.project.ports) == 2
    assert all(p.type == "rect_waveguide" for p in w.project.ports)
    assert [d.quantity for d in w.project.dumps] == ["E", "H", "J"]
    assert len(w.primitives) == 4
    from app.settings import AppSettings

    saved = (
        AppSettings.load().work_path()
        / "wr62_waveguide"
        / "wr62_waveguide.fcsim.json"
    )
    assert saved.exists(), saved
    print("WR62 WAVEGUIDE PRESET OK")


def test_preset_clears_previous_result_viewers() -> None:
    """A preset is a project replacement: no old field/run data may survive."""
    from pathlib import Path

    w = _win()
    v = w.vtk_viewer
    v._series = [object()]
    v._series_labels = ["E"]
    v._current_path = Path("old_field.vtr")
    w._last_run_report = object()
    w._last_run_work = Path("old_work")
    w._last_run_log_path = Path("old_log")
    w._staged_run_dir = Path("old_staging")
    w._last_sweep_json = {"old": True}
    w._sweep_points = [1.0, 2.0]

    w._on_load_patch()

    assert v._series == [], "old Field Viewer series survived a preset load"
    assert v._current_path is None, "old Field Viewer path survived a preset load"
    assert w._last_run_report is None, "old run report survived a preset load"
    assert w._last_run_work is None, "old work path survived a preset load"
    assert w._staged_run_dir is None, "old staging folder survived a preset load"
    assert w._last_sweep_json is None, "old sweep state survived a preset load"
    assert w._sweep_points == [], "old sweep points survived a preset load"
    assert w.primitives, "patch preset did not load geometry"
    print("PRESET RESULT RESET OK")


def test_tree_selection_highlights_only_objects() -> None:
    """Only Prim/Port rows highlight the viewer — not materials or others."""
    from PySide6.QtCore import Qt

    w = _win()
    rows: dict[str, list[int]] = {}
    for i in range(w.tree.count()):
        kind = str(w.tree.item(i).data(Qt.UserRole) or "")
        rows.setdefault(kind, []).append(i)
    assert "mat" in rows and "prim" in rows, rows.keys()

    # a material row is not a scene object: no highlight
    w.tree.setCurrentRow(rows["mat"][0])
    hl = w.mesh_viewer.highlight()
    assert not hl["boxes"] and not hl["names"], hl
    assert not w.design_viewer._highlight_names

    # a primitive row highlights that object in the Mesh Viewer and in 3D
    w.tree.setCurrentRow(rows["prim"][0])
    hl = w.mesh_viewer.highlight()
    assert hl["boxes"] or hl["names"], hl
    assert hl["label"].startswith("Prim:"), hl
    assert w.design_viewer._highlight_names, w.design_viewer._highlight_names
    assert w.design_viewer._highlight_label.startswith("Prim:")

    # a port row highlights the port
    if "port" in rows:
        w.tree.setCurrentRow(rows["port"][0])
        hl = w.mesh_viewer.highlight()
        assert hl["label"].startswith("Port:"), hl
        assert w.design_viewer._highlight_label.startswith("Port:")

    # a repeat click toggles only the viewer mark; the row stays selected
    item = w.tree.item(rows["prim"][0])
    w.tree.setCurrentRow(rows["prim"][0])  # selection change -> serial++
    w._tree_last_click_serial = -1
    w._on_tree_item_clicked(item)  # the click that selected: no toggle
    assert w.mesh_viewer.highlight()["label"].startswith("Prim:"), (
        w.mesh_viewer.highlight()
    )
    w._tree_last_click = 0.0
    w._on_tree_item_clicked(item)  # repeat: clear the viewer mark
    assert w.mesh_viewer.highlight()["label"] == "", w.mesh_viewer.highlight()
    assert w.tree.selectedItems(), "row must stay selected"
    w._tree_last_click = 0.0
    w._on_tree_item_clicked(item)  # repeat again: restore the viewer mark
    assert w.mesh_viewer.highlight()["label"].startswith("Prim:"), (
        w.mesh_viewer.highlight()
    )
    assert w.tree.selectedItems()

    print("TREE SELECTION HIGHLIGHTS OBJECTS ONLY OK")


def test_design_viewer_tab() -> None:
    """3D Design tab exists, follows the project and raises no offscreen errors."""
    w = _win()
    assert "3D Design" in [w.tabs.tabText(i) for i in range(w.tabs.count())]
    assert w.design_tab_index >= 0
    w._on_show_design3d()
    assert w.tabs.currentIndex() == w.design_tab_index
    assert len(w.design_viewer._design_prims) == len(w.primitives)
    assert len(w.design_viewer._design_ports) == len(w.project.ports)
    assert w.design_viewer._design_nf2ff is w.project.nf2ff
    print("3D DESIGN TAB OK")


def main() -> int:
    failed = 0
    for t in (
        test_menu_structure_and_shortcuts,
        test_menu_action_hits_button,
        test_view_menu_switches_tabs,
        test_project_panel_toggle,
        test_field_viewer_axes_menu,
        test_mesh2freecad_params_dialog,
        test_sim_params_dialog,
        test_mesh_params_dialog,
        test_gerber_import_dialog_scroll,
        test_log_mesh_report_tab,
        test_mesh_viewer_scene_info_tab,
        test_mesh_menu_repair_options,
        test_new_project_starts_empty,
        test_pcb_hairpin_preset,
        test_wr62_waveguide_preset,
        test_preset_clears_previous_result_viewers,
        test_tree_selection_highlights_only_objects,
        test_design_viewer_tab,
    ):
        try:
            t()
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"[FAIL] {t.__name__}: {e!r}")
    print("Menu tests:", "PASS" if failed == 0 else f"{failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
