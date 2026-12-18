"""Interactive antenna pattern viewer: polar cuts, gain vs frequency, 3D pattern.

Reads ``nf2ff/nf2ff.json`` (written by :mod:`app.postproc.nf2ff`). Follows the
``SParamViewer`` pattern: file discovery under ``work/*/simulation``, a left
file/info panel, and a matplotlib QtAgg plot panel that can be popped out.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path

import numpy as np
from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QFrame,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

import matplotlib

matplotlib.use("QtAgg")
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.backends.backend_qtagg import NavigationToolbar2QT as NavigationToolbar
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, MultipleLocator

from app.postproc.nf2ff import load_nf2ff_json  # noqa: E402
from app.viewer_colors import DEFAULT_ANTENNA_VTK_COLORS, normalize_palette, rgb01


def half_power_beamwidth(
    ang_deg: np.ndarray,
    db: np.ndarray,
    level_db: float = -3.0,
) -> dict | None:
    """Half-power beamwidth (opening angle) of the main lobe in a 1D cut.

    ``ang_deg`` / ``db`` are one polar cut (degrees, dBi). Walks from the peak
    to the first ``level_db`` (default −3 dB) crossing on each side and
    interpolates linearly. Returns None if the peak never falls below the
    threshold (omnidirectional / full circle).
    """
    ang = np.asarray(ang_deg, dtype=float).reshape(-1)
    vals = np.asarray(db, dtype=float).reshape(-1)
    n = min(ang.size, vals.size)
    if n < 3:
        return None
    ang, vals = ang[:n], vals[:n]
    finite = np.isfinite(vals)
    if not np.any(finite):
        return None
    work = np.where(finite, vals, -np.inf)
    i_pk = int(np.nanargmax(work))
    peak = float(work[i_pk])
    thr = peak + float(level_db)
    # A polar cut is a full circle and often has its peak at 0°/360° (broadside
    # patch). The old one-directional walk started at the array edge and could
    # not find the other -3 dB crossing there. Search cyclically for full
    # circles; keep a linear search for half cuts.
    full_circle = (float(np.nanmax(ang)) - float(np.nanmin(ang))) >= 300.0

    def _cross(i0: int, step: int) -> float | None:
        i = i0
        for _ in range(max(1, n - 1)):
            j = i + step
            if full_circle:
                j %= n
            elif j < 0 or j >= n:
                return None
            a, b = work[i], work[j]
            if a >= thr > b:
                t = (thr - a) / (b - a) if b != a else 0.0
                da = ang[j] - ang[i]
                if full_circle:
                    da = ((da + 180.0) % 360.0) - 180.0
                return float(ang[i] + t * da)
            i = j
        return None

    left = _cross(i_pk, -1)
    right = _cross(i_pk, +1)
    if left is None or right is None:
        return None
    width = right - left
    if width < 0:
        width += 360.0
    return {
        "width_deg": float(width),
        "left_deg": float(left),
        "right_deg": float(right),
        "peak_deg": float(ang[i_pk]) % 360.0,
        "peak_dbi": peak,
        "level_db": float(level_db),
        "threshold_dbi": thr,
    }


def front_to_back_ratio(ang_deg: np.ndarray, db: np.ndarray) -> dict | None:
    """VRV (front-to-back ratio) from a 1D gain/directivity cut.

    Peak of the cut vs the sample at peak + 180°. Both values come from the
    antenna pattern only (no S-parameters). Result in dB and as linear ratio.
    """
    ang = np.asarray(ang_deg, dtype=float).reshape(-1)
    vals = np.asarray(db, dtype=float).reshape(-1)
    n = min(ang.size, vals.size)
    if n < 3:
        return None
    ang, vals = ang[:n], vals[:n]
    work = np.where(np.isfinite(vals), vals, -np.inf)
    if not np.any(np.isfinite(work)) or float(np.max(work)) == -np.inf:
        return None
    i_pk = int(np.nanargmax(work))
    peak = float(work[i_pk])
    peak_ang = float(ang[i_pk]) % 360.0
    back_ang = (peak_ang + 180.0) % 360.0
    wrap = (ang - back_ang + 180.0) % 360.0 - 180.0
    # interpolate between the two samples bracketing the antipodal angle
    order = np.argsort(ang)
    a_s, v_s = ang[order], work[order]
    # map back_ang into the sorted angle span (usually 0..360)
    a_ext = np.concatenate([a_s, [a_s[0] + 360.0]])
    v_ext = np.concatenate([v_s, [v_s[0]]])
    target = back_ang
    if target < a_ext[0]:
        target += 360.0
    j = int(np.searchsorted(a_ext, target))
    j = max(1, min(j, a_ext.size - 1))
    a0, a1 = a_ext[j - 1], a_ext[j]
    v0, v1 = v_ext[j - 1], v_ext[j]
    t = 0.0 if a1 == a0 else (target - a0) / (a1 - a0)
    back = float(v0 + t * (v1 - v0))
    if not np.isfinite(back):
        back = float(work[int(np.argmin(np.abs(wrap)))])
    vrv_db = peak - back
    ratio = float(10.0 ** (vrv_db / 10.0))
    return {
        "vrv_db": float(vrv_db),
        "ratio": ratio,
        "peak_deg": peak_ang,
        "peak_dbi": peak,
        "back_deg": float(back_ang),
        "back_dbi": back,
    }


def find_latest_nf2ff_files(work_dir: Path) -> list[Path]:
    """Discover ``nf2ff/nf2ff.json`` (new project layout) or the legacy
    ``*/simulation/nf2ff/nf2ff.json``, newest first."""
    out: list[Path] = []
    if not work_dir or not Path(work_dir).exists():
        return out
    root = Path(work_dir)
    candidates = [root / "nf2ff" / "nf2ff.json"]
    # new layout: <work>/<project>/nf2ff/nf2ff.json
    candidates += [d / "nf2ff.json" for d in sorted(root.glob("*/nf2ff"))]
    # legacy layout: <work>/<project>/simulation/nf2ff/nf2ff.json
    candidates += [d / "nf2ff" / "nf2ff.json" for d in sorted(root.glob("*/simulation"))]
    # saved runs: <data>/runs/<run_id>/nf2ff/nf2ff.json
    candidates += [d / "nf2ff.json" for d in sorted(root.glob("runs/*/nf2ff"))]
    candidates += [d / "nf2ff.json" for d in sorted(root.glob("*/runs/*/nf2ff"))]
    for p in candidates:
        if p.exists():
            out.append(p)
    out.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return out


def _result_labels(paths: list[Path]) -> tuple[list, list[str]]:
    """Identity (project / run / date) and list label of NF2FF result files."""
    try:
        from app.postproc.result_identity import identity_labels, result_identity

        idents = [result_identity(p) for p in paths]
        return idents, identity_labels(idents)
    except Exception:  # noqa: BLE001 - a label must never break the viewer
        return [None] * len(paths), [""] * len(paths)


class AntennaGraphWindow(QMainWindow):
    """Standalone pop-out window hosting the antenna plot panel."""

    def __init__(self, viewer: "AntennaPatternViewer") -> None:
        super().__init__(None)
        self.viewer: AntennaPatternViewer | None = viewer
        self.project_name = "Untitled"
        self.setWindowTitle("Antenna Pattern — pop-out")
        self.resize(900, 720)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(6, 6, 6, 6)

        bar = QHBoxLayout()
        self.lbl_title = QLabel("Pop-out: antenna pattern")
        self.lbl_title.setStyleSheet("font-weight: bold;")
        self.set_project_name(viewer.project_name if viewer is not None else "Untitled")
        bar.addWidget(self.lbl_title)
        bar.addStretch(1)
        bar.addWidget(QLabel("Plot"))
        self.cmb_plot = QComboBox()
        self.cmb_plot.addItems(AntennaPatternViewer.PLOT_TYPES)
        bar.addWidget(self.cmb_plot)
        bar.addWidget(QLabel("Freq"))
        self.cmb_freq = QComboBox()
        self.cmb_freq.setToolTip("Evaluation frequency (mirrors the tab combo)")
        bar.addWidget(self.cmb_freq)
        self.lbl_cmap = QLabel("cmap")
        self.cmb_cmap = QComboBox()
        self.cmb_cmap.addItems(list(AntennaPatternViewer.CMAP_CHOICES))
        self.cmb_cmap.setToolTip("Colormap of the 3D pattern (colorbar follows)")
        bar.addWidget(self.lbl_cmap)
        bar.addWidget(self.cmb_cmap)
        layout.addLayout(bar)

        self.lbl_info = QLabel("")
        self.lbl_info.setWordWrap(True)
        layout.addWidget(self.lbl_info)

        if viewer is not None:
            right = viewer.right_panel
            right.setParent(None)
            layout.addWidget(right, 1)
            self.cmb_plot.blockSignals(True)
            self.cmb_plot.setCurrentText(viewer.cmb_plot.currentText())
            self.cmb_plot.blockSignals(False)
            self.cmb_cmap.blockSignals(True)
            self.cmb_cmap.setCurrentText(viewer.cmb_cmap.currentText())
            self.cmb_cmap.blockSignals(False)
            is_3d = viewer.cmb_plot.currentText() == "3D Pattern"
            self.lbl_cmap.setVisible(is_3d)
            self.cmb_cmap.setVisible(is_3d)
            self.lbl_info.setText(viewer.lbl_info.text())
            viewer.btn_popout.setText("Graph popped out")
            self.sync_freq()

        self.setCentralWidget(container)

        self.cmb_plot.currentTextChanged.connect(self._on_plot_changed)
        self.cmb_freq.currentIndexChanged.connect(self._on_freq_changed)
        self.cmb_cmap.currentTextChanged.connect(self._on_cmap_changed)

    def set_project_name(self, name: str) -> None:
        self.project_name = str(name or "").strip() or "Untitled"
        self.setWindowTitle(f"Antenna Pattern — {self.project_name}")
        if hasattr(self, "lbl_title"):
            self.lbl_title.setText(f"Project: {self.project_name} — antenna pattern")

    def _on_plot_changed(self, text: str) -> None:
        v = self.viewer
        if v is None:
            return
        v.cmb_plot.blockSignals(True)
        v.cmb_plot.setCurrentText(text)
        v.cmb_plot.blockSignals(False)
        v._redraw()

    def _on_cmap_changed(self, text: str) -> None:
        v = self.viewer
        if v is None:
            return
        v.cmb_cmap.blockSignals(True)
        v.cmb_cmap.setCurrentText(text)
        v.cmb_cmap.blockSignals(False)
        v._redraw()

    def sync_freq(self) -> None:
        """Mirror the tab's frequency list + selection into the pop-out combo."""
        v = self.viewer
        if v is None:
            return
        self.cmb_freq.blockSignals(True)
        self.cmb_freq.clear()
        for i in range(v.cmb_freq.count()):
            self.cmb_freq.addItem(v.cmb_freq.itemText(i))
        self.cmb_freq.setCurrentIndex(v.cmb_freq.currentIndex())
        self.cmb_freq.blockSignals(False)

    def _on_freq_changed(self, index: int) -> None:
        v = self.viewer
        if v is None or index < 0:
            return
        v.cmb_freq.blockSignals(True)
        v.cmb_freq.setCurrentIndex(index)
        v.cmb_freq.blockSignals(False)
        v._update_details()
        v._redraw()

    def closeEvent(self, event) -> None:  # noqa: N802
        v = self.viewer
        self.viewer = None
        if v is not None and v._graph_win is self:
            v._on_graph_popout_closed()
        super().closeEvent(event)


class Antenna3DWindow(QMainWindow):
    """Independent VTK 3D pattern window.

    The tab's QVTK child is never reparented: this window hosts a second
    AntennaPatternViewer with its own render window, like the Field Viewer
    pop-out.  The two viewers share the NF2FF data and mirror the important
    display state.
    """

    def __init__(self, source: "AntennaPatternViewer") -> None:
        super().__init__(None)
        self.source: AntennaPatternViewer | None = source
        self.project_name = source.project_name
        self._closed = False
        self._syncing = False
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.resize(1040, 800)
        self.setWindowTitle(f"Antenna 3D - {self.project_name}")
        self.viewer = AntennaPatternViewer(
            work_dir=source.work_dir, parent=None, quality=source.quality()
        )
        self.viewer.set_popout_mode()
        self.setCentralWidget(self.viewer)
        self.viewer.set_project_name(self.project_name)
        self._load_source_data()
        self._copy_source_state()
        self._connect_sync()
        self.viewer.cmb_plot.setEnabled(False)
        self.viewer.cmb_plot.setToolTip("The 3D pop-out always shows the 3D pattern.")
        self.viewer._redraw()

    def set_project_name(self, name: str) -> None:
        self.project_name = str(name or "").strip() or "Untitled"
        self.setWindowTitle(f"Antenna 3D - {self.project_name}")
        if self.viewer is not None:
            self.viewer.set_project_name(self.project_name)

    def _load_source_data(self) -> None:
        source = self.source
        if source is None:
            return
        if source.data_path is not None:
            self.viewer.load_path(source.data_path)
        elif source.data is not None:
            self.viewer.data = source.data
            self.viewer.data_path = None
            self.viewer._update_details()

    def _copy_source_state(self) -> None:
        source = self.source
        dst = self.viewer
        if source is None:
            return
        dst.set_colors(source.colors())
        widgets = (
            dst.cmb_plot,
            dst.cmb_freq,
            dst.cmb_3d_field,
            dst.cmb_cmap,
            dst.cmb_radius,
            dst.slider_dbi_min,
            dst.act_graticule,
            dst.act_wireframe,
            dst.chk_grid3d,
            dst.cmb_grid_step,
            dst.spn_grid_alpha,
            dst.spn_grid_width,
        )
        for widget in widgets:
            widget.blockSignals(True)
        try:
            index = source.cmb_freq.currentIndex()
            if 0 <= index < dst.cmb_freq.count():
                dst.cmb_freq.setCurrentIndex(index)
            dst.cmb_3d_field.setCurrentText(source.cmb_3d_field.currentText())
            dst._init_dbi_sliders()
            dst.slider_dbi_min.setValue(source.slider_dbi_min.value())
            dst._update_dbi_labels()
            dst.cmb_cmap.setCurrentText(source.cmb_cmap.currentText())
            dst.cmb_radius.setCurrentIndex(source.cmb_radius.currentIndex())
            dst.cmb_plot.setCurrentText("3D Pattern")
            dst._quality = source.quality()
            dst._view3d = tuple(source._view3d)
            dst._vtk_parallel_scale = float(source._vtk_parallel_scale)
            dst._show_graticule = bool(source._show_graticule)
            dst._show_wireframe = bool(source._show_wireframe)
            dst._grid_alpha = float(source._grid_alpha)
            dst._grid_width = float(source._grid_width)
            dst._grid_step = float(source._grid_step)
            dst.act_graticule.setChecked(dst._show_graticule)
            dst.act_wireframe.setChecked(dst._show_wireframe)
            dst.chk_grid3d.setChecked(dst._show_graticule)
            dst.spn_grid_alpha.setValue(dst._grid_alpha)
            dst.spn_grid_width.setValue(dst._grid_width)
            if 0 <= source.cmb_grid_step.currentIndex() < dst.cmb_grid_step.count():
                dst.cmb_grid_step.setCurrentIndex(source.cmb_grid_step.currentIndex())
        finally:
            for widget in widgets:
                widget.blockSignals(False)

    def _connect_sync(self) -> None:
        source = self.source
        dst = self.viewer
        if source is None:
            return
        source.cmb_freq.currentIndexChanged.connect(self._pull_freq)
        dst.cmb_freq.currentIndexChanged.connect(self._push_freq)
        source.cmb_3d_field.currentTextChanged.connect(self._pull_field)
        dst.cmb_3d_field.currentTextChanged.connect(self._push_field)
        source.cmb_cmap.currentTextChanged.connect(self._pull_cmap)
        dst.cmb_cmap.currentTextChanged.connect(self._push_cmap)
        source.cmb_radius.currentIndexChanged.connect(self._pull_radius)
        dst.cmb_radius.currentIndexChanged.connect(self._push_radius)
        source.slider_dbi_min.valueChanged.connect(self._pull_dbi)
        dst.slider_dbi_min.valueChanged.connect(self._push_dbi)
        source.act_graticule.toggled.connect(self._pull_graticule)
        dst.act_graticule.toggled.connect(self._push_graticule)
        source.act_wireframe.toggled.connect(self._pull_wireframe)
        dst.act_wireframe.toggled.connect(self._push_wireframe)
        source.spn_grid_alpha.valueChanged.connect(self._pull_grid_style)
        dst.spn_grid_alpha.valueChanged.connect(self._push_grid_style)
        source.spn_grid_width.valueChanged.connect(self._pull_grid_style)
        dst.spn_grid_width.valueChanged.connect(self._push_grid_style)
        source.cmb_grid_step.currentIndexChanged.connect(self._pull_grid_style)
        dst.cmb_grid_step.currentIndexChanged.connect(self._push_grid_style)
        source.on_view_changed = self._pull_view
        dst.on_view_changed = self._push_view

    def _begin_sync(self) -> bool:
        if self._closed or self._syncing:
            return False
        self._syncing = True
        return True

    def _end_sync(self) -> None:
        self._syncing = False

    def _pull_freq(self, index: int) -> None:
        if not self._begin_sync():
            return
        try:
            dst = self.viewer
            if 0 <= index < dst.cmb_freq.count():
                dst.cmb_freq.blockSignals(True)
                dst.cmb_freq.setCurrentIndex(index)
                dst.cmb_freq.blockSignals(False)
                dst._update_details()
                dst._redraw()
        finally:
            self._end_sync()

    def _push_freq(self, index: int) -> None:
        if not self._begin_sync() or self.source is None:
            return
        try:
            src = self.source
            if 0 <= index < src.cmb_freq.count():
                src.cmb_freq.blockSignals(True)
                src.cmb_freq.setCurrentIndex(index)
                src.cmb_freq.blockSignals(False)
                src._update_details()
                src._redraw()
        finally:
            self._end_sync()

    def _pull_field(self, text: str) -> None:
        if not self._begin_sync() or self.source is None:
            return
        try:
            src = self.source
            dst = self.viewer
            dst.cmb_3d_field.blockSignals(True)
            dst.cmb_3d_field.setCurrentText(text)
            dst.cmb_3d_field.blockSignals(False)
            dst._init_dbi_sliders()
            dst.slider_dbi_min.blockSignals(True)
            dst.slider_dbi_min.setValue(src.slider_dbi_min.value())
            dst.slider_dbi_min.blockSignals(False)
            dst._update_dbi_labels()
            dst._redraw()
        finally:
            self._end_sync()

    def _push_field(self, text: str) -> None:
        if not self._begin_sync() or self.source is None:
            return
        try:
            src = self.source
            dst = self.viewer
            src.cmb_3d_field.blockSignals(True)
            src.cmb_3d_field.setCurrentText(text)
            src.cmb_3d_field.blockSignals(False)
            src._init_dbi_sliders()
            src.slider_dbi_min.blockSignals(True)
            src.slider_dbi_min.setValue(dst.slider_dbi_min.value())
            src.slider_dbi_min.blockSignals(False)
            src._update_dbi_labels()
            src._redraw()
        finally:
            self._end_sync()

    def _pull_cmap(self, text: str) -> None:
        if not self._begin_sync():
            return
        try:
            self.viewer.cmb_cmap.blockSignals(True)
            self.viewer.cmb_cmap.setCurrentText(text)
            self.viewer.cmb_cmap.blockSignals(False)
            self.viewer._redraw()
        finally:
            self._end_sync()

    def _push_cmap(self, text: str) -> None:
        if not self._begin_sync() or self.source is None:
            return
        try:
            self.source.cmb_cmap.blockSignals(True)
            self.source.cmb_cmap.setCurrentText(text)
            self.source.cmb_cmap.blockSignals(False)
            self.source._redraw()
        finally:
            self._end_sync()

    def _pull_radius(self, index: int) -> None:
        if not self._begin_sync():
            return
        try:
            self.viewer.cmb_radius.blockSignals(True)
            self.viewer.cmb_radius.setCurrentIndex(index)
            self.viewer.cmb_radius.blockSignals(False)
            self.viewer._redraw()
        finally:
            self._end_sync()

    def _push_radius(self, index: int) -> None:
        if not self._begin_sync() or self.source is None:
            return
        try:
            self.source.cmb_radius.blockSignals(True)
            self.source.cmb_radius.setCurrentIndex(index)
            self.source.cmb_radius.blockSignals(False)
            self.source._redraw()
        finally:
            self._end_sync()

    def _pull_dbi(self, value: int) -> None:
        if not self._begin_sync():
            return
        try:
            self.viewer.slider_dbi_min.blockSignals(True)
            self.viewer.slider_dbi_min.setValue(value)
            self.viewer.slider_dbi_min.blockSignals(False)
            self.viewer._update_dbi_labels()
            self.viewer._redraw()
        finally:
            self._end_sync()

    def _push_dbi(self, value: int) -> None:
        if not self._begin_sync() or self.source is None:
            return
        try:
            self.source.slider_dbi_min.blockSignals(True)
            self.source.slider_dbi_min.setValue(value)
            self.source.slider_dbi_min.blockSignals(False)
            self.source._update_dbi_labels()
            self.source._redraw()
        finally:
            self._end_sync()

    def _pull_graticule(self, checked: bool) -> None:
        if not self._begin_sync():
            return
        try:
            dst = self.viewer
            dst.act_graticule.blockSignals(True)
            dst.act_graticule.setChecked(checked)
            dst.act_graticule.blockSignals(False)
            dst.chk_grid3d.blockSignals(True)
            dst.chk_grid3d.setChecked(checked)
            dst.chk_grid3d.blockSignals(False)
            dst._show_graticule = bool(checked)
            dst._update_graticule()
        finally:
            self._end_sync()

    def _push_graticule(self, checked: bool) -> None:
        if not self._begin_sync() or self.source is None:
            return
        try:
            src = self.source
            src.act_graticule.blockSignals(True)
            src.act_graticule.setChecked(checked)
            src.act_graticule.blockSignals(False)
            src.chk_grid3d.blockSignals(True)
            src.chk_grid3d.setChecked(checked)
            src.chk_grid3d.blockSignals(False)
            src._show_graticule = bool(checked)
            src._update_graticule()
        finally:
            self._end_sync()

    def _pull_wireframe(self, checked: bool) -> None:
        if not self._begin_sync():
            return
        try:
            dst = self.viewer
            dst.act_wireframe.blockSignals(True)
            dst.act_wireframe.setChecked(checked)
            dst.act_wireframe.blockSignals(False)
            dst._on_wireframe_toggled(checked)
        finally:
            self._end_sync()

    def _push_wireframe(self, checked: bool) -> None:
        if not self._begin_sync() or self.source is None:
            return
        try:
            src = self.source
            src.act_wireframe.blockSignals(True)
            src.act_wireframe.setChecked(checked)
            src.act_wireframe.blockSignals(False)
            src._on_wireframe_toggled(checked)
        finally:
            self._end_sync()

    def _pull_grid_style(self, *_args: object) -> None:
        if not self._begin_sync() or self.source is None:
            return
        try:
            src = self.source
            dst = self.viewer
            widgets = (dst.spn_grid_alpha, dst.spn_grid_width, dst.cmb_grid_step)
            for widget in widgets:
                widget.blockSignals(True)
            try:
                dst.spn_grid_alpha.setValue(src.spn_grid_alpha.value())
                dst.spn_grid_width.setValue(src.spn_grid_width.value())
                index = src.cmb_grid_step.currentIndex()
                if 0 <= index < dst.cmb_grid_step.count():
                    dst.cmb_grid_step.setCurrentIndex(index)
                dst._grid_alpha = float(src._grid_alpha)
                dst._grid_width = float(src._grid_width)
                dst._grid_step = float(src._grid_step)
            finally:
                for widget in widgets:
                    widget.blockSignals(False)
            dst._update_graticule()
        finally:
            self._end_sync()

    def _push_grid_style(self, *_args: object) -> None:
        if not self._begin_sync() or self.source is None:
            return
        try:
            src = self.source
            dst = self.viewer
            widgets = (src.spn_grid_alpha, src.spn_grid_width, src.cmb_grid_step)
            for widget in widgets:
                widget.blockSignals(True)
            try:
                src.spn_grid_alpha.setValue(dst.spn_grid_alpha.value())
                src.spn_grid_width.setValue(dst.spn_grid_width.value())
                index = dst.cmb_grid_step.currentIndex()
                if 0 <= index < src.cmb_grid_step.count():
                    src.cmb_grid_step.setCurrentIndex(index)
                src._grid_alpha = float(dst._grid_alpha)
                src._grid_width = float(dst._grid_width)
                src._grid_step = float(dst._grid_step)
            finally:
                for widget in widgets:
                    widget.blockSignals(False)
            src._update_graticule()
        finally:
            self._end_sync()

    def _pull_view(self) -> None:
        if not self._begin_sync() or self.source is None:
            return
        try:
            src = self.source
            dst = self.viewer
            dst._view3d = tuple(src._view3d)
            dst._vtk_parallel_scale = float(src._vtk_parallel_scale)
            if dst._vtk_available and dst.vtk_renderer is not None:
                dst._apply_vtk_camera()
                dst._vtk_render()
        finally:
            self._end_sync()

    def _push_view(self) -> None:
        if not self._begin_sync() or self.source is None:
            return
        try:
            src = self.source
            dst = self.viewer
            src._view3d = tuple(dst._view3d)
            src._vtk_parallel_scale = float(dst._vtk_parallel_scale)
            if src._vtk_available and src.vtk_renderer is not None:
                src._apply_vtk_camera()
                src._vtk_render()
        finally:
            self._end_sync()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        self.viewer._plot_split.setHandleWidth(0)
        self.viewer._plot_split.setSizes([0, 1200])
        QTimer.singleShot(0, self.viewer._vtk_fit_window)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._closed = True
        source = self.source
        self.source = None
        if source is not None:
            source.on_view_changed = None
        if self.viewer is not None:
            self.viewer.on_view_changed = None
            try:
                self.viewer._destroy_vtk()
            except Exception:  # noqa: BLE001
                pass
        if source is not None:
            source._on_3d_popout_closed(self)
        super().closeEvent(event)


