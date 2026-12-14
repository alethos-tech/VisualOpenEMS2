"""Smoke: Settings port defaults → FreeCAD/port import + PortDialog seed."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Import Qt before the app modules: on Windows some app imports load native
# libraries whose DLLs clash when PySide6 is imported later.
try:  # pragma: no cover - import-order guard for the smoke run
    from PySide6.QtWidgets import QApplication as _QApplication  # noqa: F401
except Exception:  # noqa: BLE001
    pass


def main() -> int:
    from app.freecad_io.port_marks import (
        normalize_port_dict,
        parse_ports_payload,
        port_defaults_from,
        ports_to_port_defs,
    )
    from app.settings import AppSettings

    # 1) Settings fields + port_defaults()
    s = AppSettings()
    assert s.default_port_type == "lumped"
    assert abs(s.default_port_resistance - 50.0) < 1e-9
    s.default_port_type = "msl"
    s.default_port_resistance = 75.0
    s.default_port_excite = False
    s.default_port_mesh_dirs = "xy"
    s.default_port_direction = "z"
    pd = s.port_defaults()
    assert pd["type"] == "msl"
    assert abs(pd["resistance"] - 75.0) < 1e-9
    assert pd["excite_port"] is False
    assert pd["mesh_dirs"] == "xy"
    assert pd["direction"] == "z"
    print("settings defaults:", pd)

    # 2) Defaults fill omitted fields; explicit CAD values win
    bare = {"name": "in1", "start": [0, 0, 0], "stop": [0, 0, 1]}
    nd = normalize_port_dict(bare, pd)
    assert nd is not None
    assert nd["type"] == "msl", nd
    assert abs(nd["resistance"] - 75.0) < 1e-9, nd
    assert nd["excite_port"] is False, nd
    assert nd["mesh_dirs"] == "xy", nd
    assert nd["direction"] == "z", nd  # forced by default direction

    explicit = {
        "name": "feed",
        "type": "lumped",
        "resistance": 50.0,
        "excite_port": True,
        "start": [1, 0, 0],
        "stop": [2, 0, 0],
    }
    nd2 = normalize_port_dict(explicit, pd)
    assert nd2 is not None
    assert nd2["type"] == "lumped", nd2
    assert abs(nd2["resistance"] - 50.0) < 1e-9, nd2
    assert nd2["excite_port"] is True, nd2
    print("explicit wins:", nd2)

    # 3) parse + ports_to_port_defs carry defaults
    payload = [
        {"name": "a", "start": [0, 0, 0], "stop": [0, 1, 0]},
        {
            "name": "b",
            "start": [0, 0, 0],
            "stop": [1, 0, 0],
            "type": "rect_waveguide",
            "resistance": 100.0,
            "excite_port": False,
        },
    ]
    defs = ports_to_port_defs(parse_ports_payload(payload, pd), pd)
    assert len(defs) == 2
    a = next(d for d in defs if d.name == "a")
    b = next(d for d in defs if d.name == "b")
    assert a.type == "msl" and abs(a.resistance - 75.0) < 1e-9
    assert a.excite_port is False
    assert b.type == "rect_waveguide" and abs(b.resistance - 100.0) < 1e-9
    assert b.excite_port is False
    print("defs:", [(d.name, d.type, d.resistance, d.excite_port) for d in defs])

    # 4) port_defaults_from accepts dict / settings / None
    assert port_defaults_from(None)["type"] == "lumped"
    assert port_defaults_from({"resistance": 30.0})["resistance"] == 30.0
    assert port_defaults_from(s)["type"] == "msl"

    # 5) MainWindow: port list edit actions + settings log
    from PySide6.QtWidgets import QApplication

    from app.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication(sys.argv)
    settings = AppSettings.load()
    settings.default_port_resistance = 75.0
    settings.default_port_type = "msl"
    win = MainWindow(settings)
    win.show()
    app.processEvents()

    assert hasattr(win, "btn_edit_port") and hasattr(win, "btn_del_port")
    assert hasattr(win, "_on_edit_port") and hasattr(win, "_on_remove_port")

    # seed Add Port dialog from defaults without opening dialog
    from app.models.project import PortDef as _PD

    pd = settings.port_defaults()
    seed = _PD(name="in1", type=pd["type"], resistance=pd["resistance"])
    assert seed.type == "msl"
    assert abs(seed.resistance - 75.0) < 1e-9

    win.project.ports.append(seed)
    win._refresh_ports()
    app.processEvents()
    assert win.port_list.count() == 1
    win.port_list.setCurrentRow(0)
    assert win._selected_port_index() == 0

    # remove via handler
    win._on_remove_port()
    app.processEvents()
    assert win.port_list.count() == 0
    assert win.project.ports == []

    # settings dialog fields exist (construct without exec)
    # just ensure method compiles by checking callable
    assert callable(win._on_settings)

    # 6) PortDialog MSL fields (propagation/excitation axis) round-trip
    from app.models.project import PortDef as _PD2
    from app.ui.geometry_editors import PortDialog

    msl = _PD2(
        name="msl1",
        type="msl",
        start=[-10.0, -1.0, 1.6],
        stop=[0.0, 1.0, 0.0],
        prop_direction="x",
        exc_direction="z",
    )
    dlg = PortDialog(win, port=msl)
    _form = dlg.layout()
    assert _form.labelForField(dlg.cmb_dir).text().startswith("Direction (unused for MSL)")
    assert _form.isRowVisible(dlg.cmb_dir) is False, "MSL uses its own two axes"
    assert _form.isRowVisible(dlg.cmb_prop) is True
    assert _form.isRowVisible(dlg.cmb_exc) is True
    assert dlg.cmb_prop.currentData() == "x", dlg.cmb_prop.currentData()
    assert dlg.cmb_exc.currentData() == "z", dlg.cmb_exc.currentData()
    dlg.cmb_prop.setCurrentIndex(dlg.cmb_prop.findData("y"))
    dlg._accept()
    assert dlg.result_port is not None
    assert dlg.result_port.type == "msl"
    assert dlg.result_port.prop_direction == "y"
    assert dlg.result_port.exc_direction == "z"
    print("msl dialog axes:", dlg.result_port.prop_direction, dlg.result_port.exc_direction)

    # 6b) S-param reference: Auto (openEMS) default, Feed_R and fixed value
    assert dlg.cmb_sparam_ref.currentData() == "auto"
    assert _form.labelForField(dlg.spn_r).text() == "Feed_R (Ω)"
    assert _form.isRowVisible(dlg.spn_sparam_ref_z0) is False
    _port_ref = dlg.cmb_sparam_ref.findData("port")
    assert _port_ref >= 0
    assert dlg.cmb_sparam_ref.itemText(_port_ref) == "Port resistance (Feed_R)"

    msl_fixed = _PD2(
        name="msl_fixed",
        type="msl",
        start=[-10.0, -1.0, 1.6],
        stop=[0.0, 1.0, 0.0],
        sparam_ref_mode="fixed",
        sparam_ref_z0=75.0,
    )
    dlg_fixed = PortDialog(win, port=msl_fixed)
    assert dlg_fixed.cmb_sparam_ref.currentData() == "fixed"
    assert dlg_fixed.layout().isRowVisible(dlg_fixed.spn_sparam_ref_z0) is True
    assert dlg_fixed.spn_sparam_ref_z0.value() == 75.0
    dlg_fixed._accept()
    assert dlg_fixed.result_port.sparam_ref_mode == "fixed"
    assert dlg_fixed.result_port.sparam_ref_z0 == 75.0

    wg = _PD2(
        name="wg",
        type="rect_waveguide",
        start=[0.0, 0.0, 0.0],
        stop=[0.0, 0.0, 1.0],
        direction="z",
        wg_a=10.0,
        wg_b=5.0,
    )
    dlg_wg = PortDialog(win, port=wg)
    assert dlg_wg.cmb_sparam_ref.findData("port") == -1
    print("S-param reference field: Auto / Feed_R / fixed OK")

    # 7) "Active" option: dialog round-trip, list marker, quick toggle button
    off = _PD2(name="off1", start=[0, 0, 0], stop=[0, 0, 1], direction="z", active=False)
    dlg_off = PortDialog(win, port=off)
    assert dlg_off.chk_active.isChecked() is False, "dialog must show the port as inactive"
    dlg_off._accept()
    assert dlg_off.result_port.active is False, dlg_off.result_port
    dlg_on = PortDialog(
        win,
        port=_PD2(name="on1", start=[0, 0, 0], stop=[0, 0, 1], direction="z"),
    )
    assert dlg_on.chk_active.isChecked() is True, "ports default to active"
    dlg_on._accept()
    assert dlg_on.result_port.active is True

    win.project.ports = [off]
    win._refresh_ports()
    win.port_list.setCurrentRow(0)
    assert "[off]" in win.port_list.item(0).text(), win.port_list.item(0).text()
    _port_rows = [
        win.tree.item(i).text()
        for i in range(win.tree.count())
        if win.tree.item(i).text().startswith("Port:")
    ]
    assert _port_rows and "[off]" in _port_rows[0], _port_rows
    win._on_toggle_port_active()
    assert win.project.ports[0].active is True, "toggle did not switch it on"
    assert "[off]" not in win.port_list.item(0).text(), win.port_list.item(0).text()
    win._on_toggle_port_active()
    assert win.project.ports[0].active is False
    win._drain_log_queue()
    assert "inactive" in win.log_view.toPlainText(), win.log_view.toPlainText()[-200:]
    print("port 'Active' option (dialog/list/toggle): OK")

    # 8) Lumped width option: "line" vs "area = metal width"
    #    (Port dialog combo + the main window helper that rebuilds the box)
    assert _PD2(name="d").lumped_width == "line", "lumped ports default to a line"
    ln = _PD2(
        name="ln1",
        start=[4.25, 2.5, 1.0],
        stop=[4.25, 2.5, 0.035],
        direction="z",
        metal="strip",
    )
    dlg_ln = PortDialog(win, port=ln)
    _form_ln = dlg_ln.layout()
    assert _form_ln.labelForField(dlg_ln.cmb_dir).text() == "Excitation direction"
    assert _form_ln.isRowVisible(dlg_ln.cmb_dir) is True
    assert _form_ln.isRowVisible(dlg_ln.cmb_prop) is False
    assert _form_ln.isRowVisible(dlg_ln.cmb_exc) is False
    assert "Start and Stop must differ" in dlg_ln.lbl_hint.text()
    assert dlg_ln.cmb_width.isEnabled() is True
    assert dlg_ln.cmb_width.currentData() == "line", dlg_ln.cmb_width.currentText()
    dlg_ln.cmb_width.setCurrentIndex(dlg_ln.cmb_width.findData("y"))
    dlg_ln._accept()
    assert dlg_ln.result_port.lumped_width == "y", dlg_ln.result_port
    assert dlg_ln.result_port.metal == "strip", "the metal reference must survive"
    dlg_msl = PortDialog(win, port=msl)
    assert dlg_msl.cmb_width.isEnabled() is False, "MSL ports have no lumped width"
    dlg_msl._accept()
    assert dlg_msl.result_port.lumped_width == "line", dlg_msl.result_port

    win.primitives = [
        {"kind": "box", "name": "strip", "start": [0.0, 2.0, 1.0], "stop": [10.0, 3.0, 1.035]}
    ]
    conv = _PD2(
        name="conv",
        start=[4.25, 2.5, 1.0],
        stop=[4.25, 2.5, 0.035],
        direction="z",
        lumped_width="y",
        metal="strip",
    )
    win._apply_port_width(conv, previous="line")  # line -> area
    assert abs(conv.start[1] - 2.0) < 1e-12 and abs(conv.stop[1] - 3.0) < 1e-12, conv
    assert conv.start[0] == conv.stop[0] == 4.25, "the line axis must stay a sheet"
    assert abs(conv.start[2] - 1.0) < 1e-12 and abs(conv.stop[2] - 0.035) < 1e-12, conv
    # unchanged mode: hand-edited Start/Stop values survive
    hand = _PD2(
        name="hand",
        start=[4.0, 2.2, 1.0],
        stop=[4.0, 2.8, 0.035],
        direction="z",
        lumped_width="y",
        metal="strip",
    )
    win._apply_port_width(hand, previous="y")
    assert hand.start[0] == 4.0 and hand.start[1] == 2.2, hand
    # area -> line: collapse the transverse axes to the middle
    conv.lumped_width = "line"
    win._apply_port_width(conv, previous="y")
    assert conv.start[1] == conv.stop[1] == 2.5, conv
    assert conv.start[0] == conv.stop[0] == 4.25, conv
    # a width along the excitation direction is not a width -> line
    bad = _PD2(
        name="bad",
        start=[0.0, 0.0, 0.0],
        stop=[0.0, 0.0, 1.0],
        direction="z",
        lumped_width="z",
        metal="strip",
    )
    win._apply_port_width(bad, previous="line")
    assert bad.lumped_width == "line", bad
    win._drain_log_queue()
    assert "excitation direction" in win.log_view.toPlainText()
    print("lumped width 'line' / 'area = metal width': OK")

    # 8b) Area mode with a line box (screenshot case): Start/Stop differ only
    #     along z, the mode says "area along y", and the old/manual port has no
    #     saved metal.  The metal under Start must be found and the line
    #     widened to the strip even when the mode did not change.
    win.primitives = [
        {
            "kind": "box",
            "name": "strip",
            "material": "copper",
            "start": [0.0, 2.0, 1.0],
            "stop": [10.0, 3.0, 1.035],
        },
        {
            "kind": "box",
            "name": "gnd",
            "material": "copper",
            "start": [0.0, 0.0, 0.0],
            "stop": [10.0, 5.0, 0.035],
        },
    ]
    stale = _PD2(
        name="in4",
        start=[4.25, 2.5, 1.0],
        stop=[4.25, 2.5, 0.035],
        direction="z",
        lumped_width="y",
        metal="",
    )
    win._apply_port_width(stale, previous="y")
    assert abs(stale.start[1] - 2.0) < 1e-12, stale
    assert abs(stale.stop[1] - 3.0) < 1e-12, stale
    assert stale.start[0] == stale.stop[0] == 4.25, stale
    assert stale.metal == "strip", stale.metal

    # Manually entered port: the metal is resolved from Start and the dialog
    # already shows the widened Start/Stop when "Area along y" is chosen.
    manual = _PD2(
        name="manual",
        start=[4.25, 2.5, 1.0],
        stop=[4.25, 2.5, 0.035],
        direction="z",
        lumped_width="line",
    )
    preview = win._port_width_preview("y", manual.start, manual.stop, "z", "")
    assert preview is not None, "no preview for a resolvable metal"
    assert abs(preview[0][1] - 2.0) < 1e-12, preview
    assert abs(preview[1][1] - 3.0) < 1e-12, preview
    assert preview[2] == "strip", preview[2]

    live = PortDialog(win, port=manual, width_preview=win._port_width_preview)
    assert live.cmb_width.currentData() == "line"
    live.cmb_width.setCurrentIndex(live.cmb_width.findData("y"))
    assert abs(live.spn_start[1].safe_value() - 2.0) < 1e-12, live.spn_start[1].text()
    assert abs(live.spn_stop[1].safe_value() - 3.0) < 1e-12, live.spn_stop[1].text()
    live._accept()
    assert live.result_port is not None
    assert live.result_port.metal == "strip", live.result_port.metal
    assert abs(live.result_port.start[1] - 2.0) < 1e-12
    print("automatic area width for manual/old ports: OK")

    # 8c) Every numeric field of the geometry dialogs is left-aligned
    #     (Windows draws spin boxes right-aligned by default).
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QAbstractSpinBox

    from app.models.project import MaterialDef
    from app.ui.geometry_editors import (
        DumpDialog,
        MaterialDialog,
        PrimitiveBoxDialog,
    )

    checked: list[str] = []
    for dialog in (
        PortDialog(win),
        PrimitiveBoxDialog(win),
        DumpDialog(win),
        MaterialDialog(
            win, material=MaterialDef(name="substrate", kind="dielectric")
        ),
    ):
        boxes = dialog.findChildren(QAbstractSpinBox)
        assert boxes, dialog.windowTitle()
        for box in boxes:
            assert int(box.alignment()) & int(Qt.AlignmentFlag.AlignLeft), (
                dialog.windowTitle(),
                type(box).__name__,
                box.alignment(),
            )
            checked.append(f"{dialog.windowTitle()}:{type(box).__name__}")
        vector_fields = list(getattr(dialog, "spn_start", []) or []) + list(
            getattr(dialog, "spn_stop", []) or []
        )
        for field in vector_fields:
            assert int(field.alignment()) & int(Qt.AlignmentFlag.AlignLeft), (
                dialog.windowTitle(),
                "VariableField",
                field.alignment(),
            )
        dialog.show()
        app.processEvents()
        content_width = dialog.minimumSizeHint().width()
        assert dialog.width() <= content_width + 1, (
            dialog.windowTitle(),
            dialog.width(),
            content_width,
        )
        dialog.close()
        dialog.deleteLater()

    from app.ui.object_display import DisplayOptionsWidget

    display = DisplayOptionsWidget(win)
    assert int(display.spn_transparency.alignment()) & int(Qt.AlignmentFlag.AlignLeft)
    display.deleteLater()

    from app.ui.gerber_import_dialog import _spin as _gerber_spin
    from app.ui.kicad_import_dialog import _spin as _kicad_spin

    for factory in (_kicad_spin, _gerber_spin):
        box = factory(0.0, 10.0, 3, 0.1)
        assert int(box.alignment()) & int(Qt.AlignmentFlag.AlignLeft)
        box.deleteLater()
    assert len(checked) >= 8, checked
    print("geometry dialogs: numeric fields left-aligned: OK")

    # 9) "Reverse" option: dialog round-trip + list/tree marker
    plain = _PD2(name="r0", start=[0, 0, 1.0], stop=[0, 0, 0.0], direction="z")
    assert plain.reverse is False, "ports default to 'not reversed'"
    dlg_rev = PortDialog(win, port=plain)
    assert dlg_rev.chk_reverse.isChecked() is False
    dlg_rev.chk_reverse.setChecked(True)
    dlg_rev._accept()
    assert dlg_rev.result_port.reverse is True, dlg_rev.result_port
    # the box is NOT swapped in the project - only the generated script swaps it
    assert dlg_rev.result_port.start == [0, 0, 1.0], dlg_rev.result_port.start
    assert dlg_rev.result_port.stop == [0, 0, 0.0], dlg_rev.result_port.stop
    assert dlg_rev.result_port.oriented() == ([0, 0, 0.0], [0, 0, 1.0])

    win.project.ports = [dlg_rev.result_port]
    win._refresh_ports()
    win.port_list.setCurrentRow(0)
    assert "[rev]" in win.port_list.item(0).text(), win.port_list.item(0).text()
    _port_rows = [
        win.tree.item(i).text()
        for i in range(win.tree.count())
        if win.tree.item(i).text().startswith("Port:")
    ]
    assert _port_rows and "[rev]" in _port_rows[0], _port_rows
    # editing keeps the flag, unticking clears it again
    again = PortDialog(win, port=dlg_rev.result_port)
    assert again.chk_reverse.isChecked() is True, "dialog must show the flag"
    again.chk_reverse.setChecked(False)
    again._accept()
    assert again.result_port.reverse is False
    print("port 'Reverse' option (dialog/script/list/tree): OK")

    win.close()
    print("PORT DEFAULTS SMOKE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
