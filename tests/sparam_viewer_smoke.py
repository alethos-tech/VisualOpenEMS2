"""Headless smoke for SParamViewer using offscreen Qt."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication

import numpy as np

from app.ui.sparam_viewer import (
    SParamFilePickerDialog,
    SParamPercentDialog,
    SParamViewer,
    find_latest_sparam_files,
    load_network_from_path,
)


def main() -> int:
    work = APP_ROOT / "work"
    files = find_latest_sparam_files(work)
    print("discovered:", files)
    if not files:
        print("FAIL: no sparam files under work/")
        return 1
    # Prefer a 4-port fixture: the multi-trace preset checks below need
    # S11/S22/S33/S44; the newest file in work/ may be a 1-port result.
    touch = next((p for p in files if p.suffix.lower() == ".s4p"), None)
    if touch is None:
        touch = next(
            (p for p in files if p.suffix.lower().startswith(".s")), files[0]
        )
    print("loading", touch)
    ntwk = load_network_from_path(touch)
    print("network", ntwk.nports, "pts", len(ntwk.f))

    app = QApplication.instance() or QApplication(sys.argv)
    viewer = SParamViewer(work_dir=work)
    viewer.resize(1100, 800)
    # do not auto-load via file list; load explicitly
    viewer.load_path(touch)
    print("info:", viewer.lbl_info.text())
    print("ports combo:", [viewer.cmb_port.itemText(i) for i in range(viewer.cmb_port.count())])
    print("trace S11", None if viewer._trace("S11") is None else viewer._trace("S11").shape)

    # --- display smoothing (active trace) --------------------------------
    raw_s11 = viewer._trace("S11")
    if raw_s11 is None:
        print("FAIL: S11 trace missing for smoothing check")
        return 16
    raw_copy = raw_s11.copy()
    viewer.set_smoothing_percent(10)
    smoothed_s11 = viewer._trace("S11")
    if smoothed_s11 is None or np.array_equal(raw_copy, smoothed_s11):
        print("FAIL: 10 % smoothing did not change the trace")
        return 16
    if viewer.smoothing_percent() != 10:
        print("FAIL: active trace smoothing is not 10 %")
        return 16
    viewer.set_smoothing_percent(0)
    if not np.allclose(viewer._trace("S11"), raw_copy):
        print("FAIL: 0 % smoothing did not restore the raw trace")
        return 16
    viewer.popout_graph()
    app.processEvents()
    popout = viewer._graph_win
    if popout is None or popout.spn_smooth.value() != 0:
        print("FAIL: pop-out smoothing control not initialised")
        return 16
    popout.spn_smooth.setValue(5)
    app.processEvents()
    if viewer.smoothing_percent() != 5:
        print("FAIL: pop-out smoothing did not reach the active trace")
        return 16
    viewer.set_smoothing_percent(0)
    if popout.spn_smooth.value() != 0:
        print("FAIL: pop-out smoothing control not synchronised")
        return 16
    viewer.restore_graph_to_tab()
    app.processEvents()
    print("display smoothing OK")

    # --- per-trace smoothing ----------------------------------------------
    raw_s11 = viewer._trace_from_matrix(
        np.asarray(viewer.network.s), "S11"
    ).copy()
    raw_s22 = viewer._trace_from_matrix(
        np.asarray(viewer.network.s), "S22"
    ).copy()
    viewer.set_trace_smoothing("S22", 5.0, dataset_index=0)
    if np.allclose(viewer._trace("S22"), raw_s22):
        print("FAIL: S22 should be smoothed at 5 %")
        return 19
    viewer.set_trace_smoothing("S11", 0.0, dataset_index=0)
    if not np.array_equal(viewer._trace("S11"), raw_s11):
        print("FAIL: S11 at 0 % is not raw")
        return 19
    if viewer.smoothing_percent() != 0:
        print("FAIL: active S11 should report 0 %")
        return 19
    viewer._activate_dataset(0, "S22")
    if viewer.smoothing_percent() != 5:
        print("FAIL: active S22 should report 5 %")
        return 19
    viewer.set_trace_smoothing("S22", 0.0, dataset_index=0)
    viewer._activate_dataset(0, "S11")
    print("per-trace smoothing OK")

    # --- multiple files / datasets ---------------------------------------
    s1p_files = [p for p in files if p.suffix.lower() == ".s1p"]
    if len(s1p_files) >= 2:
        viewer._activate_dataset(0, "S11")
        before = len(viewer.datasets)
        added = viewer.add_datasets(s1p_files[:2], show_error=False)
        if added != 2 or len(viewer.datasets) != before + 2:
            print("FAIL: dataset files not loaded")
            return 17
        if viewer.curve_tree.topLevelItemCount() != len(viewer.datasets):
            print("FAIL: dataset tree not populated")
            return 17
        viewer._redraw()
        app.processEvents()
        legend = viewer.figure.axes[0].get_legend()
        labels = [t.get_text() for t in legend.get_texts()] if legend else []
        for ds in viewer.datasets[before:]:
            name = viewer._dataset_label(ds)
            if not any(name in label for label in labels):
                print("FAIL: dataset missing from legend:", name, labels)
                return 17
        first_new = viewer.datasets[before]
        first_new.traces["S11"].visible = False
        viewer._rebuild_curve_tree()
        viewer._redraw()
        app.processEvents()
        if first_new.traces["S11"].visible:
            print("FAIL: dataset visibility toggle did not reach the model")
            return 17
        first_new.traces["S11"].visible = True
        viewer._rebuild_curve_tree()
        # A marker must list values from every loaded file that covers it.
        mid = float(np.mean(viewer.network.f))
        covering = [
            ds
            for ds in viewer.datasets[before:]
            if float(np.min(ds.network.f)) <= mid <= float(np.max(ds.network.f))
        ]
        if covering:
            viewer._clear_markers()
            viewer._add_marker_at_freq(mid)
            rows = [
                viewer.marker_list.item(i).text()
                for i in range(viewer.marker_list.count())
            ]
            for ds in covering:
                if not any(viewer._dataset_label(ds) in row for row in rows):
                    print(
                        "FAIL: marker list misses a loaded file:",
                        viewer._dataset_label(ds),
                        rows,
                    )
                    return 17
            viewer._clear_markers()
        viewer.remove_dataset(before)
        viewer.remove_dataset(before)
        if len(viewer.datasets) != before:
            print("FAIL: removing datasets left the wrong number")
            return 17
        picker = SParamFilePickerDialog(s1p_files[0].parent, None, [], viewer)
        if picker.list.count() < 1:
            print("FAIL: file picker lists no files")
            return 17
        picker._check_all(True)
        if not picker.selected_paths():
            print("FAIL: file picker returns no checked files")
            return 17
        picker.close()
        print("file picker OK")
        print("multiple files OK")
    else:
        print("SKIP: fewer than two s1p fixtures for the dataset check")

    # --- tree checkbox sync, marker rows, wheel smoothing -----------------
    viewer._activate_dataset(0, "S11")
    viewer._clear_markers()
    root = viewer.curve_tree.topLevelItem(0)
    s21_item = next(
        (
            root.child(i)
            for i in range(root.childCount())
            if root.child(i).text(1) == "S21"
        ),
        None,
    )
    if s21_item is None:
        print("FAIL: S21 tree item missing")
        return 20
    s21_item.setCheckState(0, Qt.CheckState.Checked)
    app.processEvents()
    if not viewer.datasets[0].traces["S21"].visible:
        print("FAIL: tree checkbox did not reach the model")
        return 20
    hidden_s21 = next(
        (
            viewer.trace_list.item(i)
            for i in range(viewer.trace_list.count())
            if viewer.trace_list.item(i).text() == "S21"
        ),
        None,
    )
    if hidden_s21 is None or hidden_s21.checkState() != Qt.CheckState.Checked:
        print("FAIL: tree checkbox did not sync the marker list source")
        return 20
    f_mid = float(np.mean(viewer.network.f))
    viewer._add_marker_at_freq(f_mid)
    rows = [
        viewer.marker_list.item(i).text()
        for i in range(viewer.marker_list.count())
    ]
    if not any("S11" in row for row in rows) or not any(
        "S21" in row for row in rows
    ):
        print("FAIL: marker list does not show every visible trace:", rows)
        return 20
    viewer._clear_markers()

    # Mouse wheel over the Smooth % cell: 0.1 % steps.
    viewer.set_trace_smoothing("S21", 0.0, dataset_index=0)
    app.processEvents()
    root = viewer.curve_tree.topLevelItem(0)
    s21_item = next(
        root.child(i)
        for i in range(root.childCount())
        if root.child(i).text(1) == "S21"
    )
    rect = viewer.curve_tree.visualItemRect(s21_item)
    pos = QPoint(viewer.curve_tree.columnViewportPosition(2) + 10, rect.center().y())
    wheel = QWheelEvent(
        QPointF(pos),
        QPointF(viewer.curve_tree.viewport().mapToGlobal(pos)),
        QPoint(0, 0),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(viewer.curve_tree.viewport(), wheel)
    app.processEvents()
    if abs(viewer.datasets[0].traces["S21"].smooth_percent - 0.1) > 1e-9:
        print(
            "FAIL: mouse wheel did not add 0.1 %:",
            viewer.datasets[0].traces["S21"].smooth_percent,
        )
        return 20
    viewer.set_trace_smoothing("S21", 0.0, dataset_index=0)
    percent_dlg = SParamPercentDialog("Smoothing", "Value:", 1.0, viewer)
    if percent_dlg.spin.singleStep() != 0.1 or percent_dlg.spin.decimals() != 1:
        print("FAIL: percent dialog does not use 0.1 % steps")
        return 20
    percent_dlg.close()
    print("tree checkbox / marker rows / wheel smoothing OK")

    # --- visibility and active switching ----------------------------------
    viewer._activate_dataset(0, "S11")
    for i in range(viewer.trace_list.count()):
        item = viewer.trace_list.item(i)
        if item.text() != "S11":
            item.setCheckState(Qt.CheckState.Unchecked)
    app.processEvents()
    if viewer._checked_traces() != ["S11"]:
        print(
            "FAIL: active trace should be the only visible trace",
            viewer._checked_traces(),
        )
        return 15
    s11_item = next(
        (
            viewer.trace_list.item(i)
            for i in range(viewer.trace_list.count())
            if viewer.trace_list.item(i).text() == "S11"
        ),
        None,
    )
    if s11_item is None:
        print("FAIL: S11 trace item missing")
        return 15
    s11_item.setCheckState(Qt.CheckState.Unchecked)
    app.processEvents()
    if "S11" in viewer._checked_traces():
        print("FAIL: S11 checkbox did not hide the trace")
        return 15
    viewer._activate_dataset(0, "S21")
    app.processEvents()
    if viewer.active_key != "S21":
        print("FAIL: S21 did not become active")
        return 15
    labels = [line.get_label() for line in viewer.figure.axes[0].lines]
    if not any("S21" in label for label in labels):
        print("FAIL: active S21 is not drawn:", labels)
        return 15
    if any("S11" in label for label in labels):
        print("FAIL: hidden S11 is still drawn:", labels)
        return 15
    viewer.datasets[0].traces["S21"].visible = False
    viewer._activate_dataset(0, "S11")
    viewer.datasets[0].traces["S11"].visible = True
    viewer._rebuild_curve_tree()
    viewer._redraw()
    print("active trace visibility OK")

    # --- explicit export: Touchstone, CSV, ASCII --------------------------
    import tempfile

    import skrf as rf

    from app.postproc.sparams import (
        export_network_touchstone,
        write_sparam_ascii,
        write_sparam_csv,
    )

    if not viewer.btn_export.isEnabled():
        print("FAIL: export button disabled with a loaded network")
        return 13
    if viewer._export_basename() != touch.stem:
        print(
            "FAIL: export must use the current file stem:",
            viewer._export_basename(),
            "!=",
            touch.stem,
        )
        return 13
    empty_viewer = SParamViewer(work_dir=work)
    if empty_viewer.btn_export.isEnabled():
        print("FAIL: export button enabled without data")
        return 13
    if empty_viewer._export_basename() != "sparams":
        print("FAIL: fallback export basename is not 'sparams'")
        return 13
    test_net = rf.Network(
        f=[1e9, 2e9],
        s=np.array(
            [
                [[0.1 + 0.2j, 0.3], [0.4, 0.5 - 0.1j]],
                [[0.2, 0.1j], [0.0, 0.6]],
            ]
        ),
        z0=50,
    )
    out_dir = Path(tempfile.mkdtemp(prefix="sparam_export_"))
    touch_out = export_network_touchstone(test_net, out_dir / "sparams")
    back = rf.Network(str(touch_out))
    if not np.allclose(back.s, test_net.s, atol=1e-9):
        print("FAIL: Touchstone round-trip mismatch")
        return 13
    csv_out = write_sparam_csv(test_net, out_dir / "sparams.csv")
    csv_text = csv_out.read_text(encoding="utf-8")
    if "freq_Hz" not in csv_text or "S21_dB" not in csv_text:
        print("FAIL: CSV header missing")
        return 13
    ascii_out = write_sparam_ascii(test_net, out_dir / "sparams.txt")
    ascii_text = ascii_out.read_text(encoding="utf-8")
    if not ascii_text.startswith("# freq_GHz") or "S11_deg" not in ascii_text:
        print("FAIL: ASCII header missing")
        return 13
    print("export Touchstone / CSV / ASCII OK:", touch_out.name, csv_out.name, ascii_out.name)

    for plot in viewer.PLOT_TYPES:
        viewer.cmb_plot.setCurrentText(plot)
        viewer._redraw()
        print("plot ok:", plot, "axes", len(viewer.figure.axes))
        if plot == "Re/Im + Phase":
            # combined plot: Re/Im on the primary axis + phase on a twin axis
            if len(viewer.figure.axes) != 2:
                print("FAIL: Re/Im + Phase must use a twin y-axis")
                return 5
            ax_main, ax_ph = viewer.figure.axes[0], viewer.figure.axes[1]
            if len(ax_main.lines) < 2 or len(ax_ph.lines) < 1:
                print("FAIL: Re/Im + Phase lines missing")
                return 5
            if "Phase" not in ax_ph.get_ylabel():
                print("FAIL: twin axis is not labelled Phase")
                return 5
            print("  Re/Im + Phase: 2 axes (Re/Im left, Phase right) OK")
        if plot == "Smith":
            ax = viewer.figure.axes[0]
            n_patches = len(ax.patches)
            n_labels = len(ax.texts)
            print(f"  smith artists: lines {len(ax.lines)}, patches {n_patches}, labels {n_labels}")
            if n_patches < 20 or n_labels < 8:
                print("FAIL: Smith chart missing skrf grid/labels")
                return 4
            print("  smith: scikit-rf full grid + labels OK")

    # Multi-trace presets: several S-parameters in one plot
    viewer.cmb_trace_set.setCurrentText("Return loss (Sii)")
    rl_keys = viewer._checked_traces()
    print("return-loss traces:", rl_keys)
    if rl_keys != ["S11", "S22", "S33", "S44"]:
        print("FAIL: return-loss preset selection")
        return 12
    viewer._redraw()
    rl_lines = [ln.get_label() for ln in viewer.figure.axes[0].lines]
    if rl_keys[0] not in rl_lines or rl_keys[-1] not in rl_lines:
        print("FAIL: return-loss traces not drawn together:", rl_lines)
        return 12
    viewer.cmb_trace_set.setCurrentText("Transmission (Sij)")
    tr_keys = viewer._checked_traces()
    print("transmission traces:", len(tr_keys), tr_keys[:4])
    if "S12" not in tr_keys or "S21" not in tr_keys or any(
        k in tr_keys for k in ("S11", "S22", "S33", "S44")
    ):
        print("FAIL: transmission preset selection")
        return 12
    viewer._redraw()
    if len([ln for ln in viewer.figure.axes[0].lines if ln.get_label() in tr_keys]) != len(tr_keys):
        print("FAIL: not all transmission traces drawn")
        return 12
    print("multi-trace presets OK")

    # Every marker lists a value row for every ticked trace; adding/removing a
    # trace rebuilds the list, and deleting any trace row deletes the marker.
    viewer.cmb_trace_set.setCurrentText("Transmission (Sij)")
    tr_keys = viewer._checked_traces()
    viewer._clear_markers()
    f_mid = float(viewer.network.f[len(viewer.network.f) // 2])
    viewer._add_marker_at_freq(f_mid)
    if viewer.marker_list.count() != len(tr_keys):
        print(
            "FAIL: marker list must have one row per selected trace:",
            viewer.marker_list.count(),
            "!=",
            len(tr_keys),
        )
        return 14
    marker_rows = [
        viewer.marker_list.item(i).text() for i in range(viewer.marker_list.count())
    ]
    missing_rows = [key for key in tr_keys if not any(key in row for row in marker_rows)]
    if missing_rows:
        print("FAIL: marker list misses selected traces:", missing_rows)
        return 14
    viewer.cmb_marker_style.setCurrentText("Z")
    z_rows = [
        viewer.marker_list.item(i).text() for i in range(viewer.marker_list.count())
    ]
    if not all("Z=" in row for row in z_rows):
        print("FAIL: marker style not applied to every trace row")
        return 14
    viewer.cmb_marker_style.setCurrentText("dB")

    def _trace_item(name: str):
        for i in range(viewer.trace_list.count()):
            item = viewer.trace_list.item(i)
            if item.text() == name:
                return item
        return None

    removed = next(
        (key for key in tr_keys if key != viewer.active_key), tr_keys[0]
    )
    item = _trace_item(removed)
    if item is None:
        print("FAIL: trace item missing:", removed)
        return 14
    item.setCheckState(Qt.CheckState.Unchecked)
    if viewer.marker_list.count() != len(tr_keys) - 1:
        print("FAIL: marker list did not drop a deselected trace")
        return 14
    if any(
        removed in viewer.marker_list.item(i).text()
        for i in range(viewer.marker_list.count())
    ):
        print("FAIL: deselected trace remains in marker list:", removed)
        return 14
    item.setCheckState(Qt.CheckState.Checked)
    if viewer.marker_list.count() != len(tr_keys):
        print("FAIL: marker list did not re-add a selected trace")
        return 14
    viewer._delete_marker_at(1)  # any trace row deletes the whole marker
    if viewer.markers or viewer.marker_list.count():
        print("FAIL: deleting a trace row must remove the marker")
        return 14
    print("multi-trace marker values + selection updates OK")

    viewer.cmb_trace_set.setCurrentText("Single trace")

    # Unsimulated S-matrix cells (NaN in sparams.json, zeros in Touchstone)
    # must not drive autoscaling: show a hint and keep the marker machinery idle.
    nan_case = work / "pcb_notch_ports" / "sparams" / "sparams.json"
    if not nan_case.exists():
        print("SKIP: no fixture with NaN S-matrix cells (work/pcb_notch_ports)")
    else:
        viewer.load_path(nan_case)
        missing = viewer._missing_traces(viewer.network)
        print("missing traces:", missing)
        if not missing:
            print("FAIL: expected NaN cells in", nan_case)
            return 11
        viewer.cmb_plot.setCurrentText("|S| dB")
        viewer.cmb_port.setCurrentText(missing[0])
        viewer._redraw()
        texts = [t.get_text() for t in viewer.figure.axes[0].texts]
        if not any("no data" in t for t in texts):
            print("FAIL: empty trace shows no 'no data' hint")
            return 11
        if "no data:" not in viewer.lbl_info.text():
            print("FAIL: info line does not list the missing traces")
            return 11
        if "no data" not in viewer._marker_list_text(missing[0], complex("nan"), 1.0, 50.0):
            print("FAIL: marker row for an empty trace")
            return 11
        n_mark = len(viewer.markers)
        viewer._goto_min()
        if len(viewer.markers) != n_mark:
            print("FAIL: marker added from an empty trace")
            return 11
        viewer.cmb_plot.setCurrentText("Smith")
        viewer._redraw()
        print("empty-trace handling OK:", missing[0])
        viewer.load_path(touch)

    viewer.cmb_plot.setCurrentText("Smith")
    viewer._redraw()
    smith_png = work / "sparam_smith_full.png"
    viewer.canvas.draw()
    viewer.canvas.print_png(str(smith_png))
    print("smith screenshot:", smith_png, smith_png.exists(), smith_png.stat().st_size if smith_png.exists() else 0)

    viewer.cmb_plot.setCurrentText("|S| dB")
    viewer._redraw()
    viewer._goto_min()
    print("markers after min:", viewer.markers)
    print("marker list rows:", viewer.marker_list.count())
    if viewer.marker_list.count() < 1:
        print("FAIL: no marker rows")
        return 2

    # click-like: add marker at midpoint
    f_mid = float(np.mean(viewer.network.f))
    viewer.markers.append(f_mid)
    viewer.markers.sort()
    viewer._refresh_markers()
    viewer._redraw()
    print("markers:", [round(f / 1e9, 4) for f in viewer.markers])

    # marker style selector: list rows follow the chosen format
    def _asc(s: str) -> str:
        return s.encode("ascii", "replace").decode()

    viewer.cmb_marker_style.setCurrentText("dB")
    row0 = viewer.marker_list.item(0).text()
    print("dB list row:", _asc(row0))
    if "dB" not in row0:
        print("FAIL: marker list does not follow the selected style")
        return 5
    viewer.cmb_marker_style.setCurrentText("Z")
    row0 = viewer.marker_list.item(0).text()
    print("Z list row:", _asc(row0))
    if "Z=" not in row0:
        print("FAIL: Z style list row")
        return 6
    viewer.cmb_marker_style.setCurrentText("All formats")
    row0 = viewer.marker_list.item(0).text()
    print("all-formats list row:", _asc(row0))
    if not ("dB" in row0 and "VSWR" in row0):
        print("FAIL: All formats list row")
        return 7
    print("marker styles OK:", len(SParamViewer.MARKER_STYLES), "styles")

    # right-click delete: custom context menu + _delete_marker_at
    if viewer.marker_list.contextMenuPolicy() != Qt.ContextMenuPolicy.CustomContextMenu:
        print("FAIL: marker list has no custom context menu")
        return 8
    n_before = len(viewer.markers)
    viewer._delete_marker_at(0)
    if len(viewer.markers) != n_before - 1:
        print("FAIL: marker not deleted", n_before, "->", len(viewer.markers))
        return 9
    if viewer.marker_list.count() != len(viewer.markers):
        print("FAIL: marker list out of sync after delete")
        return 10
    print("delete marker OK:", n_before, "->", len(viewer.markers))

    # --- zoom tool vs. marker clicks -------------------------------------
    from matplotlib.backend_bases import MouseEvent

    viewer._clear_markers()
    viewer.cmb_plot.setCurrentText("|S| dB")
    app.processEvents()
    canvas = viewer.canvas
    ax = viewer.figure.axes[0]
    canvas.draw()
    x0, x1 = ax.get_xlim()
    y0, y1 = ax.get_ylim()
    zx0 = x0 + 0.25 * (x1 - x0)
    zx1 = x0 + 0.75 * (x1 - x0)
    zy0 = y0 + 0.25 * (y1 - y0)
    zy1 = y0 + 0.75 * (y1 - y0)
    viewer.toolbar.zoom()
    app.processEvents()
    p0 = ax.transData.transform((zx0, zy0))
    p1 = ax.transData.transform((zx1, zy1))
    MouseEvent("button_press_event", canvas, p0[0], p0[1], button=1)._process()
    MouseEvent(
        "motion_notify_event",
        canvas,
        p1[0],
        p1[1],
        button=1,
        buttons={1},
    )._process()
    MouseEvent("button_release_event", canvas, p1[0], p1[1], button=1)._process()
    app.processEvents()
    ax = viewer.figure.axes[0]
    if viewer.markers:
        print("FAIL: zoom rectangle added a marker")
        return 18
    if abs(ax.get_xlim()[0] - zx0) > 0.2 or abs(ax.get_xlim()[1] - zx1) > 0.2:
        print("FAIL: zoom rectangle did not change the view", ax.get_xlim(), (zx0, zx1))
        return 18
    viewer.toolbar.zoom()
    app.processEvents()
    click = SimpleNamespace(
        button=1,
        inaxes=ax,
        xdata=(zx0 + zx1) / 2,
        ydata=(zy0 + zy1) / 2,
        x=200,
        y=200,
    )
    viewer._on_click(click)
    app.processEvents()
    ax = viewer.figure.axes[0]
    if len(viewer.markers) != 1:
        print("FAIL: normal click did not add a marker")
        return 18
    if abs(ax.get_xlim()[0] - zx0) > 0.2 or abs(ax.get_xlim()[1] - zx1) > 0.2:
        print("FAIL: marker click reset the zoom")
        return 18
    viewer._clear_markers()
    app.processEvents()
    if abs(viewer.figure.axes[0].get_xlim()[0] - zx0) > 0.2:
        print("FAIL: clearing markers reset the zoom")
        return 18
    viewer._redraw()
    app.processEvents()
    print("zoom + marker interaction OK")

    out = work / "sparam_viewer_smoke.png"
    viewer.canvas.draw()
    viewer.canvas.print_png(str(out))
    print("screenshot:", out, out.exists(), out.stat().st_size if out.exists() else 0)
    if not out.exists() or out.stat().st_size < 1000:
        print("FAIL: screenshot missing/too small")
        return 3
    print("SPARAM VIEWER SMOKE PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