class AntennaPatternViewer(QWidget):
    """Browse NF2FF antenna patterns: polar cuts, gain vs frequency, 3D pattern."""

    PLOT_TYPES = [
        "E-Plane (phi=90)",
        "H-Plane (phi=0)",
        "Azimuth (theta=90)",
        "Axial Ratio (theta cut)",
        "Gain vs Frequency",
        "Radiated Efficiency vs Frequency",
        "3D Pattern",
    ]

    THREE_D_FIELDS = ("Gain", "Dmax")

    CMAP_CHOICES = ("viridis", "plasma", "inferno", "turbo", "jet", "coolwarm", "gray")

    #: 3D radius mapping (combo labels); the item data carries the mode key
    RADIUS_MODES = ("dB", "linear", "√G")
    #: (elev, azim) presets offered by the 3D "View" menu
    DEFAULT_VIEW = (24.0, -58.0)
    VIEW_PRESETS = {
        "Iso": DEFAULT_VIEW,
        "Front": (0.0, -90.0),
        "Top": (89.0, -90.0),
        "Side": (0.0, 0.0),
    }
    #: quality/speed presets for the 3D surface.  ``grid`` is the number of
    #: interpolated theta/phi samples: rotation cost grows ~quadratically.
    QUALITY_PRESETS = {
        "fast": {
            "grid": 42,
            "antialias": False,
            "graticule": 30.0,
            "annotate": False,
            "vtk_theta": 80,
            "vtk_phi": 160,
        },
        "balanced": {
            "grid": 96,
            "antialias": True,
            "graticule": 30.0,
            "annotate": True,
            "vtk_theta": 140,
            "vtk_phi": 280,
        },
        "high": {
            "grid": 132,
            "antialias": True,
            "graticule": 15.0,
            "annotate": True,
            "vtk_theta": 200,
            "vtk_phi": 400,
        },
    }

    def __init__(
        self,
        work_dir: Path | None = None,
        parent: QWidget | None = None,
        quality: str = "balanced",
    ) -> None:
        super().__init__(parent)
        self.work_dir = Path(work_dir) if work_dir else None
        self.project_name = "Untitled"
        self.data: dict | None = None
        self.data_path: Path | None = None
        #: VTK 3D colours (Settings -> Viewer colours)
        self._colors = normalize_palette(None, DEFAULT_ANTENNA_VTK_COLORS)
        # 3D presentation state (quality is normally set from AppSettings)
        self._quality = self._normalise_quality(quality)
        self._view3d = tuple(self.DEFAULT_VIEW)
        self._show_graticule = True
        self._show_wireframe = False
        # graticule style (right-click → "3D reference grid")
        self._grid_alpha = 0.30
        self._grid_width = 0.65
        self._grid_step = 0.0  # 0 = use the quality preset's density
        # throttle 3D rebuilds while the dBi slider is dragged (the surface is
        # rebuilt from scratch; rebuilding on every slider tick would lag)
        self._dbi_redraw_timer = QTimer(self)
        self._dbi_redraw_timer.setSingleShot(True)
        self._dbi_redraw_timer.setInterval(120)
        self._dbi_redraw_timer.timeout.connect(self._redraw)
        # click markers: {"plot","kind","x","y","label","xunit","yunit"}
        self.markers: list[dict] = []
        self._markers_visible = True
        self._marker_cfg: dict | None = None
        self._graph_win: AntennaGraphWindow | None = None
        self._vtk3d_win: Antenna3DWindow | None = None
        self.on_view_changed = None
        # VTK 3D view (created lazily; matplotlib 3D remains the fallback on
        # headless/offscreen sessions where no OpenGL context is available)
        self._vtk_available = False
        self._vtk_failed = False
        self._vtk = None
        self.vtk_iren = None
        self.vtk_renderer = None
        self.vtk_title: QLabel | None = None
        self.vtk_host: QWidget | None = None
        self.vtk_orientation = None
        self.vtk_scalar_bar = None
        self.vtk_graticule_actor = None
        self.vtk_wire_actor = None
        self.vtk_pattern_actor = None
        self.vtk_peak_actor = None
        self._vtk_label_actor = None
        # VTK camera zoom (parallel projection scale); kept across redraws
        self._vtk_parallel_scale = 1.14
        self._vtk_right_press = None
        self._vtk_right_moved = False
        self._vtk_context_shown = False
        self.canvas_page: QWidget | None = None
        self.vtk_page: QWidget | None = None
        self.plot_stack: QStackedWidget | None = None
        # last HPBW / VRV results (per cut name), drawn on polar plots
        self._hpbw: dict | None = None
        self._vrv: dict | None = None
        self._plot_rmin_eff = 0.0
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        bar = QHBoxLayout()
        self.btn_open = QPushButton("Open…")
        self.btn_open.setToolTip("Open an nf2ff.json (far-field result of a run).")
        self.btn_reload = QPushButton("Reload")
        self.btn_scan = QPushButton("Scan work dir")
        self.btn_scan.setToolTip(
            "List every nf2ff.json in the whole work directory\n"
            "(not only the current project)."
        )
        self.btn_polar = QPushButton("Polarization…")
        self.btn_polar.setToolTip(
            "Axial ratio and phase center from the loaded NF2FF result\n"
            "(post-processing from E_theta/E_phi — no re-run)."
        )
        self.btn_help = QPushButton("Antenna help…")
        self.btn_help.setToolTip(
            "Explain θ/φ, E-/H-plane cuts and how to read the polar dBi plot."
        )
        self.cmb_plot = QComboBox()
        self.cmb_plot.addItems(self.PLOT_TYPES)
        self.cmb_freq = QComboBox()
        # analysis dialog (right-click any plot)
        self._radial_dlg = self._build_radial_dialog()
        self.lbl_cmap = QLabel("cmap")
        self.cmb_cmap = QComboBox()
        self.cmb_cmap.addItems(list(self.CMAP_CHOICES))
        self.cmb_cmap.setToolTip("Colormap of the 3D pattern (colorbar follows)")
        self.lbl_info = QLabel("No data loaded")
        for w in (
            self.btn_open,
            self.btn_reload,
            self.btn_scan,
            self.btn_polar,
            self.btn_help,
        ):
            bar.addWidget(w)
        bar.addWidget(QLabel("Plot"))
        bar.addWidget(self.cmb_plot)
        bar.addWidget(QLabel("Freq"))
        bar.addWidget(self.cmb_freq)
        bar.addWidget(self.lbl_cmap)
        bar.addWidget(self.cmb_cmap)
        bar.addStretch(1)
        self.lbl_project = QLabel("Project: Untitled")
        self.lbl_project.setToolTip("Currently open VisualopenEMS project")
        _pf = self.lbl_project.font()
        _pf.setBold(True)
        self.lbl_project.setFont(_pf)
        bar.addWidget(self.lbl_project)
        root.addLayout(bar)

        self._plot_split = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(self._plot_split, 1)

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.addWidget(QLabel("Loaded files"))
        self.file_list = QListWidget()
        lv.addWidget(self.file_list)
        self.lbl_detail = QLabel("")
        self.lbl_detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_detail.setWordWrap(True)
        self.lbl_detail_title = QLabel("Details")
        lv.addWidget(self.lbl_detail_title)
        lv.addWidget(self.lbl_detail)
        marker_bar = QHBoxLayout()
        marker_bar.addWidget(QLabel("Markers (click plot to add)"))
        self.chk_markers_visible = QCheckBox("show")
        self.chk_markers_visible.setChecked(True)
        self.chk_markers_visible.setToolTip(
            "Show/hide the marker dots on the plots.\n"
            "Markers stay in the list and are not deleted."
        )
        marker_bar.addWidget(self.chk_markers_visible)
        marker_bar.addStretch(1)
        lv.addLayout(marker_bar)
        self.marker_list = QListWidget()
        self.marker_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.marker_list.customContextMenuRequested.connect(self._on_marker_context_menu)
        lv.addWidget(self.marker_list)
        lv.addStretch(1)
        self.left_panel = left
        # Details (HPBW/VRV blocks) can grow beyond the splitter height.  Keep
        # the whole left pane scrollable instead of clipping the lower lines.
        self.left_scroll = QScrollArea()
        self.left_scroll.setWidgetResizable(True)
        self.left_scroll.setWidget(left)
        self.left_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.left_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.left_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self._plot_split.addWidget(self.left_scroll)

        right = QWidget()
        rv = QVBoxLayout(right)
        self.figure = Figure(figsize=(7, 6), tight_layout=False)
        self.canvas = FigureCanvas(self.figure)
        self.canvas.mpl_connect("button_release_event", self._on_3d_mouse_release)
        self.toolbar = NavigationToolbar(self.canvas, self)
        self._toolbar_save_action = next(
            (
                action
                for action in self.toolbar.actions()
                if "save" in action.toolTip().lower()
            ),
            None,
        )
        self._toolbar_home_action = next(
            (a for a in self.toolbar.actions() if a.text() == "Home"), None
        )
        self._toolbar_mpl_actions = [
            a
            for a in self.toolbar.actions()
            if a.text() in ("Back", "Forward", "Pan", "Zoom", "Subplots", "Customize")
        ]
        self._toolbar_mpl_separators = [
            a for a in self.toolbar.actions() if a.isSeparator()
        ]
        self._toolbar_home_original = getattr(self.toolbar, "home", None)
        self._toolbar_save_original = getattr(self.toolbar, "save_figure", None)
        self._toolbar_home_tip = (
            self._toolbar_home_action.toolTip()
            if self._toolbar_home_action is not None
            else ""
        )
        self._toolbar_save_text = (
            self._toolbar_save_action.text()
            if self._toolbar_save_action is not None
            else "Save"
        )
        self._toolbar_save_tip = (
            self._toolbar_save_action.toolTip()
            if self._toolbar_save_action is not None
            else ""
        )
        self._toolbar_3d_mode: bool | None = None
        for action, handler in (
            (self._toolbar_home_action, self._on_toolbar_home),
            (self._toolbar_save_action, self._on_toolbar_save),
        ):
            if action is None:
                continue
            try:
                action.triggered.disconnect()
            except (TypeError, RuntimeError):
                pass
            action.triggered.connect(handler)
        # 3D controls live inside the plot panel's toolbar (right of the save
        # icon) so the pop-out window — which reparents this panel — shows
        # them without any sync code. They sit in a single container widget
        # with layout spacing, otherwise the row is far too tight.
        # compact controls: the plot toolbar shares its row with the matplotlib
        # navigation buttons, so the 3D group has to stay narrow.  Tooltips
        # carry the labels instead of extra QLabel widgets.
        self.cmb_3d_field = QComboBox()
        self.cmb_3d_field.addItems(list(self.THREE_D_FIELDS))
        # widest item ("Dmax") must fit incl. the drop-down arrow
        self.cmb_3d_field.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToContents
        )
        self.cmb_3d_field.setMinimumWidth(72)
        self.cmb_3d_field.setToolTip(
            "3D pattern field: Gain (incl. efficiency) or Dmax (directivity)"
        )
        self.slider_dbi_min = QSlider(Qt.Orientation.Horizontal)
        self.slider_dbi_min.setMinimumWidth(70)
        self.slider_dbi_min.setToolTip(
            "Lower dB bound for the 3D radius (dB mode) and color scale\n"
            "(max = pattern max)"
        )
        self.lbl_dbi_min = QLabel("-")
        self.lbl_dbi_min.setMinimumWidth(34)
        # quick dBi-window presets: max-30 dB (clean default) / full range
        self.btn_db30 = QToolButton()
        self.btn_db30.setText("−30 dB")
        self.btn_db30.setFixedWidth(48)
        self.btn_db30.setToolTip("Set the 3D radius/color window to max − 30 dB")
        self.btn_dbfull = QToolButton()
        self.btn_dbfull.setText("Full")
        self.btn_dbfull.setFixedWidth(38)
        self.btn_dbfull.setToolTip(
            "Use the full pattern dynamic range (data min … max)"
        )
        # radius mapping of the 3D pattern
        self.cmb_radius = QComboBox()
        for label, key in (("dB", "db"), ("linear", "linear"), ("√G", "power")):
            self.cmb_radius.addItem(label, key)
        self.cmb_radius.setMinimumWidth(64)
        self.cmb_radius.setToolTip(
            "3D radius mapping:\n"
            "dB = lower bound from the slider (dB window)\n"
            "linear = normalized gain G/Gmax\n"
            "√G = normalized field amplitude"
        )
        # view presets / wireframe / graticule / export in one compact menu
        self.btn_view3d = QToolButton()
        self.btn_view3d.setText("View ▾")
        self.btn_view3d.setFixedWidth(56)
        self.btn_view3d.setToolTip(
            "Standard 3D views, wireframe, graticule and 300 dpi export"
        )
        self.btn_view3d.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu3d = QMenu(self.btn_view3d)
        for name in ("Iso", "Front", "Top", "Side"):
            elev, azim = self.VIEW_PRESETS[name]
            menu3d.addAction(name).triggered.connect(
                lambda _checked=False, e=elev, a=azim: self._set_view3d(e, a)
            )
        menu3d.addSeparator()
        self.act_graticule = menu3d.addAction("Reference graticule")
        self.act_graticule.setCheckable(True)
        self.act_graticule.setChecked(True)
        self.act_graticule.toggled.connect(self._on_graticule_toggled)
        self.act_wireframe = menu3d.addAction("Wireframe")
        self.act_wireframe.setCheckable(True)
        self.act_wireframe.setChecked(False)
        self.act_wireframe.toggled.connect(self._on_wireframe_toggled)
        menu3d.addSeparator()
        act_export = menu3d.addAction("Export 300 dpi PNG…")
        act_export.triggered.connect(lambda _checked=False: self._export_3d_png())
        self.btn_view3d.setMenu(menu3d)
        self._dbi_sep_action = self.toolbar.addSeparator()
        self.dbi_controls = QWidget()
        dv = QHBoxLayout(self.dbi_controls)
        dv.setContentsMargins(4, 0, 4, 0)
        dv.setSpacing(6)
        for w in (
            self.cmb_3d_field,
            self.slider_dbi_min,
            self.lbl_dbi_min,
            self.btn_db30,
            self.btn_dbfull,
            self.cmb_radius,
            self.btn_view3d,
        ):
            dv.addWidget(w)
        self._dbi_action = self.toolbar.addWidget(self.dbi_controls)
        # AR cut controls live in the plot toolbar as well, so the pop-out
        # window (which reparents this panel) gets them without sync code.
        self.lbl_ar_phi = QLabel("AR φ")
        self.cmb_ar_phi = QComboBox()
        self.cmb_ar_phi.addItems(
            ["0°", "45°", "90°", "135°", "180°", "225°", "270°", "315°"]
        )
        self.cmb_ar_phi.setToolTip(
            "Azimuth of the axial-ratio cut.\n"
            "Uses the nearest stored φ of the NF2FF grid (no re-run)."
        )
        self.cmb_ar_phi.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToContents
        )
        self._ar_sep_action = self.toolbar.addSeparator()
        self.ar_controls = QWidget()
        av = QHBoxLayout(self.ar_controls)
        av.setContentsMargins(6, 0, 6, 0)
        av.setSpacing(8)
        for w in (self.lbl_ar_phi, self.cmb_ar_phi):
            av.addWidget(w)
        self._ar_action = self.toolbar.addWidget(self.ar_controls)
        rv.addWidget(self.toolbar)
        # 3D uses a VTK render window; all 2D plots keep the matplotlib
        # canvas.  The stack lives inside the reparented plot panel, so the
        # pop-out window gets both without extra sync.
        self.plot_stack = QStackedWidget()
        self.canvas_page = QWidget()
        cp = QVBoxLayout(self.canvas_page)
        cp.setContentsMargins(0, 0, 0, 0)
        cp.addWidget(self.canvas)
        self.vtk_page = QWidget()
        # QVTK paints only inside its native child window.  An opaque page
        # background prevents a previously shown 2D plot from showing through
        # while the page/layout is being resized.
        self.vtk_page.setAutoFillBackground(True)
        vp = QVBoxLayout(self.vtk_page)
        vp.setContentsMargins(0, 0, 0, 0)
        vp.setSpacing(2)
        self.vtk_title = QLabel("")
        self.vtk_title.setStyleSheet(
            "font-weight: 600; color: "
            f"{self._colors.get('title', '#20242a')}; padding: 2px 4px;"
        )
        self.vtk_title.setVisible(False)
        vp.addWidget(self.vtk_title)
        self.vtk_host = QWidget()
        vh = QVBoxLayout(self.vtk_host)
        vh.setContentsMargins(0, 0, 0, 0)
        vp.addWidget(self.vtk_host, 1)
        self.plot_stack.addWidget(self.canvas_page)
        self.plot_stack.addWidget(self.vtk_page)
        rv.addWidget(self.plot_stack, 1)
        self.right_panel = right
        self._plot_split.addWidget(right)
        self._plot_split.setSizes([260, 740])

        self.btn_open.clicked.connect(self._on_open)
        self.btn_reload.clicked.connect(self._reload_current)
        self.btn_scan.clicked.connect(self._on_scan)
        self.btn_polar.clicked.connect(self._on_polarization)
        self.btn_help.clicked.connect(self._on_help)
        self.btn_popout.clicked.connect(self.popout_graph)
        self.btn_clear_markers.clicked.connect(self._clear_markers)
        self.chk_markers_visible.toggled.connect(self._on_markers_visible_toggled)
        self.btn_hpbw.clicked.connect(self._on_hpbw)
        self.btn_vrv.clicked.connect(self._on_vrv)
        self.cmb_plot.currentTextChanged.connect(lambda *_: self._redraw())
        self.cmb_plot.currentIndexChanged.connect(self._redraw)
        self.cmb_freq.currentIndexChanged.connect(self._redraw)
        self.cmb_freq.currentIndexChanged.connect(lambda *_: self._update_details())
        self.spn_rmin.valueChanged.connect(self._redraw)
        self.spn_rmax.valueChanged.connect(self._redraw)
        self.spn_rstep.valueChanged.connect(self._redraw)
        self.spn_lblpos.valueChanged.connect(self._redraw)
        self._radial_dlg.accepted.connect(self._redraw)
        self.chk_grid3d.toggled.connect(self._set_graticule_visible)
        self.spn_grid_alpha.valueChanged.connect(self._on_grid_style_changed)
        self.spn_grid_width.valueChanged.connect(self._on_grid_style_changed)
        self.cmb_grid_step.currentIndexChanged.connect(self._on_grid_step_changed)
        self.slider_dbi_min.valueChanged.connect(self._on_dbi_slider)
        self.btn_db30.clicked.connect(lambda _checked=False: self._set_dbi_auto(30.0))
        self.btn_dbfull.clicked.connect(lambda _checked=False: self._set_dbi_auto(None))
        self.cmb_radius.currentIndexChanged.connect(self._on_radius_changed)
        self.cmb_3d_field.currentTextChanged.connect(self._on_3d_field_changed)
        self.cmb_ar_phi.currentTextChanged.connect(lambda *_: self._redraw())
        self.cmb_cmap.currentTextChanged.connect(self._on_cmap_changed)
        self.file_list.currentItemChanged.connect(self._on_file_selected)
        self.canvas.mpl_connect("button_press_event", self._on_click)
        self.canvas.setToolTip(
            "Right-click any plot to open the analysis menu\n"
            "(polar: r min / r max / r step / label offset / HPBW / VRV;\n"
            "all plots: Clear markers / Pop out graph)."
        )
        self._dbi_data_min = -1.0
        self._dbi_data_max = 1.0
        self._set_dbi_controls_visible(False)
        self._set_ar_controls_visible(False)
        # The "Loaded files" list stays EMPTY until the user clicks
        # "Scan work dir" (or opens a file explicitly).

    # ----- analysis dialog (right-click any plot) --------------------------
    def _build_radial_dialog(self) -> QDialog:
        # parent=None: floats above both the tab and the pop-out window
        dlg = QDialog(None)
        dlg.setWindowTitle("Polar analysis")
        form = QFormLayout(dlg)
        self.lbl_rmin = QLabel("r min")
        self.spn_rmin = QDoubleSpinBox()
        self.spn_rmin.setRange(-200.0, 200.0)
        self.spn_rmin.setDecimals(1)
        self.spn_rmin.setSingleStep(1.0)
        self.spn_rmin.setValue(-25.0)
        self.spn_rmin.setSpecialValueText("auto")
        self.spn_rmin.setToolTip(
            "Inner ring (floor) of the polar plot in dBi.\n"
            "Negative values allowed; 0 = auto (floor at 0 dB)."
        )
        self.lbl_rmax = QLabel("r max")
        self.spn_rmax = QDoubleSpinBox()
        self.spn_rmax.setRange(0.0, 200.0)
        self.spn_rmax.setDecimals(1)
        self.spn_rmax.setSingleStep(0.5)
        self.spn_rmax.setValue(0.0)
        self.spn_rmax.setSpecialValueText("auto")
        self.spn_rmax.setToolTip(
            "Outer ring of the polar plot in dBi.\n"
            "0 = auto (rounded up to a nice value)."
        )
        self.lbl_rstep = QLabel("r step")
        self.spn_rstep = QDoubleSpinBox()
        self.spn_rstep.setRange(0.0, 50.0)
        self.spn_rstep.setDecimals(1)
        self.spn_rstep.setSingleStep(0.5)
        self.spn_rstep.setValue(0.0)
        self.spn_rstep.setSpecialValueText("auto")
        self.spn_rstep.setToolTip(
            "Spacing of the polar radial (dB) rings.\n"
            "0 = auto."
        )
        self.lbl_lblpos = QLabel("label offset")
        self.spn_lblpos = QDoubleSpinBox()
        self.spn_lblpos.setRange(0.0, 2.0)
        self.spn_lblpos.setDecimals(2)
        self.spn_lblpos.setSingleStep(0.05)
        self.spn_lblpos.setValue(0.42)
        self.spn_lblpos.setToolTip(
            "How far outside the outer ring the HPBW/VRV\n"
            "labels are placed (fraction of r max)."
        )
        self.btn_hpbw = QPushButton("Opening angle (HPBW)")
        self.btn_hpbw.setCheckable(True)
        self.btn_hpbw.setToolTip(
            "Half-power beamwidth of the current polar cut:\n"
            "angular width of the main lobe at −3 dB below the peak.\n"
            "Uses only the NF2FF gain/directivity pattern (no S-params)."
        )
        self.btn_vrv = QPushButton("VRV (F/B)")
        self.btn_vrv.setCheckable(True)
        self.btn_vrv.setToolTip(
            "Front-to-back ratio (Vorwärts-Rückwärts-Verhältnis):\n"
            "Gmax − gain at Gmax+180° of the current polar cut, in dB and linear.\n"
            "Uses only the NF2FF gain/directivity pattern (no S-params)."
        )
        form.addRow(self.lbl_rmin, self.spn_rmin)
        form.addRow(self.lbl_rmax, self.spn_rmax)
        form.addRow(self.lbl_rstep, self.spn_rstep)
        form.addRow(self.lbl_lblpos, self.spn_lblpos)
        form.addRow(self.btn_hpbw)
        form.addRow(self.btn_vrv)

        # --- 3D reference graticule (only relevant on the 3D pattern) ---
        self.grp_grid3d = QGroupBox("3D reference grid")
        gform = QFormLayout(self.grp_grid3d)
        self.chk_grid3d = QCheckBox("Show θ/φ grid")
        self.chk_grid3d.setChecked(self._show_graticule)
        self.chk_grid3d.setToolTip(
            "Reference sphere with θ rings and φ meridians.\n"
            "Also toggled by View ▾ → Reference graticule."
        )
        self.spn_grid_alpha = QDoubleSpinBox()
        self.spn_grid_alpha.setRange(0.05, 1.0)
        self.spn_grid_alpha.setDecimals(2)
        self.spn_grid_alpha.setSingleStep(0.05)
        self.spn_grid_alpha.setValue(self._grid_alpha)
        self.spn_grid_alpha.setToolTip(
            "Grid line opacity. Higher = stronger / more visible."
        )
        self.spn_grid_width = QDoubleSpinBox()
        self.spn_grid_width.setRange(0.2, 3.0)
        self.spn_grid_width.setDecimals(2)
        self.spn_grid_width.setSingleStep(0.1)
        self.spn_grid_width.setValue(self._grid_width)
        self.spn_grid_width.setToolTip("Grid line width in points.")
        self.cmb_grid_step = QComboBox()
        for label, deg in (
            ("auto (quality)", 0.0),
            ("45°", 45.0),
            ("30°", 30.0),
            ("15°", 15.0),
            ("10°", 10.0),
        ):
            self.cmb_grid_step.addItem(label, deg)
        self.cmb_grid_step.setToolTip(
            "Angular spacing of the θ rings / φ meridians.\n"
            "auto = follow the 3D quality preset (Fast/Balanced 30°, High 15°)."
        )
        gform.addRow(self.chk_grid3d)
        gform.addRow("Strength", self.spn_grid_alpha)
        gform.addRow("Line width", self.spn_grid_width)
        gform.addRow("Density", self.cmb_grid_step)
        form.addRow(self.grp_grid3d)

        self.btn_clear_markers = QPushButton("Clear markers")
        form.addRow(self.btn_clear_markers)
        self.btn_popout = QPushButton("Pop out graph")
        self.btn_popout.setToolTip("Open the pattern plot in a separate window")
        form.addRow(self.btn_popout)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(dlg.accept)
        form.addRow(buttons)
        dlg.setModal(False)
        dlg.setWindowModality(Qt.WindowModality.NonModal)
        # float above pop-out without stealing focus / hiding it
        dlg.setWindowFlag(Qt.WindowType.Tool, True)
        dlg.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        return dlg

    #: analysis-dialog controls that only make sense for the polar cuts
    _ANALYSIS_POLAR_ONLY = (
        "lbl_rmin",
        "spn_rmin",
        "lbl_rmax",
        "spn_rmax",
        "lbl_rstep",
        "spn_rstep",
        "lbl_lblpos",
        "spn_lblpos",
        "btn_hpbw",
        "btn_vrv",
    )

    def _set_analysis_mode(self, polar: bool) -> None:
        """Enable the polar-only controls of the analysis dialog only on polar
        cuts; the generic ones (Clear markers, Pop out graph) stay active for
        every antenna plot (3D, gain / efficiency vs frequency)."""
        for name in self._ANALYSIS_POLAR_ONLY:
            w = getattr(self, name, None)
            if w is not None:
                w.setEnabled(polar)
        # the grid controls only apply to the 3D pattern (right-click any plot)
        grp = getattr(self, "grp_grid3d", None)
        if grp is not None:
            grp.setVisible(self.cmb_plot.currentText() == "3D Pattern")
        self._radial_dlg.setWindowTitle("Polar analysis" if polar else "Antenna analysis")

    # ----- 3D dBi window (slider) + field selection ----------------------
    def _set_dbi_controls_visible(self, visible: bool) -> None:
        # QToolBar manages embedded widgets through their QWidgetAction; a
        # direct setVisible() on the container is undone by the toolbar
        # layout, which is why the 3D controls stayed on 2D plots.
        for action in (
            getattr(self, "_dbi_sep_action", None),
            getattr(self, "_dbi_action", None),
        ):
            if action is not None:
                action.setVisible(visible)
        self.dbi_controls.setVisible(visible)
        for w in (
            self.cmb_3d_field,
            self.slider_dbi_min,
            self.lbl_dbi_min,
            self.btn_db30,
            self.btn_dbfull,
            self.cmb_radius,
            self.btn_view3d,
            self.lbl_cmap,
            self.cmb_cmap,
        ):
            w.setVisible(visible)
        # mirror the cmap visibility into an open pop-out window
        gw = getattr(self, "_graph_win", None)
        if gw is not None and hasattr(gw, "cmb_cmap"):
            gw.lbl_cmap.setVisible(visible)
            gw.cmb_cmap.setVisible(visible)

    def _set_ar_controls_visible(self, visible: bool) -> None:
        """Show the AR azimuth selector only on the axial-ratio cut."""
        for action in (
            getattr(self, "_ar_sep_action", None),
            getattr(self, "_ar_action", None),
        ):
            if action is not None:
                action.setVisible(visible)
        self.ar_controls.setVisible(visible)
        self.lbl_ar_phi.setVisible(visible)
        self.cmb_ar_phi.setVisible(visible)

    def _set_toolbar_3d_mode(self, active: bool) -> None:
        """Repurpose the Matplotlib toolbar for the VTK 3D view.

        Home resets the VTK camera/zoom and Save exports a 3D PNG; the
        Matplotlib-only pan/zoom/subplot/customize/history actions are hidden.
        """
        if getattr(self, "_toolbar_3d_mode", None) == active:
            return
        self._toolbar_3d_mode = active
        for action in getattr(self, "_toolbar_mpl_actions", []):
            action.setVisible(not active)
        for action in getattr(self, "_toolbar_mpl_separators", []):
            action.setVisible(not active)
        if getattr(self, "_toolbar_home_action", None) is not None:
            self._toolbar_home_action.setToolTip(
                "Reset the 3D view and zoom" if active else self._toolbar_home_tip
            )
        if getattr(self, "_toolbar_save_action", None) is not None:
            self._toolbar_save_action.setText(
                "Export 3D PNG" if active else self._toolbar_save_text
            )
            self._toolbar_save_action.setToolTip(
                "Save the 3D pattern as a high-resolution PNG"
                if active
                else self._toolbar_save_tip
            )
            self._toolbar_save_action.setEnabled(True)

    def _on_toolbar_home(self, *_args: object) -> None:
        """Home: reset the VTK camera/zoom, or the Matplotlib view in 2D."""
        if self._vtk_available and self.cmb_plot.currentText() == "3D Pattern":
            self._view3d = tuple(self.DEFAULT_VIEW)
            self._vtk_parallel_scale = 1.14
            if self.vtk_renderer is not None:
                self._apply_vtk_camera()
                self._vtk_render()
                self._notify_view_changed()
            return
        if self._toolbar_home_original is not None:
            self._toolbar_home_original()

    def _on_toolbar_save(self, *_args: object) -> None:
        """Save: export the VTK 3D pattern, or the Matplotlib figure in 2D."""
        if self._vtk_available and self.cmb_plot.currentText() == "3D Pattern":
            self._export_3d_png()
            return
        if self._toolbar_save_original is not None:
            self._toolbar_save_original()

    def _update_dbi_labels(self) -> None:
        self.lbl_dbi_min.setText(f"{self.slider_dbi_min.value() / 10.0:.1f}")

    def _on_dbi_slider(self, _val: int) -> None:
        self._update_dbi_labels()
        plot = self.cmb_plot.currentText()
        if plot == "3D Pattern" and not self._dbi_redraw_timer.isActive():
            self._dbi_redraw_timer.start()

    def _on_3d_field_changed(self, *_args: object) -> None:
        self._init_dbi_sliders()
        plot = self.cmb_plot.currentText()
        if plot == "3D Pattern":
            self._redraw()

    def _on_cmap_changed(self, *_args: object) -> None:
        # mirror into an open pop-out window (always, independent of 3D state)
        gw = getattr(self, "_graph_win", None)
        if gw is not None and hasattr(gw, "cmb_cmap"):
            if gw.cmb_cmap.currentText() != self.cmb_cmap.currentText():
                gw.cmb_cmap.blockSignals(True)
                gw.cmb_cmap.setCurrentText(self.cmb_cmap.currentText())
                gw.cmb_cmap.blockSignals(False)
        plot = self.cmb_plot.currentText()
        if plot == "3D Pattern":
            self._redraw()

    def _field_has_finite(self, key: str) -> bool:
        """True when the selected frequency of ``key`` has finite values."""
        if not self.data:
            return False
        val = self.data.get(key)
        if val is None:
            return False
        try:
            arr = np.asarray(val, dtype=float)
            if arr.ndim >= 3:
                if not arr.shape[0]:
                    return False
                arr = arr[min(self._freq_index(), arr.shape[0] - 1)]
            return bool(np.any(np.isfinite(arr)))
        except (TypeError, ValueError):
            return False

    def _selected_3d_field(self) -> str:
        """Key of the pattern shown in the 3D plot (combo selection + fallback)."""
        want_d = self.cmb_3d_field.currentText() == "Dmax"
        primary = "D_dBi" if want_d else "gain_dBi"
        secondary = "gain_dBi" if want_d else "D_dBi"
        # A per-frequency masked gain slice is all-NaN, not None: fall back to
        # directivity for this frequency instead of drawing an empty surface.
        if self._field_has_finite(primary):
            return primary
        if self._field_has_finite(secondary):
            return secondary
        return primary

    def _field_fallback_note(self, field: str) -> str:
        """Title suffix when the 3D plot shows another field than selected."""
        wanted = "D_dBi" if self.cmb_3d_field.currentText() == "Dmax" else "gain_dBi"
        if field == wanted:
            return ""
        if wanted == "gain_dBi":
            return " · Gain hidden (efficiency > 1.05), showing Dmax"
        return " · Dmax unavailable, showing Gain"

    def _dbi_window(self) -> tuple[float, float]:
        """Absolute dBi window: slider min .. pattern max of the selected field."""
        lo = self.slider_dbi_min.value() / 10.0
        hi = self._dbi_data_max
        if not np.isfinite(lo) or not np.isfinite(hi) or hi - lo < 0.1:
            lo, hi = self._dbi_data_min, self._dbi_data_max
            if hi - lo < 0.1:
                lo, hi = lo - 0.5, hi + 0.5
        return lo, hi

    def _init_dbi_sliders(self) -> None:
        """Slider bounds from the selected field's data range (0.1 dBi steps)."""
        arr = None
        if self.data:
            key = self._selected_3d_field()
            v = self.data.get(key)
            if v is not None:
                arr = np.asarray(v, dtype=float)
        if arr is None or arr.size == 0 or not np.any(np.isfinite(arr)):
            self._dbi_data_min = -1.0
            self._dbi_data_max = 1.0
            self._set_dbi_controls_visible(False)
            return
        self._dbi_data_min = float(np.nanmin(arr))
        self._dbi_data_max = float(np.nanmax(arr))
        lo_i = int(np.floor(self._dbi_data_min * 10.0))
        # keep at least a 0.5 dBi window below the pattern max
        hi_i = max(lo_i + 1, int(np.floor((self._dbi_data_max - 0.5) * 10.0)))
        for s in (self.slider_dbi_min,):
            s.blockSignals(True)
        self.slider_dbi_min.setRange(lo_i, hi_i)
        # Default: max − 30 dB.  Deep nulls no longer squash the main lobes
        # into the sphere centre (the old default was the data minimum).
        default_i = int(round((self._dbi_data_max - 30.0) * 10.0))
        self.slider_dbi_min.setValue(max(lo_i, min(hi_i, default_i)))
        self.slider_dbi_min.blockSignals(False)
        self._update_dbi_labels()

    def _set_dbi_auto(self, span_db: float | None) -> None:
        """Set the 3D dB window to max−``span_db`` (None = full data range)."""
        if span_db is None:
            target = self.slider_dbi_min.minimum()
        else:
            target = int(round((self._dbi_data_max - float(span_db)) * 10.0))
            target = max(
                self.slider_dbi_min.minimum(),
                min(self.slider_dbi_min.maximum(), target),
            )
        if self.slider_dbi_min.value() == target:
            self._on_dbi_slider(target)
        else:
            self.slider_dbi_min.setValue(target)

    def _on_radius_changed(self, *_args: object) -> None:
        if self.cmb_plot.currentText() == "3D Pattern":
            self._redraw()

    @staticmethod
    def _normalise_quality(quality: str) -> str:
        q = str(quality or "").strip().lower()
        return q if q in AntennaPatternViewer.QUALITY_PRESETS else "balanced"

    def quality(self) -> str:
        """Active 3D quality preset ("fast" / "balanced" / "high")."""
        return self._quality

    def colors(self) -> dict:
        """Current VTK 3D colours (independent copy)."""
        return dict(self._colors)

    def set_colors(self, options: dict | None = None) -> None:
        """Apply the VTK 3D palette; live if the 3D view is visible."""
        self._colors = normalize_palette(options, DEFAULT_ANTENNA_VTK_COLORS)
        self._apply_color_options()

    def _apply_color_options(self) -> None:
        title = getattr(self, "vtk_title", None)
        if title is not None:
            title.setStyleSheet(
                "font-weight: 600; color: "
                f"{self._colors['title']}; padding: 2px 4px;"
            )
        try:
            transparency = max(
                0.0,
                min(
                    100.0,
                    float(self._colors.get("graticule_transparency", 70.0)),
                ),
            )
            self._grid_alpha = max(0.05, min(1.0, 1.0 - transparency / 100.0))
            spin = getattr(self, "spn_grid_alpha", None)
            if spin is not None:
                spin.blockSignals(True)
                spin.setValue(self._grid_alpha)
                spin.blockSignals(False)
        except (TypeError, ValueError):
            pass
        renderer = getattr(self, "vtk_renderer", None)
        if renderer is not None:
            renderer.SetBackground(
                *rgb01(
                    self._colors.get("background_top"),
                    DEFAULT_ANTENNA_VTK_COLORS["background_top"],
                )
            )
            renderer.SetBackground2(
                *rgb01(
                    self._colors.get("background_bottom"),
                    DEFAULT_ANTENNA_VTK_COLORS["background_bottom"],
                )
            )
            renderer.GradientBackgroundOn()
            self._style_orientation_axes()
        plot = getattr(self, "cmb_plot", None)
        if (
            getattr(self, "_vtk_available", False)
            and getattr(self, "data", None) is not None
            and plot is not None
            and plot.currentText() == "3D Pattern"
        ):
            self._plot_3d_vtk()
            return
        win3 = getattr(self, "_vtk3d_win", None)
        viewer = getattr(win3, "viewer", None) if win3 is not None else None
        if viewer is not None and viewer is not self:
            viewer.set_colors(self.colors())

    def _style_orientation_axes(self) -> None:
        widget = getattr(self, "vtk_orientation", None)
        if widget is None:
            return
        try:
            axes = widget.GetOrientationMarker()
        except Exception:  # noqa: BLE001 - older VTK / not created yet
            return
        if axes is None:
            return
        label_color = rgb01(
            self._colors.get("axis_label"),
            DEFAULT_ANTENNA_VTK_COLORS["axis_label"],
        )
        for axis in ("X", "Y", "Z"):
            color = rgb01(
                self._colors.get(f"axis_{axis.lower()}"),
                DEFAULT_ANTENNA_VTK_COLORS[f"axis_{axis.lower()}"],
            )
            try:
                getattr(axes, f"Get{axis}AxisShaftProperty")().SetColor(*color)
                getattr(axes, f"Get{axis}AxisTipProperty")().SetColor(*color)
                caption = getattr(axes, f"Get{axis}AxisCaptionActor2D")()
                caption.GetCaptionTextProperty().SetColor(*label_color)
            except Exception:  # noqa: BLE001
                pass

    def set_quality(self, quality: str) -> None:
        """Apply an AppSettings 3D quality preset; redraws an open 3D plot."""
        q = self._normalise_quality(quality)
        if q == self._quality:
            return
        self._quality = q
        win3 = getattr(self, "_vtk3d_win", None)
        if win3 is not None:
            try:
                win3.viewer.set_quality(q)
            except RuntimeError:
                self._vtk3d_win = None
        if self.cmb_plot.currentText() == "3D Pattern":
            self._redraw()

    def _capture_3d_view(self) -> None:
        """Remember the current (elev, azim) before ``figure.clear()``."""
        if self.cmb_plot.currentText() != "3D Pattern":
            return
        if self._vtk_available and self.vtk_renderer is not None:
            try:
                camera = self.vtk_renderer.GetActiveCamera()
                pos = np.asarray(camera.GetPosition(), dtype=float)
                focal = np.asarray(camera.GetFocalPoint(), dtype=float)
                vec = pos - focal
                radius = float(np.linalg.norm(vec))
                if radius > 1e-9:
                    elev = math.degrees(
                        math.asin(float(np.clip(vec[2] / radius, -1.0, 1.0)))
                    )
                    azim = math.degrees(math.atan2(float(vec[1]), float(vec[0])))
                    self._view3d = (elev, azim)
                    self._vtk_parallel_scale = float(camera.GetParallelScale())
                return
            except Exception:  # noqa: BLE001
                pass
        for ax in self.figure.axes:
            if getattr(ax, "name", "") == "3d":
                try:
                    self._view3d = (float(ax.elev), float(ax.azim))
                except Exception:  # noqa: BLE001 — view attributes vary by mpl
                    pass
                return

    def _set_view3d(self, elev: float, azim: float) -> None:
        """Apply a standard view to the live 3D view (no full redraw)."""
        self._view3d = (float(elev), float(azim))
        self._vtk_parallel_scale = 1.14
        if self._vtk_available and self.vtk_renderer is not None:
            self._apply_vtk_camera()
            self._vtk_render()
            self._notify_view_changed()
            return
        for ax in self.figure.axes:
            if getattr(ax, "name", "") == "3d":
                ax.view_init(elev=self._view3d[0], azim=self._view3d[1])
                self._refresh_orientation_triad()
                self.canvas.draw_idle()
                return

    def _on_graticule_toggled(self, checked: bool) -> None:
        self._set_graticule_visible(checked)

    def _set_graticule_visible(self, enabled: bool) -> None:
        """Show/hide the reference graticule and keep both toggles in sync."""
        self._show_graticule = bool(enabled)
        for w in (
            getattr(self, "act_graticule", None),
            getattr(self, "chk_grid3d", None),
        ):
            if w is not None and w.isChecked() != self._show_graticule:
                w.blockSignals(True)
                w.setChecked(self._show_graticule)
                w.blockSignals(False)
        if self.cmb_plot.currentText() == "3D Pattern":
            self._update_graticule()

    def _on_grid_style_changed(self, *_args: object) -> None:
        self._grid_alpha = float(self.spn_grid_alpha.value())
        self._grid_width = float(self.spn_grid_width.value())
        if self.cmb_plot.currentText() == "3D Pattern":
            self._update_graticule()

    def _on_grid_step_changed(self, *_args: object) -> None:
        self._grid_step = float(self.cmb_grid_step.currentData() or 0.0)
        if self.cmb_plot.currentText() == "3D Pattern":
            self._update_graticule()

    def _update_graticule(self) -> None:
        """Re-add/remove the grid lines without rebuilding the 3D surface."""
        if self._vtk_available and self.vtk_renderer is not None:
            self._update_vtk_graticule()
            return
        ax = None
        for candidate in self.figure.axes:
            if getattr(candidate, "name", "") == "3d":
                ax = candidate
                break
        if ax is None:
            return
        for line in list(getattr(ax, "lines", [])):
            if line.get_gid() == "antenna_graticule":
                line.remove()
        if self._show_graticule:
            preset = self.QUALITY_PRESETS[self._quality]
            step = (
                self._grid_step if self._grid_step > 0 else float(preset["graticule"])
            )
            self._add_reference_grid(ax, step)
        self.canvas.draw_idle()

    def _on_wireframe_toggled(self, checked: bool) -> None:
        self._show_wireframe = bool(checked)
        if self.cmb_plot.currentText() != "3D Pattern":
            return
        if self._vtk_available and self.vtk_wire_actor is not None:
            self.vtk_wire_actor.SetVisibility(self._show_wireframe)
            self._vtk_render()
            return
        self._redraw()

    def _export_3d_png(self) -> None:
        """Save the current 3D view (VTK window or matplotlib figure)."""
        if self.data is None:
            return
        vtk_mode = (
            self._vtk_available
            and self.cmb_plot.currentText() == "3D Pattern"
        )
        filters = (
            "PNG image (*.png)"
            if vtk_mode
            else "PNG image (*.png);;PDF document (*.pdf);;SVG image (*.svg)"
        )
        path, _filter = QFileDialog.getSaveFileName(
            self,
            "Export 3D pattern",
            "antenna_pattern_3d.png",
            filters,
        )
        if not path:
            return
        try:
            if vtk_mode:
                vtk = self._vtk
                if vtk is None:
                    return
                path = str(Path(path).with_suffix(".png"))
                self._vtk_render()
                window_to_image = vtk.vtkWindowToImageFilter()
                window_to_image.SetInput(self.vtk_iren.GetRenderWindow())
                window_to_image.SetScale(3)
                try:
                    window_to_image.ReadFrontBufferOff()
                except Exception:  # noqa: BLE001
                    pass
                window_to_image.Update()
                writer = vtk.vtkPNGWriter()
                writer.SetFileName(path)
                writer.SetInputConnection(window_to_image.GetOutputPort())
                writer.Write()
            else:
                self.figure.savefig(
                    path, dpi=300, bbox_inches="tight", facecolor="white"
                )
        except Exception as exc:  # noqa: BLE001 — show the actual writer error
            QMessageBox.warning(self, "Export failed", str(exc))

    # ----- data loading -------------------------------------------------
    def set_project_name(self, name: str) -> None:
        """Show the current project name here and in an open pop-out."""
        self.project_name = str(name or "").strip() or "Untitled"
        if hasattr(self, "lbl_project"):
            self.lbl_project.setText(f"Project: {self.project_name}")
        win = getattr(self, "_graph_win", None)
        if win is not None and hasattr(win, "set_project_name"):
            win.set_project_name(self.project_name)
        win3 = getattr(self, "_vtk3d_win", None)
        if win3 is not None and hasattr(win3, "set_project_name"):
            try:
                win3.set_project_name(self.project_name)
            except RuntimeError:
                self._vtk3d_win = None

    def set_work_dir(self, work_dir: Path) -> None:
        """Remember the work dir - without filling the file list.

        The list is only populated by "Scan work dir" (or by opening a file
        explicitly), so switching projects does not auto-list unrelated data.
        """
        self.work_dir = Path(work_dir)

    def set_popout_mode(self) -> None:
        """Compact layout for the independent 3D pop-out window."""
        self.left_scroll.setVisible(False)
        self.left_scroll.setMaximumWidth(0)
        self._plot_split.setHandleWidth(0)
        self._plot_split.setSizes([0, 1200])
        for widget in (
            self.btn_open,
            self.btn_reload,
            self.btn_scan,
            self.btn_polar,
            self.btn_help,
            self.btn_popout,
        ):
            widget.setVisible(False)
        self.lbl_info.setVisible(False)

    def _on_open(self) -> None:
        # start in the folder of the currently loaded file (or the work dir)
        if self.data_path is not None:
            start = str(Path(self.data_path).parent)
        else:
            start = str(self.work_dir) if self.work_dir else ""
        path, _ = QFileDialog.getOpenFileName(
            self, "Open nf2ff.json", start, "NF2FF JSON (nf2ff.json);;All files (*)"
        )
        if not path:
            return
        self.load_path(Path(path))
        if self.data is None:
            return
        # make sure the opened file shows up in the list and stays selected
        target = str(Path(path))
        self.file_list.blockSignals(True)
        row = next(
            (
                i
                for i in range(self.file_list.count())
                if str(self.file_list.item(i).data(Qt.ItemDataRole.UserRole)) == target
            ),
            -1,
        )
        if row < 0:
            idents, shown_labels = _result_labels([Path(path)])
            item = QListWidgetItem(shown_labels[0] or Path(path).name)
            item.setData(Qt.ItemDataRole.UserRole, target)
            item.setToolTip(idents[0].tooltip() if idents[0] else target)
            self.file_list.insertItem(0, item)
            row = 0
        self.file_list.setCurrentRow(row)
        self.file_list.blockSignals(False)

    def _reload_current(self) -> None:
        if self.data_path:
            self.load_path(self.data_path)

    def _on_scan(self, auto_load: bool = False) -> None:
        """Refresh the loaded-files list — without replacing the current data.

        Keeps the currently loaded file selected; with ``auto_load`` and nothing
        loaded yet the newest entry is loaded (first fill).
        """
        current = str(self.data_path) if self.data_path else ""
        self.file_list.blockSignals(True)
        self.file_list.clear()
        row = -1
        if self.work_dir:
            found = find_latest_nf2ff_files(self.work_dir)
            idents, shown_labels = _result_labels(found)
            for i, p in enumerate(found):
                if shown_labels[i]:
                    shown = shown_labels[i]
                else:
                    try:
                        shown = str(p.relative_to(self.work_dir))
                    except ValueError:
                        shown = p.name
                item = QListWidgetItem(shown)
                item.setData(Qt.ItemDataRole.UserRole, str(p))
                item.setToolTip(idents[i].tooltip() if idents[i] else str(p))
                self.file_list.addItem(item)
                if current and str(p) == current and row < 0:
                    row = i
        if row < 0 and self.file_list.count():
            row = 0
        if row >= 0:
            self.file_list.setCurrentRow(row)
        self.file_list.blockSignals(False)
        if auto_load and self.data is None and self.file_list.count():
            self._on_file_selected(self.file_list.currentItem())

    def _on_file_selected(self, current, _previous=None) -> None:
        if current is not None:
            raw = current.data(Qt.ItemDataRole.UserRole) or current.text()
            self.load_path(Path(raw))

    def _on_polarization(self) -> None:
        """Show axial ratio / phase center of the loaded NF2FF result."""
        from app.ui.polarization_dialog import PolarizationDialog

        if not self.data:
            QMessageBox.information(
                self,
                "Polarization",
                "Load an NF2FF result first (Open… or a run with NF2FF enabled).",
            )
            return
        payload = (self.data or {}).get("raw") or {}
        if not payload:
            QMessageBox.information(
                self,
                "Polarization",
                "The loaded result carries no raw NF2FF payload.",
            )
            return
        dlg = getattr(self, "_polar_dlg", None)
        if dlg is None:
            dlg = PolarizationDialog(self)
            self._polar_dlg = dlg
        dlg.refresh(payload)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _on_help(self) -> None:
        """Open the illustrated antenna-angle help."""
        from app.ui.antenna_help import AntennaHelpDialog

        dlg = getattr(self, "_help_dlg", None)
        if dlg is None:
            dlg = AntennaHelpDialog(self)
            self._help_dlg = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def clear(self) -> None:
        """Drop the loaded NF2FF data (empty diagram) — project without results."""
        self.data = None
        self.data_path = None
        self.markers = []
        self._hpbw = None
        self._vrv = None
        self.cmb_freq.blockSignals(True)
        self.cmb_freq.clear()
        self.cmb_freq.blockSignals(False)
        self._refresh_markers()
        self.lbl_info.setText("")
        self._update_details()
        self._redraw()
        gw = getattr(self, "_graph_win", None)
        if gw is not None:
            if hasattr(gw, "sync_freq"):
                gw.sync_freq()
            if hasattr(gw, "lbl_info"):
                gw.lbl_info.setText("")

    def load_path(self, path: Path) -> None:
        win3 = getattr(self, "_vtk3d_win", None)
        if win3 is not None:
            try:
                win3.close()
            except RuntimeError:
                self._vtk3d_win = None
        self.markers = []
        self._refresh_markers()
        self._hpbw = None
        self._vrv = None
        try:
            self.data = load_nf2ff_json(path)
            self.data_path = Path(path)
        except Exception as e:  # noqa: BLE001
            self.lbl_info.setText(f"Load failed: {e}")
            self.data = None
            self.data_path = None
            self._update_details()
            self._redraw()
            return

        freqs = self.data.get("frequencies")
        self.cmb_freq.blockSignals(True)
        self.cmb_freq.clear()
        if freqs is not None and np.asarray(freqs).size:
            for f in np.asarray(freqs).reshape(-1):
                self.cmb_freq.addItem(f"{f / 1e9:.6g} GHz" if f > 1e6 else f"{f:.6g} Hz")
        self.cmb_freq.blockSignals(False)
        gw = getattr(self, "_graph_win", None)
        if gw is not None and hasattr(gw, "sync_freq"):
            gw.sync_freq()

        prad = self.data.get("Prad")
        dmax = self.data.get("Dmax_dBi")
        eff = self.data.get("efficiency")
        _ids, _labels = _result_labels([Path(path)])
        parts = [f"result: {_labels[0]}" if _labels[0] else f"file: {path.name}"]
        if prad is not None and np.asarray(prad).size:
            parts.append(f"Prad={float(np.asarray(prad).reshape(-1)[0]):.4g} W*s^2")
        if dmax is not None and np.asarray(dmax).size:
            parts.append(f"Dmax={float(np.asarray(dmax).reshape(-1)[0]):.2f} dBi")
        if eff is not None and np.asarray(eff).size and np.isfinite(np.asarray(eff).reshape(-1)[0]):
            parts.append(f"eta={float(np.asarray(eff).reshape(-1)[0]):.3f}")
        gain = self.data.get("gain_dBi")
        gain_finite = gain is not None and bool(
            np.any(np.isfinite(np.asarray(gain, dtype=float)))
        )
        raw = self.data.get("raw") or {}
        if (
            not gain_finite
            and self.data.get("D_dBi") is not None
            and (raw.get("efficiency_warning") or raw.get("normalization_warning"))
        ):
            parts.append("gain hidden (eta > 1.05) - showing directivity")
        self.lbl_info.setText("  ".join(parts))
        self.lbl_info.setToolTip(_ids[0].tooltip() if _ids[0] else str(path))
        self._update_details()
        self._init_dbi_sliders()
        self._redraw()
        # keep an open polarization dialog in sync with the new file
        dlg = getattr(self, "_polar_dlg", None)
        if dlg is not None and dlg.isVisible():
            dlg.refresh((self.data or {}).get("raw") or {})

    def _update_details(self) -> None:
        """Details block: file name in the header + Dmax/Gmax/eta/Prad/theta/phi.

        All per-frequency values follow the Freq combo (selected index).
        """
        if self.data is None:
            self.lbl_detail_title.setText("Details")
            self.lbl_detail.setText("")
            return
        name = self.data_path.name if self.data_path else ""
        self.lbl_detail_title.setText(f"Details ({name})" if name else "Details")
        d = self.data
        i = self._freq_index()

        def _per_freq(key: str) -> float | None:
            v = d.get(key)
            if v is None:
                return None
            a = np.asarray(v, dtype=float).reshape(-1)
            if not a.size:
                return None
            x = float(a[min(i, a.size - 1)])
            return x if np.isfinite(x) else None

        def _peak(key: str) -> float | None:
            v = d.get(key)
            if v is None:
                return None
            a = np.asarray(v, dtype=float)
            if a.ndim >= 3:
                if not a.shape[0]:
                    return None
                sl = a[min(i, a.shape[0] - 1)]
                if not np.any(np.isfinite(sl)):
                    return None
                x = float(np.nanmax(sl))
            else:
                r = a.reshape(-1)
                if not r.size:
                    return None
                x = float(r[min(i, r.size - 1)])
            return x if np.isfinite(x) else None

        dmax = _per_freq("Dmax_dBi")
        if dmax is None:
            dmax = _peak("D_dBi")
        eta = _per_freq("efficiency")
        gmax = _peak("gain_dBi")
        if gmax is None and dmax is not None and eta is not None and eta > 0:
            gmax = dmax + 10.0 * math.log10(eta)
        prad = _per_freq("Prad")
        n_th = 0 if d.get("theta_deg") is None else int(np.asarray(d["theta_deg"]).size)
        n_ph = 0 if d.get("phi_deg") is None else int(np.asarray(d["phi_deg"]).size)
        lines = [
            f"Dmax: {dmax:.2f} dBi" if dmax is not None else "Dmax: n/a",
            f"Gmax: {gmax:.2f} dBi" if gmax is not None else "Gmax: n/a",
            f"eta: {eta:.3f}" if eta is not None else "eta: n/a",
            f"Prad: {prad:.4g} W*s^2" if prad is not None else "Prad: n/a",
            f"theta: {n_th} pts",
            f"phi: {n_ph} pts",
        ]
        h = self._hpbw
        if h is not None:
            lines.append("")
            lines.append(f"HPBW ({h.get('plot', '?')}):")
            lines.append(f"  opening angle: {h['width_deg']:.1f}°")
            lines.append(f"  edges: {h['left_deg']:.1f}° … {h['right_deg']:.1f}°")
            lines.append(f"  peak: {h['peak_deg']:.1f}° @ {h['peak_dbi']:.2f} dBi")
            lines.append(f"  −3 dB level: {h['threshold_dbi']:.2f} dBi")
        v = self._vrv
        if v is not None:
            lines.append("")
            lines.append(f"VRV / F-B ({v.get('plot', '?')}):")
            lines.append(f"  ratio: {v['vrv_db']:.2f} dB  (linear {v['ratio']:.3g})")
            lines.append(f"  peak: {v['peak_deg']:.1f}° @ {v['peak_dbi']:.2f} dBi")
            lines.append(f"  back: {v['back_deg']:.1f}° @ {v['back_dbi']:.2f} dBi")
        self.lbl_detail.setText("\n".join(lines))

    # ----- pop-out ------------------------------------------------------
    @property
    def graph_is_popped_out(self) -> bool:
        return self._graph_win is not None

    @property
    def view3d_is_popped_out(self) -> bool:
        return self._vtk3d_win is not None

    def _update_popout_button(self) -> None:
        if self._vtk3d_win is not None:
            self.btn_popout.setText("Close 3D window")
        elif self._graph_win is not None:
            self.btn_popout.setText("Graph popped out")
        else:
            self.btn_popout.setText("Pop out graph")

    def _open_3d_popout(self) -> None:
        try:
            win = Antenna3DWindow(self)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(
                self, "3D pop-out", f"Could not open the 3D window:\n{exc}"
            )
            return
        self._vtk3d_win = win
        win.show()
        win.raise_()
        win.activateWindow()
        self._update_popout_button()
        self._radial_dlg.close()

    def _close_3d_popout(self) -> None:
        win = self._vtk3d_win
        if win is not None:
            try:
                win.close()
            except RuntimeError:
                self._vtk3d_win = None
                self._update_popout_button()

    def _on_3d_popout_closed(self, win: "Antenna3DWindow | None" = None) -> None:
        if win is not None and self._vtk3d_win is not win:
            return
        self._vtk3d_win = None
        self._update_popout_button()

    def popout_graph(self) -> None:
        if self._graph_win is not None:
            # toggle: second click restores the graph to the tab
            self.restore_graph_to_tab()
            return
        if self.cmb_plot.currentText() == "3D Pattern" and self._vtk_available:
            if self._vtk3d_win is not None:
                self._close_3d_popout()
            else:
                self._open_3d_popout()
            return
        if self._vtk3d_win is not None:
            # The button currently means "close the independent 3D window".
            self._close_3d_popout()
            return
        win = AntennaGraphWindow(self)
        self._graph_win = win
        win.show()
        win.raise_()
        win.activateWindow()
        self._update_popout_button()
        self._redraw()
        # close the analysis dialog once the graph is popped out
        self._radial_dlg.close()

    def restore_graph_to_tab(self) -> None:
        win = self._graph_win
        if win is None:
            return
        self._graph_win = None
        win.viewer = None  # type: ignore[assignment]
        try:
            win.close()
        except Exception:  # noqa: BLE001
            pass
        self._destroy_vtk()
        right = self.right_panel
        right.setParent(None)
        self._plot_split.addWidget(right)
        self._plot_split.setSizes([260, 740])
        self._update_popout_button()
        self._redraw()

    def _on_graph_popout_closed(self) -> None:
        if self._graph_win is None:
            return
        win = self._graph_win
        self._graph_win = None
        win.viewer = None  # type: ignore[assignment]
        self._destroy_vtk()
        right = self.right_panel
        right.setParent(None)
        self._plot_split.addWidget(right)
        self._plot_split.setSizes([260, 740])
        self._update_popout_button()
        self._redraw()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        win = getattr(self, "_vtk3d_win", None)
        if win is not None:
            # Tear down the tab's VTK context before the pop-out's context
            # disappears; the reverse order leaves Windows WGL warnings.
            self.on_view_changed = None
            if getattr(win, "viewer", None) is not None:
                win.viewer.on_view_changed = None
            self._destroy_vtk()
            try:
                win.close()
                QCoreApplication.sendPostedEvents(
                    None, QEvent.Type.DeferredDelete
                )
            except RuntimeError:
                self._vtk3d_win = None
        super().closeEvent(event)

    # ----- plotting -----------------------------------------------------
    def _freq_index(self) -> int:
        if self.cmb_freq.count() <= 1:
            return 0
        return max(0, self.cmb_freq.currentIndex())

    def _pattern_2d(self, field: str) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
        """Return (cut2d[n_theta,n_phi], theta_deg, phi_deg) for the selected freq."""
        d = self.data
        if d is None:
            return None
        arr = d.get(field)
        th = d.get("theta_deg")
        ph = d.get("phi_deg")
        if arr is None or th is None or ph is None:
            return None
        arr = np.asarray(arr, dtype=float)
        th = np.asarray(th, dtype=float).reshape(-1)
        ph = np.asarray(ph, dtype=float).reshape(-1)
        if arr.ndim == 3:
            fi = min(self._freq_index(), arr.shape[0] - 1)
            arr = arr[fi]
        if arr.ndim != 2 or arr.shape[0] != th.size or arr.shape[1] != ph.size:
            return None
        return arr, th, ph

    def _downsample(self, arr2d: np.ndarray, th: np.ndarray, ph: np.ndarray, max_pts: int = 60):
        n_t, n_p = arr2d.shape
        step_t = max(1, n_t // max_pts)
        step_p = max(1, n_p // max_pts)
        return arr2d[::step_t, ::step_p], th[::step_t], ph[::step_p]

    def _resample_pattern(
        self,
        arr2d: np.ndarray,
        th: np.ndarray,
        ph: np.ndarray,
        target: int,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Interpolate a theta/phi pattern to a smooth ``target`` grid.

        The NF2FF grid is often coarse (e.g. 2° steps); interpolating before
        building the surface removes the faceted silhouette.  Falls back to
        plain sub-sampling when scipy is unavailable or the grid is degenerate.
        """
        arr = np.asarray(arr2d, dtype=float)
        th = np.asarray(th, dtype=float).reshape(-1)
        ph = np.asarray(ph, dtype=float).reshape(-1)
        if arr.ndim != 2 or arr.shape[0] != th.size or arr.shape[1] != ph.size:
            return arr, th, ph
        # unique + sorted axes (NF2FF grids are regular, but guards odd files)
        thu, it = np.unique(th, return_index=True)
        phu, ip = np.unique(ph, return_index=True)
        arr = arr[np.ix_(it, ip)]
        if arr.size == 0:
            return arr, thu, phu
        n = max(12, int(target))
        if thu.size < 2 or phu.size < 2:
            return arr, thu, phu
        fill = float(np.nanmin(arr)) if np.any(np.isfinite(arr)) else 0.0
        arr = np.nan_to_num(arr, nan=fill, posinf=fill, neginf=fill)
        thn = np.linspace(thu[0], thu[-1], n)
        phn = np.linspace(phu[0], phu[-1], n)
        try:
            from scipy.interpolate import RegularGridInterpolator

            interp = RegularGridInterpolator(
                (thu, phu), arr, method="linear", bounds_error=False, fill_value=None
            )
            TH, PH = np.meshgrid(thn, phn, indexing="ij")
            pts = np.column_stack([TH.ravel(), PH.ravel()])
            out = np.asarray(interp(pts), dtype=float).reshape(TH.shape)
            return out, thn, phn
        except Exception:  # noqa: BLE001 — scipy missing / unusual grid
            n_t, n_p = arr.shape
            step_t = max(1, n_t // n)
            step_p = max(1, n_p // n)
            return (
                arr[::step_t, ::step_p],
                thu[::step_t],
                phu[::step_p],
            )

    def _redraw(self) -> None:
        timer = getattr(self, "_dbi_redraw_timer", None)
        if timer is not None and timer.isActive():
            timer.stop()
        # figure.clear() destroys the 3D axes; keep the user's rotation so
        # cmap/field/quality changes do not snap back to the default view.
        self._capture_3d_view()
        plot = self.cmb_plot.currentText()
        if self.data is None:
            self._set_dbi_controls_visible(False)
            self._set_toolbar_3d_mode(False)
            if self.plot_stack is not None:
                self.plot_stack.setCurrentWidget(self.canvas_page)
            if self._vtk_available:
                self._destroy_vtk()
            if self.vtk_title is not None:
                self.vtk_title.setVisible(False)
            self.figure.clear()
            self.figure.text(0.5, 0.5, "No data loaded", ha="center", va="center")
            self.canvas.draw_idle()
            return

        # 3D: VTK gives true Gouraud shading and lighting.  Matplotlib 3D
        # remains the fallback when no OpenGL context is available.
        if plot == "3D Pattern" and self._ensure_vtk():
            self.figure.clear()
            if self.plot_stack is not None:
                self.plot_stack.setCurrentWidget(self.vtk_page)
            self._polar_active = False
            self._set_analysis_mode(False)
            self._set_dbi_controls_visible(True)
            self._set_ar_controls_visible(False)
            self._set_toolbar_3d_mode(True)
            self._plot_3d_vtk()
            return

        # Leaving 3D tears down the native VTK window; the pop-out panel can
        # then be reparented safely and a later 3D view recreates it.  Hide
        # the page first so the native window is off-screen even before the
        # Qt deleteLater() is processed.
        if self.plot_stack is not None:
            self.plot_stack.setCurrentWidget(self.canvas_page)
        if self._vtk_available:
            self._destroy_vtk()
        if self.vtk_title is not None:
            self.vtk_title.setVisible(False)
        self._set_toolbar_3d_mode(False)
        self.figure.clear()
        self._marker_cfg = None
        # The 3D plot positions its axes/colorbar explicitly; a tight-layout
        # engine would try to re-layout them (and warns for add_axes).
        try:
            self.figure.set_layout_engine("none" if plot == "3D Pattern" else "tight")
        except Exception:  # noqa: BLE001 — very old matplotlib
            pass
        polar = plot in (
            "E-Plane (phi=90)",
            "H-Plane (phi=0)",
            "Azimuth (theta=90)",
        )
        self._polar_active = polar
        self._set_analysis_mode(polar)
        self._set_dbi_controls_visible(plot == "3D Pattern")
        self._set_ar_controls_visible(plot == "Axial Ratio (theta cut)")
        if plot == "Gain vs Frequency":
            self._plot_gain_vs_freq()
        elif plot == "Radiated Efficiency vs Frequency":
            self._plot_eff_vs_freq()
        elif plot == "Axial Ratio (theta cut)":
            self._plot_ar_cut()
        elif plot == "3D Pattern":
            self._plot_3d()
        else:
            self._plot_polar_cut(plot)
        self._draw_markers(plot)
        self.canvas.draw_idle()

    # ----- markers (left-click a 2D plot) --------------------------------
    def _register_marker_ax(self, ax, kind: str, xunit: str, yunit: str) -> None:
        """Enable click markers on a freshly drawn 2D axes."""
        self._marker_cfg = {"ax": ax, "kind": kind, "xunit": xunit, "yunit": yunit}
        # polar plots use a radial offset (rmin_eff): click y is radius, not dBi
        self._marker_cfg["rmin_eff"] = float(getattr(self, "_plot_rmin_eff", 0.0))

    def _on_click(self, event) -> None:
        if event.button == 3 and self.data is not None and event.inaxes is not None:
            # any antenna plot opens the analysis menu; polar-only controls are
            # greyed out on the 3D / gain-/efficiency-vs-frequency plots
            self._set_analysis_mode(getattr(self, "_polar_active", False))
            # position near the click; do NOT raise/activate — that would
            # steal focus from the pop-out window and hide it behind the main UI
            pos = self.canvas.mapToGlobal(self.canvas.rect().center())
            self._radial_dlg.move(pos - self._radial_dlg.rect().center())
            self._radial_dlg.show()
            return
        cfg = self._marker_cfg
        if (
            cfg is None
            or self.data is None
            or event.button != 1
            or event.inaxes is not cfg["ax"]
            or event.x is None
            or event.y is None
        ):
            return
        ax = cfg["ax"]
        curves = [ln for ln in ax.get_lines() if not (ln.get_label() or "").startswith("_")]
        multi = len(curves) > 1
        best: tuple[float, float, float, str] | None = None
        for line in curves or ax.get_lines():
            xs = np.asarray(line.get_xdata(), dtype=float)
            ys = np.asarray(line.get_ydata(), dtype=float)
            n = min(xs.size, ys.size)
            if n == 0:
                continue
            pts = ax.transData.transform(np.column_stack([xs[:n], ys[:n]]))
            d = np.hypot(pts[:, 0] - event.x, pts[:, 1] - event.y)
            if not np.isfinite(d).any():
                continue
            i = int(np.nanargmin(d))
            if best is None or float(d[i]) < best[0]:
                best = (float(d[i]), float(xs[i]), float(ys[i]), line.get_label() or "")
        if best is None:
            return
        self._add_marker(best[1], best[2], best[3] if multi else "", cfg)

    def _add_marker(self, x: float, y: float, label: str, cfg: dict) -> None:
        if not (math.isfinite(x) and math.isfinite(y)):
            return
        plot = self.cmb_plot.currentText()
        if cfg["kind"] == "polar":
            x = float(np.degrees(x)) % 360.0
            # plotted radius is offset by rmin_eff → convert back to dBi
            y = y + float(cfg.get("rmin_eff", 0.0))
        label = label.replace(" [dBi]", "").replace(" [W]", "").strip()
        if label.startswith("_"):
            label = ""
        for m in self.markers:
            if (
                m["plot"] == plot
                and abs(m["x"] - x) < 1e-6
                and abs(m["y"] - y) < 1e-6
            ):
                return  # identical point already marked
        self.markers.append(
            {
                "plot": plot,
                "kind": cfg["kind"],
                "x": x,
                "y": y,
                "label": label,
                "xunit": cfg["xunit"],
                "yunit": cfg["yunit"],
            }
        )
        self._refresh_markers()
        self._redraw()

    def _draw_markers(self, plot: str) -> None:
        """Draw the crimson dots of every marker belonging to `plot`."""
        if not self._markers_visible or not self.markers or not self.figure.axes:
            return
        ax = self.figure.axes[0]
        if ax.name == "3d":
            return
        for m in self.markers:
            if m["plot"] != plot:
                continue
            x = math.radians(m["x"]) if m["kind"] == "polar" else m["x"]
            y = m["y"]
            if m["kind"] == "polar":
                # stored y is dBi; plot uses shifted radius
                y = y - float(getattr(self, "_plot_rmin_eff", 0.0))
            ax.plot(
                [x],
                [y],
                "o",
                color="crimson",
                ms=7,
                mec="white",
                mew=1.0,
                zorder=7,
                label="_marker",
            )

    def _refresh_markers(self) -> None:
        self.marker_list.clear()
        for m in self.markers:
            label = f"  ({m['label']})" if m.get("label") else ""
            self.marker_list.addItem(
                QListWidgetItem(
                    f"{m['plot']}: {m['x']:.4g}{m['xunit']}  {m['y']:.3g}{m['yunit']}{label}"
                )
            )

    def _on_markers_visible_toggled(self, checked: bool) -> None:
        """Hide/show marker dots without deleting the markers themselves."""
        self._markers_visible = bool(checked)
        if self.cmb_plot.currentText():
            self._redraw()

    def _clear_markers(self) -> None:
        self.markers = []
        self._refresh_markers()
        self._redraw()

    def _on_marker_context_menu(self, pos) -> None:
        """Right-click a marker row to delete it."""
        item = self.marker_list.itemAt(pos)
        if item is None:
            return
        self.marker_list.setCurrentItem(item)
        menu = QMenu(self.marker_list)
        act_del = menu.addAction("Delete marker")
        chosen = menu.exec(self.marker_list.viewport().mapToGlobal(pos))
        if chosen is act_del:
            self._delete_marker_at(self.marker_list.row(item))

    def _delete_marker_at(self, row: int) -> None:
        """Remove marker `row` (index in markers == row in marker_list)."""
        if 0 <= row < len(self.markers):
            del self.markers[row]
            self._refresh_markers()
            self._redraw()

    @staticmethod
    def _plane_cut(
        cut2d: np.ndarray, th: np.ndarray, ph: np.ndarray, phi0: float
    ) -> tuple[np.ndarray, np.ndarray]:
        """Theta cut at azimuth phi0, completed to a full 360° circle.

        A plane through the antenna consists of the phi0 half (theta 0..180,
        drawn clockwise from north) plus the phi0+180 half (theta 180..0,
        drawn continuing to 360). Without the mirror half only the right half
        of the plane would be shown.
        """
        ip = int(np.argmin(np.abs(ph - phi0)))
        target = (phi0 + 180.0) % 360.0
        wrap = (ph - target + 180.0) % 360.0 - 180.0
        ip_back = int(np.argmin(np.abs(wrap)))
        front = np.asarray(cut2d[:, ip], dtype=float)
        back = np.asarray(cut2d[:, ip_back], dtype=float)
        ang = np.concatenate([np.deg2rad(th), np.deg2rad(360.0 - th[::-1])])
        vals = np.concatenate([front, back[::-1]])
        return ang, vals

    @staticmethod
    def _radial_ticks(ax, vmin: float, vmax: float) -> None:
        """Nice radial (dB) tick steps: about five labels for any range."""
        if not np.isfinite(vmin) or not np.isfinite(vmax) or vmax <= vmin:
            return
        steps = (0.1, 0.2, 0.25, 0.5, 1.0, 2.0, 2.5, 5.0, 10.0, 20.0, 25.0, 50.0)
        target = (vmax - vmin) / 5.0
        step = next((s for s in steps if s >= target), steps[-1])
        ax.yaxis.set_major_locator(MultipleLocator(step))

    def _current_polar_cut(self) -> tuple[np.ndarray, np.ndarray, str, str] | None:
        """(ang_rad, cut_dBi, field_key, plot_name) for the selected polar cut."""
        if self.data is None:
            return None
        plot = self.cmb_plot.currentText()
        if plot not in (
            "E-Plane (phi=90)",
            "H-Plane (phi=0)",
            "Azimuth (theta=90)",
        ):
            return None
        field = self._pattern_field()
        got = self._pattern_2d(field)
        if got is None:
            return None
        cut2d, th, ph = got
        if plot in ("E-Plane (phi=90)", "H-Plane (phi=0)"):
            phi0 = 90.0 if plot.startswith("E-") else 0.0
            ang, cut = self._plane_cut(cut2d, th, ph, phi0)
        else:
            it = int(np.argmin(np.abs(th - 90.0)))
            cut = np.asarray(cut2d[it, :], dtype=float)
            ang = np.deg2rad(ph[: cut.size])
        return ang, cut, field, plot

    def _pattern_field_label(self, field: str) -> str:
        return "Gain" if field == "gain_dBi" else "Directivity"

    def _pattern_field(self) -> str:
        """Prefer the field that actually carries a varying pattern.

        Older/partial nf2ff.json files may contain a gain array that is all
        zero or NaN while the directivity is valid; blindly preferring
        gain_dBi made HPBW fail with a flat curve.
        """
        if self.data:
            for field in ("gain_dBi", "D_dBi"):
                arr = self.data.get(field)
                if arr is None:
                    continue
                a = np.asarray(arr, dtype=float)
                if a.size and np.any(np.isfinite(a)):
                    finite = a[np.isfinite(a)]
                    if finite.size and np.nanmax(finite) - np.nanmin(finite) > 1e-6:
                        return field
            if self.data.get("gain_dBi") is not None:
                return "gain_dBi"
        return "D_dBi"

    def _on_hpbw(self, checked: bool = False) -> None:
        if not checked:
            self._hpbw = None
            self._update_details()
            self._redraw()
            self.lbl_info.setText("HPBW off")
            return
        got = self._current_polar_cut()
        if got is None:
            self.btn_hpbw.setChecked(False)
            self.lbl_info.setText(
                "HPBW: select a polar cut (E-Plane / H-Plane / Azimuth) first."
            )
            return
        ang, cut, field, plot = got
        res = half_power_beamwidth(np.degrees(ang), cut, level_db=-3.0)
        if res is not None:
            res = {**res, "plot": plot, "field": field}
        self._hpbw = res
        self._update_details()
        self._redraw()
        if res is not None:
            self.lbl_info.setText(
                f"HPBW {res['width_deg']:.1f}° on {plot} "
                f"[{res['left_deg']:.1f}°..{res['right_deg']:.1f}°]"
            )
        else:
            self.lbl_info.setText(
                f"HPBW: no −3 dB crossing found on {plot} "
                "(omnidirectional or the peak is too close to a null)."
            )

    def _on_vrv(self, checked: bool = False) -> None:
        if not checked:
            self._vrv = None
            self._update_details()
            self._redraw()
            self.lbl_info.setText("VRV off")
            return
        got = self._current_polar_cut()
        if got is None:
            self.btn_vrv.setChecked(False)
            self.lbl_info.setText(
                "VRV: select a polar cut (E-Plane / H-Plane / Azimuth) first."
            )
            return
        ang, cut, field, plot = got
        res = front_to_back_ratio(np.degrees(ang), cut)
        if res is not None:
            res = {**res, "plot": plot, "field": field}
        self._vrv = res
        self._update_details()
        self._redraw()
        if res is not None:
            self.lbl_info.setText(
                f"VRV {res['vrv_db']:.2f} dB (×{res['ratio']:.3g}) on {plot}"
            )

    def _plot_polar_cut(self, plot: str) -> None:
        field = self._pattern_field()
        got = self._pattern_2d(field)
        if got is None:
            self.figure.text(0.5, 0.5, f"{field} not available", ha="center", va="center")
            return
        cut2d, th, ph = got
        ax = self.figure.add_subplot(111, projection="polar")

        if plot in ("E-Plane (phi=90)", "H-Plane (phi=0)"):
            phi0 = 90.0 if plot.startswith("E-") else 0.0
            ang, cut = self._plane_cut(cut2d, th, ph, phi0)
        elif plot.startswith("Azimuth"):
            it = int(np.argmin(np.abs(th - 90.0)))
            cut = np.asarray(cut2d[it, :], dtype=float)
            ang = np.deg2rad(ph[: cut.size])
        else:  # fallback: elevation cut at phi=0
            ip = int(np.argmin(np.abs(ph - 0.0)))
            cut = np.asarray(cut2d[:, ip], dtype=float)
            ang = np.deg2rad(th[: cut.size])

        rmin_data = float(np.nanmin(cut))
        rmax_data = float(np.nanmax(cut))
        # radial window: user overrides or auto (floor 0, nice ceiling)
        rmin_user = float(self.spn_rmin.value())
        rmax_user = float(self.spn_rmax.value())
        rmin_eff = rmin_user  # 0 = auto floor at 0 dB
        # polar r ≥ 0 only: shift data so rmin_eff → 0
        cut_plot = np.maximum(cut, rmin_eff) - rmin_eff
        self._plot_rmin_eff = rmin_eff
        self._register_marker_ax(ax, "polar", "°", "dBi")
        ax.plot(ang, cut_plot)
        if rmax_user > 0.0:
            # user rmax is absolute dBi → plot-space height
            rmax_eff = max(rmax_user - rmin_eff, 1e-6)
        else:
            peak_shift = max(rmax_data - rmin_eff, 0.0)
            rmax_eff = None  # auto below
            for nice in (1.0, 2.0, 2.5, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0, 40.0, 50.0, 60.0, 80.0, 100.0):
                if peak_shift <= nice + 1e-9:
                    rmax_eff = nice
                    break
            else:
                rmax_eff = math.ceil(peak_shift)
        ax.set_rlim(0.0, max(rmax_eff, 1e-6))
        # ring labels show actual dBi (undo the shift)
        if rmin_eff != 0.0:
            def _dbi_label(r: float, _pos: int = 0) -> str:
                return f"{r + rmin_eff:g}"

            ax.yaxis.set_major_formatter(FuncFormatter(_dbi_label))
        field_name = "Gain" if field == "gain_dBi" else "Directivity"
        title = f"{plot}  {field_name} [dBi]"
        notes: list[str] = []
        # HPBW overlay: only for the cut it was computed on
        if self._hpbw is not None and self._hpbw.get("plot") == plot:
            h = self._hpbw
            notes.append(f"HPBW {h['width_deg']:.1f}°")
            thr = h["threshold_dbi"] - rmin_eff
            a_l = math.radians(h["left_deg"] % 360.0)
            a_r = math.radians(h["right_deg"] % 360.0)
            if a_r < a_l:
                a_r += 2.0 * math.pi
            r_arc = rmax_eff  # HPBW arc on the outer ring
            arc = np.linspace(a_l, a_r, 96)
            ax.plot(
                arc,
                np.full_like(arc, r_arc),
                color="crimson",
                lw=3.5,
                label="_hpbw_arc",
                zorder=6,
            )
            for a in (a_l, a_r):
                aa = a % (2.0 * math.pi)
                ax.plot(
                    [aa, aa],
                    [0.0, r_arc],
                    "--",
                    color="crimson",
                    lw=0.8,
                    label="_hpbw_edge",
                    zorder=6,
                )
            circ = np.linspace(0.0, 2.0 * math.pi, 181)
            ax.plot(
                circ,
                np.full_like(circ, thr),
                "--",
                color="0.5",
                lw=0.9,
                label="_hpbw_thr",
                zorder=5,
            )
            a_mid = 0.5 * (a_l + a_r)
            ax.text(
                a_mid,
                rmax_eff + float(self.spn_lblpos.value()) * rmax_eff,
                f"{h['width_deg']:.1f}°",
                color="crimson",
                fontsize=10,
                fontweight="bold",
                ha="center",
                va="bottom",
                zorder=7,
                clip_on=False,
            )
        # VRV overlay: only for the cut it was computed on
        if self._vrv is not None and self._vrv.get("plot") == plot:
            v = self._vrv
            notes.append(f"VRV {v['vrv_db']:.1f} dB")
            a = math.radians(v["back_deg"] % 360.0)
            ax.plot(
                [a],
                [max(v["back_dbi"] - rmin_eff, 0.0)],
                "D",
                color="tab:orange",
                ms=7,
                mec="white",
                mew=0.8,
                label="_vrv_back",
                zorder=7,
            )
            a_pk = math.radians(v["peak_deg"] % 360.0)
            ax.plot(
                [a_pk, a],
                [
                    max(v["peak_dbi"] - rmin_eff, 0.0),
                    max(v["back_dbi"] - rmin_eff, 0.0),
                ],
                color="tab:orange",
                lw=1.0,
                ls="--",
                alpha=0.7,
                label="_vrv_line",
                zorder=6,
            )
            ax.text(
                a,
                rmax_eff + float(self.spn_lblpos.value()) * rmax_eff,
                f"F/B {v['vrv_db']:.1f} dB",
                color="tab:orange",
                fontsize=9,
                ha="center",
                va="bottom",
                zorder=7,
                clip_on=False,
            )
        if notes:
            title += "   [" + ", ".join(notes) + "]"
        ax.set_title(title, fontsize=10)
        ax.set_theta_zero_location("N")
        ax.set_theta_direction(-1)
        # radial ticks: user step (spn_rstep > 0) or auto
        step_user = float(self.spn_rstep.value())
        if step_user > 0.0:
            ax.yaxis.set_major_locator(MultipleLocator(step_user))
        else:
            self._radial_ticks(ax, 0.0, ax.get_rmax())

    def _plot_gain_vs_freq(self) -> None:
        d = self.data
        freqs = np.asarray(d.get("frequencies", []), dtype=float).reshape(-1)
        dmax = d.get("Dmax_dBi")
        gain = d.get("gain_dBi")
        prad = d.get("Prad")
        eff = d.get("efficiency")

        ax = self.figure.add_subplot(111)
        fdisp = freqs / 1e9 if freqs.size and np.nanmax(freqs) > 1e6 else freqs
        xlabel = "Frequency [GHz]" if (freqs.size and np.nanmax(freqs) > 1e6) else "Frequency"

        if dmax is not None and np.asarray(dmax).size:
            dm = np.asarray(dmax, dtype=float).reshape(-1)
            ax.plot(fdisp[: dm.size], dm, "o-", label="Dmax [dBi]")
        if gain is not None and np.asarray(gain).size:
            g = np.asarray(gain, dtype=float)
            if g.ndim == 3:
                rows = g.reshape(g.shape[0], -1)
                finite_rows = np.any(np.isfinite(rows), axis=1)
                gm = np.full(rows.shape[0], np.nan, dtype=float)
                if np.any(finite_rows):
                    gm[finite_rows] = np.nanmax(rows[finite_rows], axis=1)
            else:
                gm = g.reshape(-1)
            if np.any(np.isfinite(gm)):
                ax.plot(fdisp[: gm.size], gm, "s-", label="Gain max [dBi]")
        ax.set_xlabel(xlabel)
        ax.set_ylabel("dBi")
        ax.set_title("Gain / Directivity vs frequency")
        ax.grid(True, alpha=0.3)

        # Secondary axes + a single combined legend built AFTER every curve, so
        # the efficiency / Prad entries are not dropped (the legend used to be
        # created before the twin axis was filled).
        handles, labels = list(ax.get_legend_handles_labels())

        eff_arr = (
            np.asarray(eff, dtype=float).reshape(-1)
            if eff is not None and np.asarray(eff).size
            else None
        )
        has_eff = eff_arr is not None and bool(np.any(np.isfinite(eff_arr)))
        prad_arr = (
            np.asarray(prad, dtype=float).reshape(-1)
            if prad is not None and np.asarray(prad).size
            else None
        )

        right = None
        if has_eff:
            # efficiency is unitless (0..1) -> dedicated right axis
            right = ax.twinx()
            right.plot(
                fdisp[: eff_arr.size],
                eff_arr,
                "--",
                color="tab:green",
                alpha=0.8,
                label="eta",
            )
            right.set_ylabel("eta = Prad / Pin")
            right.set_ylim(0.0, 1.05)
            h, lbl = right.get_legend_handles_labels()
            handles += h
            labels += lbl

        if prad_arr is not None and bool(np.any(np.isfinite(prad_arr))):
            # Prad is in W*s^2 (pulse spectrum); on the 0..1 efficiency axis it
            # would be flattened onto ~0, so give it its own right axis.
            pax = ax.twinx()
            if right is not None:
                pax.spines["right"].set_position(("outward", 40))
            pax.plot(
                fdisp[: prad_arr.size],
                prad_arr,
                "^--",
                color="tab:brown",
                alpha=0.8,
                label="Prad [W*s^2]",
            )
            pax.set_ylabel("Prad [W*s^2]")
            h, lbl = pax.get_legend_handles_labels()
            handles += h
            labels += lbl

        if handles:
            ax.legend(handles, labels, loc="best", fontsize=8)
        self._register_marker_ax(ax, "xy", "GHz" if "GHz" in xlabel else "", "dBi")

    def _plot_eff_vs_freq(self) -> None:
        """Radiated efficiency eta = P_rad/P_acc vs frequency (in %).

        Uses the exported ``efficiency`` array; falls back to the gain /
        directivity ratio (eta = G/D, same angle, so max values work).
        """
        d = self.data
        freqs = np.asarray(d.get("frequencies", []), dtype=float).reshape(-1)
        eff = d.get("efficiency")
        eff = np.asarray(eff, dtype=float).reshape(-1) if eff is not None else None
        source = "P_rad / P_acc"
        if eff is None or not eff.size or not np.any(np.isfinite(eff)):
            g = d.get("gain_dBi")
            dm = d.get("Dmax_dBi")
            if g is not None and dm is not None:
                g = np.asarray(g, dtype=float)
                if g.ndim == 3:
                    rows = g.reshape(g.shape[0], -1)
                    finite_rows = np.any(np.isfinite(rows), axis=1)
                    gm = np.full(rows.shape[0], np.nan, dtype=float)
                    if np.any(finite_rows):
                        gm[finite_rows] = np.nanmax(rows[finite_rows], axis=1)
                else:
                    gm = g.reshape(-1)
                dm = np.asarray(dm, dtype=float).reshape(-1)
                n = min(gm.size, dm.size, freqs.size)
                if n:
                    eff = np.power(10.0, (gm[:n] - dm[:n]) / 10.0)
                    freqs = freqs[:n]
                    source = "gain / directivity"
        ax = self.figure.add_subplot(111)
        if eff is None or not eff.size or not np.any(np.isfinite(eff)):
            self.figure.text(
                0.5, 0.5, "efficiency not available", ha="center", va="center"
            )
            return
        n = min(eff.size, freqs.size)
        eff = eff[:n]
        fdisp = freqs / 1e9 if freqs.size and np.nanmax(freqs) > 1e6 else freqs
        xlabel = "Frequency [GHz]" if (freqs.size and np.nanmax(freqs) > 1e6) else "Frequency"
        finite = eff[np.isfinite(eff)]
        # efficiency is exported as a fraction (0..1); tolerate percent input
        scale = 100.0 if finite.size and float(np.nanmax(finite)) <= 1.5 else 1.0
        y = eff * scale
        ax.plot(fdisp[: y.size], y, "o-", color="tab:green", label=f"eta ({source})")
        ax.set_xlabel(xlabel)
        ax.set_ylabel("Radiated efficiency [%]")
        ax.set_title("Radiated efficiency vs frequency", fontsize=10)
        ax.grid(True, alpha=0.3)
        ax.legend(loc="best", fontsize=8)
        yf = y[np.isfinite(y)]
        if yf.size and float(np.nanmax(yf)) <= 105.0:
            ax.set_ylim(0.0, 105.0)
        self._register_marker_ax(ax, "xy", "GHz" if "GHz" in xlabel else "", "%")

    def _plot_ar_cut(self) -> None:
        """Axial ratio vs theta at one azimuth (post-processing, no re-run).

        The AR comes from the Stokes parameters of the stored complex
        E_theta/E_phi (:mod:`app.postproc.polarization`), so the result needs a
        complex NF2FF payload. 'Linear' directions (AR > 40 dB) are clipped for
        the plot. This is the same quantity the Polarization… table reports at
        the pattern peak, resolved over theta.
        """
        from app.postproc import polarization

        ax = self.figure.add_subplot(111)
        payload = (self.data or {}).get("raw") or {}
        e_theta, e_phi, theta, phi, _d = polarization.fields(
            payload, self._freq_index()
        )
        if e_theta is None or e_phi is None:
            ax.text(
                0.5,
                0.5,
                "This NF2FF result carries no complex E_theta/E_phi.\n"
                "Re-run the NF2FF post-processing to get the axial ratio.",
                transform=ax.transAxes,
                ha="center",
                va="center",
                fontsize=9,
            )
            ax.set_axis_off()
            return

        _ar, ar_db, _tilt, sense = polarization.axial_ratio(e_theta, e_phi)
        th = np.asarray(theta, dtype=float).reshape(-1)
        ph = np.asarray(phi, dtype=float).reshape(-1)
        ar_map = np.asarray(ar_db, dtype=float)
        if th.size == 0 or ph.size == 0 or ar_map.ndim != 2:
            ax.text(
                0.5,
                0.5,
                "No theta/phi grid in this result",
                transform=ax.transAxes,
                ha="center",
                va="center",
                fontsize=9,
            )
            ax.set_axis_off()
            return

        # nearest stored azimuth (wrap-safe), so any phi choice works
        want = self._ar_phi_deg()
        diff = np.abs((ph - want + 180.0) % 360.0 - 180.0)
        j = int(np.argmin(diff))
        phi_sel = float(ph[j])

        clip = 30.0
        ar_col = ar_map[:, j]
        finite = np.isfinite(ar_col)
        ar_plot = np.where(finite, np.minimum(ar_col, clip), clip)

        ax.axhspan(0.0, 3.0, color="tab:green", alpha=0.10, lw=0)
        ax.plot(
            th,
            ar_plot,
            "o-",
            ms=3.5,
            lw=1.4,
            color="tab:blue",
            label=f"AR at φ = {phi_sel:.0f}°",
        )
        ax.axhline(3.0, color="tab:green", ls="--", lw=1.1, label="3 dB limit")

        # widest theta that still meets 3 dB, counted outward from boresight
        # (stop at the first failure: a later low-AR lobe is not the main beam)
        lim = None
        for i in range(th.size):
            if finite[i] and ar_col[i] <= 3.0:
                lim = float(th[i])
            else:
                break
        if lim is not None:
            ax.axvline(lim, color="tab:green", lw=0.9, ls=":")
            # label on the side with more room, so it does not sit on the curve
            left = lim >= 45.0
            ax.annotate(
                f"AR ≤ 3 dB to θ = {lim:.0f}°",
                xy=(lim, 3.0),
                xytext=(lim - 3.0 if left else lim + 3.0, 10.0),
                ha="right" if left else "left",
                fontsize=8,
                color="tab:green",
            )

        sense_sel = str(np.asarray(sense, dtype=object)[0, j])
        freq_txt = self.cmb_freq.currentText()
        title = f"Axial ratio vs θ at φ = {phi_sel:.0f}°"
        if freq_txt:
            title += f"  ·  {freq_txt}"
        if sense_sel and sense_sel != "linear":
            title += f"  ·  {sense_sel}"
        ax.set_title(title, fontsize=10)
        ax.set_xlabel("θ [°]")
        ax.set_ylabel("AR [dB]")
        ax.set_xlim(float(th.min()), float(th.max()))
        ax.set_ylim(0.0, clip)
        ax.grid(True, alpha=0.3)
        ax.legend(loc="upper left", fontsize=8)
        if np.any(ar_col > clip) or np.any(~finite):
            ax.text(
                0.99,
                0.02,
                f"values above {clip:.0f} dB clipped",
                transform=ax.transAxes,
                ha="right",
                va="bottom",
                fontsize=7,
                color="0.4",
            )
        self._register_marker_ax(ax, "xy", "°", "dB")

    def _ar_phi_deg(self) -> float:
        """Azimuth selected in the AR cut combo, in degrees."""
        txt = str(self.cmb_ar_phi.currentText()).strip().rstrip("°")
        try:
            return float(txt)
        except ValueError:
            return 0.0

    def _plot_3d(self) -> None:
        field = self._selected_3d_field()
        got = self._pattern_2d(field)
        if got is None:
            self.figure.text(0.5, 0.5, f"{field} not available", ha="center", va="center")
            return
        if not np.any(np.isfinite(np.asarray(got[0], dtype=float))):
            self.figure.text(
                0.5,
                0.5,
                f"{'Gain' if field == 'gain_dBi' else 'Directivity'} has no "
                "finite values at this frequency.\n"
                "If gain is masked by efficiency > 1.05, directivity is still "
                "available.",
                ha="center",
                va="center",
            )
            return

        preset = self.QUALITY_PRESETS[self._quality]
        cut2d, th, ph = self._resample_pattern(*got, preset["grid"])
        th_r = np.deg2rad(th)
        ph_r = np.deg2rad(ph)
        TH, PH = np.meshgrid(th_r, ph_r, indexing="ij")

        # Absolute dBi window (sliders): color scale; in dB mode also radius.
        data_min = float(np.nanmin(cut2d))
        data_max = float(np.nanmax(cut2d))
        dmin, dmax = self._dbi_window()
        if dmax <= dmin:
            dmin, dmax = data_min, data_max
            if dmax - dmin < 0.1:
                dmin, dmax = dmin - 0.5, dmax + 0.5
        cut2d = np.nan_to_num(cut2d, nan=dmin, posinf=dmax, neginf=dmin)
        span = dmax - dmin
        mode = str(self.cmb_radius.currentData() or "db")
        if mode == "linear":
            # normalized gain (power) — physically true lobe silhouette
            R = np.clip(10.0 ** ((cut2d - data_max) / 10.0), 0.0, 1.0)
        elif mode == "power":
            # normalized field amplitude (sqrt of the power pattern)
            R = np.clip(10.0 ** ((cut2d - data_max) / 20.0), 0.0, 1.0)
        else:
            R = np.clip((cut2d - dmin) / span, 0.0, 1.0)
        X = R * np.sin(TH) * np.cos(PH)
        Y = R * np.sin(TH) * np.sin(PH)
        Z = R * np.cos(TH)

        field_name = "Dmax" if field == "D_dBi" else "Gain"
        # explicit axes rect: no global subplot margins (2D plots keep theirs)
        ax = self.figure.add_axes([0.012, 0.03, 0.85, 0.92], projection="3d")
        # explicit artist order: graticule behind the surface, marker/label in
        # front (matplotlib's computed 3D z-order otherwise lets the sphere
        # grid shine through the pattern)
        ax.computed_zorder = False
        import matplotlib.cm as cm
        from matplotlib import colormaps
        from matplotlib.colors import LightSource, Normalize

        norm = Normalize(vmin=dmin, vmax=dmax, clip=True)
        try:
            cmap = colormaps[self.cmb_cmap.currentText()]
        except KeyError:
            cmap = colormaps["viridis"]

        # Pre-shade the RGB colors once: rotation then only re-projects the
        # polygons instead of re-lighting them on every frame.
        rgba = cmap(norm(cut2d))
        try:
            lightsource = LightSource(azdeg=225.0, altdeg=35.0)
            shaded = lightsource.shade_rgb(
                rgba[..., :3], Z, vert_exag=1.0, blend_mode="soft"
            )
            rgb = np.clip(0.78 * shaded + 0.22 * rgba[..., :3], 0.0, 1.0)
        except Exception:  # noqa: BLE001 — keep the flat colors as fallback
            rgb = rgba[..., :3]
        rgba = np.concatenate([rgb, np.ones(rgb.shape[:2] + (1,))], axis=-1)
        surf = ax.plot_surface(
            X,
            Y,
            Z,
            facecolors=rgba,
            rstride=1,
            cstride=1,
            linewidth=0,
            antialiased=bool(preset["antialias"]),
            shade=False,
        )
        surf.set_zorder(3)
        if self._show_graticule:
            step = (
                self._grid_step if self._grid_step > 0 else float(preset["graticule"])
            )
            self._add_reference_grid(ax, step)
        if self._show_wireframe:
            step = max(1, int(preset["grid"]) // 10)
            ax.plot_wireframe(
                X,
                Y,
                Z,
                rstride=step,
                cstride=step,
                color="0.15",
                linewidth=0.3,
                alpha=0.3,
                zorder=4,
            )

        # peak marker (plus a small label on the balanced/high presets)
        try:
            pk = np.unravel_index(int(np.nanargmax(cut2d)), cut2d.shape)
            ax.scatter(
                [X[pk]],
                [Y[pk]],
                [Z[pk]],
                color="crimson",
                edgecolors="white",
                linewidths=0.8,
                s=28,
                depthshade=False,
                zorder=5,
            )
            if preset["annotate"]:
                ax.text(
                    X[pk] * 1.06,
                    Y[pk] * 1.06,
                    Z[pk] * 1.06,
                    f"{float(cut2d[pk]):.1f} dBi",
                    fontsize=7,
                    color="#20242a",
                    zorder=6,
                    bbox={
                        "boxstyle": "round,pad=0.18",
                        "facecolor": "white",
                        "edgecolor": "none",
                        "alpha": 0.78,
                    },
                )
        except (ValueError, TypeError):
            pass

        ax.set_xlim(-1.04, 1.04)
        ax.set_ylim(-1.04, 1.04)
        ax.set_zlim(-1.04, 1.04)
        # The old 1.18 left a lot of empty cube around the lobe.  With the
        # default panes removed, a slightly tighter camera is safe and makes
        # the pattern the visual focus.
        ax.set_box_aspect((1, 1, 1), zoom=1.30)
        ax.set_proj_type("ortho")
        ax.view_init(elev=self._view3d[0], azim=self._view3d[1])
        # Matplotlib's 3D panes/grid are rectangular and visually overwhelm a
        # spherical antenna pattern.  Hide them and use the sphere graticule
        # plus the compact orientation triad instead.
        ax.set_axis_off()
        ax.patch.set_alpha(0.0)
        self._add_orientation_triad(ax)

        freq_txt = str(self.cmb_freq.currentText()).strip()
        title = f"{field_name} · {freq_txt} · max {data_max:.1f} dBi"
        title += self._field_fallback_note(field)
        if mode != "db":
            title += f" · r={self.cmb_radius.currentText()}"
        ax.set_title(title, fontsize=9.5, pad=4, color="#20242a")

        extend = "neither"
        if data_min < dmin and data_max > dmax:
            extend = "both"
        elif data_min < dmin:
            extend = "min"
        elif data_max > dmax:
            extend = "max"
        mappable = cm.ScalarMappable(norm=norm, cmap=cmap)
        mappable.set_array(cut2d)
        cax = self.figure.add_axes([0.877, 0.22, 0.024, 0.58])
        cb = self.figure.colorbar(mappable, cax=cax, extend=extend)
        cb.set_label(f"{field_name} [dBi]", fontsize=8, labelpad=2, color="#30343a")
        cb.ax.tick_params(labelsize=7, length=2, pad=2, colors="#30343a")
        cb.outline.set_linewidth(0.4)
        cb.outline.set_edgecolor("#b8bcc2")

    # ----- VTK 3D pattern ------------------------------------------------
    def _ensure_vtk(self) -> bool:
        """Create the VTK render window once; False on headless/offscreen."""
        if self._vtk_available:
            return True
        if self._vtk_failed:
            return False
        # VTK crashes when it cannot get a pixel format (offscreen CI).
        if os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
            self._vtk_failed = True
            return False
        try:
            from PySide6.QtGui import QOpenGLContext

            probe = QOpenGLContext()
            if not probe.create():
                self._vtk_failed = True
                return False
        except Exception:  # noqa: BLE001 - old Qt / platform without GL
            pass
        if self.vtk_host is None:
            return False
        try:
            from app.ui.vtk_viewer import _vtk

            vtk = _vtk()
            self._vtk = vtk
            from vtkmodules.qt.QVTKRenderWindowInteractor import (
                QVTKRenderWindowInteractor,
            )

            self.vtk_iren = QVTKRenderWindowInteractor(self.vtk_host)
            self.vtk_iren.installEventFilter(self)
            self.vtk_iren.setToolTip(
                "Left drag: rotate · Middle drag: pan · "
                "Wheel or +/-: zoom · Right-click: analysis"
            )
            self.vtk_host.layout().addWidget(self.vtk_iren, 1)
            self.vtk_renderer = vtk.vtkRenderer()
            self.vtk_renderer.SetBackground(
                *rgb01(
                    self._colors.get("background_top"),
                    DEFAULT_ANTENNA_VTK_COLORS["background_top"],
                )
            )
            self.vtk_renderer.SetBackground2(
                *rgb01(
                    self._colors.get("background_bottom"),
                    DEFAULT_ANTENNA_VTK_COLORS["background_bottom"],
                )
            )
            self.vtk_renderer.GradientBackgroundOn()
            try:
                self.vtk_renderer.SetUseFXAA(True)
            except Exception:  # noqa: BLE001 - older VTK
                pass
            self.vtk_renderer.AutomaticLightCreationOff()
            self.vtk_renderer.SetLightFollowCamera(True)
            for pos, intensity, color in (
                ((2.0, 1.5, 2.5), 1.0, (1.0, 1.0, 1.0)),
                ((-2.5, -1.0, 1.0), 0.45, (0.82, 0.88, 1.0)),
                ((0.0, -2.5, -1.5), 0.35, (1.0, 0.92, 0.82)),
            ):
                light = vtk.vtkLight()
                light.SetPosition(*pos)
                light.SetFocalPoint(0.0, 0.0, 0.0)
                light.SetIntensity(intensity)
                light.SetColor(*color)
                self.vtk_renderer.AddLight(light)
            window = self.vtk_iren.GetRenderWindow()
            window.SetMultiSamples(0)
            window.AddRenderer(self.vtk_renderer)
            # Drag-to-rotate: VTK's default style switch starts in joystick
            # mode (holding the button keeps the pattern spinning).  Wheel,
            # +/- and the right button are handled in eventFilter.
            self.vtk_iren.SetInteractorStyle(
                vtk.vtkInteractorStyleTrackballCamera()
            )
            self.vtk_iren.Initialize()
            self.vtk_iren.AddObserver(
                "EndInteractionEvent", self._on_vtk_interaction
            )
            self._vtk_available = True
            QTimer.singleShot(0, self._vtk_fit_window)
            QTimer.singleShot(0, self._focus_vtk)
            return True
        except Exception as exc:  # noqa: BLE001 - no OpenGL/driver
            self._vtk_failed = True
            print(f"VTK antenna 3D view unavailable: {exc}")
            return False

    def _on_vtk_interaction(self, *_args) -> None:
        self._capture_3d_view()
        self._notify_view_changed()

    def _notify_view_changed(self) -> None:
        callback = getattr(self, "on_view_changed", None)
        if callable(callback):
            try:
                callback()
            except Exception:  # noqa: BLE001 - never break navigation
                pass

    def _focus_vtk(self) -> None:
        if self._vtk_available and self.vtk_iren is not None:
            try:
                self.vtk_iren.setFocus(Qt.FocusReason.OtherFocusReason)
            except Exception:  # noqa: BLE001
                pass

    def _vtk_show_context_menu(self, pos) -> None:
        """Open the antenna analysis dialog from inside the VTK 3D view."""
        if self.data is None or self.vtk_iren is None:
            return
        self._vtk_context_shown = True
        QTimer.singleShot(
            350, lambda: setattr(self, "_vtk_context_shown", False)
        )
        self._set_analysis_mode(bool(getattr(self, "_polar_active", False)))
        try:
            global_pos = self.vtk_iren.mapToGlobal(pos)
        except Exception:  # noqa: BLE001
            global_pos = self.vtk_iren.mapToGlobal(self.vtk_iren.rect().center())
        self._radial_dlg.move(global_pos - self._radial_dlg.rect().center())
        self._radial_dlg.show()

    def _vtk_zoom(self, factor: float) -> None:
        """Zoom the parallel-projection camera, keeping the scale for redraws."""
        if not self._vtk_available or self.vtk_renderer is None:
            return
        try:
            camera = self.vtk_renderer.GetActiveCamera()
            scale = float(camera.GetParallelScale()) * float(factor)
            scale = max(0.15, min(8.0, scale))
            self._vtk_parallel_scale = scale
            camera.SetParallelScale(scale)
            self.vtk_renderer.ResetCameraClippingRange()
            self._vtk_render()
            self._notify_view_changed()
        except Exception:  # noqa: BLE001
            pass

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - Qt API
        """3D navigation: wheel/+/- zoom, right-click analysis menu.

        VTK's trackball style uses the right button for dolly and swallows
        the context menu, so the right button is handled here instead.
        """
        if obj is getattr(self, "vtk_iren", None):
            etype = event.type()
            if etype in (
                QEvent.Type.MouseButtonPress,
                QEvent.Type.MouseButtonRelease,
            ):
                if event.button() == Qt.MouseButton.RightButton:
                    try:
                        pos = event.position().toPoint()
                    except AttributeError:  # older Qt
                        pos = event.pos()
                    if etype == QEvent.Type.MouseButtonPress:
                        self._vtk_right_press = pos
                        self._vtk_right_moved = False
                        self.vtk_iren.setFocus(Qt.FocusReason.MouseFocusReason)
                        return True
                    start = self._vtk_right_press
                    moved = self._vtk_right_moved
                    if start is not None:
                        moved = moved or (pos - start).manhattanLength() > 5
                    self._vtk_right_press = None
                    if not moved and not self._vtk_context_shown:
                        self._vtk_show_context_menu(pos)
                    return True
                if etype == QEvent.Type.MouseButtonPress:
                    self.vtk_iren.setFocus(Qt.FocusReason.MouseFocusReason)
                return False
            if etype == QEvent.Type.MouseMove and self._vtk_right_press is not None:
                try:
                    pos = event.position().toPoint()
                except AttributeError:  # older Qt
                    pos = event.pos()
                if (pos - self._vtk_right_press).manhattanLength() > 5:
                    self._vtk_right_moved = True
                return True
            if etype == QEvent.Type.Wheel:
                delta = event.angleDelta().y()
                if delta == 0:
                    delta = event.pixelDelta().y()
                if delta:
                    self._vtk_zoom(0.9 ** (delta / 120.0))
                return True
            if etype == QEvent.Type.KeyPress:
                key = event.key()
                text = event.text()
                if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal) or text == "+":
                    self._vtk_zoom(0.9)
                    return True
                if key in (Qt.Key.Key_Minus, Qt.Key.Key_Underscore) or text == "-":
                    self._vtk_zoom(1.0 / 0.9)
                    return True
            if etype == QEvent.Type.ContextMenu:
                if not self._vtk_context_shown:
                    self._vtk_show_context_menu(event.pos())
                return True
        return super().eventFilter(obj, event)

    def _vtk_render(self) -> None:
        if not self._vtk_available or self.vtk_iren is None:
            return
        try:
            self.vtk_iren.GetRenderWindow().Render()
        except Exception:  # noqa: BLE001
            pass

    def _destroy_vtk(self) -> None:
        """Tear the VTK window down before the plot panel is reparented."""
        try:
            if self.vtk_orientation is not None:
                self.vtk_orientation.SetEnabled(0)
        except Exception:  # noqa: BLE001
            pass
        self.vtk_orientation = None
        old = self.vtk_iren
        self.vtk_iren = None
        self.vtk_renderer = None
        self.vtk_scalar_bar = None
        self.vtk_graticule_actor = None
        self.vtk_wire_actor = None
        self.vtk_pattern_actor = None
        self.vtk_peak_actor = None
        self._vtk_label_actor = None
        self._vtk_available = False
        self._vtk_failed = False
        if old is not None:
            # Never setParent(None) here: that turns the QVTK child into a
            # visible top-level window, which then stays on screen over the
            # 2D plot even after deleteLater().  Keep the parent and hide the
            # widget before finalizing/destroying the native render window.
            try:
                old.hide()
                old.setEnabled(False)
            except Exception:  # noqa: BLE001
                pass
            try:
                window = old.GetRenderWindow()
                if window is not None:
                    window.Finalize()
            except Exception:  # noqa: BLE001
                pass
            try:
                layout = self.vtk_host.layout() if self.vtk_host is not None else None
                if layout is not None:
                    layout.removeWidget(old)
            except Exception:  # noqa: BLE001
                pass
            try:
                old.deleteLater()
            except Exception:  # noqa: BLE001
                pass

    def _vtk_fit_window(self) -> None:
        """Let Qt size the QVTK widget in logical pixels.

        ``QVTKRenderWindowInteractor.resizeEvent`` applies the device pixel
        ratio before resizing the native render window.  Calling
        ``vtkRenderWindow.SetSize`` here with the Qt widget's *logical*
        width/height would shrink the native window by the DPI scale (for
        example 1099 -> 879 at 125 %), leaving a strip of the previous 2D
        plot visible.  Only nudge the widget geometry and let QVTK do the
        DPI conversion itself.
        """
        if not self._vtk_available or self.vtk_iren is None:
            return
        try:
            host = self.vtk_host
            if host is None or not host.isVisible():
                return
            layout = host.layout()
            if layout is not None:
                layout.activate()
            if self.vtk_iren.size() != host.size():
                self.vtk_iren.resize(host.size())
            self.vtk_iren.update()
        except Exception:  # noqa: BLE001
            pass

    def _vtk_pattern_arrays(self, arr2d, th, ph):
        """Interpolate a theta/phi pattern onto a fine VTK sphere.

        Returns ``(unit_points, values_dB, theta_deg, phi_deg, sphere_poly)``
        or ``None``.  This part is render-window independent so it can be
        tested headless.
        """
        vtk = self._vtk
        if vtk is None:
            try:
                from app.ui.vtk_viewer import _vtk

                vtk = _vtk()
                self._vtk = vtk
            except Exception:  # noqa: BLE001
                return None
        arr = np.asarray(arr2d, dtype=float)
        th = np.asarray(th, dtype=float).reshape(-1)
        ph = np.asarray(ph, dtype=float).reshape(-1)
        if arr.ndim != 2 or arr.shape[0] != th.size or arr.shape[1] != ph.size:
            return None
        thu, it = np.unique(th, return_index=True)
        phu, ip = np.unique(ph, return_index=True)
        arr = arr[np.ix_(it, ip)]
        if arr.size == 0 or thu.size < 2 or phu.size < 2:
            return None
        fill = float(np.nanmin(arr)) if np.any(np.isfinite(arr)) else 0.0
        arr = np.nan_to_num(arr, nan=fill, posinf=fill, neginf=fill)
        # Close the phi seam when the file ends below 360 deg.
        if phu.size > 1 and phu[-1] < 359.999:
            phu = np.append(phu, phu[0] + 360.0)
            arr = np.concatenate([arr, arr[:, :1]], axis=1)
        try:
            from scipy.interpolate import RegularGridInterpolator

            method = "cubic" if (thu.size >= 4 and phu.size >= 4) else "linear"
            interp = RegularGridInterpolator(
                (thu, phu),
                arr,
                method=method,
                bounds_error=False,
                fill_value=None,
            )
        except Exception:  # noqa: BLE001
            return None

        preset = self.QUALITY_PRESETS[self._quality]
        n_theta = max(16, int(preset["vtk_theta"]))
        n_phi = max(24, int(preset["vtk_phi"]))
        sphere = vtk.vtkSphereSource()
        sphere.SetRadius(1.0)
        # VTK: ThetaResolution = around the axis, PhiResolution = pole to pole
        sphere.SetThetaResolution(n_phi)
        sphere.SetPhiResolution(n_theta)
        sphere.Update()
        poly = sphere.GetOutput()
        from vtkmodules.util.numpy_support import vtk_to_numpy

        coords = vtk_to_numpy(poly.GetPoints().GetData()).astype(float).copy()
        norm = np.linalg.norm(coords, axis=1)
        norm[norm == 0.0] = 1.0
        theta = np.degrees(np.arccos(np.clip(coords[:, 2] / norm, -1.0, 1.0)))
        phi = np.degrees(np.arctan2(coords[:, 1], coords[:, 0])) % 360.0
        pts = np.column_stack([theta, phi])
        try:
            vals = np.asarray(interp(pts), dtype=float)
        except Exception:  # noqa: BLE001 - cubic failure on odd data
            interp = RegularGridInterpolator(
                (thu, phu),
                arr,
                method="linear",
                bounds_error=False,
                fill_value=None,
            )
            vals = np.asarray(interp(pts), dtype=float)
        finite = np.isfinite(vals)
        if not finite.any():
            return None
        lo = float(np.nanmin(arr))
        hi = float(np.nanmax(arr))
        vals = np.clip(np.nan_to_num(vals, nan=lo, posinf=hi, neginf=lo), lo, hi)
        # Keep the pole rings constant; cubic interpolation can ring there.
        for mask in (theta < 0.5, theta > 179.5):
            if np.any(mask):
                vals[mask] = float(np.mean(vals[mask]))
        return coords, vals, theta, phi, poly

    def _vtk_lut(self, dmin: float, dmax: float):
        vtk = self._vtk
        if vtk is None:
            return None
        from matplotlib import colormaps

        try:
            cmap = colormaps[self.cmb_cmap.currentText()]
        except KeyError:
            cmap = colormaps["viridis"]
        lut = vtk.vtkLookupTable()
        lut.SetNumberOfTableValues(256)
        lut.SetRange(float(dmin), float(dmax))
        for index in range(256):
            r, g, b, _a = cmap(index / 255.0)
            lut.SetTableValue(index, float(r), float(g), float(b), 1.0)
        lut.Build()
        return lut

    def _vtk_graticule(self, step: float):
        """Latitude/longitude wire sphere as a VTK actor."""
        vtk = self._vtk
        if vtk is None:
            return None
        step = max(5.0, float(step))
        points = vtk.vtkPoints()
        cells = vtk.vtkCellArray()
        radius = 1.02
        n_round = 120
        for theta in np.arange(step, 180.0, step):
            start = points.GetNumberOfPoints()
            tr = math.radians(float(theta))
            for phi in np.linspace(0.0, 360.0, n_round, endpoint=False):
                pr = math.radians(float(phi))
                points.InsertNextPoint(
                    radius * math.sin(tr) * math.cos(pr),
                    radius * math.sin(tr) * math.sin(pr),
                    radius * math.cos(tr),
                )
            for i in range(n_round):
                line = vtk.vtkLine()
                line.GetPointIds().SetId(0, start + i)
                line.GetPointIds().SetId(1, start + (i + 1) % n_round)
                cells.InsertNextCell(line)
        n_arc = 90
        for phi in np.arange(0.0, 360.0, step):
            start = points.GetNumberOfPoints()
            pr = math.radians(float(phi))
            for theta in np.linspace(0.0, 180.0, n_arc + 1):
                tr = math.radians(float(theta))
                points.InsertNextPoint(
                    radius * math.sin(tr) * math.cos(pr),
                    radius * math.sin(tr) * math.sin(pr),
                    radius * math.cos(tr),
                )
            for i in range(n_arc):
                line = vtk.vtkLine()
                line.GetPointIds().SetId(0, start + i)
                line.GetPointIds().SetId(1, start + i + 1)
                cells.InsertNextCell(line)
        poly = vtk.vtkPolyData()
        poly.SetPoints(points)
        poly.SetLines(cells)
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(poly)
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        prop = actor.GetProperty()
        prop.SetColor(
            *rgb01(
                self._colors.get("graticule"),
                DEFAULT_ANTENNA_VTK_COLORS["graticule"],
            )
        )
        prop.SetOpacity(float(self._grid_alpha))
        prop.SetLineWidth(float(self._grid_width))
        return actor

    def _apply_vtk_camera(self) -> None:
        if self.vtk_renderer is None:
            return
        camera = self.vtk_renderer.GetActiveCamera()
        elev, azim = self._view3d
        e = math.radians(float(elev))
        a = math.radians(float(azim))
        distance = 3.25
        camera.SetPosition(
            distance * math.cos(e) * math.cos(a),
            distance * math.cos(e) * math.sin(a),
            distance * math.sin(e),
        )
        camera.SetFocalPoint(0.0, 0.0, 0.0)
        camera.SetViewUp(0.0, 1.0, 0.0) if abs(elev) > 85.0 else camera.SetViewUp(
            0.0, 0.0, 1.0
        )
        camera.ParallelProjectionOn()
        camera.SetParallelScale(float(self._vtk_parallel_scale))
        self.vtk_renderer.ResetCameraClippingRange()

    def _update_vtk_graticule(self) -> None:
        if not self._vtk_available or self.vtk_renderer is None:
            return
        if self.vtk_graticule_actor is not None:
            self.vtk_renderer.RemoveActor(self.vtk_graticule_actor)
            self.vtk_graticule_actor = None
        if self._show_graticule:
            preset = self.QUALITY_PRESETS[self._quality]
            step = (
                self._grid_step if self._grid_step > 0 else float(preset["graticule"])
            )
            self.vtk_graticule_actor = self._vtk_graticule(step)
            if self.vtk_graticule_actor is not None:
                self.vtk_renderer.AddActor(self.vtk_graticule_actor)
        self._vtk_render()

    def _plot_3d_vtk(self) -> None:
        """Render the 3D pattern with VTK (smooth shading, real lights)."""
        if not self._ensure_vtk():
            self._plot_3d()
            return
        vtk = self._vtk
        field = self._selected_3d_field()
        got = self._pattern_2d(field)
        if got is None:
            self.vtk_title.setText(f"{field} not available")
            self._vtk_render()
            return
        if not np.any(np.isfinite(np.asarray(got[0], dtype=float))):
            self.vtk_title.setText(
                f"{'Gain' if field == 'gain_dBi' else 'Directivity'} has no "
                "finite values at this frequency."
            )
            self._vtk_render()
            return
        arrays = self._vtk_pattern_arrays(*got)
        if arrays is None:
            self._plot_3d()
            return
        coords, values, _theta, _phi, sphere_poly = arrays
        data_min = float(np.nanmin(np.asarray(got[0], dtype=float)))
        data_max = float(np.nanmax(np.asarray(got[0], dtype=float)))
        dmin, dmax = self._dbi_window()
        if dmax <= dmin:
            dmin, dmax = data_min, data_max
            if dmax - dmin < 0.1:
                dmin, dmax = dmin - 0.5, dmax + 0.5
        span = max(dmax - dmin, 1e-9)
        mode = str(self.cmb_radius.currentData() or "db")
        if mode == "linear":
            radius = np.clip(10.0 ** ((values - data_max) / 10.0), 0.0, 1.0)
        elif mode == "power":
            radius = np.clip(10.0 ** ((values - data_max) / 20.0), 0.0, 1.0)
        else:
            radius = np.clip((values - dmin) / span, 0.0, 1.0)
        scaled = coords * radius[:, None]

        renderer = self.vtk_renderer
        renderer.RemoveAllViewProps()
        self.vtk_graticule_actor = None
        self.vtk_wire_actor = None
        self.vtk_pattern_actor = None
        self.vtk_peak_actor = None
        self._vtk_label_actor = None

        from vtkmodules.util.numpy_support import numpy_to_vtk

        points = vtk.vtkPoints()
        points.SetData(numpy_to_vtk(scaled, deep=True))
        poly = vtk.vtkPolyData()
        poly.SetPoints(points)
        poly.SetPolys(sphere_poly.GetPolys())
        scalars = numpy_to_vtk(values, deep=True)
        scalars.SetName("gain")
        poly.GetPointData().SetScalars(scalars)
        normals = vtk.vtkPolyDataNormals()
        normals.SetInputData(poly)
        normals.ComputePointNormalsOn()
        normals.SplittingOff()
        normals.Update()
        lut = self._vtk_lut(dmin, dmax)
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputConnection(normals.GetOutputPort())
        mapper.SetLookupTable(lut)
        mapper.SetScalarRange(float(dmin), float(dmax))
        mapper.SetScalarModeToUsePointData()
        mapper.SetColorModeToMapScalars()
        mapper.InterpolateScalarsBeforeMappingOn()
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        prop = actor.GetProperty()
        prop.SetInterpolationToGouraud()
        prop.SetAmbient(0.20)
        prop.SetDiffuse(0.80)
        prop.SetSpecular(0.28)
        prop.SetSpecularPower(26.0)
        prop.SetLighting(True)
        prop.SetColor(
            *rgb01(
                self._colors.get("pattern"),
                DEFAULT_ANTENNA_VTK_COLORS["pattern"],
            )
        )
        try:
            prop.SetOpacity(
                max(
                    0.0,
                    min(
                        1.0,
                        float(self._colors.get("surface_opacity", 100.0)) / 100.0,
                    ),
                )
            )
        except (TypeError, ValueError):
            pass
        renderer.AddActor(actor)
        self.vtk_pattern_actor = actor

        wire_mapper = vtk.vtkPolyDataMapper()
        wire_mapper.SetInputConnection(normals.GetOutputPort())
        wire_mapper.ScalarVisibilityOff()
        wire_actor = vtk.vtkActor()
        wire_actor.SetMapper(wire_mapper)
        wprop = wire_actor.GetProperty()
        wprop.SetRepresentationToWireframe()
        wprop.SetColor(
            *rgb01(
                self._colors.get("wireframe"),
                DEFAULT_ANTENNA_VTK_COLORS["wireframe"],
            )
        )
        wprop.SetLineWidth(0.45)
        try:
            wprop.SetOpacity(
                max(
                    0.0,
                    min(
                        1.0,
                        1.0
                        - float(
                            self._colors.get("wireframe_transparency", 75.0)
                        )
                        / 100.0,
                    ),
                )
            )
        except (TypeError, ValueError):
            wprop.SetOpacity(0.25)
        wire_actor.SetVisibility(self._show_wireframe)
        renderer.AddActor(wire_actor)
        self.vtk_wire_actor = wire_actor

        if self._show_graticule:
            preset = self.QUALITY_PRESETS[self._quality]
            step = (
                self._grid_step if self._grid_step > 0 else float(preset["graticule"])
            )
            graticule = self._vtk_graticule(step)
            if graticule is not None:
                renderer.AddActor(graticule)
                self.vtk_graticule_actor = graticule

        peak_index = int(np.nanargmax(values))
        peak_point = scaled[peak_index]
        peak_value = float(values[peak_index])
        peak = vtk.vtkSphereSource()
        peak.SetRadius(0.025)
        peak.SetCenter(*[float(v) for v in peak_point])
        peak.SetThetaResolution(16)
        peak.SetPhiResolution(16)
        peak.Update()
        peak_mapper = vtk.vtkPolyDataMapper()
        peak_mapper.SetInputConnection(peak.GetOutputPort())
        peak_actor = vtk.vtkActor()
        peak_actor.SetMapper(peak_mapper)
        peak_actor.GetProperty().SetColor(
            *rgb01(
                self._colors.get("peak"),
                DEFAULT_ANTENNA_VTK_COLORS["peak"],
            )
        )
        peak_actor.GetProperty().SetSpecular(0.4)
        renderer.AddActor(peak_actor)
        self.vtk_peak_actor = peak_actor

        bar = vtk.vtkScalarBarActor()
        bar.SetLookupTable(lut)
        bar.SetTitle("Gain [dBi]" if field != "D_dBi" else "Dmax [dBi]")
        bar.SetNumberOfLabels(5)
        bar.SetMaximumWidthInPixels(132)
        bar.SetMaximumHeightInPixels(520)
        bar.SetTextPad(4)
        bar.SetBarRatio(0.28)
        bar.GetTitleTextProperty().SetColor(
            *rgb01(
                self._colors.get("colorbar_title"),
                DEFAULT_ANTENNA_VTK_COLORS["colorbar_title"],
            )
        )
        bar.GetLabelTextProperty().SetColor(
            *rgb01(
                self._colors.get("colorbar_text"),
                DEFAULT_ANTENNA_VTK_COLORS["colorbar_text"],
            )
        )
        bar.GetTitleTextProperty().SetFontSize(12)
        bar.GetLabelTextProperty().SetFontSize(10)
        bar.SetPosition(0.86, 0.10)
        bar.SetPosition2(0.12, 0.72)
        # AddActor2D was removed in VTK 9.7; AddViewProp works in every version.
        renderer.AddViewProp(bar)
        self.vtk_scalar_bar = bar

        # Create the orientation marker once per VTK instance.  A new
        # vtkOrientationMarkerWidget on every redraw leaves its renderer in
        # the interactor, so several x/y/z triads pile up.
        if self.vtk_orientation is None:
            axes = vtk.vtkAxesActor()
            axes.SetXAxisLabelText("x")
            axes.SetYAxisLabelText("y")
            axes.SetZAxisLabelText("z")
            axes.SetShaftTypeToCylinder()
            axes.SetCylinderRadius(0.04)
            axes.SetNormalizedShaftLength(0.8, 0.8, 0.8)
            for caption in (
                axes.GetXAxisCaptionActor2D(),
                axes.GetYAxisCaptionActor2D(),
                axes.GetZAxisCaptionActor2D(),
            ):
                caption.GetCaptionTextProperty().SetFontSize(18)
            widget = vtk.vtkOrientationMarkerWidget()
            widget.SetOrientationMarker(axes)
            widget.SetInteractor(self.vtk_iren)
            widget.SetViewport(0.0, 0.0, 0.36, 0.42)
            widget.SetEnabled(1)
            widget.InteractiveOff()
            self.vtk_orientation = widget
            self._style_orientation_axes()

        field_name = "Dmax" if field == "D_dBi" else "Gain"
        freq_txt = str(self.cmb_freq.currentText()).strip()
        title = f"{field_name} · {freq_txt} · max {data_max:.1f} dBi"
        title += self._field_fallback_note(field)
        if mode != "db":
            title += f" · r={self.cmb_radius.currentText()}"
        self.vtk_title.setText(title)
        self.vtk_title.setVisible(True)
        renderer.ResetCamera()
        self._apply_vtk_camera()
        self._vtk_render()
        QTimer.singleShot(0, self._vtk_fit_window)

    def _add_orientation_triad(self, ax) -> None:
        """Small x/y/z compass that follows the 3D camera orientation."""
        triad = self.figure.add_axes([0.018, 0.018, 0.105, 0.105], zorder=20)
        triad.set_gid("antenna_triad")
        triad.patch.set_alpha(0.0)
        triad.set_axis_off()
        self._paint_orientation_triad(triad, ax)

    def _paint_orientation_triad(self, triad, ax) -> None:
        """Project the three unit axes into the current 2D screen view."""
        try:
            from mpl_toolkits.mplot3d import proj3d

            proj = ax.get_proj()
            ox, oy, _ = proj3d.proj_transform(0.0, 0.0, 0.0, proj)
            vectors = []
            for xyz, color, label in (
                ((1.0, 0.0, 0.0), "#c0392b", "x"),
                ((0.0, 1.0, 0.0), "#27833a", "y"),
                ((0.0, 0.0, 1.0), "#2f6db0", "z"),
            ):
                px, py, _ = proj3d.proj_transform(*xyz, proj)
                vectors.append((np.array([px - ox, py - oy]), color, label))
            scale = max(float(np.linalg.norm(vec)) for vec, _, _ in vectors)
        except Exception:  # noqa: BLE001 — keep the viewer usable if mpl changes
            return
        if scale < 1e-9:
            return

        triad.clear()
        triad.set_gid("antenna_triad")
        triad.set_zorder(20)
        triad.patch.set_alpha(0.0)
        triad.set_axis_off()
        triad.set_xlim(-1.25, 1.25)
        triad.set_ylim(-1.25, 1.25)
        triad.set_aspect("equal", adjustable="box")
        for vec, color, label in vectors:
            # Preserve the projected length: an axis pointing towards the
            # camera is intentionally shorter than one across the screen.
            d = vec / scale * 1.02
            if float(np.linalg.norm(d)) < 0.09:
                triad.plot(
                    [float(d[0])], [float(d[1])],
                    marker="o", ms=4.5, color=color, zorder=3,
                )
                tx, ty = float(d[0]) * 1.8, float(d[1]) * 1.8
            else:
                triad.annotate(
                    "",
                    xy=(float(d[0]), float(d[1])),
                    xytext=(0.0, 0.0),
                    arrowprops={
                        "arrowstyle": "-|>",
                        "color": color,
                        "lw": 1.4,
                        "shrinkA": 0.0,
                        "shrinkB": 0.0,
                    },
                    zorder=3,
                )
                tx, ty = float(d[0]) * 1.18, float(d[1]) * 1.18
            triad.text(
                tx,
                ty,
                label,
                color=color,
                fontsize=8,
                fontweight="bold",
                ha="center",
                va="center",
                zorder=4,
            )
        triad.plot([0.0], [0.0], marker="o", ms=2.0, color="#4a4f57", zorder=5)

    def _refresh_orientation_triad(self) -> None:
        """Update the compass after a programmatic or mouse view change."""
        if self.cmb_plot.currentText() != "3D Pattern":
            return
        ax3d = next(
            (a for a in self.figure.axes if getattr(a, "name", "") == "3d"), None
        )
        triad = next(
            (a for a in self.figure.axes if a.get_gid() == "antenna_triad"), None
        )
        if ax3d is None or triad is None:
            return
        try:
            self._view3d = (float(ax3d.elev), float(ax3d.azim))
        except Exception:  # noqa: BLE001
            pass
        self._paint_orientation_triad(triad, ax3d)
        self.canvas.draw_idle()

    def _on_3d_mouse_release(self, event) -> None:
        if getattr(event, "button", None) == 1:
            self._refresh_orientation_triad()

    def _add_reference_grid(self, ax, step_deg: float) -> None:
        """θ rings / φ meridians on the unit sphere (one Line3D artist)."""
        step = float(step_deg) if step_deg and step_deg > 0 else 30.0
        phi = np.linspace(0.0, 2.0 * np.pi, 145)
        xs: list[float] = []
        ys: list[float] = []
        zs: list[float] = []
        nan = float("nan")
        for t_deg in np.arange(step, 180.0, step):
            t = np.deg2rad(t_deg)
            xs.extend((np.sin(t) * np.cos(phi)).tolist())
            ys.extend((np.sin(t) * np.sin(phi)).tolist())
            zs.extend([float(np.cos(t))] * phi.size)
            xs.append(nan)
            ys.append(nan)
            zs.append(nan)
        theta = np.linspace(0.0, np.pi, 73)
        for p_deg in np.arange(0.0, 360.0, step):
            p = np.deg2rad(p_deg)
            xs.extend((np.sin(theta) * np.cos(p)).tolist())
            ys.extend((np.sin(theta) * np.sin(p)).tolist())
            zs.extend(np.cos(theta).tolist())
            xs.append(nan)
            ys.append(nan)
            zs.append(nan)
        line = ax.plot(
            xs,
            ys,
            zs,
            color="0.55",
            linewidth=self._grid_width,
            alpha=self._grid_alpha,
            zorder=1,
        )[0]
        line.set_gid("antenna_graticule")
