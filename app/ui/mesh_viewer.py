"""Interactive mesh + geometry viewer for the openEMS workflow.

Shows:
  - 2D slices (XY / XZ / YZ) with mesh grid + primitives + ports + NF2FF
    (boxes as rectangles, cylinders as circles, polygons with their real
    outline — never the bounding box of a polygon)
  - Per-axis cell-size plots
  - Domain overview
  - One-click export to AppCSXCAD for true 3D review
"""

from __future__ import annotations

import os
import subprocess
import time
import types
from pathlib import Path

import numpy as np
from PySide6.QtCore import QEvent, QTimer, Qt, Signal
from PySide6.QtGui import QActionGroup, QBrush, QColor, QCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

import matplotlib

matplotlib.use("QtAgg")
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.backends.backend_qtagg import NavigationToolbar2QT as NavigationToolbar
from matplotlib.figure import Figure
from matplotlib.colors import to_rgba
from matplotlib.collections import LineCollection, PolyCollection
from matplotlib.patches import Circle, FancyBboxPatch, Rectangle
from matplotlib.patches import Polygon as MplPolygon

from app.meshing.gap_refine import (
    DEFAULT_LINES_PER_GAP,
    DEFAULT_MAX_GAP_M,
    DEFAULT_MIN_SPACING_M,
    GapSuggestion,
    apply_gap_suggestions,
    audit_metal_gaps,
    unit_label,
)
from app.meshing.polygon_geometry import polygon_bbox as _polygon_bbox
from app.meshing.polygon_geometry import polygon_cut_paths as _polygon_cut_paths
from app.meshing.preview import (
    default_color_for,
    export_csx_xml,
    get_sim_area,
    iter_primitive_infos,
    mesh_cells_from_lines,
    mesh_lines_from_csx,
    primitives_outside_domain,
)
from app.ui.object_display import (
    display_alpha,
    display_rgb,
    display_visible,
    normalize_display,
)

# Axis index helpers
_AXIS = {"x": 0, "y": 1, "z": 2}
#: What a click in "Port mode" places: lumped or MSL (see the right-click menu).
PORT_KINDS: tuple[tuple[str, str], ...] = (("lumped", "Lumped"), ("msl", "MSL"))
#: CSX property kinds that act as the port's electrodes (PEC / conducting sheet)
_METAL_KINDS = ("metal", "conducting")


def _is_metal(info) -> bool:
    """True for a PEC / conducting-sheet primitive (a port electrode)."""
    kind = str(getattr(info, "kind", "") or "").lower()
    return any(tok in kind for tok in _METAL_KINDS)


def _axis_letter(index: int) -> str:
    return ("x", "y", "z")[int(index)] if 0 <= int(index) < 3 else ""


def _close(a, b, rel: float = 1e-6) -> bool:
    """True when two coordinates are equal up to a relative tolerance.

    The CSX AABBs come back float32-rounded, the project boxes are doubles.
    """
    try:
        fa, fb = float(a), float(b)
    except (TypeError, ValueError):
        return False
    return abs(fa - fb) <= rel * max(1.0, abs(fa), abs(fb))


def _plane_tol(*values) -> float:
    """Tolerance for slice-plane / extent tests (see :func:`_close`).

    CSXCAD returns float32 bounds, so the top face of a box at 0.254 mm comes
    back as 0.2540000081 mm: a plane sitting exactly on that face (0.254) would
    be "outside" with a 1e-9 epsilon and the object would vanish from the
    slice. The tolerance is an absolute floor plus a relative part for the
    coordinate magnitude.
    """
    mag = 0.0
    for v in values:
        try:
            mag = max(mag, abs(float(v)))
        except (TypeError, ValueError):
            continue
    return 1e-9 + 1e-6 * max(1.0, mag)


#: Plane slider travel (internal steps): base resolution = /SLIDER_BASE_STEP
#: (= 2000 steps, twice the old 0..1000) and Ctrl gives the full 0..20000
#: (10x finer than the base resolution).
SLIDER_RANGE = 20000
SLIDER_BASE_STEP = 10
# For a 2D slice: which two axes are in-plane, which is the slice normal
_SLICE_AXES = {
    "XY": ("x", "y", "z"),
    "XZ": ("x", "z", "y"),
    "YZ": ("y", "z", "x"),
}


def _highlight_plane_center(boxes, normal: str) -> float | None:
    """Coordinate used to focus the slice on the highlighted geometry.

    Polygons use their real elevation (``poly_coord``) instead of the middle
    of their CAD AABB; an extruded polygon uses the middle of its actual
    extrusion.  A flat copper trace at z=1.651 mm with a stale 0…1.651 mm CAD
    box was focused at 0.8255 mm — exactly the "trace not visible" report.
    """
    idx = _AXIS.get(str(normal).lower())
    if idx is None:
        return None
    coords: list[float] = []
    for st, sp, poly in boxes or []:
        if (
            poly is not None
            and str(getattr(poly, "poly_axis", "")).lower() == str(normal).lower()
        ):
            c0 = float(getattr(poly, "poly_coord", 0.0))
            length = max(0.0, float(getattr(poly, "poly_length", 0.0) or 0.0))
            coords.append(c0 + 0.5 * length)
            continue
        try:
            coords.append(0.5 * (float(st[idx]) + float(sp[idx])))
        except (TypeError, ValueError, IndexError):
            continue
    if not coords:
        return None
    return 0.5 * (min(coords) + max(coords))


def _slice_key(view: str) -> str | None:
    """Combo label ('XY slice') -> _SLICE_AXES key ('XY'), else None.

    Regression guard: the combo items carry a ' slice' suffix, so comparing
    the raw label against _SLICE_AXES never matched — slices silently drew
    the cell-sizes plot and the plane slider/spinbox did nothing.
    """
    key = str(view).split(" ", 1)[0]
    return key if key in _SLICE_AXES else None


def _draw_polygon_paths(
    ax,
    paths,
    *,
    facecolor,
    edgecolor,
    linewidth: float,
    linestyle: str = "-",
    label: str | None = None,
    zorder=None,
) -> None:
    """Draw :func:`polygon_cut_paths` output (outlines / segments / quads).

    A polygon primitive must not be drawn as its bounding box: the helpers in
    :mod:`app.meshing.polygon_geometry` derive the real cut per slice, this
    wrapper turns the paths into matplotlib patches / lines.
    """
    for k, path in enumerate(paths):
        kw = {}
        if zorder is not None:
            kw["zorder"] = zorder
        if len(path) >= 3:
            ax.add_patch(
                MplPolygon(
                    path,
                    closed=True,
                    facecolor=facecolor,
                    edgecolor=edgecolor,
                    linewidth=linewidth,
                    linestyle=linestyle,
                    label=label if k == 0 else None,
                    **kw,
                )
            )
        else:
            ax.plot(
                [p[0] for p in path],
                [p[1] for p in path],
                color=edgecolor,
                linewidth=linewidth,
                linestyle=linestyle,
                label=label if k == 0 else None,
                **kw,
            )


def _line_cut_paths(
    points,
    ia: int,
    ib: int,
    inorm: int,
    plane: float,
    tol: float,
) -> list[list[tuple[float, float]]]:
    """2-D polyline pieces of a 3-D wire/curve that lie in the slice."""
    paths: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] = []
    for raw in points or ():
        try:
            pt = [float(raw[0]), float(raw[1]), float(raw[2])]
        except (TypeError, ValueError, IndexError):
            continue
        if abs(pt[inorm] - float(plane)) <= tol:
            current.append((pt[ia], pt[ib]))
        else:
            if len(current) >= 2:
                paths.append(current)
            current = []
    if len(current) >= 2:
        paths.append(current)
    return paths


def _circle_in_slice(
    start, stop, radius, ia: int, ib: int, inorm: int
) -> tuple[float, float, float] | None:
    """``(cx, cy, r)`` when an axis-aligned cylinder is cut by the slice.

    Returns None for non-cylinders and for tilted cylinders (their AABB is not
    a circle in the slice) — the caller then draws the bounding box.
    """
    try:
        r = float(radius or 0.0)
    except Exception:  # noqa: BLE001
        return None
    if r <= 0:
        return None
    ext = [abs(float(stop[k]) - float(start[k])) for k in range(3)]
    tol = 1e-6 * max(1.0, r)
    # the two in-plane extents must equal the diameter, the normal one must be
    # at least that (the normal axis is the cylinder axis)
    if abs(ext[ia] - 2 * r) > tol or abs(ext[ib] - 2 * r) > tol:
        return None
    if ext[inorm] < ext[ia] - tol:
        return None
    cx = 0.5 * (float(start[ia]) + float(stop[ia]))
    cy = 0.5 * (float(start[ib]) + float(stop[ib]))
    return cx, cy, r


def _nf2ff_is_on(nf2ff) -> bool:
    """True when an NF2FF definition exists AND the project option is enabled."""
    return nf2ff is not None and bool(getattr(nf2ff, "enabled", True))


def _triangle_slice_segments(
    triangles: np.ndarray,
    ia: int,
    ib: int,
    inorm: int,
    plane: float,
) -> list[list[tuple[float, float]]]:
    """Intersection segments of an STL triangle soup with an axis plane."""
    if triangles is None or len(triangles) == 0:
        return []
    tol = 1e-6 * max(1.0, abs(float(plane)))
    segments: list[list[tuple[float, float]]] = []
    for tri in np.asarray(triangles, dtype=float):
        if tri.shape != (3, 3):
            continue
        d = [float(tri[k, inorm]) - float(plane) for k in range(3)]
        if all(v > tol for v in d) or all(v < -tol for v in d):
            continue
        points: list[np.ndarray] = []
        coplanar = all(abs(v) <= tol for v in d)
        if coplanar:
            points = [tri[0], tri[1], tri[2]]
        else:
            for a, b in ((0, 1), (1, 2), (2, 0)):
                da, db = d[a], d[b]
                if abs(da) <= tol:
                    points.append(tri[a])
                if abs(db) <= tol:
                    points.append(tri[b])
                if da * db < -(tol * tol):
                    f = da / (da - db)
                    points.append(tri[a] + f * (tri[b] - tri[a]))
        # Deduplicate points (float32 coordinate collisions at shared edges).
        unique: list[np.ndarray] = []
        for point in points:
            if not any(
                np.linalg.norm(point[[ia, ib]] - other[[ia, ib]]) <= tol
                for other in unique
            ):
                unique.append(point)
        if len(unique) >= 2:
            for k in range(len(unique) - 1):
                segments.append(
                    [
                        (float(unique[k][ia]), float(unique[k][ib])),
                        (float(unique[k + 1][ia]), float(unique[k + 1][ib])),
                    ]
                )
            if len(unique) >= 3:
                segments.append(
                    [
                        (float(unique[-1][ia]), float(unique[-1][ib])),
                        (float(unique[0][ia]), float(unique[0][ib])),
                    ]
                )
    return segments


def _triangle_projections(
    triangles: np.ndarray, ia: int, ib: int
) -> list[np.ndarray]:
    """Project every triangle onto a 2-D overview plane."""
    if triangles is None or len(triangles) == 0:
        return []
    out: list[np.ndarray] = []
    for tri in np.asarray(triangles, dtype=float):
        if tri.shape == (3, 3):
            out.append(tri[:, [ia, ib]])
    return out


def _canvas_figure_size(canvas: FigureCanvas) -> tuple[float, float]:
    """Return the figure size in inches matching the canvas' physical pixels.

    Qt reports widget sizes in *logical* pixels, while ``figure.dpi`` already
    includes the device pixel ratio on HiDPI screens (100 * DPR).  Dividing
    the logical width by that dpi makes the figure 1/DPR too small and leaves
    blank strips on the right and bottom - exactly the bug at 125 % Windows
    scaling.  Scale the logical size by the DPR before dividing.
    """
    fig = canvas.figure
    dpi = float(fig.dpi) or 100.0
    dpr = float(canvas.devicePixelRatioF()) or 1.0
    return (
        max(float(canvas.width()) * dpr, 1.0) / dpi,
        max(float(canvas.height()) * dpr, 1.0) / dpi,
    )


class ResponsiveCanvas(FigureCanvas):
    """FigureCanvas that tracks the Qt widget size (no tiny fixed figsize)."""

    def __init__(self, figure: Figure, parent: QWidget | None = None) -> None:
        super().__init__(figure)
        if parent is not None:
            self.setParent(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(360, 240)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )

    def resizeEvent(self, event) -> None:  # noqa: N802
        # FigureCanvasQT already uses physical pixels, but run our own size
        # sync afterwards so tight_layout is applied to the final size.
        super().resizeEvent(event)
        try:
            w, h = _canvas_figure_size(self)
            if w > 0.5 and h > 0.5:
                self.figure.set_size_inches(w, h, forward=False)
                # The figures are created without tight_layout=True so the
                # slice can reserve a strip for the legend; re-run it here so
                # labels stay visible while the dock is resized.
                rect = getattr(self, "_tight_rect", None)
                if rect is None:
                    self.figure.tight_layout()
                else:
                    self.figure.tight_layout(rect=rect)
        except Exception:  # noqa: BLE001
            pass


class MeshNavigationToolbar(NavigationToolbar):
    """Matplotlib toolbar whose Home button uses the live mesh-view reset."""

    def __init__(self, canvas, parent, home_cb=None):
        self._home_cb = home_cb
        super().__init__(canvas, parent)

    def home(self, *args, **kwargs):
        if callable(self._home_cb):
            return self._home_cb()
        return super().home(*args, **kwargs)


def bind_wheel_zoom(canvas: FigureCanvas) -> None:
    """Mouse wheel zoom on all axes + double-click home.

    NavigationToolbar does not zoom with the wheel — this fills that gap.
    """
    state = {"active": True}

    def _on_scroll(event) -> None:
        if not state["active"] or event.inaxes is None:
            return
        if event.button == "up":
            factor = 1 / 1.15
        elif event.button == "down":
            factor = 1.15
        else:
            return
        ax = event.inaxes
        xlim = ax.get_xlim()
        ylim = ax.get_ylim()
        x0, x1 = xlim
        y0, y1 = ylim
        # data coords under cursor
        try:
            xdata = ax.transData.inverted().transform((event.x, event.y))[0]
            ydata = ax.transData.inverted().transform((event.x, event.y))[1]
        except Exception:  # noqa: BLE001
            xdata = 0.5 * (x0 + x1)
            ydata = 0.5 * (y0 + y1)
        # relative position of cursor in current view
        rx = (xdata - x0) / (x1 - x0) if x1 != x0 else 0.5
        ry = (ydata - y0) / (y1 - y0) if y1 != y0 else 0.5
        new_w = (x1 - x0) * factor
        new_h = (y1 - y0) * factor
        # keep absolute zoom sane
        if new_w <= 0 or new_h <= 0:
            return
        new_x0 = xdata - rx * new_w
        new_x1 = new_x0 + new_w
        new_y0 = ydata - ry * new_h
        new_y1 = new_y0 + new_h
        ax.set_xlim(new_x0, new_x1)
        ax.set_ylim(new_y0, new_y1)
        canvas.draw_idle()

    def _on_dblclick(event) -> None:
        if not getattr(event, "dblclick", False):
            return
        home = getattr(canvas, "_home_cb", None)
        if callable(home):
            home()
            return
        for ax in canvas.figure.axes:
            ax.relim()
            ax.autoscale()
            ax.autoscale_view()
        canvas.draw_idle()

    def _toggle(active: bool) -> None:
        state["active"] = bool(active)

    canvas.mpl_connect("scroll_event", _on_scroll)
    canvas.mpl_connect("button_press_event", _on_dblclick)
    canvas._wheel_zoom_toggle = _toggle  # type: ignore[attr-defined]
    canvas.setToolTip(
        "Scroll wheel: zoom at cursor\n"
        "Double-click: reset view\n"
        "Toolbar: pan / zoom / home"
    )


#: colours used by the Mesh Viewer overlays; editable in Viewer settings
DEFAULT_MESH_COLORS = {
    "grid": "#707070",
    "domain": "#000000",
    "nf2ff": "#800080",
    "port": "#e53935",
    "port_inactive": "#8a8a8a",
    "critical": "#c62828",
}

#: selectable critical-cell runtime-penalty thresholds
CRITICAL_PENALTY_STEPS = (
    1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0,
    15.0, 20.0, 30.0, 50.0, 75.0, 100.0,
)


class MeshGeometryViewer(QWidget):
    """Matplotlib-based mesh / geometry inspector + Mesh Editor."""

    #: emitted when the user changes the manual mesh-line overrides (the caller
    #: may refresh the scene info / mark the mesh stale for a rebuild).
    mesh_edited = Signal()
    #: the critical-cell overlay was switched on/off (right-click or Mesh menu)
    critical_changed = Signal(bool)
    #: the list of critical-cell marks changed (build, accept, remove, repair)
    critical_cells_changed = Signal()
    #: minimum runtime penalty shown in the critical-cell overlay (1/10/100 x)
    critical_threshold_changed = Signal(float)
    #: "go to source" on a critical-cell mark: (cell, source tag).  The tag is
    #: e.g. ``box:cu_01_monopole``, ``port:in1``, ``manual`` or ``easyMesh``.
    critical_source_requested = Signal(object, str)
    #: emitted by "Rebuild from scratch" — the caller clears the overrides and
    #: runs a full (easyMesh) build, discarding the manual lines.
    rebuild_requested = Signal()
    #: Port mode: a left click in a slice placed a port there. The payload is a
    #: dict with the computed box (``start``/``stop``/``type``/``direction``,
    #: ``prop_direction``/``exc_direction`` for MSL, ``metal``/``partner`` and an
    #: optional ``warning``). The caller opens the port dialog and then calls
    #: :meth:`clear_port_marker`.
    port_place_requested = Signal(object)
    #: Port mode was switched on/off (right-click menu) — for a log hint.
    port_mode_changed = Signal(bool)
    #: Port type (lumped / MSL) + the in-plane width axis chosen in the menu.
    port_type_changed = Signal(str, str)
    #: Mesh-line snap sensitivity (fraction of the span, absolute minimum in
    #: drawing units, zoom-relative mode) chosen in the right-click menu.
    snap_sensitivity_changed = Signal(float, float, bool)

    def __init__(self, work_dir: Path | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.work_dir = Path(work_dir) if work_dir else None
        #: throwaway output (AppCSXCAD hand-off XML); set by the main window from
        #: AppSettings.scratch_path(), falls back to work_dir
        self.scratch_dir: Path | None = None
        self.project_name = "Untitled"
        self._csx = None
        self._project = None  # app.models.project.Project | None
        self._primitives: list[dict] = []
        self._ports: list = []
        self._nf2ff = None
        self._sel_line: tuple[str, float] | None = None  # highlighted editor row
        self._selected_lines: list[tuple[str, float]] = []  # (axis, coord) highlighted
        #: cells the mesh report / last run flagged (app.meshing.critical_cells)
        self._critical: list = []
        #: draw them? Off by default — the marks are a diagnostic overlay the
        #: user switches on via the right-click menu (count is always shown there)
        self._critical_on = False
        #: only marks with at least this runtime penalty are drawn (1/10/100x)
        self._critical_min_penalty = 1.0
        #: overlay colours (editable in Viewer settings)
        self._colors = dict(DEFAULT_MESH_COLORS)
        # auto grid (per axis) before manual overrides — lets editor edits be
        # re-applied to the EXISTING mesh without re-running easyMesh
        self._auto_mesh: dict | None = None
        # scene caches from the last built CSX so geometry / ports / NF2FF / the
        # domain stay visible after the mesh grid is deleted
        self._scene_infos: list = []
        self._scene_area = None
        #: live domain outline after a boundary/air-margin edit; overrides the
        #: cached CSX area until the next set_csx() rebuild supplies a new one
        self._domain_override = None
        #: non-empty while the loaded grid predates a Simulation/Mesh
        #: Parameters Apply (air margin, PML, frequencies ...): the old lines
        #: are still drawn, so the slice title says "Build Mesh" again
        self._mesh_outdated_reason = ""
        self._editor_panel = None
        self._split = None
        # port mode (right-click menu): click in a slice -> red dot + dialog
        self._port_mode = False
        #: what a click places: "lumped" or "msl"; ``_port_width_axis`` is the
        #: in-plane axis the port is as wide as the clicked metal in ("" = a
        #: line along the slice normal, i.e. lumped without width).
        self._port_type = "lumped"
        self._port_width_axis = ""
        #: Mesh-editor edge snapping: band = max(span * fraction, minimum).
        #: 0 for the fraction disables snapping (right-click menu).
        #: ``_snap_use_view`` (default) uses the visible axis span, so the
        #: band stays a constant fraction of the screen at every zoom level;
        #: off uses the full simulation domain instead.
        self._snap_band_frac = 0.01
        self._snap_min_band = 0.0
        self._snap_use_view = True
        #: object selected in the Project / Geometry list (boxes + names)
        self._highlight: dict = {"boxes": [], "names": [], "label": ""}
        #: per-object display (colour / transparency / visible) of the drawn
        #: objects, keyed by the identity of the CSX primitive info; rebuilt on
        #: every redraw from the project's ``object_display``
        self._scene_display: dict[int, dict] = {}
        #: modifier state at the last slider mouse event (Ctrl = fine/free)
        self._slider_mods = Qt.KeyboardModifier.NoModifier
        #: (slice key "XY"/"XZ"/"YZ", x, y) of the unconfirmed placement
        self._port_marker: tuple[str, float, float] | None = None
        #: fit the next CSX instead of restoring an older zoom (project change)
        self._fit_next = False
        self._build_ui()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        self.cmb_view = QComboBox()
        self.cmb_view.addItems(["XY slice", "XZ slice", "YZ slice", "Cell sizes", "Overview"])
        self.cmb_view.setCurrentIndex(0)
        self.spn_plane = QDoubleSpinBox()
        self.spn_plane.setDecimals(4)
        self.spn_plane.setRange(-1e6, 1e6)
        self.spn_plane.setSuffix(" mm")
        self.spn_plane.setValue(0.0)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        # handlers map the 0..SLIDER_RANGE axis onto the domain (see _on_slider /
        # _update_plane_range): 2000 steps by default (2x the old 0..1000) and
        # 10x finer while Ctrl is held.
        self.slider.setRange(0, SLIDER_RANGE)
        self.slider.setValue(0)
        self.slider.setMinimumWidth(320)  # ~2x the old default travel
        self.slider.setToolTip(
            "Slice plane along the view normal.\n"
            f"Normal: snaps to the nearest mesh line, {SLIDER_RANGE // SLIDER_BASE_STEP} steps.\n"
            "Ctrl while dragging: 10x finer AND free (no mesh snapping) — "
            "lets you put the plane between mesh lines.\n"
            "Enabled once a mesh is built (Build Mesh)."
        )
        # mode hint next to the plane spinbox (the position itself is in the box)
        self.lbl_plane = QLabel("")
        self.lbl_plane.setToolTip(
            "Shows '· fine' while Ctrl is held:\n"
            "10x finer steps and no snapping to mesh lines.\n"
            "The plane position itself is in the spinbox next to this hint."
        )
        self.slider.installEventFilter(self)
        self.chk_mesh = QCheckBox("Mesh grid")
        self.chk_mesh.setChecked(True)
        self.chk_mesh.setToolTip(
            "Draw the mesh grid in the slice plots.\n"
            "Opacity / line width: the slider next to this box."
        )
        self.slider_mesh = QSlider(Qt.Orientation.Horizontal)
        # opacity + line width of the mesh grid lines in the slice plot
        self.slider_mesh.setRange(0, 100)
        self.slider_mesh.setValue(35)
        self.slider_mesh.setFixedWidth(90)
        self.slider_mesh.setToolTip(
            "Mesh grid lines in the slice plot — opacity and line width.\n"
            "Left = faint and thin (less clutter next to geometry/ports),\n"
            "right = opaque and thick (easier to read the cells).\n"
            "Only drawn while 'Mesh grid' is ticked."
        )
        # live readout next to the grid slider (value in %)
        self.lbl_mesh = QLabel("")
        self.lbl_mesh.setMinimumWidth(40)
        self.lbl_mesh.setToolTip(self.slider_mesh.toolTip())
        self.chk_geom = QCheckBox("Geometry")
        self.chk_geom.setChecked(True)
        self.chk_geom.setToolTip("Draw the geometry (primitives, imported CAD) in the slice plots.")
        self.chk_ports = QCheckBox("Ports")
        self.chk_ports.setChecked(True)
        self.chk_ports.setToolTip("Draw the ports in the slice plots.")
        self.chk_nf2ff = QCheckBox("NF2FF")
        self.chk_nf2ff.setChecked(True)
        self.chk_nf2ff.setToolTip("Draw the NF2FF box in the slice plots.")
        self.chk_editor = QCheckBox("Mesh editor")
        self.chk_editor.setToolTip(
            "Show the manual mesh-line editor panel (add / edit / delete grid\n"
            "lines per axis). Hidden by default."
        )
        self.btn_appcsxcad = QPushButton("Open in AppCSXCAD (3D)…")
        self.btn_export_xml = QPushButton("Export CSX XML…")
        self.btn_fit = QPushButton("Fit")
        self.btn_fit.setToolTip(
            "Fit the mesh and domain into the plot (reset zoom and pan)."
        )
        self.btn_maximize = QPushButton("Maximize")
        self.btn_maximize.setToolTip(
            "Hide the log panel and give the Mesh Viewer the full window\n"
            "height. Click Restore (or leave the tab) to bring it back."
        )
        self.btn_popout = QPushButton("Pop-out…")
        self.btn_popout.setToolTip(
            "Show the mesh viewer in a large (maximized) window."
        )

        # Two rows: as one line this bar was ~2040 px wide and thereby set the
        # minimum width of the whole main window - the Project/Geometry splitter
        # could not be dragged any more.
        bar = QHBoxLayout()
        for w in (
            self.cmb_view,
            QLabel("Plane"),
            self.spn_plane,
            self.slider,
            self.lbl_plane,
        ):
            bar.addWidget(w)
        bar.addStretch(1)
        bar.addWidget(self.btn_fit)
        bar.addWidget(self.btn_maximize)
        bar.addWidget(self.btn_popout)
        self.lbl_project = QLabel("Project: Untitled")
        self.lbl_project.setToolTip("Currently open VisualopenEMS project")
        _pf = self.lbl_project.font()
        _pf.setBold(True)
        self.lbl_project.setFont(_pf)
        bar.addWidget(self.lbl_project)
        root.addLayout(bar)

        # These view switches live in the plot's right-click menu.  Keep the
        # widgets as hidden state/signal targets, but do not add a second
        # toolbar row to the viewer.
        for w in (
            self.chk_mesh,
            self.slider_mesh,
            self.lbl_mesh,
            self.chk_geom,
            self.chk_ports,
            self.chk_nf2ff,
            self.chk_editor,
        ):
            w.hide()

        # object appearance (colour / transparency / visibility) is edited per
        # object in the Geometry dialogs (see app.ui.object_display)

        split = QSplitter(Qt.Orientation.Horizontal)
        self._split = split
        root.addWidget(split, 1)

        # Left: plot area with tabs (slice + cell sizes always available)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        self.plot_tabs = QTabWidget()
        self.plot_tabs.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        # Permanent host widgets — canvases/toolbars are recreated on each set_csx
        # to avoid stale matplotlib/Qt state after openEMS runs in-process.
        self.slice_host = QWidget()
        self.slice_host.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.slice_layout = QVBoxLayout(self.slice_host)
        self.slice_layout.setContentsMargins(0, 0, 0, 0)
        self.plot_tabs.addTab(self.slice_host, "Slice / Overview")

        self.cells_host = QWidget()
        self.cells_host.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.cells_layout = QVBoxLayout(self.cells_host)
        self.cells_layout.setContentsMargins(0, 0, 0, 0)
        self.plot_tabs.addTab(self.cells_host, "Cell sizes")
        # The View combo ("XY slice" … "Cell sizes" … "Overview") is the only
        # selector: it draws the plot and switches this page itself.  A
        # clickable tab bar showed an undrawn, empty "Cell sizes" page.
        self.plot_tabs.tabBar().hide()
        self.plot_tabs.setDocumentMode(True)
        lv.addWidget(self.plot_tabs)
        left.setMinimumSize(480, 360)
        split.addWidget(left)
        # Editor panel: hidden until the "Mesh editor" box is ticked.
        self._editor_panel = self._build_editor_panel()
        self._editor_panel.setMinimumWidth(0)
        self._editor_panel.setMaximumWidth(0)
        self._editor_panel.setVisible(False)
        split.addWidget(self._editor_panel)

        self.fig_slice = None
        self.canvas_slice = None
        self.toolbar_slice = None
        self.fig_cells = None
        self.canvas_cells = None
        self.toolbar_cells = None
        self._recreate_canvases()

        # The editor starts hidden: never reserve its 330 px until it is shown.
        split.setSizes([1000, 0])
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 0)

        # connections
        self.cmb_view.currentIndexChanged.connect(self._on_view_changed)
        self.spn_plane.valueChanged.connect(self._on_plane_changed)
        self.slider.valueChanged.connect(self._on_slider)
        self.chk_mesh.toggled.connect(self._on_mesh_toggled)
        self.slider_mesh.valueChanged.connect(self._on_mesh_style_changed)
        self.chk_geom.toggled.connect(self._redraw)
        self.chk_ports.toggled.connect(self._redraw)
        self.chk_nf2ff.toggled.connect(self._redraw)
        self.btn_fit.clicked.connect(self.home_view)
        self.btn_maximize.clicked.connect(self._on_toggle_maximize)
        self.btn_appcsxcad.clicked.connect(self._on_open_appcsxcad)
        self.btn_export_xml.clicked.connect(self._on_export_xml)
        self.btn_popout.clicked.connect(self._on_popout)

        # initial readouts (slider values are set before the signals hook up)
        self._update_plane_info()
        self._update_mesh_info()

        # Mesh editor
        self.chk_editor.toggled.connect(self._on_editor_toggled)
        self.lst_edit_lines.itemSelectionChanged.connect(self._on_editor_selection)
        self.cmb_edit_axis.currentIndexChanged.connect(self._refresh_editor)
        self.btn_edit_add.clicked.connect(self._editor_add)
        self.btn_edit_remove.clicked.connect(self._editor_remove_selected)
        self.btn_edit_restore.clicked.connect(self._editor_restore_selected)
        self.btn_edit_reset_axis.clicked.connect(lambda: self._editor_reset(None))
        self.btn_edit_reset_all.clicked.connect(self._editor_reset_all)
        self.btn_edit_rebuild.clicked.connect(self.rebuild_requested.emit)

        self._on_view_changed(0)
        self._refresh_editor()

    # ------------------------------------------------------- mesh editor
    def _build_editor_panel(self) -> QWidget:
        box = QGroupBox("Mesh editor — manual lines")
        v = QVBoxLayout(box)

        row = QHBoxLayout()
        row.addWidget(QLabel("Axis"))
        self.cmb_edit_axis = QComboBox()
        self.cmb_edit_axis.addItems(["x", "y", "z"])
        row.addWidget(self.cmb_edit_axis)
        row.addStretch(1)
        v.addLayout(row)

        row2 = QHBoxLayout()
        self.spn_edit_line = QDoubleSpinBox()
        self.spn_edit_line.setDecimals(4)
        self.spn_edit_line.setRange(-1e6, 1e6)
        self.spn_edit_line.setSuffix(" mm")
        self.btn_edit_add = QPushButton("Add line")
        row2.addWidget(self.spn_edit_line)
        row2.addWidget(self.btn_edit_add)
        v.addLayout(row2)

        self.lst_edit_lines = QListWidget()
        self.lst_edit_lines.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.lst_edit_lines.setToolTip(
            "Current lines on the chosen axis.  '+' = added by you, '-' = removed\n"
            "by you (auto line), blank = from easyMesh. Select rows (Shift/Ctrl for\n"
            "several) to remove / restore; Del removes the selection."
        )
        v.addWidget(self.lst_edit_lines, 1)
        # Del / Backspace removes the selected line(s) — via an event filter so
        # it works regardless of which child has the focus.
        self.lst_edit_lines.installEventFilter(self)

        row3 = QHBoxLayout()
        self.btn_edit_remove = QPushButton("Remove selected")
        self.btn_edit_restore = QPushButton("Restore selected")
        row3.addWidget(self.btn_edit_remove)
        row3.addWidget(self.btn_edit_restore)
        v.addLayout(row3)

        self.btn_edit_reset_axis = QPushButton("Reset axis")
        self.btn_edit_reset_all = QPushButton("Reset all")
        row5 = QHBoxLayout()
        row5.addWidget(self.btn_edit_reset_axis)
        row5.addWidget(self.btn_edit_reset_all)
        v.addLayout(row5)

        self.btn_edit_rebuild = QPushButton("Rebuild from scratch…")
        self.btn_edit_rebuild.setToolTip(
            "Discard ALL manual lines and rebuild the mesh with easyMesh from\n"
            "scratch (asks for confirmation)."
        )
        v.addWidget(self.btn_edit_rebuild)

        self.btn_gap_refine = QPushButton("Refine metal gaps…")
        self.btn_gap_refine.setToolTip(
            "Find metal/port gaps that the current mesh does not resolve yet\n"
            "and add the suggested lines as manual mesh lines.\n"
            "Includes LumpedElement/Excitation/MSLPort boxes and polygons,\n"
            "cylinders and polyhedra - not just axis-aligned boxes."
        )
        self.btn_gap_refine.clicked.connect(lambda: self._refine_metal_gaps())
        v.addWidget(self.btn_gap_refine)

        row6 = QHBoxLayout()
        self.btn_export_edits = QPushButton("Export edits…")
        self.btn_export_edits.setToolTip(
            "Write the manual mesh additions/removals as JSON (mm) for the P0\n"
            "mesh-refine workflow (--edits-in)."
        )
        self.btn_export_edits.clicked.connect(lambda: self.export_mesh_edits())
        self.btn_import_edits = QPushButton("Import edits…")
        self.btn_import_edits.setToolTip(
            "Apply a P0 mesh-refine result (visualopenems-mesh-edits JSON) as\n"
            "manual lines. Existing manual edits are kept; duplicates are skipped."
        )
        self.btn_import_edits.clicked.connect(lambda: self.import_mesh_edits())
        row6.addWidget(self.btn_export_edits)
        row6.addWidget(self.btn_import_edits)
        v.addLayout(row6)

        lbl = QLabel(
            "Edit lines here (add / select / remove) — or click in the slice:\n"
            "a click in free space adds a line, a click on a line selects it\n"
            "(Shift+click always adds). Edits are saved in the project and\n"
            "applied after automatic meshing; Build Mesh applies them to the grid.\n"
            "Export/Import edits exchanges them with the P0 mesh-refine workflow."
        )
        lbl.setWordWrap(True)
        lbl.setStyleSheet("color:#666;")
        v.addWidget(lbl)
        return box

    def _on_editor_toggled(self, checked: bool) -> None:
        """Show / hide the editor panel; give it width when shown."""
        if checked and self._port_mode:
            # Mesh-line editing and port placement are mutually exclusive.
            self.set_port_mode(False)
        if self._editor_panel is not None:
            if checked:
                self._editor_panel.setMinimumWidth(280)
                self._editor_panel.setMaximumWidth(16777215)
                self._editor_panel.setVisible(True)
            else:
                self._editor_panel.setMinimumWidth(0)
                self._editor_panel.setMaximumWidth(0)
                self._editor_panel.setVisible(False)
        if self._split is not None:
            total = max(self._split.width(), 1)
            if checked:
                self._split.setSizes([max(total - 330, 200), 330])
            else:
                # Hidden panels must give their width back immediately; Qt
                # otherwise keeps a blank 330 px column until the next resize.
                self._split.setSizes([total, 0])
        if checked:
            self._refresh_editor()
            self._refresh_gap_button()
        else:
            # leaving the editor also drops the line selection/highlight
            self.clear_line_selection()
        QTimer.singleShot(0, self._fit_plot_area)

    def _on_editor_selection(self, *_args) -> None:
        """Remember the highlighted line(s) so the slice can emphasise them."""
        ax = self.cmb_edit_axis.currentText()
        self._selected_lines = [
            (ax, float(it.data(Qt.ItemDataRole.UserRole)))
            for it in self.lst_edit_lines.selectedItems()
        ]
        self._sel_line = self._selected_lines[0] if self._selected_lines else None
        try:
            self._redraw()
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _lines_dict(mesh, attr: str, create: bool = True) -> dict:
        d = getattr(mesh, attr, None)
        if isinstance(d, dict):
            return d
        d = {}
        if create:
            setattr(mesh, attr, d)
        return d

    def _mesh_spec(self):
        proj = getattr(self, "_project", None)
        return getattr(proj, "mesh", None)

    @staticmethod
    def _has(lst, c: float) -> bool:
        return any(abs(float(v) - float(c)) < 1e-6 for v in (lst or []))

    def set_auto_grid(self, auto: dict | None) -> None:
        """Cache the auto grid (per axis, before manual overrides) from a build.

        With it, an editor edit is applied to the EXISTING mesh by re-deriving
        the grid from ``auto`` + the overrides — no easyMesh re-run.
        """
        self._auto_mesh = dict(auto) if auto else None

    def _apply_editor_change(self) -> None:
        """Apply the override set to the CURRENT mesh (no full rebuild)."""
        mesh = self._mesh_spec()
        if mesh is not None and self._csx is not None and self._auto_mesh:
            try:
                from app.meshing.manual_mesh import apply_lines_axis

                g = self._csx.GetGrid()
                adds = self._lines_dict(mesh, "manual_mesh_lines", create=False)
                rems = self._lines_dict(mesh, "manual_mesh_lines_removed", create=False)
                for d, name in enumerate(("x", "y", "z")):
                    base = self._auto_mesh.get(name)
                    if not base:
                        continue
                    new_lines, _ = apply_lines_axis(
                        base,
                        [float(v) for v in adds.get(name, []) or []],
                        [float(v) for v in rems.get(name, []) or []],
                    )
                    g.SetLines(d, [float(v) for v in new_lines])
                # Stored repairs (MeshSpec.mesh_repairs) come after the manual
                # lines in generate_mesh too - keep the live grid consistent.
                from app.meshing.repair import apply_mesh_repairs

                apply_mesh_repairs(self._csx, mesh, None)
                # ... and so do the symmetry planes (cut after the repairs)
                from app.meshing.symmetry import cut_grid

                cut_grid(
                    self._csx,
                    getattr(self._project, "boundary", None),
                    log=lambda _m: None,
                )
            except Exception as e:  # noqa: BLE001
                print(f"mesh editor incremental apply failed: {e}")
        self._refresh_editor()
        try:
            self._redraw()
        except Exception:  # noqa: BLE001
            pass
        self._refresh_gap_button()
        self.mesh_edited.emit()

    # ------------------------------------------------ feature-aware gaps
    def gap_suggestions(self) -> list[GapSuggestion]:
        """Unresolved metal/port gaps and the lines that would resolve them."""
        if self._csx is None or self._coord_system() != "cartesian":
            return []
        mesh = self._mesh_spec()
        try:
            unit_m = float(mesh.unit_to_meters()) if mesh is not None else 1e-3
        except Exception:  # noqa: BLE001
            unit_m = 1e-3
        try:
            return audit_metal_gaps(
                self._csx,
                max_gap_units=DEFAULT_MAX_GAP_M / unit_m,
                lines_per_gap=DEFAULT_LINES_PER_GAP,
                min_spacing_units=DEFAULT_MIN_SPACING_M / unit_m,
            )
        except Exception as exc:  # noqa: BLE001 — never break the viewer
            print(f"mesh gap audit failed: {exc}")
            return []

    def _refresh_gap_button(self) -> None:
        button = getattr(self, "btn_gap_refine", None)
        if button is None:
            return
        gaps = self.gap_suggestions()
        n_lines = sum(len(item.suggested_lines) for item in gaps)
        button.setEnabled(bool(gaps))
        if gaps:
            button.setText(f"Refine metal gaps ({n_lines})…")
            button.setToolTip(
                f"{len(gaps)} critical metal/port gap(s), {n_lines} line(s) suggested.\n"
                "Click to add them as manual mesh lines."
            )
        else:
            button.setText("Refine metal gaps…")
            button.setToolTip("No unresolved metal/port gaps found.")

    def _gap_unit(self) -> tuple[float, str]:
        mesh = self._mesh_spec()
        try:
            unit_m = float(mesh.unit_to_meters()) if mesh is not None else 1e-3
        except Exception:  # noqa: BLE001
            unit_m = 1e-3
        return unit_m, unit_label(unit_m)

    def _refine_metal_gaps(
        self, suggestions: list[GapSuggestion] | None = None
    ) -> int:
        """Add the suggested gap lines as manual mesh lines."""
        mesh = self._mesh_spec()
        if mesh is None or self._csx is None:
            return 0
        gaps = list(suggestions if suggestions is not None else self.gap_suggestions())
        if not gaps:
            return 0
        unit_m, label = self._gap_unit()
        n_lines = sum(len(item.suggested_lines) for item in gaps)
        details = "\n".join(item.describe(label) for item in gaps[:8])
        if len(gaps) > 8:
            details += f"\n… and {len(gaps) - 8} more"
        answer = QMessageBox.question(
            self,
            "Refine metal gaps",
            f"Add {n_lines} mesh line(s) in {len(gaps)} critical metal/port gap(s)?\n\n"
            f"{details}\n\n"
            "The lines are stored as manual mesh lines and applied to the current mesh.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return 0
        adds = self._lines_dict(mesh, "manual_mesh_lines")
        removed = self._lines_dict(mesh, "manual_mesh_lines_removed")
        min_spacing = DEFAULT_MIN_SPACING_M / unit_m
        for item in gaps:
            axis = item.axis_name
            removed[axis] = [
                float(value)
                for value in removed.get(axis, [])
                if not any(
                    abs(float(value) - wanted) < min_spacing
                    for wanted in item.suggested_lines
                )
            ]
        added = apply_gap_suggestions(
            adds, gaps, min_spacing_units=min_spacing
        )
        if added:
            self._apply_editor_change()
            print(f"mesh gap refine: +{added} manual line(s)")
        self._refresh_gap_button()
        return added

    # ------------------------------------------- P0 mesh-edit round-trip
    def _edits_default_dir(self) -> Path:
        base = Path(self.work_dir) if self.work_dir else Path.cwd()
        return base / f"{self.project_name or 'project'}_mesh_edits.json"

    def export_mesh_edits(
        self,
        path: str | Path | None = None,
        *,
        default_dir: str | Path | None = None,
    ) -> Path | None:
        """Write the manual add/remove lines as P0 mesh-edit JSON (mm)."""
        from app.meshing.mesh_edits import export_edits_json

        mesh = self._mesh_spec()
        if mesh is None:
            return None
        if getattr(mesh, "is_cylindrical", False):
            QMessageBox.information(
                self,
                "Export mesh edits",
                "Mesh edits are only available for cartesian meshes.",
            )
            return None
        adds = self._lines_dict(mesh, "manual_mesh_lines", create=False)
        rems = self._lines_dict(
            mesh, "manual_mesh_lines_removed", create=False
        )
        n_add = sum(len(values or []) for values in adds.values())
        n_rem = sum(len(values or []) for values in rems.values())
        if not n_add and not n_rem:
            QMessageBox.information(
                self,
                "Export mesh edits",
                "There are no manual mesh edits to export.\n"
                "Add or remove lines in the Mesh Editor first.",
            )
            return None
        target = Path(path) if path is not None else None
        if target is None:
            if default_dir is not None:
                default = Path(default_dir) / f"{self.project_name or 'project'}_mesh_edits.json"
            else:
                default = self._edits_default_dir()
            selected, _ = QFileDialog.getSaveFileName(
                self,
                "Export mesh edits (JSON)",
                str(default),
                "JSON (*.json)",
            )
            if not selected:
                return None
            target = Path(selected)
        if target.suffix.lower() != ".json":
            target = target.with_suffix(".json")
        try:
            written = export_edits_json(
                adds,
                rems,
                target,
                unit=mesh.drawing_unit,
                coord_system=mesh.coord_system,
                source=self.project_name,
            )
        except Exception as exc:  # noqa: BLE001 — export must never kill the GUI
            QMessageBox.warning(
                self, "Export mesh edits", f"Export failed:\n{exc}"
            )
            return None
        print(f"mesh edits written: {written} (+{n_add}/-{n_rem})")
        return written

    def import_mesh_edits(
        self,
        path: str | Path | None = None,
        *,
        default_dir: str | Path | None = None,
    ) -> dict | None:
        """Merge a P0 mesh-edit JSON into the manual lines and apply it."""
        from app.meshing.mesh_edits import merge_edits, read_edits_json

        mesh = self._mesh_spec()
        if mesh is None:
            return None
        if getattr(mesh, "is_cylindrical", False):
            QMessageBox.information(
                self,
                "Import mesh edits",
                "Mesh edits are only available for cartesian meshes.",
            )
            return None
        source = Path(path) if path is not None else None
        if source is None:
            initial = (
                Path(default_dir)
                if default_dir is not None
                else self._edits_default_dir().parent
            )
            selected, _ = QFileDialog.getOpenFileName(
                self,
                "Import mesh edits (JSON)",
                str(initial),
                "JSON (*.json)",
            )
            if not selected:
                return None
            source = Path(selected)
        try:
            parsed = read_edits_json(source)
        except Exception as exc:  # noqa: BLE001 — bad files get a dialog
            QMessageBox.warning(
                self, "Import mesh edits", f"Import failed:\n{exc}"
            )
            return None
        adds = self._lines_dict(mesh, "manual_mesh_lines")
        rems = self._lines_dict(mesh, "manual_mesh_lines_removed")
        stats = merge_edits(
            adds, rems, parsed, unit=mesh.drawing_unit
        )
        if stats["total_changes"]:
            self._apply_editor_change()
        else:
            self._refresh_editor()
        print(
            f"mesh edits import: +{stats['added']} -{stats['removed']} "
            f"(restored {stats['restored']}, dropped {stats['dropped_adds']}, "
            f"duplicates {stats['duplicates']}) from {source.name}"
        )
        return stats

    def _refresh_editor(self, *_args) -> None:
        if not hasattr(self, "lst_edit_lines"):
            return
        self.lst_edit_lines.blockSignals(True)
        self.lst_edit_lines.clear()
        self._sel_line = None
        self._selected_lines = []
        mesh = self._mesh_spec()
        ax = self.cmb_edit_axis.currentText()
        # constrain the coordinate spin to the domain (no lines outside it)
        _rng = self._domain_range(ax)
        if _rng is not None:
            self.spn_edit_line.setRange(_rng[0], _rng[1])
        else:
            self.spn_edit_line.setRange(-1e6, 1e6)
        built: list[float] = []
        if self._csx is not None:
            try:
                built = sorted(
                    float(v) for v in np.asarray(mesh_lines_from_csx(self._csx)[ax], float)
                )
            except Exception:  # noqa: BLE001
                built = []
        adds = self._lines_dict(mesh, "manual_mesh_lines", create=False).get(ax, []) if mesh else []
        rems = (
            self._lines_dict(mesh, "manual_mesh_lines_removed", create=False).get(ax, [])
            if mesh
            else []
        )
        # Show the *effective* grid: current built lines (from easyMesh) plus
        # pending additions; a removal disappears once the rebuild dropped it.
        vals = sorted(set(built) | {float(v) for v in adds})
        for v in vals:
            if self._has(adds, v):
                prefix, color = "+", "#2e7d32"
            elif self._has(built, v) and self._has(rems, v):
                prefix, color = "−", "#c62828"  # pending removal (still on grid)
            else:
                prefix, color = " ", "#333333"
            item = QListWidgetItem(f"{prefix} {v:.4f}")
            item.setData(Qt.ItemDataRole.UserRole, float(v))
            item.setForeground(QBrush(QColor(color)))
            self.lst_edit_lines.addItem(item)
        self.lst_edit_lines.blockSignals(False)

    def _domain_range(self, axis_name: str) -> tuple[float, float] | None:
        """FDTD domain extent [lo, hi] on one axis, or None if unknown."""
        area = self._grid_area()
        if area is None:
            return None
        idx = _AXIS[axis_name]
        lo, hi = float(area[0][idx]), float(area[1][idx])
        return (lo, hi) if hi > lo else None

    def _clamp_to_domain(self, axis_name: str, c: float) -> float:
        """Keep a new line inside the FDTD domain (no lines outside it)."""
        rng = self._domain_range(axis_name)
        if rng is None:
            return c
        cc = min(max(c, rng[0]), rng[1])
        if abs(cc - c) > 1e-9:
            print(
                f"mesh editor: {c:.4g} is outside the domain "
                f"[{rng[0]:.4g}, {rng[1]:.4g}] on {axis_name} — clamped to {cc:.4g}"
            )
        return cc

    def _editor_add(self, coord: float | None = None) -> None:
        mesh = self._mesh_spec()
        if mesh is None:
            return
        ax = self.cmb_edit_axis.currentText()
        c = float(self.spn_edit_line.value() if coord is None else coord)
        c = self._clamp_to_domain(ax, c)
        self.spn_edit_line.setValue(c)
        adds = self._lines_dict(mesh, "manual_mesh_lines")
        rems = self._lines_dict(mesh, "manual_mesh_lines_removed")
        rems[ax] = [v for v in rems.get(ax, []) if not self._has([c], v)]
        if not self._has(adds.get(ax, []), c):
            adds.setdefault(ax, []).append(c)
        self._refresh_editor()
        self._apply_editor_change()

    def _editor_remove_selected(self) -> None:
        mesh = self._mesh_spec()
        items = self.lst_edit_lines.selectedItems()
        if mesh is None or not items:
            return
        ax = self.cmb_edit_axis.currentText()
        adds = self._lines_dict(mesh, "manual_mesh_lines")
        rems = self._lines_dict(mesh, "manual_mesh_lines_removed")
        for item in items:
            c = float(item.data(Qt.ItemDataRole.UserRole))
            if self._has(adds.get(ax, []), c):
                adds[ax] = [v for v in adds.get(ax, []) if not self._has([c], v)]
            elif not self._has(rems.get(ax, []), c):
                rems.setdefault(ax, []).append(c)
        self._refresh_editor()
        self._apply_editor_change()

    def _editor_restore_selected(self) -> None:
        mesh = self._mesh_spec()
        items = self.lst_edit_lines.selectedItems()
        if mesh is None or not items:
            return
        ax = self.cmb_edit_axis.currentText()
        rems = self._lines_dict(mesh, "manual_mesh_lines_removed")
        for item in items:
            c = float(item.data(Qt.ItemDataRole.UserRole))
            rems[ax] = [v for v in rems.get(ax, []) if not self._has([c], v)]
        self._refresh_editor()
        self._apply_editor_change()

    def _editor_reset(self, axis: str | None) -> None:
        mesh = self._mesh_spec()
        if mesh is None:
            return
        if axis is None:
            axis = self.cmb_edit_axis.currentText()
        for attr in ("manual_mesh_lines", "manual_mesh_lines_removed"):
            d = self._lines_dict(mesh, attr, create=False)
            if axis in d:
                d.pop(axis, None)
        self._refresh_editor()
        self._apply_editor_change()

    def _editor_reset_all(self) -> None:
        mesh = self._mesh_spec()
        if mesh is None:
            return
        mesh.manual_mesh_lines = None
        mesh.manual_mesh_lines_removed = None
        self._refresh_editor()
        self._apply_editor_change()

    def _effective_lines(self, axis_name: str) -> list[float]:
        """Grid lines as shown in the editor list: built (easyMesh) + pending adds."""
        built: list[float] = []
        if self._csx is not None:
            try:
                built = [float(v) for v in np.asarray(mesh_lines_from_csx(self._csx)[axis_name], float)]
            except Exception:  # noqa: BLE001
                built = []
        mesh = self._mesh_spec()
        adds = self._lines_dict(mesh, "manual_mesh_lines", create=False).get(axis_name, []) if mesh else []
        return sorted(set(built) | {float(v) for v in adds})

    def _edge_coords(
        self,
        axis_name: str,
        *,
        other_axis: str | None = None,
        other_val: float | None = None,
        plane_axis: str | None = None,
        plane_val: float | None = None,
    ) -> list[float]:
        """Geometry-edge coordinates on one axis.

        For boxes/cylinders/spheres this is the AABB face.  For polygons and
        extruded polygons the *actual* outline is used (not just the bbox), so
        a click can snap onto a slanted/hexagonal edge.  Polyhedron/STL
        primitives contribute their real triangle edges cut by the current
        slice plane.  When ``other_axis`` / ``other_val`` are given only
        geometry whose cross-section contains that point (plus tolerance)
        contributes.
        """
        idx = _AXIS[axis_name]
        other_idx = _AXIS[other_axis] if other_axis in _AXIS else None
        plane_idx = _AXIS[plane_axis] if plane_axis in _AXIS else None
        other_tol = (
            0.01 * self._axis_span(other_axis)
            if other_axis in _AXIS and other_axis
            else 0.0
        )

        def in_slice(info) -> bool:
            if other_idx is None or other_val is None:
                return True
            lo = float(info.start[other_idx]) - other_tol
            hi = float(info.stop[other_idx]) + other_tol
            return lo <= float(other_val) <= hi

        vals: list[float] = []
        if self._csx is not None:
            try:
                for info in iter_primitive_infos(
                    self._csx,
                    coord_system=self._coord_system(),
                    include_triangles=True,
                ):
                    if not in_slice(info):
                        continue
                    got: list[float] = []
                    triangles = getattr(info, "triangles", None)
                    if triangles is not None and len(triangles):
                        # Exact cross-section of an STL/Polyhedron at the
                        # current slice plane.  Build the triangle-plane
                        # intersection, then evaluate it at the clicked
                        # in-plane coordinate: this also catches slanted
                        # triangle edges, not just their vertices.
                        eps = 1e-9
                        for tri in triangles:
                            points: list = []
                            if plane_idx is not None and plane_val is not None:
                                for a, b in ((0, 1), (1, 2), (2, 0)):
                                    p1, p2 = tri[a], tri[b]
                                    v1 = float(p1[plane_idx])
                                    v2 = float(p2[plane_idx])
                                    d1, d2 = v1 - plane_val, v2 - plane_val
                                    if abs(d1) <= eps:
                                        points.append(p1)
                                    if abs(d2) <= eps:
                                        points.append(p2)
                                    if d1 * d2 < -eps:
                                        t = (plane_val - v1) / (v2 - v1)
                                        points.append(p1 + t * (p2 - p1))
                            else:
                                points.extend(tri)

                            if (
                                other_idx is not None
                                and other_val is not None
                            ):
                                # Intersect each cross-section segment with
                                # other_axis = other_val.
                                for i in range(len(points)):
                                    p1 = points[i]
                                    if abs(
                                        float(p1[other_idx])
                                        - float(other_val)
                                    ) <= eps:
                                        got.append(float(p1[idx]))
                                    for j in range(i + 1, len(points)):
                                        p2 = points[j]
                                        o1 = float(p1[other_idx])
                                        o2 = float(p2[other_idx])
                                        if abs(o2 - o1) <= eps:
                                            continue
                                        if (
                                            min(o1, o2)
                                            <= float(other_val)
                                            <= max(o1, o2)
                                        ):
                                            t = (
                                                float(other_val) - o1
                                            ) / (o2 - o1)
                                            p = p1 + t * (p2 - p1)
                                            got.append(float(p[idx]))
                            else:
                                for p in points:
                                    got.append(float(p[idx]))
                    else:
                        poly_axis = str(getattr(info, "poly_axis", "") or "")
                        if getattr(info, "poly_points", ()) and poly_axis:
                            if poly_axis == axis_name:
                                got.append(float(info.poly_coord))
                                if float(getattr(info, "poly_length", 0.0)) > 0:
                                    got.append(
                                        float(info.poly_coord)
                                        + float(info.poly_length)
                                    )
                            else:
                                # CSXCAD cyclic mapping: normal x -> (y,z),
                                # normal y -> (z,x), normal z -> (x,y).
                                inplane = {
                                    "x": ("y", "z"),
                                    "y": ("z", "x"),
                                    "z": ("x", "y"),
                                }.get(poly_axis, ())
                                if len(inplane) == 2:
                                    has_contour_cut = (
                                        other_axis in inplane
                                        and other_val is not None
                                        and other_axis != axis_name
                                    )
                                    if not has_contour_cut:
                                        # No slice position: offer all
                                        # projected vertices.
                                        if axis_name == inplane[0]:
                                            got.extend(
                                                float(pt[0])
                                                for pt in info.poly_points
                                            )
                                        elif axis_name == inplane[1]:
                                            got.extend(
                                                float(pt[1])
                                                for pt in info.poly_points
                                            )
                                    # Exact contour coordinate at the clicked
                                    # in-plane position (for slanted edges, not
                                    # just the vertices/AABB).
                                    if has_contour_cut:
                                        iu = 0 if axis_name == inplane[0] else 1
                                        iv = 1 - iu
                                        pts = list(info.poly_points)
                                        for p1, p2 in zip(
                                            pts, pts[1:] + pts[:1]
                                        ):
                                            v1, v2 = (
                                                float(p1[iv]),
                                                float(p2[iv]),
                                            )
                                            u1, u2 = (
                                                float(p1[iu]),
                                                float(p2[iu]),
                                            )
                                            if (
                                                min(v1, v2)
                                                <= float(other_val)
                                                <= max(v1, v2)
                                            ):
                                                if abs(v2 - v1) > 1e-12:
                                                    t = (
                                                        float(other_val) - v1
                                                    ) / (v2 - v1)
                                                    got.append(
                                                        u1 + t * (u2 - u1)
                                                    )
                                                else:
                                                    got.append(u1)
                        if not got and getattr(info, "line_points", ()):
                            # Wire/curve: offer the authored polyline points.
                            got.extend(
                                float(pt[idx]) for pt in info.line_points
                            )
                        if not got:
                            try:
                                got = [
                                    float(info.start[idx]),
                                    float(info.stop[idx]),
                                ]
                            except Exception:  # noqa: BLE001
                                got = []
                    vals.extend(got)
            except Exception:  # noqa: BLE001
                pass
        for p in self._ports:
            st = getattr(p, "start", None) or (p.get("start") if isinstance(p, dict) else None)
            sp = getattr(p, "stop", None) or (p.get("stop") if isinstance(p, dict) else None)
            for v in (st, sp):
                if not v:
                    continue
                try:
                    if other_idx is not None and other_val is not None:
                        o = float(v[other_idx])
                        if not (
                            float(other_val) - other_tol
                            <= o
                            <= float(other_val) + other_tol
                        ):
                            continue
                    vals.append(float(v[idx]))
                except Exception:  # noqa: BLE001
                    continue
        return sorted({round(v, 9) for v in vals})

    def _snap_to_edge(
        self,
        axis_name: str,
        val: float,
        band_frac: float = 0.01,
        *,
        min_band: float = 0.0,
        span_override: float | None = None,
        other_axis: str | None = None,
        other_val: float | None = None,
        plane_axis: str | None = None,
        plane_val: float | None = None,
    ) -> float:
        """Snap ``val`` to the nearest nearby geometry edge within a band."""
        edges = self._edge_coords(
            axis_name,
            other_axis=other_axis,
            other_val=other_val,
            plane_axis=plane_axis,
            plane_val=plane_val,
        )
        if not edges:
            return val
        if span_override is not None and float(span_override) > 0.0:
            span = float(span_override)
        else:
            span = self._axis_span(axis_name)
        frac = max(0.0, float(band_frac))
        band = frac * span if span > 0 else 0.0
        if frac > 0.0:
            band = max(band, max(0.0, float(min_band)))
        else:
            band = 0.0
        e = min(edges, key=lambda c: abs(c - val))
        return e if (band > 0.0 and abs(e - val) <= band) else val

    def set_snap_sensitivity(
        self,
        band_frac: float,
        min_band: float = 0.0,
        use_view: bool | None = None,
    ) -> None:
        """Set the Mesh-Editor edge-snap sensitivity.

        ``band_frac`` is the fraction of the reference span around the click
        that may snap; ``min_band`` is an absolute minimum in drawing units so
        the band stays usable in domain-relative mode.  ``use_view`` selects
        the reference span: ``True`` = currently visible axis (constant on
        screen at any zoom), ``False`` = full simulation domain.  A
        ``band_frac`` of 0 turns snapping off.
        """
        try:
            frac = max(0.0, float(band_frac))
        except (TypeError, ValueError):
            frac = 0.0
        try:
            minimum = max(0.0, float(min_band))
        except (TypeError, ValueError):
            minimum = 0.0
        if frac <= 0.0:
            minimum = 0.0
        view_relative = (
            bool(self._snap_use_view) if use_view is None else bool(use_view)
        )
        if (
            abs(frac - self._snap_band_frac) < 1e-12
            and abs(minimum - self._snap_min_band) < 1e-12
            and view_relative == self._snap_use_view
        ):
            return
        self._snap_band_frac = frac
        self._snap_min_band = minimum
        self._snap_use_view = view_relative
        self.snap_sensitivity_changed.emit(frac, minimum, view_relative)

    def snap_sensitivity(self) -> tuple[float, float]:
        """Current ``(band fraction, absolute minimum)`` snap sensitivity."""
        return self._snap_band_frac, self._snap_min_band

    def snap_sensitivity_mode(self) -> bool:
        """True when the snap band follows the visible zoom (default)."""
        return self._snap_use_view

    def _select_row_for(self, coord: float) -> None:
        for i in range(self.lst_edit_lines.count()):
            v = float(self.lst_edit_lines.item(i).data(Qt.ItemDataRole.UserRole))
            if abs(v - coord) < 1e-6:
                self.lst_edit_lines.setCurrentRow(i)
                return

    def select_manual_line(self, axis: str, coords: list[float]) -> bool:
        """Open the Mesh editor on ``axis`` and select a line at ``coords``.

        Used by the critical-cell "go to source" action when the cell was
        forced by a manual line.  Returns True when a matching editor row was
        selected (False when the line is not part of the current grid).
        """
        axis = str(axis).lower()
        if axis not in ("x", "y", "z"):
            return False
        self.chk_editor.setChecked(True)
        self.cmb_edit_axis.setCurrentText(axis)
        self._refresh_editor()
        for coord in coords or []:
            try:
                value = float(coord)
            except (TypeError, ValueError):
                continue
            for i in range(self.lst_edit_lines.count()):
                try:
                    row_value = float(
                        self.lst_edit_lines.item(i).data(
                            Qt.ItemDataRole.UserRole
                        )
                    )
                except (TypeError, ValueError):
                    continue
                tol = 1e-9 + 1e-6 * max(1.0, abs(value))
                if abs(row_value - value) <= tol:
                    self.lst_edit_lines.setCurrentRow(i)
                    return True
        return False

    def _is_line_selected(self, axis: str, coord: float) -> bool:
        """True when this (axis, coordinate) is one of the highlighted lines."""
        return any(
            str(a) == str(axis) and abs(float(c) - float(coord)) < 1e-6
            for a, c in (self._selected_lines or [])
        )

    def clear_line_selection(self) -> None:
        """Drop the mesh-line selection (editor rows + slice highlight).

        The editor list owns the selection: clearing it triggers
        :meth:`_on_editor_selection`, which empties ``_selected_lines`` and
        redraws the slice without the highlight.
        """
        if hasattr(self, "lst_edit_lines"):
            self.lst_edit_lines.clearSelection()
        self._selected_lines = []
        self._sel_line = None

    # ----------------------------------------- object display (Mesh Viewer)
    def _object_display(self, name: str) -> dict:
        """Display settings of a project object (defaults when none are set)."""
        store = getattr(self._project, "object_display", None) if self._project else None
        raw = store.get(name) if isinstance(store, dict) else None
        return normalize_display(raw)

    @staticmethod
    def _primitive_built(pr: dict) -> bool:
        """False for stl primitives whose mesh file is gone (dropped by the run)."""
        if str(pr.get("kind", "")) != "stl":
            return True
        path = pr.get("path") or pr.get("mesh_path") or ""
        return bool(path) and Path(path).exists()

    def _display_map(self, infos) -> dict[int, dict]:
        """Map every drawn CSX primitive onto its object's display settings.

        The build groups the project primitives into one CSX property per
        material (info names ``<material>#<index>``). Walking the project
        primitives in list order and the infos in property order therefore
        assigns each drawn primitive to the object it came from — independent
        of the material grouping. Two properties can share a name (an old
        recorded run), so the primitives are keyed by identity, not by name.
        """
        queues: dict[str, list[dict]] = {}
        for pr in self._primitives or []:
            if not self._primitive_built(pr):
                continue  # the run script drops stl primitives with a missing mesh
            mat = str(pr.get("material") or "copper")
            queues.setdefault(mat, []).append(pr)
        out: dict[int, dict] = {}
        for info in infos:
            if self._is_port_artifact(info.kind, info.name):
                continue  # ports are drawn separately and never styled
            mat = str(info.name).rsplit("#", 1)[0]
            queue = queues.get(mat)
            if not queue:
                continue  # object of a recorded run that is not in the project
            pr = queue.pop(0)
            out[id(info)] = self._object_display(str(pr.get("name") or ""))
        return out

    def _info_display(self, info) -> dict:
        """Display settings of one drawn CSX primitive (defaults when unknown)."""
        disp = self._scene_display.get(id(info))
        return disp if isinstance(disp, dict) else normalize_display(None)

    def _info_hidden(self, info) -> bool:
        """True when the object behind this CSX primitive is switched invisible."""
        disp = self._scene_display.get(id(info))
        return disp is not None and not display_visible(disp)

    def _object_color(
        self,
        kind: str,
        name: str,
        display: dict | None = None,
    ) -> tuple[float, float, float, float]:
        """Face RGBA: per-object colour/transparency or the per-kind default."""
        disp = display if isinstance(display, dict) else normalize_display(None)
        base = default_color_for(kind, name)
        rgb = display_rgb(disp)
        if rgb is None:
            rgb = base[:3]
        return (rgb[0], rgb[1], rgb[2], display_alpha(disp))

    @staticmethod
    def _object_edge(
        color: tuple[float, float, float, float], min_alpha: float = 0.85
    ) -> tuple[float, float, float, float]:
        """Outline colour: same RGB, but never as faint as the fill."""
        return (color[0], color[1], color[2], max(min_alpha, color[3]))

    def refresh_view(self) -> None:
        """Redraw the current view from the current mesh data, same zoom/pan.

        The mesh-line selection is undone (see :meth:`clear_line_selection`) and
        the editor list is rebuilt, so externally changed lines show up.
        """
        try:
            self._refresh_editor()  # also clears _selected_lines / _sel_line
        except Exception as e:  # noqa: BLE001
            print(f"mesh viewer refresh (editor) error: {e}")
        self._selected_lines = []
        self._sel_line = None
        try:
            self._redraw()  # keeps the zoom while the view type is unchanged
        except Exception as e:  # noqa: BLE001
            print(f"mesh viewer refresh error: {e}")

    def fit_if_stale(self) -> bool:
        """Fit only when the current view is far larger than the mesh domain.

        Called when the Mesh Viewer tab is opened, so a zoom left over from a
        much larger project does not hide the current mesh.  A normal zoom is
        left untouched.
        """
        state = {"slice": self._figure_limits(self.fig_slice)}
        if not self._view_is_stale(state, self._csx):
            return False
        self.home_view()
        return True

    def _fit_plot_area(self) -> None:
        """Give a hidden Mesh-editor panel's space back to the plot."""
        if self._split is not None:
            total = max(self._split.width(), 1)
            if self._editor_panel is None or self._editor_panel.isHidden():
                if self._editor_panel is not None:
                    self._editor_panel.setMinimumWidth(0)
                    self._editor_panel.setMaximumWidth(0)
                self._split.setSizes([total, 0])
        self.sync_canvas()

    def sync_canvas(self) -> None:
        """Force the figures to the live canvas size after a layout change.

        Qt sometimes delivers the final resize after the first draw (tab
        switch, log hide/show, maximize).  Without this the axes can keep the
        size of the previous, smaller layout and leave large empty margins.
        """
        for canvas in (self.canvas_slice, self.canvas_cells):
            if canvas is None:
                continue
            try:
                fig = canvas.figure
                width, height = _canvas_figure_size(canvas)
                if width <= 0.5 or height <= 0.5:
                    continue
                fig.set_size_inches(width, height, forward=False)
                canvas._tight_rect = None
                fig.tight_layout()
                canvas.draw_idle()
            except Exception as e:  # noqa: BLE001 - never block the viewer
                print(f"mesh viewer canvas sync failed: {e}")

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        QTimer.singleShot(0, self._fit_plot_area)

    def home_view(self) -> None:
        """Reset zoom/pan of the current viewer (toolbar home, menu, dblclick)."""
        # _redraw() deliberately preserves the old axes limits for the same
        # view.  Dropping the view signature makes it build fresh, autoscaled
        # axes instead; this is the reliable reset even after a CSX rebuild.
        self._drawn_view = None
        self._redraw()
        for fig, canvas in (
            (self.fig_slice, self.canvas_slice),
            (self.fig_cells, self.canvas_cells),
        ):
            if fig is None:
                continue
            for ax in fig.axes:
                try:
                    ax.relim()
                    ax.autoscale_view()
                except Exception:  # noqa: BLE001
                    pass
            if canvas is not None:
                canvas.draw_idle()

    def _axis_span(self, axis_name: str) -> float:
        area = get_sim_area(self._csx) if self._csx is not None else None
        idx = {"x": 0, "y": 1, "z": 2}[axis_name]
        if area is not None:
            lo, hi = self._axis_limits(area, idx)
            if hi > lo:
                return float(hi - lo)
        lines = self._effective_lines(axis_name)
        return float(max(lines) - min(lines)) if len(lines) >= 2 else 0.0

    def _handle_slice_click(self, event, shift: bool) -> None:
        """A left click on the slice: select a line in a narrow band, else add."""
        # Mesh lines are an editor action only: with the editor off, clicks
        # must not add / select / delete grid lines.
        if not self.chk_editor.isChecked():
            return
        view = _slice_key(self.cmb_view.currentText())
        if view is None:
            return
        ax_a, ax_b, _normal = _SLICE_AXES[view]
        axis = self.cmb_edit_axis.currentText()
        if axis not in (ax_a, ax_b):
            axis = ax_a  # the editor axis is the slice normal -> use an in-plane one
            self.cmb_edit_axis.setCurrentText(axis)
        val = event.xdata if axis == ax_a else event.ydata
        if val is None:
            return
        val = float(val)
        # Default: BOTH the existing-line selection band and the geometry-edge
        # snap band use the VISIBLE axis span, so their screen width does not
        # change with zoom.  Domain-relative mode remains in the right-click
        # menu for the old behaviour.
        span_override = None
        if self._snap_use_view:
            try:
                lim = (
                    event.inaxes.get_xlim()
                    if axis == ax_a
                    else event.inaxes.get_ylim()
                )
                span_override = abs(float(lim[1]) - float(lim[0]))
            except Exception:  # noqa: BLE001 - fall back to the domain
                span_override = None
        _ref_span = (
            float(span_override)
            if span_override is not None and float(span_override) > 0.0
            else self._axis_span(axis)
        )
        # Snap to an existing line only within a NARROW band (0.6 % of the
        # reference span) -> selects it; anywhere else adds a new line. Shift
        # bypasses it.
        if not shift:
            lines = self._effective_lines(axis)
            if lines:
                arr = np.asarray(lines, float)
                j = int(np.argmin(np.abs(arr - val)))
                band = 0.006 * _ref_span
                if band > 0.0 and abs(float(arr[j]) - val) <= band:
                    coord = float(arr[j])
                    if self._is_line_selected(axis, coord):
                        self.clear_line_selection()  # clicking it again deselects
                    else:
                        self._select_row_for(coord)
                    return
        # Snap a newly added line onto a geometry edge when the click is near one.
        other_axis = ax_b if axis == ax_a else ax_a
        other_val = event.ydata if axis == ax_a else event.xdata
        val = self._snap_to_edge(
            axis,
            val,
            band_frac=self._snap_band_frac,
            min_band=0.0 if self._snap_use_view else self._snap_min_band,
            span_override=span_override,
            other_axis=other_axis,
            other_val=other_val,
            plane_axis=_normal,
            plane_val=float(self.spn_plane.value()),
        )
        self._editor_add(val)

    def _add_snap_sensitivity_menu(self, menu):
        """Add the checkable "Snap sensitivity" presets to a context menu.

        Returns ``{QAction: payload}`` so the caller can apply the selected
        entry after ``menu.exec()``.  Presets use
        ``(band_fraction, minimum_band)``; the zoom-mode toggle uses
        ``("mode", None)``.
        """
        sub = menu.addMenu("Snap sensitivity")
        sub.setEnabled(bool(self.chk_editor.isChecked()))
        sub.setToolTip(
            "Mesh-editor edge snapping: how close a click must be to a geometry\n"
            "edge. Zoom-relative (default) uses a fraction of the VISIBLE axis\n"
            "span, so the band stays the same width on screen at every zoom.\n"
            "Turn it off to use the full simulation domain instead. Port mode\n"
            "never snaps. Enable Mesh editor to change this."
        )
        act_view = sub.addAction("Zoom-relative (default)")
        act_view.setCheckable(True)
        act_view.setChecked(bool(self._snap_use_view))
        act_view.setToolTip(
            "Default: snap band = percentage of the currently visible slice\n"
            "axis. Zooming in/out keeps the band at the same screen width.\n"
            "Off: use the full simulation domain (old behaviour)."
        )
        sub.addSeparator()
        presets = (
            ("Off", 0.0, 0.0, "Do not snap new mesh lines to geometry edges."),
            (
                "Fine (0.5 %)",
                0.005,
                0.0,
                "Precise: only clicks very close to an edge snap.",
            ),
            (
                "Normal (1 %)",
                0.01,
                0.0,
                "Default: 1 % of the selected span (visible view by default).",
            ),
            (
                "Wide (2.5 %)",
                0.025,
                0.05,
                "Easier snapping: 2.5 % of the span; domain mode also keeps\n"
                "an absolute minimum of 0.05 mm.",
            ),
            (
                "Very wide (5 %)",
                0.05,
                0.10,
                "Easiest snapping: 5 % of the span; domain mode also keeps\n"
                "an absolute minimum of 0.1 mm.",
            ),
        )
        actions = {act_view: ("mode", None)}
        for label, frac, min_band, tip in presets:
            act = sub.addAction(label)
            act.setCheckable(True)
            act.setChecked(
                abs(self._snap_band_frac - frac) < 1e-12
                and abs(self._snap_min_band - min_band) < 1e-12
            )
            act.setToolTip(tip)
            actions[act] = (frac, min_band)
        return actions

    def _show_context_menu(self, event=None) -> None:
        """Right-click menu on the plot area (editor toggle + pop-out)."""
        menu = QMenu(self)
        act_editor = menu.addAction("Mesh editor")
        act_editor.setCheckable(True)
        act_editor.setChecked(bool(self.chk_editor.isChecked()))
        act_editor.setToolTip(
            "Show the manual mesh-line editor (turns Port mode off)."
        )
        act_mesh = menu.addAction("Mesh grid")
        act_mesh.setCheckable(True)
        act_mesh.setChecked(bool(self.chk_mesh.isChecked()))
        act_mesh.setToolTip(
            "Draw the mesh grid in the slice plots.\n"
            "Opacity / line width: Grid strength below."
        )
        grid_menu = menu.addMenu("Grid strength")
        grid_menu.setToolTip(
            "Opacity and line width of the mesh grid lines.\n"
            "Selecting a value also enables Mesh grid."
        )
        grid_actions = {}
        for pct in (0, 10, 20, 30, 35, 40, 50, 60, 70, 80, 90, 100):
            label = f"{pct} %" + (" (default)" if pct == 35 else "")
            act = grid_menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(int(self.slider_mesh.value()) == pct)
            grid_actions[act] = pct
        act_geom = menu.addAction("Geometry")
        act_geom.setCheckable(True)
        act_geom.setChecked(bool(self.chk_geom.isChecked()))
        act_geom.setToolTip("Draw primitives and imported CAD in the slice plots.")
        act_ports = menu.addAction("Ports")
        act_ports.setCheckable(True)
        act_ports.setChecked(bool(self.chk_ports.isChecked()))
        act_ports.setToolTip("Draw the ports in the slice plots.")
        act_nf2ff = menu.addAction("NF2FF")
        act_nf2ff.setCheckable(True)
        act_nf2ff.setChecked(bool(self.chk_nf2ff.isChecked()))
        act_nf2ff.setToolTip("Draw the NF2FF box in the slice plots.")
        menu.addSeparator()
        act_port = menu.addAction("Port mode (click in a slice to place)")
        act_port.setCheckable(True)
        act_port.setChecked(bool(self._port_mode))
        act_port.setToolTip(
            "Left-click anywhere in a slice view (XY/XZ/YZ) to place a port at\n"
            "exactly those coordinates (no snapping): a red dot marks the spot\n"
            "and the port dialog opens with the computed box prefilled.\n"
            "Turns Mesh editor off. The port runs into the screen (slice normal)\n"
            "from the bottom face of the clicked metal to the top face of the next\n"
            "metal surface - that length is found automatically. Type, width and\n"
            "MSL axes are set in the Port dialog after the click."
        )
        snap_actions = self._add_snap_sensitivity_menu(menu)
        # What the click places is chosen in the Port dialog (type / width /
        # axes); the right-click menu stays focused on mode switches.
        n_crit = self.critical_count()
        act_crit = menu.addAction(f"Mark critical cells ({n_crit})")
        act_crit.setCheckable(True)
        act_crit.setChecked(bool(self._critical_on))
        act_crit.setEnabled(n_crit > 0)
        act_crit.setToolTip(
            "Show the cells that cost runtime — the ones that set the timestep:\n"
            "cells below the requested min cell size, extremely small cells and\n"
            "the engine's smallest-timestep cell. Consecutive cells are merged\n"
            "into one region. Drawn as dashed outlines in the slice views (so the\n"
            "grid stays visible) and as bands in the Cell-sizes plots.\n"
            "Neighbour grading jumps and too-large cells stay in the mesh report.\n"
            "Off by default: the count next to the entry tells you whether there\n"
            "is anything to look at before you switch the overlay on."
        )
        crit_actions = self._critical_menu(menu, event)
        gap_items = self.gap_suggestions()
        n_gap_lines = sum(len(item.suggested_lines) for item in gap_items)
        gap_label = (
            f"Refine metal gaps ({n_gap_lines})…"
            if gap_items
            else "Refine metal gaps…"
        )
        act_gaps = menu.addAction(gap_label)
        act_gaps.setEnabled(bool(gap_items))
        act_gaps.setToolTip(
            "Find metal/port gaps that the current mesh does not resolve yet and\n"
            "add the suggested lines as manual mesh lines.\n"
            "Includes LumpedElement/Excitation/MSLPort boxes and polygons,\n"
            "cylinders and polyhedra - not just axis-aligned boxes."
        )
        act_pop = menu.addAction("Pop-out viewer…")
        menu.addSeparator()
        n_sel = len(getattr(self, "_selected_lines", []) or [])
        del_label = "Delete selected line(s)"
        if n_sel:
            del_label += f" ({n_sel})"
        act_del = menu.addAction(del_label)
        act_del.setEnabled(n_sel > 0 and bool(self.chk_editor.isChecked()))
        act_del.setToolTip(
            "Remove the selected line(s) from the mesh (like Del).\n"
            "Enable 'Mesh editor' to edit mesh lines."
        )
        menu.addSeparator()
        act_refresh = menu.addAction("Refresh view (keep zoom)")
        act_refresh.setToolTip(
            "Redraw the current view from the current mesh data.\n"
            "View, zoom and pan stay as they are; the mesh-line selection is\n"
            "dropped (like clicking the selected line again)."
        )
        act_home = menu.addAction("Reset / Home view")
        chosen = menu.exec(QCursor.pos())
        if chosen is act_editor:
            self.chk_editor.setChecked(not self.chk_editor.isChecked())
        elif chosen is act_mesh:
            self.chk_mesh.setChecked(not self.chk_mesh.isChecked())
        elif chosen in grid_actions:
            self.slider_mesh.setValue(int(grid_actions[chosen]))
            if not self.chk_mesh.isChecked():
                self.chk_mesh.setChecked(True)
        elif chosen is act_geom:
            self.chk_geom.setChecked(not self.chk_geom.isChecked())
        elif chosen is act_ports:
            self.chk_ports.setChecked(not self.chk_ports.isChecked())
        elif chosen is act_nf2ff:
            self.chk_nf2ff.setChecked(not self.chk_nf2ff.isChecked())
        elif chosen is act_port:
            self.set_port_mode(not self._port_mode)
        elif chosen is act_crit:
            self.set_critical_enabled(not self._critical_on)
        elif chosen in snap_actions:
            payload = snap_actions[chosen]
            if payload[0] == "mode":
                self.set_snap_sensitivity(
                    self._snap_band_frac,
                    self._snap_min_band,
                    not self._snap_use_view,
                )
            else:
                self.set_snap_sensitivity(*payload)
        elif chosen in crit_actions:
            action = str(crit_actions[chosen])
            if action.startswith("penalty:"):
                try:
                    self.set_critical_threshold(float(action.split(":", 1)[1]))
                except ValueError:
                    pass
            else:
                self._on_critical_action(action, self._critical_near(event))
        elif chosen is act_gaps:
            self._refine_metal_gaps(gap_items)
        elif chosen is act_pop:
            self._on_popout()
        elif chosen is act_del:
            self._editor_remove_selected()
        elif chosen is act_refresh:
            self.refresh_view()
        elif chosen is act_home:
            self.home_view()

    def _on_slice_click(self, event) -> None:
        """Slice click: right = menu; left = add a line / select one on a line."""
        try:
            if event.button == 3:
                self._show_context_menu(event)
                return
            if event.button != 1 or event.inaxes is None:
                return
            if getattr(self.toolbar_slice, "mode", ""):
                return  # pan/zoom active — leave the click to the toolbar
            # A double-click resets the view; count it as one click, not two adds.
            now = time.monotonic()
            if now - getattr(self, "_last_click_t", 0.0) < 0.25:
                self._last_click_t = now
                return
            self._last_click_t = now
            if self._port_mode:
                self._place_port_at(event)  # port mode: no line snapping
                return
            self._handle_slice_click(event, shift=(event.key == "shift"))
        except Exception as e:  # noqa: BLE001 — never crash on a stray click
            print(f"mesh editor click error: {e}")

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt override)
        """Del / Backspace on the editor list removes the selected line(s)."""
        if obj is getattr(self, "lst_edit_lines", None) and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
                self._editor_remove_selected()
                return True
        if obj is self.slider and event.type() in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseMove,
            QEvent.Type.MouseButtonRelease,
        ):
            # remember Ctrl for the valueChanged() that follows this event
            mods = event.modifiers()
            if mods != self._slider_mods:
                self._slider_mods = mods
                self._update_plane_info()
        return super().eventFilter(obj, event)

    def _on_toggle_maximize(self) -> None:
        """Ask the main window to hide/show the log panel for a taller plot."""
        handler = getattr(self.window(), "toggle_mesh_viewer_maximized", None)
        if handler is None:
            return
        try:
            maximized = bool(handler())
        except Exception as e:  # noqa: BLE001 - never block the viewer
            print(f"mesh viewer maximize failed: {e}")
            return
        self.btn_maximize.setText("Restore" if maximized else "Maximize")

    def _on_popout(self) -> None:
        """Open a large, maximized detached window with the current scene."""
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Mesh Viewer — {self.project_name}")
        screen = self.screen()
        if screen is None:
            from PySide6.QtWidgets import QApplication

            screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            dlg.resize(int(geo.width() * 0.92), int(geo.height() * 0.90))
        else:
            dlg.resize(1600, 1000)
        lay = QVBoxLayout(dlg)
        host = MeshGeometryViewer(work_dir=self.work_dir, parent=dlg)
        host.scratch_dir = self.scratch_dir
        host.set_project_name(self.project_name)
        host.set_project_context(
            project=self._project,
            primitives=self._primitives,
            ports=self._ports,
            nf2ff=self._nf2ff,
        )
        lay.addWidget(host, 1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(dlg.reject)
        bb.accepted.connect(dlg.accept)
        lay.addWidget(bb)
        # copy live CSX into the pop-out viewer
        if self._csx is not None:
            host.set_csx(self._csx)
        dlg.showMaximized()
        dlg.exec()

    def _recreate_canvases(self) -> None:
        """Drop old Figure/Canvas/Toolbar widgets and build fresh ones.

        NavigationToolbar keeps artist references; openEMS in the same process
        can invalidate them. Recreating avoids hard crashes on the 2nd mesh build.
        """
        # --- slice canvas ---
        if self.canvas_slice is not None:
            try:
                self.slice_layout.removeWidget(self.toolbar_slice)
                self.slice_layout.removeWidget(self.canvas_slice)
                self.toolbar_slice.deleteLater()
                self.canvas_slice.deleteLater()
            except Exception:  # noqa: BLE001
                pass
        # tight_layout is applied explicitly at the end of each draw so the
        # slice can reserve a fixed strip for the legend (outside the axes).
        self.fig_slice = Figure(figsize=(10, 7))
        self.canvas_slice = ResponsiveCanvas(self.fig_slice, self.slice_host)
        self.toolbar_slice = MeshNavigationToolbar(
            self.canvas_slice, self, home_cb=self.home_view
        )
        self.slice_layout.addWidget(self.toolbar_slice)
        self.slice_layout.addWidget(self.canvas_slice, 1)
        bind_wheel_zoom(self.canvas_slice)
        self.canvas_slice._home_cb = self.home_view
        try:
            self.canvas_slice.mpl_connect("button_press_event", self._on_slice_click)
        except Exception:  # noqa: BLE001
            pass
        # fresh canvases -> no zoom to preserve for the next redraw
        self._drawn_view = None

        # --- cells canvas ---
        if self.canvas_cells is not None:
            try:
                self.cells_layout.removeWidget(self.toolbar_cells)
                self.cells_layout.removeWidget(self.canvas_cells)
                self.toolbar_cells.deleteLater()
                self.canvas_cells.deleteLater()
            except Exception:  # noqa: BLE001
                pass
        self.fig_cells = Figure(figsize=(10, 5))
        self.canvas_cells = ResponsiveCanvas(self.fig_cells, self.cells_host)
        self.toolbar_cells = MeshNavigationToolbar(
            self.canvas_cells, self, home_cb=self.home_view
        )
        self.cells_layout.addWidget(self.toolbar_cells)
        self.cells_layout.addWidget(self.canvas_cells, 1)
        bind_wheel_zoom(self.canvas_cells)
        self.canvas_cells._home_cb = self.home_view

    # ----------------------------------------------------------- data input
    def set_csx(self, csx, keep_view: bool = False) -> None:
        """Store CSX, recreate canvases, and refresh all plots.

        ``keep_view`` preserves the current view type, slice plane and zoom
        across the canvas rebuild (used by the automatic background mesh
        rebuild so an edit does not reset what the user is looking at).
        """
        state = (
            self._capture_view_state()
            if keep_view and not self._fit_next
            else None
        )
        self._csx = csx
        if state is not None and self._view_is_stale(state, csx):
            # Old zoom from a much larger/different project: fit this mesh.
            state = None
        self._fit_next = False
        # a freshly built CSX already carries the current boundary/air margin
        self._domain_override = None
        self._mesh_outdated_reason = ""
        try:
            self._recreate_canvases()
            if state is not None:
                self._restore_view_state(state)
            else:
                self._refresh()
            self._update_controls_enabled()
            self._refresh_editor()
            self._refresh_gap_button()
        except Exception as e:  # noqa: BLE001 — never crash the GUI on redraw
            print(f"mesh viewer set_csx refresh error: {e}")

    def _capture_view_state(self) -> dict:
        """Snapshot the visible view (type, plane, zoom) across a rebuild."""
        return {
            "view": self.cmb_view.currentText(),
            "plane": float(self.spn_plane.value()),
            "slice": self._figure_limits(self.fig_slice),
            "cells": self._figure_limits(self.fig_cells),
        }

    @staticmethod
    def _view_is_stale(state: dict, csx) -> bool:
        """True when a saved zoom is much larger than the new mesh domain.

        A view carried over from another project can shrink a small antenna to
        a dot in a huge empty plot.  Keep normal zoom/pan, but drop a view that
        is more than 3x wider or taller than the new domain.
        """
        if not state or csx is None:
            return False
        try:
            area = get_sim_area(csx)
            if area is None:
                return False
            (x0, x1), (y0, y1) = state["slice"][0]
            view_x = abs(float(x1) - float(x0))
            view_y = abs(float(y1) - float(y0))
            dom_x = abs(float(area[1][0]) - float(area[0][0]))
            dom_y = abs(float(area[1][1]) - float(area[0][1]))
        except (KeyError, IndexError, TypeError, ValueError):
            return False
        if min(view_x, view_y, dom_x, dom_y) <= 0.0:
            return False
        return view_x > 3.0 * dom_x or view_y > 3.0 * dom_y

    def _restore_view_state(self, state: dict) -> None:
        """Re-apply a :meth:`_capture_view_state` snapshot after set_csx()."""
        self.cmb_view.blockSignals(True)
        self.cmb_view.setCurrentText(state.get("view", "XY slice"))
        self.cmb_view.blockSignals(False)
        self.spn_plane.blockSignals(True)
        self.spn_plane.setValue(float(state.get("plane", 0.0)))
        self.spn_plane.blockSignals(False)
        self._update_plane_range(reset=False)
        self._update_info()
        view = state.get("view", "XY slice")
        key = _slice_key(view)
        try:
            if key is not None:
                self.plot_tabs.setCurrentIndex(0)
                self._draw_slice(key)
            elif view == "Overview":
                self.plot_tabs.setCurrentIndex(0)
                self._draw_overview()
            else:
                self.plot_tabs.setCurrentIndex(1)
                self._draw_cells()
            self._drawn_view = view
        except Exception as e:  # noqa: BLE001
            print(f"mesh viewer restore view error: {e}")
        self._apply_figure_limits(self.fig_slice, state.get("slice"))
        self._apply_figure_limits(self.fig_cells, state.get("cells"))
        for c in (self.canvas_slice, self.canvas_cells):
            if c is not None:
                c.draw_idle()

    def set_project_name(self, name: str) -> None:
        """Show the current project name and fit the view on a project change."""
        new_name = str(name or "").strip() or "Untitled"
        if new_name != self.project_name:
            # A zoom/pan from the previous project is meaningless here.
            self._fit_next = True
            self._drawn_view = None
        self.project_name = new_name
        if hasattr(self, "lbl_project"):
            self.lbl_project.setText(f"Project: {self.project_name}")

    def set_project_context(
        self,
        project=None,
        primitives: list[dict] | None = None,
        ports: list | None = None,
        nf2ff=None,
    ) -> None:
        """Optional: Project model + primitive dicts for richer overlay."""
        self._project = project
        self._primitives = list(primitives or [])
        self._ports = list(ports or [])
        self._nf2ff = nf2ff
        # Do NOT redraw here — caller should follow with set_csx() for a new CSX.
        # Redrawing with a stale CSX while the caller is replacing it can crash.

    def set_primitives(self, primitives: list[dict] | None = None) -> None:
        """Update only the project primitive dicts (no CSX/mesh swap, no redraw).

        Tree selection must work for geometry added/edited after the last
        Build Mesh; :meth:`_project_highlight_boxes` uses these dicts when the
        built CSX does not contain the object (yet).
        """
        self._primitives = list(primitives or [])

    def set_nf2ff(self, nf2ff=None) -> None:
        """Update the NF2FF overlay in place (after Fit/Edit NF2FF) and redraw.

        Only the box changed — the CSX/mesh stay valid, so a plain redraw is safe.
        """
        self._nf2ff = nf2ff
        try:
            self._redraw()
        except Exception as e:  # noqa: BLE001 — never crash the GUI on redraw
            print(f"mesh viewer nf2ff update error: {e}")

    def set_domain_area(self, area) -> None:
        """Redraw the domain outline without rebuilding mesh/CSX.

        Used when Simulation Parameters change the air margin / boundary: the
        still-loaded mesh keeps its grid, but the black dashed domain box, the
        plane range and the domain readout follow the new values immediately.
        Pass ``None`` to drop the override and use the CSX/cached domain again.
        """
        if area is None:
            self._domain_override = None
        else:
            try:
                lo = [float(v) for v in area[0]]
                hi = [float(v) for v in area[1]]
                if len(lo) != 3 or len(hi) != 3 or any(
                    hi[i] <= lo[i] for i in range(3)
                ):
                    raise ValueError("domain box must be a non-empty 3D box")
                new = (lo, hi)
            except Exception as e:  # noqa: BLE001 — never break the viewer
                print(f"mesh viewer domain update ignored: {e}")
                return
            if self._domain_override == new:
                return
            self._domain_override = new
        try:
            self._update_plane_range(reset=False)
            self._update_info()
            self._redraw()
        except Exception as e:  # noqa: BLE001
            print(f"mesh viewer domain update error: {e}")

    def set_mesh_outdated(self, reason: str = "") -> None:
        """Mark the drawn grid as older than the current parameters.

        The grid lines of the last build stay visible (rebuilding is the
        user's choice), but the slice title and the info pane say that they
        no longer match the domain.  ``""`` clears the mark; :meth:`set_csx`
        clears it too.
        """
        reason = str(reason or "")
        if reason == self._mesh_outdated_reason:
            return
        self._mesh_outdated_reason = reason
        try:
            self._update_info()
            self._redraw()
        except Exception as e:  # noqa: BLE001 — never crash the GUI on redraw
            print(f"mesh viewer outdated-mark error: {e}")

    @property
    def mesh_outdated(self) -> bool:
        return bool(self._mesh_outdated_reason) and self._csx is not None

    def set_ports(self, ports: list | None = None) -> None:
        """Update the port overlay in place (after Add/Edit port) and redraw.

        Like :meth:`set_nf2ff` only the overlay changed, so a plain redraw is safe
        (no CSX swap, which would risk the retired-object crash).
        """
        self._ports = list(ports or [])
        try:
            self._redraw()
        except Exception as e:  # noqa: BLE001 — never crash the GUI on redraw
            print(f"mesh viewer ports update error: {e}")

    # ------------------------------------------------- object highlight (tree)
    def set_highlight(
        self, boxes=None, names=None, label: str = "", focus: bool = False
    ) -> None:
        """Highlight the object selected in the Project / Geometry list.

        ``boxes`` are ``(start, stop)`` pairs in drawing units, ``names`` are
        object / material / port names — a drawn element is highlighted when its
        box or its name matches. Passing nothing clears the highlight.
        ``focus=True`` also puts the slice plane on the middle of that object
        (so it is visible in the current slice — see :meth:`focus_highlight`).
        """
        clean_boxes: list = []
        for box in boxes or []:
            try:
                b0, b1 = box
                clean_boxes.append(
                    (
                        tuple(float(v) for v in b0),
                        tuple(float(v) for v in b1),
                    )
                )
            except (TypeError, ValueError):
                continue
        self._highlight = {
            "boxes": clean_boxes,
            "names": [str(n) for n in (names or []) if str(n)],
            "label": str(label or ""),
        }
        try:
            if focus:
                self.focus_highlight()  # plane -> middle of the object
            else:
                self._redraw()  # keeps the zoom while the view type is unchanged
        except Exception as e:  # noqa: BLE001
            print(f"mesh viewer highlight redraw error: {e}")

    def highlight(self) -> dict:
        """Current highlight (``boxes``/``names``/``label``)."""
        return dict(self._highlight)

    def clear_highlight(self) -> None:
        """Drop the highlight of the Project / Geometry selection."""
        self.set_highlight()

    # ----------------------------------------------------------- critical cells
    def colors(self) -> dict:
        """Current overlay colours (hex strings), for Viewer settings."""
        return dict(self._colors)

    def set_colors(self, options: dict | None = None) -> None:
        """Apply overlay colours (grid/domain/NF2FF/ports/critical)."""
        if isinstance(options, dict):
            for key, default in DEFAULT_MESH_COLORS.items():
                value = options.get(key, default)
                try:
                    if isinstance(value, str) and QColor(value).isValid():
                        self._colors[key] = value
                except Exception:  # noqa: BLE001
                    pass
        try:
            self._redraw()
        except Exception as e:  # noqa: BLE001
            print(f"mesh viewer colour update error: {e}")

    def critical_threshold(self) -> float:
        return float(self._critical_min_penalty)

    def set_critical_threshold(self, value: float, *, redraw: bool = True) -> None:
        """Only draw critical marks with penalty >= value (1/10/100x)."""
        try:
            value = max(1.0, float(value))
        except (TypeError, ValueError):
            return
        if abs(value - self._critical_min_penalty) < 1e-9:
            return
        self._critical_min_penalty = value
        if redraw:
            try:
                self._redraw()
            except Exception as e:  # noqa: BLE001
                print(f"mesh viewer critical threshold error: {e}")
            self.critical_threshold_changed.emit(value)
            self.critical_cells_changed.emit()

    def set_critical_cells(self, cells=None) -> None:
        """Mark the cells the mesh report (or the last run) flagged.

        ``cells`` are :class:`app.meshing.critical_cells.CriticalCell` objects;
        ``None``/empty clears the marks. The right-click menu toggles whether
        they are drawn (:meth:`set_critical_enabled`).
        """
        self._critical = list(cells or [])
        try:
            self._redraw()
        except Exception as e:  # noqa: BLE001 — never crash the viewer
            print(f"mesh viewer critical redraw error: {e}")
        self.critical_cells_changed.emit()

    def add_critical_cell(self, cell) -> None:
        """Append one mark (e.g. the engine's smallest-timestep cell)."""
        if cell is None:
            return
        self._critical.append(cell)
        try:
            self._redraw()
        except Exception as e:  # noqa: BLE001
            print(f"mesh viewer critical redraw error: {e}")
        self.critical_cells_changed.emit()

    def set_critical_enabled(self, on: bool) -> None:
        """Draw / hide the critical-cell marks (right-click menu)."""
        self._critical_on = bool(on)
        try:
            self._redraw()
        except Exception as e:  # noqa: BLE001
            print(f"mesh viewer critical redraw error: {e}")
        self.critical_changed.emit(self._critical_on)

    def critical_count(self) -> int:
        return len(self._critical)

    def critical_open_count(self) -> int:
        """Marks that are neither accepted nor already repaired away."""
        return sum(
            1 for c in self._critical if not getattr(c, "accepted", False)
        )

    def worst_open_cell(self):
        """The open, repairable mark with the largest runtime penalty."""
        candidates = [
            c
            for c in self._critical
            if not getattr(c, "accepted", False)
            and bool(getattr(c, "repairable", True))
        ]
        if not candidates:
            return None
        return max(
            candidates, key=lambda c: float(getattr(c, "penalty", 1.0) or 1.0)
        )

    def critical_action_state(self, cell) -> dict[str, bool]:
        """Which per-mark action is honest for ``cell`` (enablement).

        Shared by the viewer's right-click submenu and the Mesh menu so the two
        can never disagree about what is allowed.
        """
        state = {
            "repair": False,
            "remove": False,
            "snap": False,
            "accept": False,
            "explain": False,
        }
        if cell is None:
            return state
        axis = "xyz"[cell.axis]
        accepted = bool(getattr(cell, "accepted", False))
        size = float(cell.cell_size)
        prot = self._protected_lines(axis)
        faces = [float(cell.lo[cell.axis]), float(cell.hi[cell.axis])]
        free = [
            v
            for v in faces
            if not any(abs(v - p) <= 1e-6 * max(1.0, abs(v)) for p in prot)
        ]
        lines = self._axis_grid_lines(axis)
        med = (
            float(np.median(np.diff(np.asarray(lines, float))))
            if len(lines) > 2
            else 0.0
        )
        sliver = med > 0 and size <= 1e-3 * med
        state["repair"] = bool(getattr(cell, "repairable", True)) and not accepted
        state["remove"] = bool(free) and not accepted
        state["snap"] = sliver and not accepted
        state["accept"] = not accepted
        state["explain"] = True
        return state

    def repair_worst_open_cell(self) -> str | None:
        """Open the repair preview for the worst open, repairable mark.

        Returns the mark's label, or ``None`` when nothing is repairable (all
        regions accepted or bounded by authored coordinates).
        """
        worst = self.worst_open_cell()
        if worst is None:
            return None
        self.set_critical_enabled(True)
        self._critical_repair(worst)
        return worst.label

    def open_repairable_cells(self) -> list:
        """Every open mark a repair may touch (not accepted, not authored-only)."""
        return [
            c
            for c in self._critical
            if not getattr(c, "accepted", False)
            and bool(getattr(c, "repairable", True))
        ]

    def repair_all_open_cells(self) -> int | None:
        """Plan, preview and apply one grouped repair of every open region.

        Regions of one axis that lie within each other's grading room are
        merged and repaired together; the preview shows the whole-mesh effect
        of all of them. Each repaired region is stored as its own
        ``MeshSpec.mesh_repairs`` rule, in order, so a rebuild and the solver
        script replay the same grid. Returns the number of regions repaired,
        0 when the dialog was cancelled or nothing changed, and ``None`` when
        there is no open, repairable mark.
        """
        from PySide6.QtWidgets import QDialog

        from app.meshing.repair import apply_repairs, plan_group_repair, preview
        from app.ui.repair_dialog import RepairDialog

        cells = self.open_repairable_cells()
        if not cells:
            return None
        mesh = self._mesh_spec()
        if mesh is None or self._csx is None:
            return None
        self.set_critical_enabled(True)
        unit_m = float(mesh.unit_to_meters())
        unit = str(getattr(mesh, "drawing_unit", "mm") or "mm")
        ratio = float(mesh.effective_max_grading_ratio())
        grid = {ax: self._axis_grid_lines(ax) for ax in "xyz"}
        protected = {ax: self._protected_lines(ax) for ax in "xyz"}
        regions = [
            ("xyz"[c.axis], float(c.lo[c.axis]), float(c.hi[c.axis])) for c in cells
        ]

        def plan(floor):
            return plan_group_repair(
                regions, grid, floor=floor, ratio=ratio, protected=protected, expand=1
            )

        def make(floor):
            group = plan(floor)
            if not group.changed:
                return (
                    "No cell below the floor in any open region - nothing to merge.\n\n"
                    "Raise the minimum cell to coarsen the regions, or accept the "
                    "regions the geometry needs.",
                    False,
                )
            head = [
                f"{len(group.repairs)} region(s) repaired in one step "
                f"({len(cells)} open mark(s); marks within each other's grading "
                "room are merged).",
            ]
            if group.unchanged:
                head.append(
                    f"{len(group.unchanged)} region(s) left as they are (already "
                    "at or above the floor)."
                )
            pv = preview(group.repairs, grid, unit_m)
            return "\n".join(head) + "\n\n" + pv.text(), True

        smallest = min(float(c.cell_size) for c in cells)
        span = max((g[-1] - g[0]) for g in grid.values() if len(g) > 1)
        dlg = RepairDialog(
            self,
            title="Repair all open regions (grouped)",
            floor=0.0,
            floor_min=0.0,
            floor_max=max(span, smallest * 8.0),
            unit=unit,
            preview_fn=make,
            auto_text="auto (per region)",
            note=(
                f"{len(cells)} open, repairable mark(s) on "
                + ", ".join(sorted({r[0] for r in regions}))
                + ". 'auto' keeps each region's own rule (a dip merges into its "
                "finer neighbour, a plateau coarsens to the cells around it); a "
                "value applies the same minimum cell to every region.\n"
                "Authored lines (geometry, ports, dumps, NF2FF, manual) are "
                "protected and stay in the grid."
            ),
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return 0
        group = plan(dlg.floor_value())
        if not group.changed:
            return 0
        apply_repairs(self._csx, group.repairs)
        rules = [dict(r) for r in (getattr(mesh, "mesh_repairs", None) or [])]
        rules.extend(group.rules)
        mesh.mesh_repairs = rules
        self._critical = [
            c
            for c in self._critical
            if not any(
                self._mark_inside(c, rep.axis, rep.lo, rep.hi) for rep in group.repairs
            )
        ]
        self.critical_cells_changed.emit()
        self._refresh_editor()
        try:
            self._redraw()
        except Exception:  # noqa: BLE001
            pass
        self.mesh_edited.emit()
        return len(group.repairs)

    def _critical_marks(self) -> list:
        """Marks to draw (empty while off; filtered by runtime penalty)."""
        if not self._critical_on:
            return []
        threshold = float(self._critical_min_penalty)
        return [
            c
            for c in self._critical
            if float(getattr(c, "penalty", 1.0) or 1.0) >= threshold
        ]

    # --------------------------------------------- critical cell actions (V1-V3)
    def _axis_grid_lines(self, axis: str) -> list[float]:
        """Current grid lines of one axis (drawing units)."""
        if self._csx is None:
            return []
        try:
            return sorted(
                float(v)
                for v in np.asarray(self._csx.GetGrid().GetLines(axis), float)
            )
        except Exception:  # noqa: BLE001 - no grid yet
            return []

    def _protected_lines(self, axis: str) -> list[float]:
        """Authored coordinates of this axis - a repair never removes them."""
        try:
            from app.meshing.coord_diag import source_coordinates
            from app.meshing.repair import protected_coordinates

            mesh = self._mesh_spec()
            src = source_coordinates(
                getattr(self, "_project", None),
                getattr(self, "_primitives", None) or [],
                getattr(mesh, "manual_mesh_lines", None),
            )
            return list(protected_coordinates(src).get(axis, []))
        except Exception:  # noqa: BLE001 - protection is best effort
            return []

    def _critical_near(self, event=None):
        """The mark closest to the right-click position (open marks first)."""
        marks = [c for c in self._critical if not getattr(c, "accepted", False)]
        if not marks:
            marks = list(self._critical)
        if not marks:
            return None
        view = _slice_key(self.cmb_view.currentText())
        if view is None or event is None or getattr(event, "xdata", None) is None:
            return marks[0]
        ax_a, ax_b, _normal = _SLICE_AXES[view]
        best = None
        best_d = None
        for cell in marks:
            axis = "xyz"[cell.axis]
            if axis not in (ax_a, ax_b):
                continue
            value = event.xdata if axis == ax_a else event.ydata
            if value is None:
                continue
            mid = 0.5 * (float(cell.lo[cell.axis]) + float(cell.hi[cell.axis]))
            dist = abs(float(value) - mid)
            if best_d is None or dist < best_d:
                best, best_d = cell, dist
        return best or marks[0]

    def _critical_menu(self, menu, event=None) -> dict:
        """Add the per-mark actions to the context menu (V3)."""
        cell = self._critical_near(event)
        n_open = len([c for c in self._critical if not getattr(c, "accepted", False)])
        sub = menu.addMenu(f"Critical cells ({n_open} open)")
        sub.setEnabled(cell is not None)
        actions: dict = {}
        if cell is None:
            sub.setToolTip("No mark yet - build the mesh first.")
            return actions
        thr_menu = sub.addMenu("Minimum time penalty")
        thr_menu.setToolTip(
            "Hide critical cells below this runtime penalty.\n"
            "Fine steps from 1x to 10x, then coarser to 100x."
        )
        grp = QActionGroup(thr_menu)
        grp.setExclusive(True)
        for value in CRITICAL_PENALTY_STEPS:
            label = "1x (show all)" if value == 1.0 else f"{value:g}x"
            act_thr = thr_menu.addAction(label)
            act_thr.setCheckable(True)
            act_thr.setChecked(abs(self._critical_min_penalty - value) < 1e-9)
            act_thr.setActionGroup(grp)
            actions[act_thr] = f"penalty:{value:g}"
        sub.addSeparator()
        # "Go to source": the attribution already names the primitive/port/
        # manual line that forced this cell; turn it into a selection in the
        # Project / Geometry tree (or the Mesh editor).
        sources: list[str] = []
        for raw in str(getattr(cell, "source", "") or "").split(" + "):
            tag = raw.strip()
            if tag and tag not in sources:
                sources.append(tag)
        source_tip = (
            "Select the primitive / port / manual line that forced this\n"
            "cell in the Project / Geometry tree.  The Mesh Viewer then\n"
            "focuses its slice plane on that source."
        )
        if sources:
            if len(sources) == 1:
                act_src = sub.addAction(
                    f"Select source in Project: {sources[0]}"
                )
                act_src.setToolTip(source_tip)
                actions[act_src] = f"source:{sources[0]}"
            else:
                src_menu = sub.addMenu("Select source in Project / Geometry")
                src_menu.setToolTip(source_tip)
                for tag in sources:
                    act_src = src_menu.addAction(tag)
                    act_src.setToolTip(source_tip)
                    actions[act_src] = f"source:{tag}"
        else:
            act_src = sub.addAction("Open Mesh Parameters (easyMesh source)…")
            act_src.setToolTip(
                "No authored coordinate sits on this cell: easyMesh created it\n"
                "through circle/arc detection, the graded interface or the PML\n"
                "transition.  Mesh Parameters controls those rules."
            )
            actions[act_src] = "source:easyMesh"
        sub.addSeparator()
        unit = str(
            getattr(self._mesh_spec(), "drawing_unit", "mm") or "mm"
        )
        axis = "xyz"[cell.axis]
        size = float(cell.cell_size)
        sub.setToolTip(cell.label)
        repairable = bool(getattr(cell, "repairable", True))
        state = self.critical_action_state(cell)
        act = sub.addAction(f"Repair this {axis} region ({size:.4g} {unit})…")
        act.setEnabled(state["repair"])
        if not repairable:
            act.setToolTip(
                "Both faces are authored coordinates (cause: geometry) - the\n"
                "geometry needs this cell, a repair would remove a real line.\n"
                "Use 'Accept region' to keep it out of the open findings."
            )
        elif cell.accepted:
            act.setToolTip("This region is accepted - undo it in the project file.")
        else:
            act.setToolTip(
                "Re-space the lines around this cell: merge it into its smaller\n"
                "neighbour, keep every authored coordinate, relax the grading.\n"
                "Shows lines removed, new min cell, dt and the expected runtime\n"
                "BEFORE anything changes; the rule is stored in the project."
            )
        actions[act] = "repair"

        act = sub.addAction("Remove the offending line…")
        prot = self._protected_lines(axis)
        faces = [float(cell.lo[cell.axis]), float(cell.hi[cell.axis])]
        free = [
            v for v in faces
            if not any(abs(v - p) <= 1e-6 * max(1.0, abs(v)) for p in prot)
        ]
        act.setEnabled(state["remove"])
        act.setToolTip(
            "Delete one auto grid line (stored as a Mesh Editor removal).\n"
            "Both faces are authored coordinates - nothing to remove."
            if not free
            else "Delete one auto grid line; the two cells merge. May leave a\n"
            "grading jump - 'Repair' re-spaces instead and keeps the grading."
        )
        actions[act] = "remove"

        act = sub.addAction("Snap onto the neighbour line…")
        lines = self._axis_grid_lines(axis)
        med = float(np.median(np.diff(np.asarray(lines, float)))) if len(lines) > 2 else 0.0
        sliver = med > 0 and size <= 1e-3 * med
        act.setEnabled(state["snap"])
        act.setToolTip(
            "Only for a duplicate-scale sliver (cell < 0.1 % of a normal cell).\n"
            f"This cell is {size:.4g} {unit} - a real gap, not a duplicate:\n"
            "snapping would remove a line the geometry needs."
            if not sliver
            else "The two lines are the same coordinate up to float noise: drop\n"
            "the auto one so only the authored coordinate remains."
        )
        actions[act] = "snap"

        act = sub.addAction("Accept region (do not repair)")
        act.setEnabled(state["accept"])
        act.setToolTip(
            "Store this region in MeshSpec.accepted_cells: the mark stays (grey)\n"
            "but the report counts it as accepted instead of an open finding."
        )
        actions[act] = "accept"

        act = sub.addAction("Explain…")
        act.setToolTip("Cause, source, runtime penalty and what a repair would do.")
        actions[act] = "explain"
        return actions

    def _on_critical_action(self, action: str, cell) -> None:
        if cell is None:
            return
        if action == "repair":
            self._critical_repair(cell)
        elif action == "remove":
            self._critical_remove(cell)
        elif action == "snap":
            self._critical_snap(cell)
        elif action == "accept":
            self._critical_accept(cell)
        elif action == "explain":
            self._critical_explain(cell)
        elif action.startswith("source:"):
            self.critical_source_requested.emit(cell, action.split(":", 1)[1])

    def coarsen_pec_interiors(self) -> None:
        """Preview/apply app-side coarsening of solid PEC box interiors."""
        from PySide6.QtWidgets import QDialog

        from app.meshing.pec_interior import (
            default_floor,
            format_scan,
            plan_pec_interior_repairs,
        )
        from app.meshing.repair import apply_repairs, preview
        from app.meshing.rules import compute_targets
        from app.ui.repair_dialog import RepairDialog

        mesh = self._mesh_spec()
        project = getattr(self, "_project", None)
        if mesh is None or self._csx is None or project is None:
            return
        build_mesh = (
            project.effective_mesh()
            if hasattr(project, "effective_mesh")
            else mesh
        )
        lines = {ax: self._axis_grid_lines(ax) for ax in "xyz"}
        if any(len(vals) < 2 for vals in lines.values()):
            return
        unit_m = float(build_mesh.unit_to_meters())
        unit = str(getattr(build_mesh, "drawing_unit", "mm") or "mm")
        targets = compute_targets(build_mesh)
        max_floor = float(getattr(targets, "max_cell_units", 0.0) or 0.0)
        if max_floor <= 0.0:
            return
        start_floor = max(1e-9, default_floor(build_mesh, targets))
        ratio = float(build_mesh.effective_max_grading_ratio())
        protected = {ax: self._protected_lines(ax) for ax in "xyz"}

        def make(floor: float) -> tuple[str, bool]:
            plan = plan_pec_interior_repairs(
                lines,
                project,
                self._primitives,
                floor=floor,
                ratio=ratio,
                max_cell=max_floor,
                protected=protected,
            )
            text = [format_scan(plan.scan, unit_m), ""]
            if not plan.changed:
                text.append(
                    "Nothing to remove at this floor. Lower the floor, or "
                    "clear stored PEC interior rules and rebuild to refine again."
                )
                return "\n".join(text), False
            text.append(
                "Intervals already at the floor are left unchanged; the preview "
                "below lists the ones that can still be coarsened."
            )
            text.append(preview(plan.repairs, lines, unit_m).text())
            text.append("")
            text.append(
                "Apply stores one mesh_repairs rule per interval; Build Mesh "
                "and the solver script then reproduce the same grid."
            )
            return "\n".join(text), True

        dlg = RepairDialog(
            self,
            title="Coarsen PEC interiors",
            floor=start_floor,
            floor_min=0.0,
            floor_max=max_floor,
            unit=unit,
            preview_fn=make,
            note=(
                "Removes mesh lines strictly inside solid PEC boxes that span "
                "the full domain in the other two axes (e.g. a waveguide "
                "wall). A grid line is global, so boxes that only fill part "
                "of the cross-section are skipped. Default = project Max cell "
                "size; raise it up to the hard cell limit (the smaller of Max "
                "cell size and lambda/10) for fewer cells. Protected "
                "ports/dumps/manual lines stay."
            ),
            help_topic="PEC Interiors",
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        plan = plan_pec_interior_repairs(
            lines,
            project,
            self._primitives,
            floor=dlg.floor_value(),
            ratio=ratio,
            max_cell=max_floor,
            protected=protected,
        )
        if not plan.changed:
            return
        apply_repairs(self._csx, plan.repairs)
        rules = [
            dict(r)
            for r in (getattr(mesh, "mesh_repairs", None) or [])
            if str(r.get("kind", "") or "") != "pec_interior"
        ]
        rules.extend(plan.rule_specs())
        mesh.mesh_repairs = rules
        for interval, _rep in plan.entries:
            self._critical = [
                c
                for c in self._critical
                if not self._mark_inside(c, interval.axis, interval.lo, interval.hi)
            ]
        self.critical_cells_changed.emit()
        self._refresh_editor()
        try:
            self._redraw()
        except Exception:  # noqa: BLE001 - a redraw must not lose the repair
            pass
        self.mesh_edited.emit()

    def clear_pec_interior_rules(self) -> int:
        """Drop stored PEC interior rules; Build Mesh regenerates the grid."""
        from app.meshing.pec_interior import (
            clear_pec_interior_rules as _clear,
        )

        mesh = self._mesh_spec()
        if mesh is None:
            return 0
        removed = _clear(mesh)
        if removed:
            self.mesh_edited.emit()
        return removed

    def _critical_repair(self, cell) -> None:
        """Plan, preview and apply a local re-spacing of this region (V1)."""
        from PySide6.QtWidgets import QDialog

        from app.meshing.repair import apply_repairs, preview, repair_axis
        from app.ui.repair_dialog import RepairDialog

        mesh = self._mesh_spec()
        if mesh is None or self._csx is None:
            return
        axis = "xyz"[cell.axis]
        lines = self._axis_grid_lines(axis)
        if len(lines) < 3:
            return
        unit_m = float(mesh.unit_to_meters())
        unit = str(getattr(mesh, "drawing_unit", "mm") or "mm")
        ratio = float(mesh.effective_max_grading_ratio())
        protected = self._protected_lines(axis)
        lo = float(cell.lo[cell.axis])
        hi = float(cell.hi[cell.axis])

        def plan(floor):
            return repair_axis(
                lines, axis, lo, hi, floor=floor, ratio=ratio,
                protected=protected, expand=1,
            )

        def make(floor: float):
            rep = plan(float(floor))
            if rep is None or not rep.changed:
                return (
                    "No cell below the floor in this region - nothing to merge.\n\n"
                    f"The region is uniformly fine ({float(cell.cell_size):.6g} "
                    f"{unit}).\nRaise the minimum cell to coarsen it, or accept "
                    "the region if the geometry needs it.",
                    False,
                )
            pv = preview(
                [rep],
                {ax: self._axis_grid_lines(ax) for ax in "xyz"},
                unit_m,
            )
            return pv.text(), True

        default = plan(None)
        default_floor = (
            float(default.floor) if default is not None else float(cell.cell_size)
        )
        dlg = RepairDialog(
            self,
            title=f"Repair {axis} region",
            floor=default_floor,
            floor_min=max(0.0, float(cell.cell_size) * 0.5),
            floor_max=max(lines[-1] - lines[0], default_floor * 8.0),
            unit=unit,
            preview_fn=make,
            note=(
                f"{cell.label}\n"
                f"{len(protected)} authored line(s) on {axis} are protected and "
                "stay in the grid."
            ),
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        rep = plan(dlg.floor_value())
        if rep is None or not rep.changed:
            return
        apply_repairs(self._csx, [rep])
        rules = [dict(r) for r in (getattr(mesh, "mesh_repairs", None) or [])]
        rules.append(
            {
                "axis": axis,
                "lo": float(rep.lo),
                "hi": float(rep.hi),
                "floor": float(rep.floor),
                "expand": 1,
            }
        )
        mesh.mesh_repairs = rules
        self._critical = [
            c for c in self._critical if not self._mark_inside(c, axis, rep.lo, rep.hi)
        ]
        self.critical_cells_changed.emit()
        self._refresh_editor()
        try:
            self._redraw()
        except Exception:  # noqa: BLE001
            pass
        self.mesh_edited.emit()

    @staticmethod
    def _mark_inside(cell, axis: str, lo: float, hi: float) -> bool:
        if "xyz"[cell.axis] != axis:
            return False
        a = float(cell.lo[cell.axis])
        b = float(cell.hi[cell.axis])
        tol = max(1e-9, 1e-6 * abs(float(hi) - float(lo)))
        return a >= float(lo) - tol and b <= float(hi) + tol

    def _critical_remove(self, cell) -> None:
        """Delete one auto line (stored as a Mesh Editor removal)."""
        from PySide6.QtWidgets import QMessageBox

        mesh = self._mesh_spec()
        if mesh is None:
            return
        axis = "xyz"[cell.axis]
        unit = str(getattr(mesh, "drawing_unit", "mm") or "mm")
        prot = self._protected_lines(axis)
        faces = [float(cell.lo[cell.axis]), float(cell.hi[cell.axis])]
        free = [
            v for v in faces
            if not any(abs(v - p) <= 1e-6 * max(1.0, abs(v)) for p in prot)
        ]
        if not free:
            QMessageBox.information(
                self,
                "Remove line",
                "Both faces of this cell are authored coordinates\n"
                "(primitive, port, dump, NF2FF or manual line).\n\n"
                "Removing one would delete a line the geometry needs - use\n"
                "'Accept region' if the cell is genuine.",
            )
            return
        target = free[0]
        answer = QMessageBox.question(
            self,
            "Remove line",
            f"Remove the grid line at {target:.6g} {unit} on {axis}?\n\n"
            "The two cells merge. This may leave a grading jump that the mesh\n"
            "report flags - 'Repair this region' re-spaces the lines instead\n"
            "and keeps the grading valid.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        adds = self._lines_dict(mesh, "manual_mesh_lines")
        rems = self._lines_dict(mesh, "manual_mesh_lines_removed")
        if self._has(adds.get(axis, []), target):
            adds[axis] = [
                v for v in adds.get(axis, []) if not self._has([target], v)
            ]
        elif not self._has(rems.get(axis, []), target):
            rems.setdefault(axis, []).append(target)
        self._critical = [
            c
            for c in self._critical
            if not self._mark_inside(
                c, axis, float(cell.lo[cell.axis]), float(cell.hi[cell.axis])
            )
        ]
        self._apply_editor_change()
        self.critical_cells_changed.emit()

    def _critical_snap(self, cell) -> None:
        """Drop the auto line of a duplicate-scale sliver (same as remove)."""
        self._critical_remove(cell)

    def _critical_accept(self, cell) -> None:
        """Store the region as accepted (no longer an open finding)."""
        mesh = self._mesh_spec()
        if mesh is None:
            return
        axis = "xyz"[cell.axis]
        lo = float(cell.lo[cell.axis])
        hi = float(cell.hi[cell.axis])
        specs = [dict(s) for s in (getattr(mesh, "accepted_cells", None) or [])]
        already = any(
            str(s.get("axis")) == axis
            and abs(float(s.get("lo", 0.0)) - lo) <= 1e-9 * max(1.0, abs(lo))
            and abs(float(s.get("hi", 0.0)) - hi) <= 1e-9 * max(1.0, abs(hi))
            for s in specs
        )
        if not already:
            specs.append(
                {
                    "axis": axis,
                    "lo": lo,
                    "hi": hi,
                    "note": "accepted in the Mesh Viewer",
                }
            )
            mesh.accepted_cells = specs
        cell.accepted = True
        try:
            self._redraw()
        except Exception:  # noqa: BLE001
            pass
        self.critical_cells_changed.emit()
        self.mesh_edited.emit()

    def _critical_explain(self, cell) -> None:
        """Cause, source, penalty and the default repair plan."""
        from PySide6.QtWidgets import QMessageBox

        from app.meshing.repair import preview, repair_axis

        mesh = self._mesh_spec()
        unit_m = float(mesh.unit_to_meters()) if mesh is not None else 0.001
        unit = str(getattr(mesh, "drawing_unit", "mm") or "mm")
        axis = "xyz"[cell.axis]
        rows = [
            f"axis            : {axis}",
            f"cell size       : {float(cell.cell_size):.6g} {unit}",
            f"region          : {float(cell.lo[cell.axis]):.6g} … "
            f"{float(cell.hi[cell.axis]):.6g} {unit}",
            f"runtime penalty : {float(getattr(cell, 'penalty', 1.0)):.3g}x "
            "(cell of this axis / this cell)",
        ]
        if getattr(cell, "source", ""):
            rows.append(f"source          : {cell.source}")
        if getattr(cell, "cause", ""):
            rows.append(f"cause           : {cell.cause}")
        if getattr(cell, "accepted", False):
            rows.append("status          : accepted (not an open finding)")
        rows.append("")
        rows.append(
            "geometry  = both faces are authored coordinates (the geometry needs\n"
            "            the cell; a repair would remove a real line)\n"
            "requested = below the min cell size you requested\n"
            "artifact  = easyMesh made it (grading/smoothing/arc/PML); a repair\n"
            "            can remove it without touching the geometry\n"
            "engine    = the cell the solver reported as the timestep limit"
        )
        if mesh is not None and self._csx is not None:
            lines = self._axis_grid_lines(axis)
            rep = repair_axis(
                lines,
                axis,
                float(cell.lo[cell.axis]),
                float(cell.hi[cell.axis]),
                ratio=float(mesh.effective_max_grading_ratio()),
                protected=self._protected_lines(axis),
                expand=1,
            )
            rows.append("")
            if rep is None or not rep.changed:
                rows.append(
                    "A repair would not change this region at the default floor\n"
                    "(it is uniformly fine, or every line is protected)."
                )
            else:
                pv = preview(
                    [rep], {ax: self._axis_grid_lines(ax) for ax in "xyz"}, unit_m
                )
                rows.append("A repair would do this:")
                rows.append(pv.text())
        box = QMessageBox(self)
        box.setWindowTitle("Critical cell")
        box.setText(cell.label)
        box.setDetailedText("\n".join(rows))
        box.setIcon(QMessageBox.Icon.Information)
        box.exec()

    def focus_highlight(self) -> bool:
        """Put the slice plane on the middle of the highlighted object.

        Example: an XY slice and an object spanning z = 0…5 mm -> the plane moves
        to z = 2.5 mm, so the object is visible in that slice. The value is
        clamped to the FDTD domain by the plane spinbox. Returns True when the
        plane was changed.

        The plot is repainted even when the plane does not (visibly) move: a
        ``setValue()`` that rounds to the same 4 decimals emits no
        ``valueChanged`` (the CSX boxes are float32-rounded, so ``mid`` almost
        never equals the spinbox value bit for bit). Without that explicit
        redraw the slice kept the outline/label of the *previous* selection —
        exactly the "I clicked this object but the old one stays highlighted"
        report.
        """
        key = _slice_key(self.cmb_view.currentText())
        if key is None:
            self._redraw()  # Overview / Cell sizes draw the highlight too
            return False
        normal = _SLICE_AXES[key][2]
        boxes = self._project_highlight_boxes() or self._highlight_boxes()
        if not boxes:
            self._redraw()  # label/count may have changed without a match
            return False
        mid = _highlight_plane_center(boxes, normal)
        if mid is None:
            self._redraw()
            return False
        before = float(self.spn_plane.value())
        if abs(before - mid) <= 1e-12:
            self._redraw()
            return False
        self.spn_plane.setValue(mid)  # -> _on_plane_changed -> redraw
        if abs(float(self.spn_plane.value()) - before) <= 1e-12:
            # setValue() was swallowed by the spinbox rounding -> no signal
            self._redraw()
        return True

    def _highlight_boxes(self) -> list[tuple[tuple, tuple, object]]:
        """``(start, stop, poly)`` of every drawn element matching the highlight.

        ``poly`` is the :class:`~app.meshing.preview.PrimitiveInfo` of a
        polygon primitive (so the highlight can follow its real outline) or
        ``None`` for everything else.
        """
        out: list[tuple[tuple, tuple, object]] = []

        def _add(st, sp, name: str, poly=None) -> None:
            if st is None or sp is None:
                return
            try:
                st = tuple(float(v) for v in st)
                sp = tuple(float(v) for v in sp)
            except (TypeError, ValueError):
                return
            if self._is_highlighted(st, sp, name):
                out.append((st, sp, poly))

        for info in self._grid_infos():
            _add(
                getattr(info, "start", None),
                getattr(info, "stop", None),
                str(getattr(info, "name", "") or ""),
                info if getattr(info, "poly_points", ()) else None,
            )
        for p in self._ports or []:
            st = getattr(p, "start", None) or (
                p.get("start") if isinstance(p, dict) else None
            )
            sp = getattr(p, "stop", None) or (
                p.get("stop") if isinstance(p, dict) else None
            )
            _add(st, sp, str(getattr(p, "name", "") or ""))
        nf = self._nf2ff
        if nf is not None:
            _add(
                getattr(nf, "start", None), getattr(nf, "stop", None), "nf2ff"
            )
        return out

    def _project_highlight_boxes(self) -> list[tuple[tuple, tuple, object]]:
        """Fallback highlight geometry from the project / tree selection.

        A built CSX may not contain a newly added trace yet, and sheet
        inflation changes a zero-thickness box (``start.z == stop.z``) so its
        CSX bbox no longer matches the project box.  The selection must still
        focus the slice and draw the outline in that case.

        The boxes handed over by the tree are authoritative (they are derived
        from the *current* project, not from the possibly stale CSX).  A
        matching project primitive only contributes its real polygon plane so
        a flat trace is focused at its actual elevation instead of the middle
        of a stale CAD bounding box.
        """
        from types import SimpleNamespace

        hl = getattr(self, "_highlight", None) or {}
        names = [str(n) for n in (hl.get("names") or []) if str(n)]
        boxes = list(hl.get("boxes") or [])
        out: list[tuple[tuple, tuple, object]] = []

        def _add(st, sp, poly=None) -> None:
            try:
                st3 = tuple(float(v) for v in st)
                sp3 = tuple(float(v) for v in sp)
            except (TypeError, ValueError):
                return
            if len(st3) == 3 and len(sp3) == 3:
                out.append((st3, sp3, poly))

        def _poly(pr) -> object | None:
            if not (pr.get("points") and pr.get("axis")):
                return None
            try:
                points = tuple(
                    (float(pt[0]), float(pt[1]))
                    for pt in pr.get("points") or []
                    if len(pt) >= 2
                )
                return SimpleNamespace(
                    poly_points=points,
                    poly_axis=str(pr.get("axis") or "z").lower(),
                    poly_coord=float(pr.get("coord", 0.0) or 0.0),
                    poly_length=float(pr.get("length", 0.0) or 0.0),
                )
            except (TypeError, ValueError):
                return None

        by_name = {}
        for pr in getattr(self, "_primitives", []) or []:
            name = str(pr.get("name") or "").lower()
            if name:
                by_name[name] = pr

        for i, name in enumerate(names):
            pr = by_name.get(name.lower())
            poly = _poly(pr) if pr is not None else None
            if i < len(boxes):
                try:
                    b0, b1 = boxes[i]
                except (TypeError, ValueError):
                    continue
                _add(b0, b1, poly)
            elif pr is not None:
                _add(pr.get("start"), pr.get("stop"), poly)

        if not out:
            # No names (e.g. a result-only view): use the tree boxes directly.
            for box in boxes:
                try:
                    b0, b1 = box
                except (TypeError, ValueError):
                    continue
                _add(b0, b1)
        return out

    def _is_highlighted(self, start=None, stop=None, name: str = "") -> bool:
        """True when this element is the one selected in the geometry list."""
        hl = getattr(self, "_highlight", None) or {}
        boxes = hl.get("boxes") or []
        names = hl.get("names") or []
        if not boxes and not names:
            return False
        if name:
            mine = str(name).lower()
            base = mine.split("#")[0]  # CSX property names look like "copper#1"
            wanted = {str(n).lower() for n in names}
            if mine in wanted or base in wanted:
                return True
        if start is None or stop is None:
            return False
        for b0, b1 in boxes:
            try:
                if all(
                    _close(start[k], b0[k]) and _close(stop[k], b1[k])
                    for k in range(3)
                ):
                    return True
            except (TypeError, ValueError, IndexError):
                continue
        return False

    def _draw_highlight(self, ax, ia: int, ib: int, inorm: int, plane) -> bool:
        """Thick yellow outline around the highlighted object (slice/overview).

        ``plane`` = the slice coordinate along the normal axis, or None to draw
        every footprint (overview projections).
        """
        hl = getattr(self, "_highlight", None) or {}
        if not (hl.get("boxes") or hl.get("names")):
            return False
        eps = 1e-9
        style = dict(
            fill=False, edgecolor="#ffd400", linewidth=3.0, zorder=8,
            label="_nolegend_",
        )
        mesh = self._grid_mesh()
        drawn = False
        boxes = self._project_highlight_boxes() or self._highlight_boxes()
        for st, sp, poly in boxes:
            tol = eps
            if plane is not None:
                if (
                    poly is not None
                    and str(getattr(poly, "poly_axis", "")).lower()
                    == _axis_letter(inorm)
                ):
                    # Flat polygons use their real elevation; their CAD bbox
                    # may span 0…z and would let the plane test pass at the
                    # wrong position.
                    c0 = float(getattr(poly, "poly_coord", 0.0))
                    length = max(
                        0.0, float(getattr(poly, "poly_length", 0.0) or 0.0)
                    )
                    lo_n, hi_n = c0, c0 + length
                else:
                    lo_n, hi_n = min(st[inorm], sp[inorm]), max(st[inorm], sp[inorm])
                # an element in the neighbouring cell counts as well (like the
                # port overlay), so a plane between mesh lines still shows it
                tol = self._cell_span(mesh, _axis_letter(inorm), (lo_n + hi_n) / 2.0)
                if plane < lo_n - tol or plane > hi_n + tol:
                    continue
            if poly is not None:
                # polygon: highlight the real outline, not the bounding box
                paths = _polygon_cut_paths(
                    poly.poly_points,
                    poly.poly_axis,
                    poly.poly_coord,
                    poly.poly_length,
                    ia,
                    ib,
                    inorm,
                    plane,
                    tol,
                )
                if paths:
                    _draw_polygon_paths(
                        ax,
                        paths,
                        facecolor="none",
                        edgecolor="#ffd400",
                        linewidth=3.0,
                        label="_nolegend_",
                        zorder=8,
                    )
                    drawn = True
                continue
            x0, x1 = min(st[ia], sp[ia]), max(st[ia], sp[ia])
            y0, y1 = min(st[ib], sp[ib]), max(st[ib], sp[ib])
            if abs(x1 - x0) < eps and abs(y1 - y0) < eps:
                ax.plot(
                    [(x0 + x1) / 2], [(y0 + y1) / 2], marker="o", markersize=12,
                    markerfacecolor="none", markeredgecolor="#ffd400",
                    markeredgewidth=3.0, zorder=8, label="selected",
                )
            else:
                ax.add_patch(Rectangle((x0, y0), x1 - x0, y1 - y0, **style))
            drawn = True
        return drawn

    # --------------------------------------------------------------- port mode
    def set_port_mode(self, on: bool) -> None:
        """Arm / disarm "click in a slice to place a port" (right-click menu)."""
        if on and self.chk_editor.isChecked():
            # Mesh-line editing and port placement are mutually exclusive.
            self.chk_editor.setChecked(False)
        self._port_mode = bool(on)
        if not self._port_mode:
            self._port_marker = None
        cursor = (
            Qt.CursorShape.CrossCursor
            if self._port_mode
            else Qt.CursorShape.ArrowCursor
        )
        for canvas in (self.canvas_slice, self.canvas_cells):
            if canvas is not None:
                canvas.setCursor(cursor)
        self.port_mode_changed.emit(self._port_mode)
        try:
            self._redraw()
        except Exception as e:  # noqa: BLE001 — never crash on a toggle
            print(f"mesh viewer port mode redraw error: {e}")

    def clear_port_marker(self) -> None:
        """Drop the red 'placed port' dot (the dialog was handled)."""
        if self._port_marker is None:
            return
        self._port_marker = None
        try:
            self._redraw()
        except Exception as e:  # noqa: BLE001
            print(f"mesh viewer port marker redraw error: {e}")

    # --------------------------------------------------- port type (lumped/MSL)
    def set_port_type(self, kind: str, orientation: str = "") -> None:
        """What a click places: ``"lumped"`` or ``"msl"`` (with the width axis).

        ``orientation`` is the in-plane axis the port is as wide as the clicked
        metal in (empty = no width). For MSL the line then runs along the other
        in-plane axis (one mesh cell); for a lumped port the other in-plane axis
        stays at the click (a zero-thickness sheet = "area" port). Without an
        ``orientation`` a lumped port is a plain line; an MSL port keeps the
        axis chosen before (a width is mandatory there).
        """
        kind = "msl" if str(kind or "").lower() == "msl" else "lumped"
        axis = str(orientation or "").strip().lower()
        if kind == "msl" and not axis:
            axis = self._port_width_axis
        self._port_type = kind
        self._port_width_axis = axis if axis in ("x", "y", "z") else ""
        self.port_type_changed.emit(self._port_type, self._port_width_axis)

    def port_type(self) -> tuple[str, str]:
        """``(kind, width_axis)`` as chosen in the right-click menu."""
        return self._port_type, self._port_width_axis

    def _add_port_type_menu(self, menu) -> None:
        """Add the "Port type" submenu: lumped line/area + MSL, with the axis."""
        sub = menu.addMenu("Port type")
        sub.setToolTip(
            "Lumped (line): a line from the clicked metal to the next metal\n"
            "surface or PEC simulation-box wall.\n"
            "Lumped, width along X/Y: the same length, but as wide as the clicked\n"
            "metal along the chosen in-plane axis (a zero-thickness sheet - the\n"
            "classic area lumped port).\n"
            "MSL: the same box, one mesh cell long along the other in-plane axis."
        )
        ax_a, ax_b, _normal = self._in_plane_axes()
        act = sub.addAction("Lumped (line)")
        act.setCheckable(True)
        act.setChecked(self._port_type == "lumped" and not self._port_width_axis)
        act.setToolTip(
            "1-D lumped port: Start/Stop differ only along the slice normal."
        )
        act.triggered.connect(lambda _checked=False: self._on_port_type_action("lumped", ""))
        for axis in (ax_a, ax_b):
            other = ax_b if axis == ax_a else ax_a
            act = sub.addAction(f"Lumped, width along {axis.upper()}")
            act.setCheckable(True)
            act.setChecked(
                self._port_type == "lumped"
                and str(self._port_width_axis or "").lower() == axis
            )
            act.setToolTip(
                f"Area lumped port: as wide as the clicked metal along {axis.upper()}\n"
                f"and zero thickness towards {other.upper()} (a sheet at the click)."
            )
            act.triggered.connect(
                lambda _checked=False, a=axis: self._on_port_type_action("lumped", a)
            )
        for axis in (ax_a, ax_b):
            other = ax_b if axis == ax_a else ax_a
            act = sub.addAction(f"MSL, width along {axis.upper()}")
            act.setCheckable(True)
            act.setChecked(
                self._port_type == "msl"
                and str(self._port_width_axis or "").lower() == axis
            )
            act.setToolTip(
                f"Microstrip port: as wide as the clicked metal along {axis.upper()},\n"
                f"propagating along the other in-plane axis ({other.upper()})."
            )
            act.triggered.connect(
                lambda _checked=False, a=axis: self._on_port_type_action("msl", a)
            )

    def _on_port_type_action(self, kind: str, axis: str) -> None:
        """Menu slot: switch the port type (also arms port mode)."""
        self.set_port_type(kind, axis)
        if not self._port_mode:
            self.set_port_mode(True)  # the choice is about the next click

    def _in_plane_axes(self) -> tuple[str, str, str]:
        """(axis_a, axis_b, normal) of the shown slice (XY as fallback)."""
        key = _slice_key(self.cmb_view.currentText())
        return _SLICE_AXES[key] if key else _SLICE_AXES["XY"]

    def _pec_boundary_layers(self, inorm: int) -> list:
        """Synthetic PEC layers for the simulation-box walls.

        A PEC domain face is a perfect metal surface even though it is not a
        primitive.  Port placement must see it as the ground/partner layer
        (e.g. zmin = PEC under a microstrip).
        """
        project = getattr(self, "_project", None)
        boundary = getattr(project, "boundary", None)
        area = self._grid_area()
        if boundary is None or area is None:
            return []
        sides = ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax")
        out: list = []
        for side in sides:
            if str(getattr(boundary, side, "")).upper() != "PEC":
                continue
            axis = "xyz".index(side[0])
            if axis != inorm:
                continue
            plane = float(area[0][axis] if side.endswith("min") else area[1][axis])
            st = [float(area[0][0]), float(area[0][1]), float(area[0][2])]
            sp = [float(area[1][0]), float(area[1][1]), float(area[1][2])]
            st[axis] = sp[axis] = plane
            info = types.SimpleNamespace(
                name=f"PEC boundary {side}",
                start=st,
                stop=sp,
                kind="Metal",
                priority=10,
            )
            out.append((plane, plane, info))
        return out

    def _metal_layers(self, key: str, a: float, b: float) -> list:
        """Metal layers covering the clicked in-plane point, bottom first.

        Each entry is ``(lo, hi, info)``: the layer's extent along the slice
        normal plus its :class:`~app.meshing.preview.PrimitiveInfo`.
        """
        ax_a, ax_b, normal = _SLICE_AXES[key]
        ia, ib, inorm = _AXIS[ax_a], _AXIS[ax_b], _AXIS[normal]
        eps = 1e-9
        layers: list = []
        for info in self._grid_infos():
            if not _is_metal(info):
                continue
            try:
                st = [float(v) for v in info.start]
                sp = [float(v) for v in info.stop]
            except (TypeError, ValueError, IndexError):
                continue
            if not (min(st[ia], sp[ia]) - eps <= a <= max(st[ia], sp[ia]) + eps):
                continue
            if not (min(st[ib], sp[ib]) - eps <= b <= max(st[ib], sp[ib]) + eps):
                continue
            lo, hi = sorted((st[inorm], sp[inorm]))
            layers.append((lo, hi, info))
        # Add PEC simulation-box faces as metal layers.  A port clicked on a
        # trace above a PEC zmin boundary then gets that wall as its partner.
        layers.extend(self._pec_boundary_layers(inorm))
        layers.sort(key=lambda t: t[0])
        return layers

    def _primitive_name(self, info) -> str:
        """Project primitive name for a CSX primitive (else its CSX name).

        The CSX properties are named after the material ("copper#1"), so the
        project primitive with the same box is looked up for a readable log.
        """
        fallback = str(getattr(info, "name", "") or "")
        try:
            st = [float(v) for v in info.start]
            sp = [float(v) for v in info.stop]
        except (TypeError, ValueError, IndexError):
            return fallback
        for pr in self._primitives:
            pst, psp = pr.get("start"), pr.get("stop")
            if not pst or not psp:
                continue
            try:
                if all(
                    abs(float(pst[k]) - st[k]) < 1e-5
                    and abs(float(psp[k]) - sp[k]) < 1e-5
                    for k in range(3)
                ):
                    return str(pr.get("name") or fallback)
            except (TypeError, ValueError, IndexError):
                continue
        return fallback

    @staticmethod
    def _layer_at(layers: list, plane: float):
        """The layer containing ``plane``, else the nearest one (None if empty)."""
        if not layers:
            return None
        eps = 1e-9
        for lo, hi, info in layers:
            if lo - eps <= plane <= hi + eps:
                return (lo, hi, info)

        def _dist(layer) -> float:
            lo, hi, _info = layer
            return 0.0 if lo <= plane <= hi else min(abs(plane - lo), abs(plane - hi))

        return min(layers, key=_dist)

    def _cell_around(self, axis: str, value: float) -> tuple[float, float]:
        """Mesh cell around ``value`` (a thin band when the mesh is unknown)."""
        arr = np.asarray(self._grid_mesh().get(axis, []), dtype=float)
        if arr.size >= 2:
            j = int(np.searchsorted(arr, float(value)))
            j = min(max(j, 1), int(arr.size) - 1)
            return float(arr[j - 1]), float(arr[j])
        span = abs(float(self._axis_span(axis) or 0.0))
        half = max(1e-9, span * 5e-4)
        return float(value) - half, float(value) + half

    def port_box_at(
        self,
        key: str,
        a: float,
        b: float,
        plane: float,
        kind: str = "",
        orientation: str = "",
    ) -> dict | None:
        """Compute the port box for a click at ``(a, b)`` in the slice ``key``.

        The port runs along the slice normal (into the screen): from the bottom
        face of the clicked metal down to the top face of the next metal surface
        (if there is none below, the next one above is used instead — its bottom
        face). ``kind``/``orientation`` default to the menu selection. With a
        width axis the port is as wide as the clicked metal along that in-plane
        axis; MSL ports are one mesh cell long along the other in-plane axis
        (the line), a lumped area port stays a sheet at the click.

        Returns a dict with ``start``/``stop`` (drawing units), ``type``,
        ``direction``, ``prop_direction``/``exc_direction``, ``width_axis``/
        ``width``, ``metal``, ``partner`` and ``side`` — or ``None`` when no
        second metal is found.
        """
        ax_a, ax_b, normal = _SLICE_AXES[key]
        ia, ib, inorm = _AXIS[ax_a], _AXIS[ax_b], _AXIS[normal]
        layers = self._metal_layers(key, a, b)
        cur = self._layer_at(layers, plane)
        if cur is None:
            return None
        cur_lo, cur_hi, cur_info = cur
        eps = 1e-9
        below = [t for t in layers if t is not cur and t[1] <= cur_lo + eps]
        above = [t for t in layers if t is not cur and t[0] >= cur_hi - eps]
        side = ""
        partner = None
        if below:  # next metal surface below: bottom of the click -> its top
            partner = max(below, key=lambda t: t[1])
            start_n, stop_n, side = cur_lo, partner[1], "below"
        elif above:  # nothing below -> top of the click -> bottom of the next
            partner = min(above, key=lambda t: t[0])
            start_n, stop_n, side = cur_hi, partner[0], "above"
        if partner is None or abs(stop_n - start_n) <= eps:
            return None

        start = [0.0, 0.0, 0.0]
        stop = [0.0, 0.0, 0.0]
        start[ia], start[ib] = float(a), float(b)
        stop[ia], stop[ib] = float(a), float(b)
        start[inorm], stop[inorm] = float(start_n), float(stop_n)
        port_kind, width_axis = self._port_type, self._port_width_axis
        if kind:
            port_kind = "msl" if str(kind).lower() == "msl" else "lumped"
        if orientation:
            width_axis = str(orientation).strip().lower()
        box = {
            "type": port_kind,
            "start": start,
            "stop": stop,
            "direction": normal,
            "prop_direction": "",
            "exc_direction": "",
            "metal": self._primitive_name(cur_info),
            "partner": self._primitive_name(partner[2]),
            "side": side,
            "warning": "",
        }
        iw = _AXIS.get(str(width_axis or "").lower())
        if iw is not None and iw == inorm:
            iw = None  # the width must lie in the slice plane
        w_lo, w_hi = 0.0, 0.0
        if iw is not None:
            w_lo, w_hi = sorted((float(cur_info.start[iw]), float(cur_info.stop[iw])))
            if w_hi - w_lo <= eps:  # degenerate metal -> use the click
                w_lo = w_hi = float(a) if iw == ia else float(b)
        if port_kind != "msl":
            if iw is None:
                return box  # line: no in-plane extent at all
            # Area lumped port: as wide as the clicked metal, zero thickness
            # towards the other in-plane axis (a sheet at the click). The length
            # along the slice normal (metal face to metal face) is unchanged, so
            # openEMS sees a 2-D box with the full metal width.
            start[iw], stop[iw] = w_lo, w_hi
            box.update(width_axis=_axis_letter(iw), width=w_hi - w_lo)
            return box
        # MSL: as wide as the clicked metal and one mesh cell long along the line
        # (openEMS needs that cell for its propagation sense + its strip).
        if iw is None:
            iw = ia  # no/!in-plane orientation -> first in-plane axis
            w_lo, w_hi = sorted((float(cur_info.start[iw]), float(cur_info.stop[iw])))
            if w_hi - w_lo <= eps:
                w_lo = w_hi = float(a) if iw == ia else float(b)
        ip = ib if iw == ia else ia
        p_lo, p_hi = self._cell_around(_axis_letter(ip), float(a) if ip == ia else float(b))
        vals = {ia: [float(a), float(a)], ib: [float(b), float(b)]}
        vals[iw] = [w_lo, w_hi]
        vals[ip] = [p_lo, p_hi]
        for k in (ia, ib):
            start[k], stop[k] = vals[k][0], vals[k][1]
        box.update(
            prop_direction=_axis_letter(ip),
            exc_direction=normal,
            width_axis=_axis_letter(iw),
            width=w_hi - w_lo,
        )
        return box

    def _place_port_at(self, event) -> None:
        """Port mode: compute the port box at the clicked point and mark it red.

        The two in-plane coordinates come straight from the click, the third one
        from the current slice plane (the plane slider snaps to mesh lines, the
        click itself does not). The box (and, with a width axis, the width) is
        derived from the metal surfaces around the click - see
        :meth:`port_box_at`.
        """
        key = _slice_key(self.cmb_view.currentText())
        if key is None:
            return  # Overview / Cell sizes: no 2D coordinate system
        ax_a, ax_b, normal = _SLICE_AXES[key]
        ia, ib, inorm = _AXIS[ax_a], _AXIS[ax_b], _AXIS[normal]
        if event.xdata is None or event.ydata is None:
            return
        a, b = float(event.xdata), float(event.ydata)
        plane = float(self.spn_plane.value())
        self._port_marker = (key, a, b)
        try:
            self._redraw()
        except Exception as e:  # noqa: BLE001
            print(f"mesh viewer port marker redraw error: {e}")
        box = self.port_box_at(key, a, b, plane)
        if box is None:
            # no second metal surface: keep the old behaviour (click = both ends)
            pt = [0.0, 0.0, 0.0]
            pt[ia], pt[ib], pt[inorm] = a, b, plane
            iw = _AXIS.get(str(self._port_width_axis or "").lower())
            if iw is not None and iw == inorm:
                iw = None
            prop = ""
            if self._port_type == "msl":
                iw = ia if iw is None else iw
                prop = _axis_letter(ib if iw == ia else ia)
            box = {
                "type": self._port_type,
                "start": list(pt),
                "stop": list(pt),
                "direction": normal,
                "prop_direction": prop,
                "exc_direction": normal if self._port_type == "msl" else "",
                "width_axis": _axis_letter(iw) if iw is not None else "",
                "metal": "",
                "partner": "",
                "side": "",
                "warning": (
                    "no second metal surface found at the click — start/stop are "
                    "the clicked point; give the port a length by hand"
                ),
            }
        self.port_place_requested.emit(box)

    def clear(self) -> None:
        """Drop scene data only — do NOT touch matplotlib figures here.

        Calling clf()/draw_idle() on the live QtAgg canvas and then
        set_csx() (which recreates canvases) can hard-crash after openEMS
        has run in-process. set_csx() owns figure lifecycle.
        """
        self._csx = None
        self._project = None
        self._primitives = []
        self._ports = []
        self._nf2ff = None
        self._domain_override = None
        self._info_text = ""
        self._auto_mesh = None
        self._selected_lines = []
        self._sel_line = None
        self._update_controls_enabled()

    def reset_view(self) -> None:
        """Clear data AND redraw empty figures (New Project / no results).

        ``clear()`` deliberately keeps the matplotlib figures alive for the
        set_csx() lifecycle.  For a new project we need the visible leftovers
        gone too, so recreate the canvases and draw a neutral placeholder.
        """
        # Drop every scene cache, otherwise _redraw()/the scene info would
        # keep showing the previous project's geometry + domain.
        self._scene_infos = []
        self._scene_area = None
        self._domain_override = None
        self._scene_display = {}
        self._drawn_view = None
        self._port_marker = None
        self._critical = []
        self._critical_on = False
        self._highlight = {"boxes": [], "names": [], "label": ""}
        self.clear()  # data + controls (uses the cleared scene caches above)
        self._info_text = ""
        try:
            self._recreate_canvases()
            self._draw_placeholder()
            self._refresh_editor()
            self._update_controls_enabled()
            self._update_info()
            self._info_text = ""
            for canvas in (self.canvas_slice, self.canvas_cells):
                if canvas is not None:
                    canvas.draw_idle()
        except Exception as e:  # noqa: BLE001 - a reset must never crash
            print(f"mesh viewer reset error: {e}")
        try:
            self.critical_cells_changed.emit()
        except Exception:  # noqa: BLE001
            pass

    def _draw_placeholder(self) -> None:
        """Draw a neutral 'nothing loaded' message on both view tabs."""
        for fig in (self.fig_slice, self.fig_cells):
            if fig is None:
                continue
            try:
                fig.clf()
                ax = fig.add_subplot(111)
                ax.text(
                    0.5,
                    0.5,
                    "No project / mesh loaded",
                    transform=ax.transAxes,
                    ha="center",
                    va="center",
                    color="#777777",
                    fontsize=11,
                )
                ax.set_axis_off()
            except Exception as e:  # noqa: BLE001
                print(f"mesh viewer placeholder error: {e}")

    def clear_mesh(self) -> None:
        """Remove the mesh GRID but keep geometry / ports / NF2FF / domain.

        Geometry and the domain are cached from the last build (_collect_scene),
        so after the mesh is deleted the viewer still draws the structure, the
        ports, the NF2FF box and the domain outline — only the mesh grid goes.
        """
        self._csx = None
        self._auto_mesh = None
        self._selected_lines = []
        self._sel_line = None
        self._update_controls_enabled()
        self._update_info()
        try:
            self._refresh_editor()
        except Exception:  # noqa: BLE001
            pass
        self._redraw()

    @staticmethod
    def _safe_clear_fig(fig, canvas) -> None:
        try:
            fig.clf()
        except Exception:  # noqa: BLE001
            pass
        try:
            canvas.draw_idle()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------- actions
    def _on_view_changed(self, _idx: int) -> None:
        if _slice_key(self.cmb_view.currentText()) and self._csx is not None:
            # recalibrate plane spinbox + slider for the NEW slice normal and
            # pick a plane that shows geometry (the old value belongs to a
            # different axis and may cut nothing)
            self._update_plane_range(reset=True)
        self._update_controls_enabled()
        self._update_plane_info()
        self._redraw()

    def _update_controls_enabled(self) -> None:
        """Plane spinbox + slider: only meaningful with a CSX and a slice view."""
        has_scene = self._csx is not None or self._scene_area is not None
        active = _slice_key(self.cmb_view.currentText()) is not None and has_scene
        self.spn_plane.setEnabled(active)
        self.slider.setEnabled(active)
        self.slider_mesh.setEnabled(active and self.chk_mesh.isChecked())
        self._update_plane_info()
        self._update_mesh_info()

    def _mesh_alpha(self) -> float:
        """Mesh grid line alpha (0..1) from the visibility slider."""
        return float(self.slider_mesh.value()) / 100.0

    def _on_mesh_toggled(self, _checked: bool = False) -> None:
        self._update_controls_enabled()
        self._redraw()

    def _on_mesh_style_changed(self, _value: int = 0) -> None:
        self._update_mesh_info()
        self._redraw()

    def _update_mesh_info(self) -> None:
        """Readout next to the grid slider (alpha / line-width strength in %)."""
        txt = f"{int(self.slider_mesh.value())}%"
        if not self.chk_mesh.isChecked():
            txt += " (grid off)"
        self.lbl_mesh.setText(txt)

    @staticmethod
    def _ctrl_down_static() -> bool:
        try:
            from PySide6.QtWidgets import QApplication

            return bool(
                QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier
            )
        except Exception:  # noqa: BLE001 — headless: no Ctrl
            return False

    def _slider_fine(self) -> bool:
        """Ctrl held -> 10x finer steps and no snapping to mesh lines."""
        if self._slider_mods & Qt.KeyboardModifier.ControlModifier:
            return True
        return self._ctrl_down_static()

    def _slider_step(self) -> int:
        """Internal steps per slider position (10 by default, 1 with Ctrl)."""
        return 1 if self._slider_fine() else SLIDER_BASE_STEP

    def _set_slider_from_frac(self, frac: float) -> None:
        """Move the plane slider to ``frac`` (0..1 of the domain), no signals."""
        step = self._slider_step()
        pos = int(round(np.clip(frac, 0.0, 1.0) * SLIDER_RANGE / step)) * step
        self.slider.blockSignals(True)
        self.slider.setValue(int(np.clip(pos, 0, SLIDER_RANGE)))
        self.slider.blockSignals(False)

    def _update_plane_info(self) -> None:
        """Ctrl-mode hint next to the plane spinbox (the value is in the box)."""
        key = _slice_key(self.cmb_view.currentText())
        fine = key is not None and self._slider_fine()
        self.lbl_plane.setText("· fine" if fine else "")

    def _on_plane_changed(self, value: float) -> None:
        # keep the slider in sync (0..SLIDER_RANGE maps to the domain range)
        key = _slice_key(self.cmb_view.currentText())
        if key is None:
            return
        normal = _SLICE_AXES[key][2]
        area = self._grid_area()
        if area is not None:
            lo, hi = area[0][_AXIS[normal]], area[1][_AXIS[normal]]
            if hi > lo:
                self._set_slider_from_frac((value - lo) / (hi - lo))
        self._update_plane_info()
        self._redraw()

    def _on_slider(self, pos: int) -> None:
        key = _slice_key(self.cmb_view.currentText())
        if key is None:
            return
        normal = _SLICE_AXES[key][2]
        area = self._grid_area()
        if area is None:
            return
        # Base resolution: quantise to every SLIDER_BASE_STEP-th position (Ctrl
        # gives the raw 1-step resolution -> 10x finer).
        step = self._slider_step()
        if step > 1 and pos % step:
            pos = int(round(pos / step)) * step
            self.slider.blockSignals(True)
            self.slider.setValue(int(np.clip(pos, 0, SLIDER_RANGE)))
            self.slider.blockSignals(False)
        lo, hi = float(area[0][_AXIS[normal]]), float(area[1][_AXIS[normal]])
        value = lo + (hi - lo) * (pos / SLIDER_RANGE)
        # Normal mode snaps onto the nearest mesh line so the section visibly
        # jumps; Ctrl (fine) keeps the exact position so the finer steps (and
        # planes between mesh lines) are actually reachable.
        if not self._slider_fine():
            value = self._nearest_mesh_line(normal, value)
        self.spn_plane.blockSignals(True)
        self.spn_plane.setValue(value)
        self.spn_plane.blockSignals(False)
        self._update_plane_info()
        self._redraw()

    def current_csx(self):
        """The CSX currently shown (``None`` when no mesh has been built)."""
        return self._csx

    def _on_export_xml(self) -> None:
        if self._csx is None:
            QMessageBox.information(self, "Export", "No CSX loaded — build mesh first.")
            return
        from PySide6.QtWidgets import QFileDialog

        default = str((self.work_dir or Path(".")) / "csx_export.xml")
        path, _ = QFileDialog.getSaveFileName(
            self, "Export CSX XML", default, "XML files (*.xml)"
        )
        if not path:
            return
        try:
            out = export_csx_xml(self._csx, path)
            QMessageBox.information(self, "Export", f"CSX written to:\n{out}")
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Export failed", str(e))

    def _on_open_appcsxcad(self) -> None:
        """Export temporary XML and launch AppCSXCAD for true 3D review."""
        if self._csx is None:
            QMessageBox.information(self, "AppCSXCAD", "No CSX loaded — build mesh first.")
            return
        appcsxcad = self._find_appcsxcad()
        if not appcsxcad:
            QMessageBox.warning(
                self,
                "AppCSXCAD not found",
                "Could not locate AppCSXCAD.\n"
                "Set the openEMS root in Settings, or export XML manually.",
            )
            return
        work = self.scratch_dir or self.work_dir or Path(".")
        xml_path = Path(work) / "appcsxcad_view.xml"
        try:
            export_csx_xml(self._csx, xml_path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Export failed", str(e))
            return
        try:
            subprocess.Popen(
                [str(appcsxcad), str(xml_path)],
                cwd=str(appcsxcad.parent),
            )
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Launch failed", str(e))

    def _find_appcsxcad(self) -> Path | None:
        from app.platform_tools import find_appcsxcad

        root = ""
        try:
            from app.settings import AppSettings

            root = AppSettings.load().openems_root
        except Exception:  # noqa: BLE001
            pass
        found = find_appcsxcad(root)
        if found is not None:
            return found
        # CSXCAD may expose the binary path directly.
        try:
            from CSXCAD import AppCSXCAD_BIN

            if AppCSXCAD_BIN:
                candidate = Path(AppCSXCAD_BIN)
                if candidate.is_file():
                    return candidate
        except Exception:  # noqa: BLE001
            pass
        return None

    # ------------------------------------------------------------- drawing
    def _refresh(self) -> None:
        if self._csx is None:
            self.clear()
            return
        self._update_plane_range(reset=True)
        if _slice_key(self.cmb_view.currentText()) is None:
            # non-slice view active while meshing (Cell sizes / Overview):
            # _update_plane_range returns early, so put the plane on the origin
            # explicitly — a slice view must start at 0 mm after a fresh mesh
            self.spn_plane.setValue(0.0)
        self._update_info()
        self._redraw()

    def _update_plane_range(self, reset: bool = False) -> None:
        key = _slice_key(self.cmb_view.currentText())
        if key is None:
            return
        normal = _SLICE_AXES[key][2]
        area = self._grid_area()
        if area is None:
            return
        lo, hi = float(area[0][_AXIS[normal]]), float(area[1][_AXIS[normal]])
        self.spn_plane.setRange(lo, hi)
        # Map the slider onto the real domain so the plane actually lands on
        # mesh lines instead of the fixed 0..100 range.
        self.slider.blockSignals(True)
        self.slider.setRange(0, SLIDER_RANGE)
        if reset:
            # a freshly built / loaded mesh starts on the model origin
            # (clamped by the spinbox range when 0 lies outside the domain)
            self.spn_plane.setValue(0.0)
        self.spn_plane.setValue(self.spn_plane.value())
        self.slider.blockSignals(False)
        frac = (self.spn_plane.value() - lo) / (hi - lo) if hi > lo else 0.0
        self._set_slider_from_frac(frac)
        self._update_plane_info()

    def _nearest_mesh_line(self, normal: str, value: float) -> float:
        """Snap the plane value to the closest mesh line on the slice normal."""
        try:
            lines = np.asarray(self._grid_mesh()[normal], dtype=float)
            if lines.size == 0:
                return value
            return float(lines[np.argmin(np.abs(lines - value))])
        except Exception:  # noqa: BLE001
            return value

    def _coord_system(self) -> str:
        """'cylindrical' when the project context says so (else cartesian)."""
        proj = getattr(self, "_project", None)
        if proj is not None:
            return str(getattr(proj.mesh, "coord_system", "cartesian") or "cartesian")
        return "cartesian"

    def _update_info(self) -> None:
        if (
            self._csx is None
            and self._scene_area is None
            and not self._scene_infos
            and self._domain_override is None
            and not self._primitives
        ):
            # Nothing loaded (New Project): keep the info pane empty instead
            # of printing an "empty mesh / no primitives" skeleton.
            self._info_text = ""
            return
        lines: list[str] = []
        lines.append("=== Mesh ===")
        if self.mesh_outdated:
            lines.append(
                f"  OUTDATED: {self._mesh_outdated_reason} changed since the last "
                "build - the lines below are the old grid. Build Mesh again."
            )
        mesh = self._grid_mesh()
        from app.meshing.polar import axis_labels

        _labels = dict(zip("xyz", axis_labels(self._coord_system())))
        for d in "xyz":
            arr = mesh[d]
            if arr.size == 0:
                lines.append(f"  {_labels[d]}: (empty)")
                continue
            mids, sizes = mesh_cells_from_lines(arr)
            lines.append(
                f"  {_labels[d]}: {arr.size} lines, "
                f"cells {sizes.size}, "
                f"min {sizes.min():.4g}, max {sizes.max():.4g}, "
                f"range [{arr.min():.4g}, {arr.max():.4g}]"
            )
        if self._coord_system() == "cylindrical":
            lines.append("  (cylindrical: ρ/φ/z — φ stored in radians 0..2π)")
        area = self._grid_area()
        if area is not None:
            lines.append(
                f"  Domain: [{area[0][0]:.3g}, {area[0][1]:.3g}, {area[0][2]:.3g}] → "
                f"[{area[1][0]:.3g}, {area[1][1]:.3g}, {area[1][2]:.3g}]"
            )
        lines.append("")
        lines.append("=== Primitives (CSX) ===")
        infos = self._grid_infos()
        if not infos:
            lines.append("  (none)")
        for info in infos:
            lines.append(
                f"  {info.name} [{info.kind}] "
                f"({info.start[0]:.3g},{info.start[1]:.3g},{info.start[2]:.3g}) → "
                f"({info.stop[0]:.3g},{info.stop[1]:.3g},{info.stop[2]:.3g})"
            )
        if self._primitives:
            lines.append("")
            lines.append("=== Project primitives (dict) ===")
            for pr in self._primitives:
                st = pr.get("start", [0, 0, 0])
                sp = pr.get("stop", [0, 0, 0])
                lines.append(
                    f"  {pr.get('name', '?')} mat={pr.get('material', '?')} "
                    f"({st[0]:.3g},{st[1]:.3g},{st[2]:.3g}) → ({sp[0]:.3g},{sp[1]:.3g},{sp[2]:.3g})"
                )
        if self._ports:
            lines.append("")
            lines.append("=== Ports ===")
            for p in self._ports:
                st = getattr(p, "start", None) or p.get("start", [0, 0, 0])
                sp = getattr(p, "stop", None) or p.get("stop", [0, 0, 0])
                name = getattr(p, "name", None) or p.get("name", "port")
                rev = "  [rev]" if bool(getattr(p, "reverse", False)) else ""
                lines.append(
                    f"  {name}{rev}: ({st[0]:.3g},{st[1]:.3g},{st[2]:.3g}) → "
                    f"({sp[0]:.3g},{sp[1]:.3g},{sp[2]:.3g})"
                )
        if self._nf2ff is not None:
            lines.append("")
            lines.append("=== NF2FF ===")
            nf = self._nf2ff
            st = getattr(nf, "start", None)
            sp = getattr(nf, "stop", None)
            en = getattr(nf, "enabled", False)
            lines.append(f"  enabled={en}")
            if st and sp:
                lines.append(
                    f"  box: ({st[0]:.3g},{st[1]:.3g},{st[2]:.3g}) → ({sp[0]:.3g},{sp[1]:.3g},{sp[2]:.3g})"
                )
        self._info_text = "\n".join(lines)

    def info_text(self) -> str:
        return getattr(self, "_info_text", "")

    def _redraw(self) -> None:
        if self._csx is None and self._scene_area is None and not self._scene_infos:
            return  # nothing to show at all
        try:
            view = self.cmb_view.currentText()
            key = _slice_key(view)
            # Keep the current zoom when only a visibility toggle / style
            # changed (same view): the plot is rebuilt from scratch, so the
            # axes limits must be captured before and re-applied after.
            same_view = view == self._drawn_view
            keep_slice = self._figure_limits(self.fig_slice) if same_view else None
            keep_cells = self._figure_limits(self.fig_cells) if same_view else None
            if key is not None:
                self.plot_tabs.setCurrentIndex(0)
                self._draw_slice(key)
            elif view == "Overview":
                self.plot_tabs.setCurrentIndex(0)
                self._draw_overview()
            else:  # Cell sizes
                self.plot_tabs.setCurrentIndex(1)
                self._draw_cells()
            self._drawn_view = view
            if same_view:
                self._apply_figure_limits(self.fig_slice, keep_slice)
                self._apply_figure_limits(self.fig_cells, keep_cells)
                for canvas in (self.canvas_slice, self.canvas_cells):
                    if canvas is not None:
                        canvas.draw_idle()
        except Exception as e:  # noqa: BLE001 — never crash the GUI on redraw
            print(f"mesh viewer redraw error: {e}")

    @staticmethod
    def _figure_limits(fig) -> list[tuple[tuple[float, float], tuple[float, float]]] | None:
        """Axes limits of a figure (for zoom preservation across redraws)."""
        if fig is None or not fig.axes:
            return None
        out = []
        for ax in fig.axes:
            try:
                out.append((tuple(ax.get_xlim()), tuple(ax.get_ylim())))
            except Exception:  # noqa: BLE001
                return None
        return out

    @staticmethod
    def _apply_figure_limits(fig, keep) -> None:
        if not keep or fig is None or len(fig.axes) != len(keep):
            return
        for ax, (xlim, ylim) in zip(fig.axes, keep):
            ax.set_xlim(xlim)
            ax.set_ylim(ylim)

    def _collect_scene(self):
        """Return (mesh_lines, prim_infos, ports, nf2ff, area).

        Without a built CSX (mesh deleted) the cached geometry / domain from the
        last build is used, so geometry, ports, NF2FF and the domain stay visible
        while the mesh grid is gone.
        """
        if self._csx is not None:
            mesh = mesh_lines_from_csx(self._csx)
            infos = iter_primitive_infos(
                self._csx,
                coord_system=self._coord_system(),
                include_triangles=True,
            )
            csx_area = get_sim_area(self._csx)
            self._scene_infos = list(infos)
            self._scene_area = csx_area
            area = self._domain_override or csx_area
            infos = list(infos)
            self._scene_display = self._display_map(infos)
            return mesh, infos, self._ports, self._nf2ff, area
        empty = {"x": np.asarray([]), "y": np.asarray([]), "z": np.asarray([])}
        infos = list(self._scene_infos)
        self._scene_display = self._display_map(infos)
        area = self._domain_override or self._scene_area
        return empty, infos, self._ports, self._nf2ff, area

    # Cached-scene accessors: fall back to the last build when the mesh grid has
    # been deleted (_csx is None), so geometry / ports / NF2FF / domain survive.
    def _grid_mesh(self) -> dict:
        if self._csx is not None:
            try:
                return mesh_lines_from_csx(self._csx)
            except Exception:  # noqa: BLE001
                pass
        return {"x": np.asarray([]), "y": np.asarray([]), "z": np.asarray([])}

    def _grid_area(self):
        grid = None
        if self._csx is not None:
            try:
                grid = get_sim_area(self._csx)
            except Exception:  # noqa: BLE001
                grid = None
        if self._domain_override is not None:
            # The override is estimated from geometry + air margin + PML after a
            # Simulation Parameters edit.  While it still describes the loaded
            # grid (every face within about one cell) the grid's own extent is
            # exact; only a real change of the margin/boundary shows the new box.
            if grid is not None and self._override_matches_grid(grid):
                return grid
            return self._domain_override
        if grid is not None:
            return grid
        return self._scene_area

    def _override_matches_grid(self, grid) -> bool:
        try:
            lo, hi = self._domain_override
            g = self._csx.GetGrid()
            for i in range(3):
                lines = np.asarray(g.GetLines(i), dtype=float)
                cell = float(np.max(np.diff(lines))) if lines.size > 1 else 0.0
                tol = 1.5 * cell + 1e-9
                if abs(float(lo[i]) - float(grid[0][i])) > tol:
                    return False
                if abs(float(hi[i]) - float(grid[1][i])) > tol:
                    return False
            return True
        except Exception:  # noqa: BLE001
            return False

    def _grid_infos(self) -> list:
        if self._csx is not None:
            try:
                return list(
                    iter_primitive_infos(
                        self._csx,
                        coord_system=self._coord_system(),
                        include_triangles=True,
                    )
                )
            except Exception:  # noqa: BLE001
                return list(self._scene_infos)
        return list(self._scene_infos)

    def _outside_names(self, infos, area) -> set[str]:
        """Names of primitives that stick out of the FDTD domain.

        A symmetry plane cuts the domain on purpose: the mirrored half of the
        structure lies outside the computed box but is represented by the
        PEC/PMC wall.  The domain is therefore unfolded about every plane
        before the test, so only real overflow is reported.
        """
        try:
            return {
                info.name
                for info, _j, _a, _s in primitives_outside_domain(
                    infos, self._unfold_symmetry(area)
                )
            }
        except Exception:  # noqa: BLE001
            return set()

    def _unfold_symmetry(self, area):
        """Domain box mirrored about the project's symmetry planes."""
        if area is None or self._coord_system() != "cartesian":
            return area
        boundary = getattr(self._project, "boundary", None)
        try:
            from app.meshing.symmetry import AXES, planes

            sym = planes(boundary)
        except Exception:  # noqa: BLE001
            return area
        if not sym:
            return area
        lo = [float(v) for v in area[0]]
        hi = [float(v) for v in area[1]]
        for ax, (_kind, plane) in sym.items():
            i = AXES.index(ax)
            if abs(lo[i] - plane) <= abs(hi[i] - plane):
                lo[i] = min(lo[i], 2.0 * plane - hi[i])
            else:
                hi[i] = max(hi[i], 2.0 * plane - lo[i])
        return [lo, hi]

    @staticmethod
    def _cell_span(mesh: dict, axis_name: str, coord: float) -> float:
        """Largest cell that touches ``coord`` on ``axis_name`` (0 if unknown).

        Used so degenerate features (ports perpendicular to the slice) show up
        for the cells they belong to instead of requiring an exact plane hit.
        """
        try:
            lines = np.sort(np.asarray(mesh.get(axis_name, []), dtype=float))
        except Exception:  # noqa: BLE001
            return 0.0
        if lines.size < 2:
            return 0.0
        below = lines[lines <= coord]
        above = lines[lines >= coord]
        cells: list[float] = []
        if below.size >= 2:
            cells.append(float(below[-1] - below[-2]))
        if above.size >= 2:
            cells.append(float(above[1] - above[0]))
        if not cells:
            cells = [float(np.max(np.diff(lines)))]
        return max(cells)

    @staticmethod
    def _is_port_artifact(kind: str, name: str = "") -> bool:
        """True for CSX properties that belong to a port, not to the structure.

        openEMS stores every port as a set of CSX primitives (LumpedElement,
        Excitation, ProbeBox/ResBox) whose sliding-plane footprints used to be
        drawn by the *structure* block.  A user-placed lumped element is also
        a ``LumpedElement`` property; only the generated ``port_*`` names are
        port artifacts, so it stays part of the structure.
        """
        k = (kind or "").lower()
        n = (name or "").lower()
        if any(tok in k for tok in ("excitation", "probe", "resbox", "dump")):
            return True
        return "lumped" in k and n.startswith("port_")

    @staticmethod
    def _legend_group(label) -> str:
        """Legend text grouped by material/object base name.

        CSX primitives are named ``copper#1``, ``copper#2``, …; one legend row
        per primitive made the legend huge and covered the plot.  The artist
        labels keep the full CSX name (used for hit-testing and the per-object
        display settings); only the legend groups them.  The selected object's
        full name is already in the title.
        """
        name = str(label or "")
        return name.split("#", 1)[0] or name

    def _draw_slice(self, view: str) -> None:
        ax_a, ax_b, normal = _SLICE_AXES[view]
        ia, ib, inorm = _AXIS[ax_a], _AXIS[ax_b], _AXIS[normal]
        eps = 1e-9  # shared tolerance: also used by the ports block below,
        #             so it must exist even when the geometry is hidden
        plane = float(self.spn_plane.value())
        mesh, infos, ports, nf2ff, area = self._collect_scene()
        outside = self._outside_names(infos, area)

        if self.fig_slice is None or self.canvas_slice is None:
            self._recreate_canvases()
        self.fig_slice.clf()
        ax = self.fig_slice.add_subplot(111)

        # Domain outline
        if area is not None:
            x0, y0 = area[0][ia], area[0][ib]
            x1, y1 = area[1][ia], area[1][ib]
            ax.add_patch(
                Rectangle(
                    (x0, y0), x1 - x0, y1 - y0,
                    fill=False, edgecolor=self._colors.get("domain", "#000000"),
                    linewidth=1.2, linestyle="--", label="Domain",
                )
            )

        # Mesh grid lines
        if self.chk_mesh.isChecked():
            alpha = self._mesh_alpha()
            lw = 0.3 + 1.4 * alpha
            for lines, idx in ((mesh[ax_a], ia), (mesh[ax_b], ib)):
                arr = np.sort(np.asarray(lines, dtype=float))
                if arr.size == 0:
                    continue
                if idx == ia:
                    ax.vlines(
                        arr, *self._axis_limits(area, ib),
                        colors=self._colors.get("grid", "#707070"),
                        linewidths=lw, alpha=alpha,
                    )
                else:
                    ax.hlines(
                        arr, *self._axis_limits(area, ia),
                        colors=self._colors.get("grid", "#707070"),
                        linewidths=lw, alpha=alpha,
                    )

        # Critical cells (mesh report / last run): only the cells that set the
        # timestep. Axis findings are whole-plane regions → outline only, so the
        # grid stays visible; the exact engine cell gets a filled box.
        for cell in self._critical_marks():
            lo, hi = cell.lo, cell.hi
            # An axis finding is a whole plane: in a slice whose normal *is* that
            # axis it would cover the entire frame (and hide everything). Only
            # the exact engine cell is drawn there as a box.
            if cell.kind != "engine_timestep" and cell.axis == inorm:
                continue
            if not (lo[inorm] - eps <= plane <= hi[inorm] + eps):
                continue  # this cell does not touch the slice plane
            x0, y0 = float(lo[ia]), float(lo[ib])
            w, h = float(hi[ia]) - x0, float(hi[ib]) - y0
            if w <= 0.0 or h <= 0.0:
                continue
            engine = cell.kind == "engine_timestep"
            accepted = bool(getattr(cell, "accepted", False))
            penalty = float(getattr(cell, "penalty", 1.0) or 1.0)
            base = self._colors.get("critical", "#c62828")
            if accepted:
                edge, face, lw, style = "#9e9e9e", (0.6, 0.6, 0.6, 0.16), 1.0, "-"
                label = "accepted cell"
            else:
                # Stronger fill / line for worse runtime penalties.
                if engine or penalty >= 100.0:
                    alpha, lw = 0.32, 2.0
                    label = "critical cell (>=100x)" if penalty >= 100.0 else "critical cell"
                elif penalty >= 10.0:
                    alpha, lw = 0.24, 1.4
                    label = "critical region (>=10x)"
                else:
                    alpha, lw = 0.14, 1.0
                    label = "critical region"
                edge = base
                face = to_rgba(base, alpha)
                style = "-" if engine else (0, (4, 2))
            ax.add_patch(
                Rectangle(
                    (x0, y0), w, h,
                    facecolor=face,
                    edgecolor=edge,
                    linewidth=lw,
                    linestyle=style,
                    zorder=6,
                    label=label,
                )
            )

        # Pending Mesh-Editor overrides on the in-plane axes — shown before a
        # rebuild so the user sees exactly what will be added / removed.
        mesh_spec = self._mesh_spec()
        if mesh_spec is not None:
            adds = self._lines_dict(mesh_spec, "manual_mesh_lines", create=False)
            rems = self._lines_dict(mesh_spec, "manual_mesh_lines_removed", create=False)
            for axn, idx in ((ax_a, ia), (ax_b, ib)):
                g = np.asarray(mesh.get(axn, []), dtype=float)

                def _on_grid(c, g=g):
                    return g.size > 0 and float(np.min(np.abs(g - c))) <= 1e-6

                for c in adds.get(axn, []) or []:
                    c = float(c)
                    if _on_grid(c):
                        continue  # already applied -> a normal grid line by now
                    if idx == ia:
                        ax.axvline(c, color="#2e7d32", linestyle="--", linewidth=1.2,
                                   alpha=0.9, label="manual line (pending)")
                    else:
                        ax.axhline(c, color="#2e7d32", linestyle="--", linewidth=1.2,
                                   alpha=0.9, label="manual line (pending)")
                for c in rems.get(axn, []) or []:
                    c = float(c)
                    if not _on_grid(c):
                        continue  # applied -> the line is already gone
                    if idx == ia:
                        ax.axvline(c, color="#c62828", linestyle=":", linewidth=1.2,
                                   alpha=0.9, label="removed line (pending)")
                    else:
                        ax.axhline(c, color="#c62828", linestyle=":", linewidth=1.2,
                                   alpha=0.9, label="removed line (pending)")

        # Emphasise the line selected in the editor list (only when it lies in
        # this slice plane).
        # Highlight ONLY the selected line(s) (no full-height/width band: a span
        # changes the data limits under aspect='equal' -> the view jumps).
        for saxis, scoord in getattr(self, "_selected_lines", []) or []:
            for axn, idx in ((ax_a, ia), (ax_b, ib)):
                if axn != saxis:
                    continue
                if idx == ia:
                    ax.axvline(scoord, color="#ff9800", linewidth=2.8, zorder=7,
                               label="selected line")
                else:
                    ax.axhline(scoord, color="#ff9800", linewidth=2.8, zorder=7,
                               label="selected line")

        # Geometry primitives: draw 2D footprint when the box intersects the slice plane
        if self.chk_geom.isChecked():
            eps = 1e-9
            # Low priority first: a metal patch (priority 100) must stay
            # visible on top of the dielectric (10) it sits on — CSXCAD
            # resolves overlapping objects by priority as well.
            for info in sorted(infos, key=lambda i: int(getattr(i, "priority", 0) or 0)):
                if self._is_port_artifact(info.kind, info.name):
                    continue  # ports are drawn by the "Show ports" block below
                if self._info_hidden(info):
                    continue  # object switched invisible in the Geometry dialog
                lo_n, hi_n = info.start[inorm], info.stop[inorm]
                tol = _plane_tol(lo_n, hi_n)
                if plane < lo_n - tol or plane > hi_n + tol:
                    continue
                x0, x1 = info.start[ia], info.stop[ia]
                y0, y1 = info.start[ib], info.stop[ib]
                color = self._object_color(info.kind, info.name, self._info_display(info))
                bad = info.name in outside
                circle = _circle_in_slice(
                    info.start, info.stop, getattr(info, "radius", 0.0), ia, ib, inorm
                )
                if circle is not None:  # cylinder: draw the true cross-section
                    cx, cy, r = circle
                    ax.add_patch(
                        Circle(
                            (cx, cy), r,
                            facecolor=color,
                            edgecolor=(1.0, 0.0, 0.0, 1.0) if bad else self._object_edge(color),
                            linewidth=2.0 if bad else 1.0,
                            label=info.name,
                        )
                    )
                    continue
                if getattr(info, "line_points", ()):  # wire / curve polyline
                    _paths = _line_cut_paths(
                        info.line_points, ia, ib, inorm, plane, tol
                    )
                    for _path in _paths:
                        _xs, _ys = zip(*_path)
                        ax.plot(
                            _xs,
                            _ys,
                            color=color,
                            linewidth=(
                                2.0
                                if getattr(info, "wire_radius", 0.0)
                                else 1.2
                            ),
                            label=info.name,
                        )
                    if _paths:
                        continue
                if getattr(info, "poly_points", ()):  # polygon: true outline
                    _draw_polygon_paths(
                        ax,
                        _polygon_cut_paths(
                            info.poly_points, info.poly_axis, info.poly_coord,
                            info.poly_length, ia, ib, inorm, plane, tol,
                        ),
                        facecolor=color,
                        edgecolor=(1.0, 0.0, 0.0, 1.0) if bad else self._object_edge(color),
                        linewidth=2.0 if bad else 1.0,
                        label=info.name,
                    )
                    continue
                triangles = getattr(info, "triangles", None)
                if triangles is not None:
                    tri_tol = 1e-6 * max(1.0, abs(float(plane)))
                    coplanar = [
                        tri
                        for tri in np.asarray(triangles, dtype=float)
                        if tri.shape == (3, 3)
                        and all(
                            abs(float(tri[k, inorm]) - float(plane)) <= tri_tol
                            for k in range(3)
                        )
                    ]
                    if coplanar:
                        pc = PolyCollection(
                            [tri[:, [ia, ib]] for tri in coplanar],
                            facecolors=[color],
                            edgecolors="none",
                        )
                        pc.set_label(info.name)
                        ax.add_collection(pc)
                    segments = _triangle_slice_segments(
                        triangles, ia, ib, inorm, plane
                    )
                    if segments:
                        lc = LineCollection(
                            segments,
                            colors=[color],
                            linewidths=2.0 if bad else 1.4,
                        )
                        lc.set_label(info.name)
                        ax.add_collection(lc)
                        continue
                    if coplanar:
                        continue
                ax.add_patch(
                    Rectangle(
                        (x0, y0), x1 - x0, y1 - y0,
                        facecolor=color,
                        edgecolor=(1.0, 0.0, 0.0, 1.0) if bad else self._object_edge(color),
                        linewidth=2.0 if bad else 1.0,
                        label=info.name,
                    )
                )

        # Project primitives (dicts) as extra outlines
        if self.chk_geom.isChecked():
            eps = 1e-9
            for pr in self._primitives:
                disp = self._object_display(str(pr.get("name") or ""))
                if not display_visible(disp):
                    continue  # object switched invisible in the Geometry dialog
                kind = str(pr.get("kind") or "box")
                st = pr.get("start", [0, 0, 0])
                sp = pr.get("stop", [0, 0, 0])
                if kind == "polygon":
                    # the dict's start/stop can be stale after the points were
                    # edited -> derive the AABB from the outline itself
                    bb = _polygon_bbox(
                        pr.get("points") or [],
                        pr.get("axis") or "z",
                        float(pr.get("coord") or 0.0),
                        float(pr.get("length") or 0.0),
                    )
                    if bb is not None:
                        st, sp = bb
                tol = _plane_tol(st[inorm], sp[inorm])
                if plane < st[inorm] - tol or plane > sp[inorm] + tol:
                    continue
                x0, x1 = st[ia], sp[ia]
                y0, y1 = st[ib], sp[ib]
                mat = pr.get("material", "")
                color = self._object_color(
                    "Metal" if "copper" in mat or "ground" in mat else "Material",
                    str(pr.get("name", mat)),
                    disp,
                )
                edge = color[:3] + (max(0.9, color[3]),)
                if kind in ("wire", "curve"):
                    _paths = _line_cut_paths(
                        pr.get("points") or [], ia, ib, inorm, plane, tol
                    )
                    for _path in _paths:
                        _xs, _ys = zip(*_path)
                        ax.plot(
                            _xs,
                            _ys,
                            color=edge,
                            linewidth=1.5,
                            linestyle=":",
                        )
                    if _paths:
                        continue
                if kind == "polygon":
                    _draw_polygon_paths(
                        ax,
                        _polygon_cut_paths(
                            pr.get("points") or [],
                            pr.get("axis") or "z",
                            float(pr.get("coord") or 0.0),
                            float(pr.get("length") or 0.0),
                            ia, ib, inorm, plane, tol,
                        ),
                        facecolor="none",
                        edgecolor=edge,
                        linewidth=1.5,
                        linestyle=":",
                    )
                    continue
                circle = None
                if str(pr.get("kind")) == "cylinder":
                    # dict start/stop are the AXIS endpoints -> build the AABB
                    r = float(pr.get("radius") or 0.0)
                    bb0 = [min(st[k], sp[k]) - r for k in range(3)]
                    bb1 = [max(st[k], sp[k]) + r for k in range(3)]
                    circle = _circle_in_slice(bb0, bb1, r, ia, ib, inorm)
                    if circle is None:  # tilted cylinder: bounding box
                        x0, x1 = bb0[ia], bb1[ia]
                        y0, y1 = bb0[ib], bb1[ib]
                if circle is not None:
                    cx, cy, r = circle
                    ax.add_patch(
                        Circle(
                            (cx, cy), r,
                            fill=False, edgecolor=edge,
                            linewidth=1.5, linestyle=":",
                        )
                    )
                    continue
                ax.add_patch(
                    Rectangle(
                        (x0, y0), x1 - x0, y1 - y0,
                        fill=False, edgecolor=edge,
                        linewidth=1.5, linestyle=":",
                    )
                )

        # Ports
        if self.chk_ports.isChecked():
            for p in ports:
                st = getattr(p, "start", None) or (p.get("start") if isinstance(p, dict) else None)
                sp = getattr(p, "stop", None) or (p.get("stop") if isinstance(p, dict) else None)
                if not st or not sp:
                    continue
                lo_n, hi_n = min(st[inorm], sp[inorm]), max(st[inorm], sp[inorm])
                # A port that lies perpendicular to the slice has (almost) no
                # extent along the normal — show it for the cells touching it
                # instead of only when the plane hits its exact coordinate.
                tol = self._cell_span(mesh, normal, (lo_n + hi_n) / 2.0)
                if plane < lo_n - tol or plane > hi_n + tol:
                    continue
                x0, x1 = min(st[ia], sp[ia]), max(st[ia], sp[ia])
                y0, y1 = min(st[ib], sp[ib]), max(st[ib], sp[ib])
                active = bool(getattr(p, "active", True))
                # inactive ports (PortDef.active=False) are greyed out
                port_color = self._colors.get("port", "#e53935")
                inactive_color = self._colors.get("port_inactive", "#8a8a8a")
                face = to_rgba(port_color, 0.55) if active else to_rgba(inactive_color, 0.35)
                edge = port_color if active else inactive_color
                linestyle = "-" if active else ":"
                label = "Ports" if active else "Ports (off)"
                # degenerate (line/point) ports → draw marker at center
                if abs(x1 - x0) < eps and abs(y1 - y0) < eps:
                    ax.plot(
                        [(x0 + x1) / 2], [(y0 + y1) / 2],
                        marker="o", markersize=8,
                        color=port_color if active else inactive_color,
                        markeredgecolor="white", markeredgewidth=0.8, zorder=5,
                        label=label,
                    )
                else:
                    ax.add_patch(
                        Rectangle(
                            (x0, y0), x1 - x0, y1 - y0,
                            facecolor=face,
                            edgecolor=edge, linewidth=1.2, linestyle=linestyle,
                            zorder=5,
                            label=label,
                        )
                    )

        # Port mode: the unconfirmed click is marked with a red dot (+ coords)
        if self._port_marker is not None and self._port_marker[0] == view:
            _mk, mx, my = self._port_marker
            ax.plot(
                [mx], [my], marker="o", markersize=11,
                color=self._colors.get("port", "#e53935"),
                markeredgecolor="white", markeredgewidth=1.2, zorder=9,
                label="New port",
            )
            ax.annotate(
                f"({mx:.4g}, {my:.4g})", (mx, my), textcoords="offset points",
                xytext=(8, 8), color=self._colors.get("port", "#e53935"),
                fontsize=8, zorder=9,
            )

        # NF2FF box footprint
        if self.chk_nf2ff.isChecked() and _nf2ff_is_on(nf2ff):
            st = getattr(nf2ff, "start", None)
            sp = getattr(nf2ff, "stop", None)
            if st and sp:
                if not (plane < min(st[inorm], sp[inorm]) or plane > max(st[inorm], sp[inorm])):
                    x0, x1 = min(st[ia], sp[ia]), max(st[ia], sp[ia])
                    y0, y1 = min(st[ib], sp[ib]), max(st[ib], sp[ib])
                    ax.add_patch(
                        Rectangle(
                            (x0, y0), x1 - x0, y1 - y0,
                            fill=False, edgecolor=self._colors.get("nf2ff", "#800080"),
                            linewidth=1.4, linestyle="-.", label="NF2FF",
                        )
                    )

        # Object selected in the Project / Geometry list -> thick outline
        sel_drawn = self._draw_highlight(ax, ia, ib, inorm, plane)

        ax.set_xlabel(ax_a + " [mm]")
        ax.set_ylabel(ax_b + " [mm]")
        note = "  [OUTSIDE DOMAIN]" if outside else ""
        if self.mesh_outdated:
            note += "  [MESH OUTDATED - Build Mesh]"
        sel = ""
        hl = getattr(self, "_highlight", None) or {}
        if hl.get("boxes") or hl.get("names"):
            label = hl.get("label") or "selection"
            sel = (
                f"  [selected: {label}]"
                if sel_drawn
                else f"  [selected: {label} - not in this plane]"
            )
        ax.set_title(
            f"{view} slice @ {normal}={plane:.4g} mm{note}{sel}",
            color="red" if outside else ("#c45f00" if self.mesh_outdated else "black"),
        )
        # Mesh cells must stay square (1:1) - stretching would misrepresent
        # the physical geometry.
        ax.set_aspect("equal", adjustable="datalim")
        ax.grid(True, alpha=0.25)
        # unique legend entries
        handles, labels = ax.get_legend_handles_labels()
        seen: dict[str, object] = {}
        for h, l in zip(handles, labels):
            key = self._legend_group(l)
            if key and key not in seen:
                seen[key] = h
        if seen:
            # Legend inside the axes.  With equal data aspect an outside legend
            # reserves a wide strip and shrinks the mesh plot, especially for
            # wide planes (the old code could leave a third of the view empty).
            self.canvas_slice._tight_rect = None
            self.fig_slice.tight_layout()
            ax.legend(
                seen.values(),
                seen.keys(),
                loc="upper right",
                fontsize=8,
                borderaxespad=0.4,
                framealpha=0.92,
            )
        else:
            self.canvas_slice._tight_rect = None
            self.fig_slice.tight_layout()
        self.canvas_slice.draw_idle()

    def _draw_overview(self) -> None:
        mesh, infos, ports, nf2ff, area = self._collect_scene()
        outside = self._outside_names(infos, area)
        if self.fig_slice is None or self.canvas_slice is None:
            self._recreate_canvases()
        self.fig_slice.clf()
        # 2x2: XY footprint, XZ, YZ, plus domain summary text
        axes_defs = [("XY", 0, 1, 2), ("XZ", 0, 2, 1), ("YZ", 1, 2, 0)]
        for k, (name, ia, ib, inorm) in enumerate(axes_defs):
            ax = self.fig_slice.add_subplot(2, 2, k + 1)
            if area is not None:
                ax.add_patch(
                    Rectangle(
                        (area[0][ia], area[0][ib]),
                        area[1][ia] - area[0][ia],
                        area[1][ib] - area[0][ib],
                        fill=False, edgecolor=self._colors.get("domain", "#000000"),
                        linestyle="--", linewidth=1.0,
                    )
                )
            for info in sorted(infos, key=lambda i: int(getattr(i, "priority", 0) or 0)):
                if self._info_hidden(info):
                    continue  # object switched invisible in the Geometry dialog
                color = self._object_color(info.kind, info.name, self._info_display(info))
                bad = info.name in outside
                circle = _circle_in_slice(
                    info.start, info.stop, getattr(info, "radius", 0.0), ia, ib, inorm
                )
                if circle is not None:  # cylinder: true cross-section
                    cx, cy, r = circle
                    ax.add_patch(
                        Circle(
                            (cx, cy), r,
                            facecolor=color,
                            edgecolor=(1.0, 0.0, 0.0, 1.0) if bad else self._object_edge(color, 0.8),
                            linewidth=2.0 if bad else 0.8,
                        )
                    )
                    continue
                if getattr(info, "line_points", ()):  # wire / curve projection
                    _p = list(info.line_points)
                    if len(_p) >= 2:
                        ax.plot(
                            [p[ia] for p in _p],
                            [p[ib] for p in _p],
                            color=color,
                            linewidth=(
                                2.0
                                if getattr(info, "wire_radius", 0.0)
                                else 1.2
                            ),
                        )
                        continue
                if getattr(info, "poly_points", ()):  # polygon: true outline
                    _draw_polygon_paths(
                        ax,
                        _polygon_cut_paths(
                            info.poly_points, info.poly_axis, info.poly_coord,
                            info.poly_length, ia, ib, inorm, None, 0.0,
                        ),
                        facecolor=color,
                        edgecolor=(1.0, 0.0, 0.0, 1.0) if bad else self._object_edge(color, 0.8),
                        linewidth=2.0 if bad else 0.8,
                    )
                    continue
                triangles = getattr(info, "triangles", None)
                if triangles is not None:
                    projections = _triangle_projections(triangles, ia, ib)
                    if projections:
                        pc = PolyCollection(
                            projections,
                            facecolors=[color],
                            edgecolors=(
                                (1.0, 0.0, 0.0, 1.0)
                                if bad
                                else self._object_edge(color, 0.5)
                            ),
                            linewidths=0.35,
                        )
                        ax.add_collection(pc)
                        continue
                ax.add_patch(
                    Rectangle(
                        (info.start[ia], info.start[ib]),
                        info.stop[ia] - info.start[ia],
                        info.stop[ib] - info.start[ib],
                        facecolor=color,
                        edgecolor=(1.0, 0.0, 0.0, 1.0) if bad else self._object_edge(color, 0.8),
                        linewidth=2.0 if bad else 0.8,
                    )
                )
            if self.chk_ports.isChecked():
                for p in ports:
                    st = getattr(p, "start", None) or (p.get("start") if isinstance(p, dict) else None)
                    sp = getattr(p, "stop", None) or (p.get("stop") if isinstance(p, dict) else None)
                    if not st or not sp:
                        continue
                    cx = 0.5 * (st[ia] + sp[ia])
                    cy = 0.5 * (st[ib] + sp[ib])
                    active = bool(getattr(p, "active", True))
                    ax.plot(
                        [cx], [cy], marker="o", markersize=5,
                        color=(
                            self._colors.get("port", "#e53935")
                            if active
                            else self._colors.get("port_inactive", "#8a8a8a")
                        ),
                        zorder=5,
                    )
            if self.chk_nf2ff.isChecked() and _nf2ff_is_on(nf2ff):
                st = getattr(nf2ff, "start", None)
                sp = getattr(nf2ff, "stop", None)
                if st and sp:
                    ax.add_patch(
                        Rectangle(
                            (min(st[ia], sp[ia]), min(st[ib], sp[ib])),
                            abs(sp[ia] - st[ia]), abs(sp[ib] - st[ib]),
                            fill=False, edgecolor=self._colors.get("nf2ff", "#800080"),
                            linestyle="-.", linewidth=1.2,
                        )
                    )
            # object selected in the Project / Geometry list -> thick outline
            self._draw_highlight(ax, ia, ib, inorm, None)
            ax.set_xlabel("xyz"[ia] + " [mm]")
            ax.set_ylabel("xyz"[ib] + " [mm]")
            ax.set_title(f"{name} projection")
            ax.set_aspect("equal", adjustable="datalim")
            ax.grid(True, alpha=0.25)

        # 4th subplot: mesh stats text
        ax = self.fig_slice.add_subplot(2, 2, 4)
        ax.axis("off")
        txt = ["Mesh cells per axis:"]
        for d in "xyz":
            _, sizes = mesh_cells_from_lines(mesh[d])
            if sizes.size:
                txt.append(
                    f"  {d}: n={sizes.size}  min={sizes.min():.4g}  "
                    f"max={sizes.max():.4g}  mean={sizes.mean():.4g}"
                )
            else:
                txt.append(f"  {d}: empty")
        if area is not None:
            txt.append("")
            txt.append(
                f"Domain size:\n  "
                f"{area[1][0]-area[0][0]:.4g} × {area[1][1]-area[0][1]:.4g} × {area[1][2]-area[0][2]:.4g} mm"
            )
        txt.append("")
        txt.append(f"Primitives: {len(infos)}")
        txt.append(f"Ports: {len(ports)}")
        if outside:
            txt.append("")
            txt.append(f"OUTSIDE DOMAIN: {len(outside)}")
            for name in sorted(outside)[:4]:
                txt.append(f"  ! {name}")
            if len(outside) > 4:
                txt.append(f"  ... +{len(outside) - 4} more")
        ax.text(0.05, 0.95, "\n".join(txt), transform=ax.transAxes,
                va="top", ha="left", family="monospace", fontsize=9,
                color="red" if outside else "black")
        self.canvas_slice._tight_rect = None
        self.fig_slice.tight_layout()
        self.canvas_slice.draw_idle()

    def _draw_cells(self) -> None:
        mesh = self._grid_mesh()
        if self.fig_cells is None or self.canvas_cells is None:
            self._recreate_canvases()
        self.fig_cells.clf()
        axes = self.fig_cells.subplots(1, 3)
        for ax, d in zip(axes, "xyz"):
            arr = mesh[d]
            if arr.size < 2:
                ax.set_title(f"{d}: empty")
                continue
            mids, sizes = mesh_cells_from_lines(arr)
            ax.plot(mids, sizes, ".", ms=3, color="steelblue")
            # critical cells of this axis (mesh report / last run): the engine
            # cell is a 3-D cell, so it is marked in all three plots
            idx = "xyz".index(d)
            marks = [
                c for c in self._critical_marks()
                if c.kind == "engine_timestep" or c.axis == idx
            ]
            for c in marks:
                lo, hi = float(c.lo[idx]), float(c.hi[idx])
                size = float(c.cell_size)
                accepted = bool(getattr(c, "accepted", False))
                penalty = float(getattr(c, "penalty", 1.0) or 1.0)
                base = self._colors.get("critical", "#c62828")
                col = "#9e9e9e" if accepted else base
                fill_alpha = 0.10 if penalty < 10.0 else (0.16 if penalty < 100.0 else 0.24)
                if c.kind == "engine_timestep":
                    ax.plot(
                        [0.5 * (lo + hi)], [size], "o", ms=7, mfc="none",
                        mec=col, mew=1.8 if penalty >= 100.0 else 1.4, zorder=6,
                    )
                else:
                    # a merged region: the span plus the size of its smallest cell
                    ax.axvspan(lo, hi, color=col, alpha=fill_alpha, lw=0, zorder=0)
                    ax.hlines(size, lo, hi, colors=col,
                              linewidth=1.6 if penalty >= 10.0 else 1.2,
                              zorder=6)
                    # anchor marker: a one-cell region is only a hairline wide
                    ax.plot([0.5 * (lo + hi)], [size], "v", ms=5,
                            color=col, zorder=6)
            ax.set_xlabel(f"{d} position [mm]")
            ax.set_ylabel("cell size [mm]")
            ax.set_title(f"{d}: {sizes.size} cells")
            ax.grid(True, alpha=0.3)
        self.fig_cells.tight_layout()
        self.canvas_cells.draw_idle()

    @staticmethod
    def _axis_limits(area, idx: int) -> tuple[float, float]:
        if area is None:
            return (-1.0, 1.0)
        lo, hi = float(area[0][idx]), float(area[1][idx])
        if hi <= lo:
            return (lo - 1.0, lo + 1.0)
        return (lo, hi)
