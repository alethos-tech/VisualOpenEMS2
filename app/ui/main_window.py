"""Main window — English UI for FreeCAD → openEMS workflow."""

from __future__ import annotations

import base64
import json
import time
import traceback
from collections import deque
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue

from PySide6 import QtCore
from PySide6.QtCore import QEvent, QUrl, QObject, Qt, QTimer, Signal, QThread
from PySide6.QtGui import (
    QAction,
    QColor,
    QCursor,
    QDesktopServices,
    QFont,
    QImage,
    QKeySequence,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDockWidget,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QStatusBar,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.freecad_io.importer import load_geometry_file, overall_bounds
from app.addons import (
    activate_ai_addon,
    activate_odbpp_addon,
    find_ai_addon,
    find_odbpp_addon,
    install_ai_addon_zip,
    install_odbpp_addon_zip,
)
from app.log_filter import CATEGORIES as LOG_CATEGORIES, classify_message
from app.models.project import GeomAssignment, PortDef, Project
from app.models.port_width import (
    AXES as PORT_WIDTH_AXES,
    metal_name_at_port,
    normalize_mode as normalize_port_width,
    primitive_span,
    rebuild_box as rebuild_port_width_box,
)
from app.ui.input_alignment import align_left as align_input_left
from app.runlog import (
    format_engine_elapsed,
    format_run_end,
    format_run_start,
    format_run_step,
)
from app.settings import AppSettings
from app.storage.run_store import ProjectStore, find_sparams_in_run
from app.simulation.progress import EngineProgress
from app.simulation.runner import SimulationRunner
from app.simulation.script_gen import generate_run_script
from app.csxcad_builder.primitives import patch_antenna_primitives
from app.csxcad_builder.quantize import f32 as _f32
from app.freecad_io.freecad_mesh import tessellate_cad_to_meshes
from app.ui.object_display import DisplayOptionsWidget, normalize_display
from app.ui.peak_progress import PeakHoldProgressBar
from app.ui.tab_help import show_tab_help

# Tree kinds the context menu / geometry menu can duplicate (geom and nf2ff
# are singleton/read-only entries).
DUP_TREE_KINDS = frozenset({"prim", "assign", "mat", "port", "dump"})

#: Log lines kept behind the category filters (the text view caps at the same
#: number of blocks, so filtering never keeps more than the view could show).
LOG_BUFFER_MAX_LINES = 200_000


class _ConfirmDiscardDialog(QDialog):
    """QDialog that asks before discarding unsaved edits on reject/close."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.confirm_reject = None  # callable() -> True = close, False = keep open

    def reject(self) -> None:  # noqa: D401 - Qt override
        callback = self.confirm_reject
        if callback is not None and not callback():
            return
        super().reject()


def _read_text(path: Path) -> str | None:
    """File content, or None when the file is missing/unreadable."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


class _LogBridge(QObject):
    """Thread-safe log hop: worker threads emit, UI thread runs the slot."""

    line = Signal(str)


class _IndentedTreeDelegate(QStyledItemDelegate):
    """Indent child rows of the flat project list to look like a tree.

    ``Qt.UserRole + 2`` stores the row depth (0 = heading, 1 = child).  The
    item text itself stays unchanged (existing prefixes like ``Prim:`` remain
    searchable); only painting shifts the child text/selection to the right.
    """

    CHILD_INDENT = 16

    def paint(self, painter, option, index) -> None:  # noqa: D102 - delegate
        depth_raw = index.data(Qt.UserRole + 2)
        try:
            depth = int(depth_raw or 0)
        except (TypeError, ValueError):
            depth = 0
        if depth <= 0:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        opt.rect = option.rect.adjusted(depth * self.CHILD_INDENT, 0, 0, 0)
        super().paint(painter, opt, index)


_PRIM_KIND_GROUP_LABELS = {
    "box": "Boxes",
    "cylinder": "Cylinders",
    "cylindrical_shell": "Cylindrical Shells",
    "sphere": "Spheres",
    "spherical_shell": "Spherical Shells",
    "polygon": "Polygons",
    "stl": "STL / Meshes",
    "lumped": "Lumped Elements",
    "wire": "Wires",
    "curve": "Curves",
}

_MATERIAL_KIND_GROUP_LABELS = {
    "pec": "PEC / Conductors",
    "dielectric": "Dielectrics",
    "conducting_sheet": "Conducting Sheets",
    "lumped_rlc": "Lumped RLC",
    "ignore": "Ignored",
}

_PORT_TYPE_GROUP_LABELS = {
    "lumped": "Lumped Ports",
    "msl": "MSL / Microstrip Ports",
    "probe": "Probe Ports",
    "rect_waveguide": "Rectangular Waveguide Ports",
    "cylindrical": "Cylindrical Waveguide Ports",
    "cylindrical_waveguide": "Cylindrical Waveguide Ports",
    "coaxial": "Coaxial Ports",
}


def _group_entries_by_key(
    entries: list[tuple[str, str, int]],
) -> list[tuple[str, str, list[int]]]:
    """Group ``(key, label, index)`` entries preserving first-seen order."""
    buckets: dict[str, dict] = {}
    order: list[str] = []
    for key, label, index in entries:
        bucket = buckets.get(key)
        if bucket is None:
            bucket = {"label": label, "indices": []}
            buckets[key] = bucket
            order.append(key)
        bucket["indices"].append(index)
    return [(key, buckets[key]["label"], buckets[key]["indices"]) for key in order]


def _primitive_layer_name(prim: dict) -> str:
    """Copper layer name of a PCB primitive, or ``''`` for non-layer objects."""
    layer = str(prim.get("layer_name") or "").strip()
    if layer:
        return layer
    source = str(prim.get("source_layer") or "").strip()
    if source.lower().startswith("cu_") and len(source) > 3:
        return source[3:]
    return ""


def _primitive_mid_z(prim: dict) -> float:
    try:
        start = prim.get("start")
        stop = prim.get("stop")
        if start is not None and stop is not None and len(start) >= 3 and len(stop) >= 3:
            return 0.5 * (float(start[2]) + float(stop[2]))
        if "coord" in prim:
            return float(prim["coord"])
    except (TypeError, ValueError):
        pass
    return 0.0


def _primitive_pcb_group(prim: dict) -> tuple[str, str]:
    """Return ``(key, label)`` for a non-layer primitive in a PCB project."""
    source = str(prim.get("source_layer") or "").strip().lower()
    kind = str(prim.get("kind") or "box").strip().lower()
    name = str(prim.get("name") or "").strip().lower()
    material = str(prim.get("material") or "").strip().lower()
    if (
        "substrate" in source
        or "dielectric" in source
        or source in ("substrate", "solder_mask", "soldermask")
        or (kind in ("polygon", "box") and "substrate" in name and "dielectric" not in material)
    ):
        return "cat:substrate", "Substrate / Dielectric"
    if source == "via" or source.startswith("via"):
        return "cat:via", "Vias"
    if source in ("pad_barrel", "padbarrel", "barrel") or "barrel" in source:
        return "cat:barrel", "Plated Holes (Barrels)"
    if source in ("npth",) or source.startswith("npth"):
        return "cat:npth", "NPTH Holes"
    if source in ("slot",) or source.startswith("slot"):
        return "cat:slot", "Slots"
    label = _PRIM_KIND_GROUP_LABELS.get(
        kind, kind.replace("_", " ").title() if kind else "Other"
    )
    return f"kind:{kind}", label


def _group_primitive_indices(primitives: list[dict]) -> list[tuple[str, str, list[int]]]:
    """Group primitive indices into layer/kind sections for the tree.

    PCB projects (primitives with ``cu_*`` / ``layer_name`` copper layers) are
    sorted by layer from top to bottom using the primitives' z extent, then
    substrate, vias, holes, slots and other geometry kinds.  Generic projects
    are grouped by geometry kind.
    """
    is_pcb = any(_primitive_layer_name(p) for p in primitives)
    buckets: dict[str, dict] = {}
    order: list[str] = []
    for idx, prim in enumerate(primitives):
        layer = _primitive_layer_name(prim)
        if layer:
            key = f"layer:{layer}"
            label = f"Layer: {layer}"
            sort_class = 0
            z = _primitive_mid_z(prim)
        elif is_pcb:
            key, label = _primitive_pcb_group(prim)
            sort_class = {
                "cat:substrate": 1,
                "cat:via": 2,
                "cat:barrel": 3,
                "cat:slot": 4,
                "cat:npth": 5,
            }.get(key, 6)
            z = 0.0
        else:
            kind = str(prim.get("kind") or "box").strip().lower()
            key = f"kind:{kind}"
            label = _PRIM_KIND_GROUP_LABELS.get(
                kind, kind.replace("_", " ").title() if kind else "Other"
            )
            sort_class = 1
            z = 0.0
        bucket = buckets.get(key)
        if bucket is None:
            bucket = {
                "key": key,
                "label": label,
                "indices": [],
                "sort_class": sort_class,
                "z_sum": 0.0,
                "z_n": 0,
                "order": len(order),
            }
            buckets[key] = bucket
            order.append(key)
        bucket["indices"].append(idx)
        bucket["z_sum"] += z
        bucket["z_n"] += 1

    def _sort_key(key: str) -> tuple:
        b = buckets[key]
        avg_z = b["z_sum"] / b["z_n"] if b["z_n"] else 0.0
        if b["sort_class"] == 0:
            return (0, -avg_z, b["order"])
        return (b["sort_class"], 0.0, b["order"])

    return [
        (buckets[k]["key"], buckets[k]["label"], buckets[k]["indices"])
        for k in sorted(order, key=_sort_key)
    ]


class MainWindow(QMainWindow):
    def __init__(self, settings: AppSettings) -> None:
        super().__init__()
        self.settings = settings
        try:
            from app.ui.variable_field import set_variable_autocomplete_enabled

            set_variable_autocomplete_enabled(
                bool(getattr(settings, "variable_autocomplete", True))
            )
        except Exception:  # noqa: BLE001 - optional UI sugar must never block startup
            pass
        self.project = Project.new_default("untitled")
        self.primitives: list[dict] = []
        self.runner = SimulationRunner(settings, app_root=APP_ROOT)
        #: one-shot new-project hint when 0.37 is available but 0.36 is active
        self._engine_hint_shown = False
        #: (settings key, EngineCapabilities) cache for the run preflight
        self._capabilities_cache: tuple[tuple[str, str], object] | None = None
        self._current_file_path: Path | None = None
        # signature of the project state the Mesh Viewer's CSX was built from
        self._mesh_sig: str | None = None
        #: signature the viewer's current (geometry-only) scene was built from
        self._viewer_geometry_sig: str | None = None
        #: True while the tree / material list is rebuilt (programmatic selection)
        self._tree_rebuilding = False
        #: serial of the selection (a click that changed it must not toggle)
        self._tree_selection_serial = 0
        self._tree_last_click_serial = -1
        self._tree_last_click = 0.0
        # user deleted the mesh -> suppress the automatic rebuild until the next
        # explicit Build Mesh
        self._mesh_deleted = False
        #: a preset must build a fresh mesh instead of trusting a leftover
        #: csx.xml in its work folder; a project load may restore its recorded
        #: mesh. Read by the Mesh Viewer tab-entry handler.
        self._mesh_prefer_recorded = True
        # background mesh build (worker thread) state
        self._mesh_building = False
        self._mesh_thread = None
        #: bumped when the project is replaced; a queued result from an older
        #: build is discarded instead of overwriting the new project's viewer
        self._mesh_build_generation = 0
        #: MeshTiming report of the last mesh build (Mesh menu -> Mesh Timing)
        self._last_mesh_timing = None
        #: Phase-0 coordinate probe of the last mesh build (read-only)
        self._last_coord_diag = None
        #: text of the last post-run status block (Simulation menu -> Status)
        self._last_sim_report_text = ""
        #: Structured report + paths of the last run (AI error assistant).
        self._last_run_report = None
        self._last_run_work: Path | None = None
        self._last_run_log_path: Path | None = None
        self._last_run_exit_code = None
        self._last_run_message = ""
        self._ai_session_id = ""
        self._ai_worker = None
        self._ai_last_prompt = ""
        self._ai_knowledge = None
        self._ai_undo: tuple[Project, list[dict]] | None = None
        self._ai_panel = None
        self._ai_dock = None
        self._ai_addon_available = False
        self._ai_addon_info = None
        self._ai_addon_error = ""
        #: loopback bridge for MCP clients; created only when Settings -> MCP
        #: enables it (off by default for security)
        self._mcp_bridge = None
        #: Transactional run workflow: the current run is written here until
        #: the user explicitly commits or discards it.  Committed runs live in
        #: <project>/runs/<id>/ and are never modified in place.
        self._staged_run_dir: Path | None = None
        self._staged_run_status: str = ""
        self._project_store_obj: ProjectStore | None = None
        #: Auto-load the newest S-params for the CURRENT project when the
        #: viewer is empty.  Off for a new/untitled project and while a run is
        #: active, so old files from a reused work folder cannot reappear.
        self._allow_auto_results = False
        #: same guard for the Antenna/NF2FF viewer: a new or failed run must
        #: not auto-load the previous run's nf2ff.json
        self._allow_auto_nf2ff = False
        #: True while _load_last_results restores the project's S-param
        #: reference; prevents the viewer's reference_changed signal from
        #: rewriting the project descriptor during a project switch.
        self._suspend_reference_sync = False
        #: path of the last S-param reference already reported as missing
        self._sparam_reference_missing: str | None = None
        # reserved: Mesh-Editor edits are applied to the existing mesh directly
        # (no full rebuild), so no auto-build timer is needed anymore
        self._auto_mesh_build = False
        # multi-run driver state (Run All Ports and variable sweep)
        self._multi_plans: list | None = None
        self._multi_pos: int = 0
        self._multi_timer = None
        self._multi_kind: str | None = None
        self._staged_run_kind: str = "single"
        self._sweep_points: list = []
        self._sweep_spec = None
        self._sweep_work: Path | None = None
        self._last_sweep_json: Path | None = None
        # run-log session: monotonic start time (None when no run is active)
        self._run_t0: float | None = None
        self._abort_requested = False
        # Cross-thread log queue must exist before _build_ui: startup code
        # already logs (e.g. the auto-maximized Mesh Viewer hiding the log).
        self._log_bridge = _LogBridge(self)
        self._log_bridge.line.connect(self._log, Qt.ConnectionType.QueuedConnection)
        self._log_queue: Queue[str] = Queue()
        # Project-tree grouping state (expanded group keys; groups start
        # collapsed so a freshly loaded project stays compact) and current
        # group -> primitive-name mapping for visibility toggles.
        self._tree_expanded_groups: set[str] = set()
        self._tree_group_names: dict[str, list[str]] = {}
        self._build_ui()
        self._update_run_actions()
        self._apply_window_geometry()
        self._update_window_title()
        # Baseline for the "unsaved project changes" close prompt.  New/open/
        # save refresh this snapshot; markers and form settings are part of it.
        self._saved_project_sig: str | None = None
        self._mark_project_saved()
        self.statusBar().showMessage("Ready")

    def _update_window_title(self) -> None:
        """Title = app name + project name (+ file name) so windows differ."""
        try:
            name = str(getattr(self.project, "name", "") or "no project").strip()
        except Exception:  # noqa: BLE001
            name = "no project"
        path = getattr(self, "_current_file_path", None)
        suffix = f"  —  {Path(path).name}" if path else ""
        mcp = "  [MCP ACTIVE]" if self._mcp_bridge_active() else ""
        self.setWindowTitle(f"VisualopenEMS — {name}{suffix}{mcp}")
        self._update_viewer_project_names(name)

    def _update_viewer_project_names(self, name: str | None = None) -> None:
        """Push the current project name into every embedded/pop-out viewer."""
        label = str(
            name
            if name is not None
            else getattr(self.project, "name", "Untitled") or "Untitled"
        ).strip() or "Untitled"
        for attr in (
            "mesh_viewer",
            "design_viewer",
            "sparam_viewer",
            "antenna_viewer",
            "vtk_viewer",
        ):
            viewer = getattr(self, attr, None)
            if viewer is not None and hasattr(viewer, "set_project_name"):
                try:
                    viewer.set_project_name(label)
                except Exception as e:  # noqa: BLE001 - labels must not block
                    print(f"{attr} project label update failed:", e)

    def _screen_avail(self):
        screen = self.screen()
        if screen is None:
            from PySide6.QtWidgets import QApplication

            screen = QApplication.primaryScreen()
        if screen is None:
            return QtCore.QRect(0, 0, 1280, 800)
        return screen.availableGeometry()

    def _dialog_size(self, key: str) -> tuple[int, int] | None:
        """Remembered size of a resizable dialog (``None`` -> its default)."""
        try:
            w, h = (int(v) for v in (self.settings.dialog_sizes or {}).get(key, []))
        except Exception:  # noqa: BLE001 — corrupt/old entry: use the default
            return None
        return (w, h) if w >= 320 and h >= 260 else None

    def _remember_dialog_size(self, key: str, dlg) -> None:
        """Remember a resizable dialog's size for the next open (clamped)."""
        avail = self._screen_avail()
        size = dlg.size()
        w = max(320, min(int(size.width()), max(320, avail.width() - 40)))
        h = max(260, min(int(size.height()), max(260, avail.height() - 40)))
        sizes = dict(self.settings.dialog_sizes or {})
        if list(sizes.get(key) or []) == [w, h]:
            return
        sizes[key] = [w, h]
        self.settings.dialog_sizes = sizes
        try:
            self.settings.save()
        except Exception as e:  # noqa: BLE001 — never block a dialog close
            print("save dialog size failed:", e)

    def _dialog_geometry(self, key: str):
        """Remembered geometry (``QByteArray``) of a dialog, or ``None``."""
        raw = (getattr(self.settings, "dialog_geometry", None) or {}).get(key) or ""
        if not raw:
            return None
        try:
            return QtCore.QByteArray(base64.b64decode(raw))
        except Exception as e:  # noqa: BLE001 — corrupt entry: use the default
            print("restore dialog geometry failed:", e)
            return None

    def _remember_dialog_geometry(self, key: str, dlg) -> None:
        """Persist a dialog's size and position for the next open."""
        value = base64.b64encode(bytes(dlg.saveGeometry())).decode("ascii")
        geos = dict(getattr(self.settings, "dialog_geometry", None) or {})
        if geos.get(key) == value:
            return
        geos[key] = value
        self.settings.dialog_geometry = geos
        try:
            self.settings.save()
        except Exception as e:  # noqa: BLE001 — never block a dialog close
            print("save dialog geometry failed:", e)

    def _apply_window_geometry(self) -> None:
        """Restore saved geometry, else fit on the primary available screen."""
        avail = self._screen_avail()
        # Adaptive minimum: never force a size larger than the screen
        min_w = max(700, min(900, avail.width() - 40))
        min_h = max(450, min(600, avail.height() - 40))
        self.setMinimumSize(min_w, min_h)

        geo = getattr(self.settings, "window_geometry", "") or ""
        if geo:
            try:
                import base64

                data = base64.b64decode(geo)
                if self.restoreGeometry(QtCore.QByteArray(data)):
                    self._clamp_to_screen(avail)
                    self._reset_ai_dock_width()
                    return
            except Exception as e:  # noqa: BLE001
                print("restore geometry failed:", e)

        self._fit_default(avail)
        self._reset_ai_dock_width()

    def _reset_ai_dock_width(self) -> None:
        """Keep the AI dock compact even if old geometry restored it wider."""
        dock = getattr(self, "_ai_dock", None)
        if dock is None:
            return
        try:
            self.resizeDocks([dock], [420], Qt.Orientation.Horizontal)
        except Exception:  # noqa: BLE001 - layout hint only
            pass

    def _fit_default(self, avail) -> None:
        """~92% of available space, clamped to screen, centered."""
        min_w = max(700, min(900, avail.width() - 40))
        min_h = max(450, min(600, avail.height() - 40))
        w = int(avail.width() * 0.92)
        h = int(avail.height() * 0.92)
        w = max(min_w, min(w, avail.width() - 16, 1600))
        h = max(min_h, min(h, avail.height() - 16, 900))
        self.resize(w, h)
        x = avail.x() + max(0, (avail.width() - w) // 2)
        y = avail.y() + max(0, (avail.height() - h) // 2)
        self.move(x, y)

    def _clamp_to_screen(self, avail) -> None:
        geo = self.frameGeometry()
        if geo.width() > avail.width() or geo.height() > avail.height():
            self._fit_default(avail)
            return
        # pull fully on-screen if needed
        x = self.x()
        y = self.y()
        if x < avail.x():
            x = avail.x()
        if y < avail.y():
            y = avail.y()
        if x + geo.width() > avail.x() + avail.width():
            x = max(avail.x(), avail.x() + avail.width() - geo.width())
        if y + geo.height() > avail.y() + avail.height():
            y = max(avail.y(), avail.y() + avail.height() - geo.height())
        self.move(x, y)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        # Final safety: if something (sizeHint/docks) blew past the screen, refit.
        avail = self._screen_avail()
        if self.width() > avail.width() or self.height() > avail.height():
            self._fit_default(avail)
        QTimer.singleShot(0, self._fit_log_splitter)

    def _fit_log_splitter(self) -> None:
        """A hidden log panel must not keep its old height in the splitter."""
        if not hasattr(self, "right_split") or not hasattr(self, "log_panel"):
            return
        if not self.log_panel.isHidden():
            return
        self.log_panel.setMinimumHeight(0)
        self.log_panel.setMaximumHeight(0)
        total = self.right_split.height()
        if total > 0:
            self.right_split.setSizes([total, 0])
            viewer = getattr(self, "mesh_viewer", None)
            if viewer is not None:
                QTimer.singleShot(0, viewer.sync_canvas)

    def _project_signature(self) -> str | None:
        """Serialise the project state used to detect unsaved changes."""
        try:
            return json.dumps(
                self.project.to_dict(), sort_keys=True, default=str
            )
        except Exception as e:  # noqa: BLE001 - never block closing
            print("project signature failed:", e)
            return None

    def _mark_project_saved(self) -> None:
        """Remember the current project state as the saved baseline."""
        try:
            # Use the same form→project sync as the close check, otherwise a
            # fresh window could look "dirty" immediately after construction.
            self._sync_project_from_form()
            self.project.primitives = list(self.primitives)
        except Exception as e:  # noqa: BLE001 - baseline is best effort
            print("project baseline sync failed:", e)
        self._saved_project_sig = self._project_signature()

    def _has_unsaved_project_changes(self) -> bool:
        """True when markers/settings/project data differ from the last save."""
        try:
            self._sync_project_from_form()
            self.project.primitives = list(self.primitives)
        except Exception as e:  # noqa: BLE001 - closing must stay possible
            print("unsaved-change check failed:", e)
            return False
        baseline = getattr(self, "_saved_project_sig", None)
        current = self._project_signature()
        if baseline is None or current is None:
            return False
        return current != baseline

    def _confirm_close_with_unsaved_changes(self) -> bool:
        """Prompt before closing the main GUI with unsaved project state."""
        if not self._has_unsaved_project_changes():
            return True
        reply = QMessageBox.warning(
            self,
            "Unsaved changes",
            "The project has unsaved changes (for example S-parameter "
            "markers or settings).\n\n"
            "Save the project before closing?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if reply == QMessageBox.StandardButton.Save:
            self._on_save()
            # A cancelled Save As must keep the window open.
            return not self._has_unsaved_project_changes()
        return reply == QMessageBox.StandardButton.Discard

    def _confirm_close_staged_results(self) -> bool:
        """Ask what to do with uncommitted staging before closing."""
        staged = self._staged_run_dir
        if staged is None or not Path(staged).is_dir():
            return True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Uncommitted staged results")
        box.setText(
            "Simulation results are still staged and are not part of the saved "
            "project. Saving the project definition does not commit them."
        )
        box.setInformativeText(
            f"{staged}\n\n"
            "Commit publishes the run as an immutable result and makes it the "
            "active result. Keep staged leaves the files on disk for later. "
            "Discard deletes only the staging folder."
        )
        commit_btn = box.addButton(
            "Commit and close", QMessageBox.ButtonRole.AcceptRole
        )
        keep_btn = box.addButton(
            "Keep staged and close", QMessageBox.ButtonRole.ActionRole
        )
        discard_btn = box.addButton(
            "Discard and close", QMessageBox.ButtonRole.DestructiveRole
        )
        cancel_btn = box.addButton(QMessageBox.StandardButton.Cancel)
        can_commit = (
            self._current_file_path is not None and not self.runner.is_running()
        )
        commit_btn.setEnabled(can_commit)
        if can_commit and self._staged_run_status != "failed":
            box.setDefaultButton(commit_btn)
        else:
            box.setDefaultButton(keep_btn)
        box.setEscapeButton(cancel_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is None or clicked is cancel_btn:
            return False
        if clicked is discard_btn:
            self._discard_staged_run(reason="discarded while closing")
            return True
        if clicked is commit_btn:
            if self._staged_run_status == "failed":
                reply = QMessageBox.question(
                    self,
                    "Commit failed run?",
                    "The staged run is marked as failed/aborted.\n\n"
                    "Commit it anyway for later inspection?",
                    QMessageBox.StandardButton.Yes
                    | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if reply != QMessageBox.StandardButton.Yes:
                    return False
            return self._commit_staged_run() is not None
        # Keep staged and close.
        return True

    def closeEvent(self, event) -> None:  # noqa: N802
        # Headless smoke tests close windows without a user to answer the
        # modal Save/Discard/Cancel prompt; keep the production GUI guarded.
        try:
            headless = QApplication.platformName().lower() in ("offscreen", "minimal")
        except Exception:  # noqa: BLE001
            headless = False
        if not headless and not self._confirm_close_staged_results():
            event.ignore()
            return
        if not headless and not self._confirm_close_with_unsaved_changes():
            event.ignore()
            return
        # Close the MCP endpoint before the Qt objects are torn down.
        self._stop_mcp_bridge()
        # Stop a running AI request before the Qt objects are torn down.
        ai_worker = getattr(self, "_ai_worker", None)
        if ai_worker is not None:
            try:
                ai_worker.cancel()
                ai_worker.wait(3000)
            except Exception as e:  # noqa: BLE001
                print("wait for AI worker failed:", e)
        # Let a running background mesh build finish before tearing down the
        # CSX/FDTD objects and the GUI thread.
        thread = getattr(self, "_mesh_thread", None)
        if thread is not None:
            try:
                if thread.isRunning():
                    thread.wait(5000)
            except Exception as e:  # noqa: BLE001
                print("wait for mesh thread failed:", e)
        try:
            import base64

            data = bytes(self.saveGeometry())
            self.settings.window_geometry = base64.b64encode(data).decode("ascii")
            self.settings.log_panel_visible = self.btn_log_toggle.isChecked()
            self.settings.project_panel_visible = self.btn_project_toggle.isChecked()
            if hasattr(self, "main_splitter"):
                if self.project_panel.isVisible():
                    self.settings.main_splitter_sizes = list(
                        self.main_splitter.sizes()
                    )
                elif self._project_panel_sizes:
                    self.settings.main_splitter_sizes = list(
                        self._project_panel_sizes
                    )
            if hasattr(self, "right_split"):
                if self.log_panel.isVisible():
                    self.settings.log_splitter_sizes = list(self.right_split.sizes())
                elif self._log_sizes:
                    self.settings.log_splitter_sizes = list(self._log_sizes)
            if hasattr(self, "tabs"):
                title = self.tabs.tabText(self.tabs.currentIndex())
                self.settings.current_tab = str(title or "")
            self.settings.save()
        except Exception as e:  # noqa: BLE001
            print("save geometry failed:", e)
        try:
            from app.freecad_io.mesh2freecad import cleanup_all

            cleanup_all()
        except Exception as e:  # noqa: BLE001
            print("Mesh2FreeCAD cleanup failed:", e)
        super().closeEvent(event)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)

        # Hidden off-screen action buttons (kept referenced — a bare local would
        # be GC'd and its C++ object deleted). All of them are reachable via the
        # menu bar; they only exist as the menu's click/state targets (esp.
        # btn_log_toggle for the View menu check state, btn_help for the label,
        # btn_build_mesh for run-time enable/disable).
        self.btn_new = QPushButton("New Project")
        self.btn_open = QPushButton("Open…")
        self.btn_save = QPushButton("Save…")
        self.btn_import = QPushButton("Import Geometry…")
        self.btn_freecad = QPushButton("FreeCAD…")
        self.btn_freecad.setToolTip(
            "Launch FreeCAD GUI or export FCStd/STEP → meshes for openEMS"
        )
        self.btn_patch = QPushButton("Preset: Patch Antenna…")
        self.btn_yagi = QPushButton("Preset: Yagi Antenna…")
        self.btn_yagi.setToolTip(
            "2.45 GHz Yagi-Uda + FreeCAD model (FCStd/STEP/STL) under work/yagi_antenna"
        )
        self.btn_pcb = QPushButton("Preset: PCB Filter…")
        self.btn_pcb.setToolTip(
            "2.45 GHz microstrip notch filter on FR4 (2 ports) under work/pcb_filter"
        )
        self.btn_pcb_bp = QPushButton("Preset: PCB Bandpass…")
        self.btn_pcb_bp.setToolTip(
            "5.6 GHz 5-pole Chebyshev band-pass, five open stubs on PTFE "
            "(2 ports) under work/pcb_bandpass"
        )
        self.btn_pcb_hairpin = QPushButton("Preset: PCB Hairpin…")
        self.btn_pcb_hairpin.setToolTip(
            "2.4 GHz compact 5-pole hairpin band-pass on RT/duroid 6010, "
            "10 % bandwidth, no vias (2 ports) under work/pcb_hairpin"
        )
        self.btn_gps = QPushButton("Preset: GPS Patch…")
        self.btn_gps.setToolTip(
            "1.57542 GHz GPS L1 circularly polarised patch on FR4 1.6 mm "
            "(chamfered polygon, one probe feed) under work/gps_patch"
        )
        self.btn_wr62 = QPushButton("Preset: WR62 Waveguide…")
        self.btn_wr62.setToolTip(
            "Straight WR62 rectangular waveguide, 100 mm, TE10 at 10 GHz, "
            "with E/H/J field dumps under work/wr62_waveguide"
        )
        self.btn_run = QPushButton("Run Simulation")
        self.btn_abort = QPushButton("Abort")
        self.btn_script = QPushButton("Script…")
        self.btn_script.setToolTip(
            "View / edit the generated project_run.py (Run Simulation regenerates it)"
        )
        self.btn_settings = QPushButton("Settings…")
        self.btn_sparams = QPushButton("S-Params Viewer")
        self.btn_sparams_popout = QPushButton("Pop-out S-Graph")
        self.btn_sparams_popout.setToolTip("Open the S-param plot in a separate window")
        self.btn_antenna = QPushButton("Antenna Pattern Viewer")
        self.btn_antenna_popout = QPushButton("Pop-out Antenna Graph")
        self.btn_antenna_popout.setToolTip("Open the antenna pattern plot in a separate window")
        self.btn_log_toggle = QPushButton("Log")
        self.btn_log_toggle.setCheckable(True)
        self.btn_log_toggle.setChecked(bool(getattr(self.settings, "log_panel_visible", True)))
        # checkable state target for View → "Project / Geometry Panel" (the pane
        # itself has no button; show/hide also works from its right-click menu)
        self.btn_project_toggle = QPushButton("Project")
        self.btn_project_toggle.setCheckable(True)
        self.btn_project_toggle.setChecked(
            bool(getattr(self.settings, "project_panel_visible", True))
        )
        self.btn_help = QPushButton("Help")
        self.btn_help.setToolTip("Open help for the currently selected tab")
        self.btn_exit = QPushButton("Exit")
        self._hidden_toolbar_buttons: list[QPushButton] = [
            self.btn_new,
            self.btn_open,
            self.btn_save,
            self.btn_import,
            self.btn_freecad,
            self.btn_patch,
            self.btn_yagi,
            self.btn_pcb,
            self.btn_pcb_bp,
            self.btn_pcb_hairpin,
            self.btn_gps,
            self.btn_run,
            self.btn_abort,
            self.btn_script,
            self.btn_settings,
            self.btn_sparams,
            self.btn_sparams_popout,
            self.btn_antenna,
            self.btn_antenna_popout,
            self.btn_log_toggle,
            self.btn_project_toggle,
            self.btn_help,
            self.btn_exit,
        ]
        for b in self._hidden_toolbar_buttons:
            b.hide()

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter = splitter  # holds [Project/Geometry pane, tabs]
        # Dedicated narrow handle at the extreme left window edge.  Only this
        # edge exposes the panel's hide/show menu; the pane itself is reserved
        # for object selection/deletion.
        shell = QWidget()
        shell_layout = QHBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)
        self.project_panel_edge = QWidget(shell)
        self.project_panel_edge.setFixedWidth(6)
        self.project_panel_edge.setStyleSheet("background-color: #c8c8c8;")
        self.project_panel_edge.setCursor(Qt.CursorShape.PointingHandCursor)
        self.project_panel_edge.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu
        )
        self.project_panel_edge.customContextMenuRequested.connect(
            lambda pos, h=self.project_panel_edge: self._show_project_panel_edge_menu(
                h, pos
            )
        )
        self.project_panel_edge.setToolTip(
            "Project panel edge\nRight-click: hide/show the panel"
        )
        shell_layout.addWidget(self.project_panel_edge)
        shell_layout.addWidget(splitter, 1)
        root.addWidget(shell, 1)

        # Left: project tree + geometry
        left = QWidget()
        self.project_panel = left
        self._project_panel_sizes: list[int] | None = (
            list(getattr(self.settings, "main_splitter_sizes", None) or []) or None
        )
        lv = QVBoxLayout(left)
        self.lbl_project_panel = QLabel("Project / Geometry")
        lv.addWidget(self.lbl_project_panel)
        self.tree = QListWidget()
        self.tree.setItemDelegate(_IndentedTreeDelegate(self.tree))
        self.tree.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        # No buttons below the tree any more: everything is reachable via the
        # Geometry menu (Add/Edit/Duplicate/Delete/NF2FF) or right-click.
        self.tree.setToolTip(
            "Project structure.\n"
            "Geometry is grouped by layer (PCB) or geometry kind; double-click "
            "a group heading to expand/collapse it and use the group checkbox "
            "to show/hide its objects in the Mesh Viewer and 3D Design "
            "(display only, simulation unchanged).\n"
            "Double-click an object to edit; Ctrl/Shift-click selects multiple "
            "objects; right-click for Show/Hide selected, Edit/Duplicate/"
            "Remove; Delete key removes the selection.\n"
            "Geom entries are imported CAD - edit geometry in FreeCAD.\n"
            "Hide the panel from the narrow edge at the far left or via "
            "View -> Project / Geometry Panel (Ctrl+B)."
        )
        lv.addWidget(self.tree)
        self.tree.itemDoubleClicked.connect(self._on_tree_double_clicked)
        # selecting an entry highlights the object in the Mesh Viewer; a second
        # click on the already selected row toggles only the viewer mark
        self.tree.itemSelectionChanged.connect(self._on_tree_selection_changed)
        self.tree.itemClicked.connect(self._on_tree_item_clicked)
        self.tree.itemChanged.connect(self._on_tree_item_changed)
        # Clicking the empty area below the last entry clears the selection and
        # the Mesh/3D viewer highlights as well (QListWidget otherwise keeps the
        # current row selected).
        self.tree.viewport().installEventFilter(self)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._on_tree_context_menu)
        self.tree.keyPressEvent = self._tree_key_press  # type: ignore[method-assign]
        # right-click on the panel background / its title, too
        for w in (left, self.lbl_project_panel):
            w.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            w.customContextMenuRequested.connect(self._show_project_panel_context_menu)
        splitter.addWidget(left)

        # Right tabs
        tabs = QTabWidget()
        # Vertical split: workflow tabs on top, log panel below
        # (not a QDockWidget, not a tab — avoids duplicate log UI).
        self.right_split = QSplitter(Qt.Orientation.Vertical)
        self.right_split.addWidget(tabs)
        splitter.addWidget(self.right_split)

        # Geometry tab
        geom_tab = QWidget()
        gv = QVBoxLayout(geom_tab)
        self.geom_info = QPlainTextEdit()
        self.geom_info.setReadOnly(True)
        gv.addWidget(QLabel("Imported objects"))
        gv.addWidget(self.geom_info)
        self.mat_list = QListWidget()
        gv.addWidget(QLabel("Materials"))
        gv.addWidget(self.mat_list)
        # a material picked here highlights its objects in the Mesh Viewer too
        self.mat_list.itemSelectionChanged.connect(self._on_material_selection_changed)
        self._refresh_materials()
        tabs.addTab(geom_tab, "Geometry")

        # Mesh form (hidden off-screen — canonical sync/edit target for the
        # Mesh Parameters dialog + build). The Mesh tab page was removed in
        # favour of the Mesh Parameters window (Mesh menu → Mesh Parameters…).
        # Keep a strong ref: without a parent a hidden QWidget would be GC'd
        # and its child spins/combos would become deleted C++ objects.
        self._mesh_form = QWidget()
        self._mesh_form.hide()
        mv = QVBoxLayout(self._mesh_form)
        top = QHBoxLayout()
        form = QFormLayout()
        self.cmb_preset = QComboBox()
        self.cmb_preset.addItems(["low", "medium", "high", "very_high"])
        self.cmb_preset.setCurrentText("medium")
        from app.ui.freq_units import (
            FREQ_UNITS,
            configure_freq_spin,
            set_spin_hz,
            spin_hz,
            unit_combo_items,
        )

        self._freq_unit_name = "GHz"
        self._freq_unit_factor = float(FREQ_UNITS["GHz"])
        self.cmb_freq_unit = QComboBox()
        unit_combo_items(self.cmb_freq_unit)
        self.cmb_freq_unit.setCurrentText(self._freq_unit_name)
        self.cmb_freq_unit.setToolTip(
            "Display unit for frequencies (Hz / kHz / MHz / GHz).\n"
            "Values are always stored and simulated in Hz."
        )

        self.spn_f0 = QDoubleSpinBox()
        self.spn_f0.setKeyboardTracking(False)
        configure_freq_spin(self.spn_f0, self._freq_unit_name)
        self.spn_f0.setValue(2.45)  # GHz display default
        self.spn_f0.setToolTip(
            "Center/design frequency f0: mesh target frequency and the centre of the\n"
            "Gauss (and Sinus) excitation.\n"
            "Editing f0/fc updates Start/Stop as f0±fc."
        )
        self.spn_fc = QDoubleSpinBox()
        self.spn_fc.setKeyboardTracking(False)
        configure_freq_spin(self.spn_fc, self._freq_unit_name)
        self.spn_fc.setValue(0.5)
        self.spn_fc.setToolTip(
            "Gauss corner frequency (bandwidth/2) — used by the Gauss excitation only.\n"
            "Editing f0/fc updates Start/Stop as f0±fc."
        )
        from app.simulation.excitation import available_kinds, kind_label

        self.cmb_excite = QComboBox()
        for _kind in available_kinds():
            self.cmb_excite.addItem(kind_label(_kind), _kind)
        self.cmb_excite.setToolTip(
            "FDTD excitation waveform (Run / generated project_run.py):\n"
            "Gauss — broadband pulse defined by f0/fc (default, best for S-params).\n"
            "Sinus — single frequency f0; S-params are only meaningful near f0.\n"
            "Step — broadband step, normalised to the band's highest frequency.\n"
            "Dirac — broadband impulse.\n"
            "Custom — two-column CSV (time in seconds, amplitude); needs an\n"
            "openEMS build with SetCustomExcite."
        )
        self.edt_excite_file = QLineEdit()
        self.edt_excite_file.setReadOnly(True)
        self.edt_excite_file.setPlaceholderText("no file selected")
        self.edt_excite_file.setToolTip(
            "Custom excitation waveform: two columns (time [s], amplitude).\n"
            "Comma/semicolon/tab/space separated, optional header, # comments."
        )
        self.btn_excite_file = QPushButton("…")
        self.btn_excite_file.setToolTip("Choose the custom excitation CSV file")
        exc_file_row = QWidget()
        exc_file_layout = QHBoxLayout(exc_file_row)
        exc_file_layout.setContentsMargins(0, 0, 0, 0)
        exc_file_layout.addWidget(self.edt_excite_file, 1)
        exc_file_layout.addWidget(self.btn_excite_file)
        self.wdg_excite_file = exc_file_row
        self._excite_guard = False
        self._update_excitation_state()
        self.spn_start_f = QDoubleSpinBox()
        self.spn_start_f.setKeyboardTracking(False)
        configure_freq_spin(self.spn_start_f, self._freq_unit_name)
        self.spn_start_f.setValue(1.95)
        self.spn_start_f.setToolTip(
            "Simulation start frequency (mesh λ + S-param range).\n"
            "Edit this and Stop directly — independent of f0/fc."
        )
        self.spn_stop_f = QDoubleSpinBox()
        self.spn_stop_f.setKeyboardTracking(False)
        configure_freq_spin(self.spn_stop_f, self._freq_unit_name)
        self.spn_stop_f.setValue(2.95)
        self.spn_stop_f.setToolTip(
            "Simulation stop frequency (mesh λ + S-param range).\n"
            "Edit this and Start directly — independent of f0/fc."
        )
        self.cmb_unit = QComboBox()
        self.cmb_unit.addItems(["mm", "um", "m"])
        self.cmb_coords = QComboBox()
        self.cmb_coords.addItems(["cartesian", "cylindrical"])
        self.cmb_coords.setToolTip(
            "FDTD coordinate system (mirror of Mesh Parameters → Coordinate system)"
        )
        form.addRow("Mesh preset", self.cmb_preset)
        form.addRow("Frequency unit", self.cmb_freq_unit)
        form.addRow("Center frequency f0", self.spn_f0)
        form.addRow("Corner frequency fc", self.spn_fc)
        form.addRow("Excitation", self.cmb_excite)
        form.addRow("Custom waveform", exc_file_row)
        form.addRow("Start frequency", self.spn_start_f)
        form.addRow("Stop frequency", self.spn_stop_f)
        form.addRow("Drawing unit", self.cmb_unit)
        form.addRow("Coordinate system", self.cmb_coords)
        top.addLayout(form)
        top.addStretch(1)
        self.btn_build_mesh = QPushButton("Build Mesh")
        top.addWidget(self.btn_build_mesh)
        mv.addLayout(top)

        # Mesh check report (single source: _set_mesh_report fills the log
        # panel's Mesh Report tab; this widget is the legacy off-screen target)
        self.mesh_report = QPlainTextEdit()
        self.mesh_report.setReadOnly(True)
        self.mesh_report.hide()
        mv.addWidget(self.mesh_report)

        # Mesh Viewer tab — full-size interactive slice / cell-size plots
        from app.ui.mesh_viewer import MeshGeometryViewer

        # The viewer itself is the tab page: a wrapper layout could keep it at
        # its size hint and leave an empty strip around it.
        self.mesh_viewer = MeshGeometryViewer(work_dir=self.settings.work_path())
        self.mesh_viewer.scratch_dir = self.settings.scratch_path()
        self.mesh_viewer.set_colors(getattr(self.settings, "mesh_viewer_colors", None))
        self.mesh_viewer.set_critical_threshold(
            float(getattr(self.settings, "mesh_critical_min_penalty", 1.0) or 1.0),
            redraw=False,
        )
        self.mesh_viewer.mesh_edited.connect(self._on_mesh_edited)
        self.mesh_viewer.critical_changed.connect(self._on_critical_overlay_changed)
        self.mesh_viewer.critical_cells_changed.connect(self._sync_critical_menu)
        self.mesh_viewer.critical_source_requested.connect(
            self._on_critical_source_requested
        )
        self.mesh_viewer.critical_threshold_changed.connect(
            self._on_critical_threshold_changed
        )
        self.mesh_viewer.rebuild_requested.connect(self._on_rebuild_scratch)
        self.mesh_viewer.port_place_requested.connect(self._on_mesh_port_place)
        self.mesh_viewer.port_mode_changed.connect(self._on_mesh_port_mode_changed)
        self.mesh_viewer.port_type_changed.connect(self._on_mesh_port_type_changed)
        self.mesh_viewer.snap_sensitivity_changed.connect(
            self._on_mesh_snap_sensitivity_changed
        )
        self.mesh_viewer_tab_index = tabs.addTab(self.mesh_viewer, "Mesh Viewer")

        # 3D Design tab: read-only VTK inspection of geometry, ports and NF2FF.
        # It reuses the Field Viewer's VTK pane and exposes a small scene API
        # for later measurement / clipping / picking tools.
        from app.ui.design_viewer import Design3DViewer

        self.design_viewer = Design3DViewer(work_dir=self.settings.work_path())
        self.design_viewer.open_appcsxcad_requested.connect(
            self._on_design_open_appcsxcad
        )
        self.design_viewer.set_mesh_color(
            str(getattr(self.settings, "design_mesh_color", "#ffffff"))
        )
        self.design_viewer.set_mesh_opacity(
            float(getattr(self.settings, "design_mesh_opacity", 0.25) or 0.25)
        )
        self.design_viewer.set_mouse_options(
            getattr(self.settings, "field_viewer_mouse", None)
        )
        self.design_viewer.set_colors(
            getattr(self.settings, "design_viewer_colors", None)
        )
        tabs.addTab(self.design_viewer, "3D Design")
        self.design_tab_index = tabs.indexOf(self.design_viewer)

        # Sim Params (hidden off-screen — canonical sync/edit target). The
        # Sim Params tab page was removed in favour of the Simulation
        # Parameters window (Simulation menu → Simulation Parameters…).
        # Keep a strong ref: without a parent a hidden QWidget would be GC'd
        # and its child spins/combos would become deleted C++ objects.
        from app.ui.sim_params import SimParamsPanel

        self._sim_form = QWidget()
        self._sim_form.hide()
        sim_form_layout = QVBoxLayout(self._sim_form)
        self.sim_params = SimParamsPanel()
        sim_form_layout.addWidget(self.sim_params)

        # Ports / Dumps (hidden off-screen — canonical sync/edit target). The
        # Ports / Dumps tab page was removed in favour of the Ports / Dumps
        # window (Geometry menu → Ports / Dumps…). Keep a strong ref: without
        # a parent a hidden QWidget would be GC'd and its children deleted.
        ports_tab = QWidget()
        ports_tab.hide()
        self._ports_form = ports_tab
        pv = QVBoxLayout(ports_tab)
        self.port_list = QListWidget()
        self.port_list.setToolTip(
            "Project ports.\nDouble-click a row to edit (type, R, direction, start/stop).\n"
            "'[off]' = inactive: kept in the project but not simulated.\n"
            "Defaults for FreeCAD import: Settings -> Port defaults."
        )
        port_btn_row = QHBoxLayout()
        self.btn_edit_port = QPushButton("Edit Port…")
        self.btn_del_port = QPushButton("Remove Port")
        self.btn_toggle_port = QPushButton("Active on/off")
        self.btn_toggle_port.setToolTip(
            "Switch the selected port on/off.\n"
            "Inactive ports stay in the project (shown as '[off]'), are drawn\n"
            "greyed out and are not written to the simulation: no port number,\n"
            "no S-parameter column, ignored by 'Run All Ports'."
        )
        self.btn_toggle_port.clicked.connect(self._on_toggle_port_active)
        port_btn_row.addWidget(self.btn_edit_port)
        port_btn_row.addWidget(self.btn_del_port)
        port_btn_row.addWidget(self.btn_toggle_port)
        port_btn_row.addStretch(1)
        pv.addWidget(QLabel("Ports (double-click to edit)"))
        pv.addWidget(self.port_list)
        pv.addLayout(port_btn_row)
        self.chk_nf2ff = QCheckBox("Enable NF2FF box")
        self.chk_nf2ff.setChecked(True)
        self.chk_dumps = QCheckBox("Enable field dumps")
        self.chk_dumps.setChecked(True)
        pv.addWidget(self.chk_nf2ff)
        pv.addWidget(self.chk_dumps)
        self.btn_add_dump = QPushButton("Add Field Dump…")
        pv.addWidget(self.btn_add_dump)
        self.btn_edit_nf2ff2 = QPushButton("Edit NF2FF Box…")
        pv.addWidget(self.btn_edit_nf2ff2)
        # ports_tab is hidden off-screen (no addTab) — see Ports/Dumps window

        # Simulator log — panel under the tabs (single instance, toggle via toolbar Log)
        log_font = QFont("Consolas")
        log_font.setStyleHint(QFont.StyleHint.Monospace)
        log_font.setPointSize(10)

        self.log_panel = QWidget()
        self.log_panel.setObjectName("log_panel")
        lp = QVBoxLayout(self.log_panel)
        lp.setContentsMargins(4, 4, 4, 4)
        log_bar = QHBoxLayout()
        self.btn_log_clear = QPushButton("Clear")
        self.btn_log_pop = QPushButton("Pop-out…")
        self.btn_log_save = QPushButton("Save log…")
        self.btn_log_save.setToolTip(
            "Save the log lines currently shown (the category filters apply)."
        )
        self.btn_log_autoscroll = QCheckBox("Auto-scroll")
        self.btn_log_autoscroll.setChecked(True)
        self.btn_log_autoscroll.setToolTip(
            "Keep the log scrolled to the newest line."
        )
        self.btn_log_timestamps = QCheckBox("Timestamps")
        self.btn_log_timestamps.setToolTip(
            "Prefix new log messages with [HH:MM:SS.mmm].\n"
            "Optional; the setting is remembered between sessions."
        )
        self.chk_log_wrap = QCheckBox("Word wrap")
        self.chk_log_wrap.setToolTip(
            "Wrap long lines at the panel width instead of scrolling sideways.\n"
            "The setting is remembered between sessions."
        )
        log_bar.addWidget(self.btn_log_clear)
        log_bar.addWidget(self.btn_log_pop)
        log_bar.addWidget(self.btn_log_save)
        log_bar.addWidget(self.btn_log_autoscroll)
        log_bar.addWidget(self.btn_log_timestamps)
        log_bar.addWidget(self.chk_log_wrap)

        # Category switches: every line stays in the buffer, the view shows
        # only the enabled classes.  All categories start visible.
        saved_filters = getattr(self.settings, "log_filters", {}) or {}
        self._log_filters: dict[str, bool] = {
            key: bool(saved_filters.get(key, True)) for key, _, _ in LOG_CATEGORIES
        }
        self._log_entries: deque[tuple[str, str]] = deque()
        self._log_total_lines = 0
        log_bar.addSpacing(12)
        log_bar.addWidget(QLabel("Show:"))
        self.log_filter_buttons: dict[str, QCheckBox] = {}
        for key, label, tip in LOG_CATEGORIES:
            btn = QCheckBox(label)
            btn.setChecked(self._log_filters[key])
            btn.setToolTip(tip)
            btn.toggled.connect(
                lambda checked, k=key: self._toggle_log_category(k, checked)
            )
            log_bar.addWidget(btn)
            self.log_filter_buttons[key] = btn

        log_bar.addStretch(1)
        self.lbl_log_count = QLabel("0 lines")
        log_bar.addWidget(self.lbl_log_count)
        lp.addLayout(log_bar)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(log_font)
        self.log_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.log_view.setMaximumBlockCount(200_000)
        self.log_view.setPlaceholderText("Simulator / app log output…")
        self.log_view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.log_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        # Mesh report (same text as the Mesh tab's report; single source)
        self.log_mesh_report = QPlainTextEdit()
        self.log_mesh_report.setReadOnly(True)
        self.log_mesh_report.setFont(log_font)
        self.log_mesh_report.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.log_mesh_report.setPlaceholderText(
            "Mesh check report appears after Build… (also shown on the Mesh tab)"
        )

        self.log_tabs = QTabWidget()
        self.log_tabs.setObjectName("log_tabs")
        self.log_tabs.addTab(self.log_view, "Log")
        self.log_tabs.addTab(self.log_mesh_report, "Mesh Report")
        lp.addWidget(self.log_tabs, 1)
        self.right_split.addWidget(self.log_panel)

        # Mesh Viewer Scene Info (mirrors the viewer's info_view) — inside log panel
        self.mesh_viewer_scene_info = QPlainTextEdit()
        self.mesh_viewer_scene_info.setReadOnly(True)
        self.mesh_viewer_scene_info.setFont(log_font)
        self.mesh_viewer_scene_info.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.mesh_viewer_scene_info.setPlaceholderText(
            "Build mesh first, then the scene info appears here (same as the Mesh Viewer's info panel)"
        )
        self.log_tabs.addTab(self.mesh_viewer_scene_info, "Mesh Viewer Scene Info")
        self.log_mesh_viewer_scene_info_tab_index = self.log_tabs.indexOf(
            self.mesh_viewer_scene_info
        )

        # Right-click anywhere in the log area opens the log-area options. It used
        # to be only the thin status bar below, which was hard to hit: now the
        # panel background, the tab bar, the button row and the line counter
        # react too, and the text views keep Copy/Select All.
        for w in (
            self.log_panel,
            self.log_tabs.tabBar(),
            self.btn_log_clear,
            self.btn_log_pop,
            self.btn_log_save,
            self.btn_log_autoscroll,
            self.btn_log_timestamps,
            *self.log_filter_buttons.values(),
            self.lbl_log_count,
        ):
            w.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            w.customContextMenuRequested.connect(self._show_status_context_menu)
        for w in (self.log_panel, self.log_tabs.tabBar(), self.lbl_log_count):
            w.setToolTip(
                "Right-click: log-area options (show/hide the Log and the "
                "Project / Geometry panel, pick a log tab, auto-scroll, save)"
            )
        for view in (self.log_view, self.log_mesh_report, self.mesh_viewer_scene_info):
            view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            view.customContextMenuRequested.connect(
                lambda pos, v=view: self._show_log_view_context_menu(v, pos)
            )
        # Only the divider handle, not the whole splitter: the splitter spans the
        # plot area, so a right-click anywhere in the canvas opened the log menu
        # instead of the plot's own menu.
        handle = self.right_split.handle(1)
        if handle is not None:
            handle.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            handle.customContextMenuRequested.connect(self._show_status_context_menu)
            handle.setToolTip(
                "Drag: resize the log panel · right-click: log-area options"
            )

        self.right_split.setSizes([520, 220])
        self._log_sizes: list[int] | None = (
            list(getattr(self.settings, "log_splitter_sizes", None) or []) or None
        )
        self._apply_log_panel_visibility(
            bool(getattr(self.settings, "log_panel_visible", True))
        )

        # S-parameters tab (skrf Smith chart + markers + cursor)
        from app.ui.sparam_viewer import SParamViewer

        self.sparam_viewer = SParamViewer(work_dir=self.settings.work_path())
        # Persist marker changes in the project JSON (written on project Save).
        self.sparam_viewer.markers_changed.connect(
            self._on_sparam_markers_changed
        )
        self.sparam_viewer.reference_changed.connect(
            self._on_sparam_reference_changed
        )
        self.sparam_viewer.previous_run_requested.connect(
            self._on_compare_previous_run
        )
        self.sparam_viewer.set_previous_run_available(True)
        # "Scan work dir" always searches the global work dir; set_work_dir()
        # may scope the initial listing to a single project.
        self.sparam_viewer.scan_root = self.settings.work_path()
        tabs.addTab(self.sparam_viewer, "S-Params")
        self.sparam_tabs = tabs
        self.tabs = tabs  # main workflow tab widget (View menu)
        self.sparam_tab_index = tabs.indexOf(self.sparam_viewer)

        # Antenna pattern tab (NF2FF far-field: directivity + gain)
        from app.ui.antenna_viewer import AntennaPatternViewer

        self.antenna_viewer = AntennaPatternViewer(
            work_dir=self.settings.work_path(),
            quality=str(getattr(self.settings, "antenna_3d_quality", "balanced")),
        )
        self.antenna_viewer.set_colors(
            getattr(self.settings, "antenna_vtk_colors", None)
        )
        tabs.addTab(self.antenna_viewer, "Antenna")
        self.antenna_tab_index = tabs.indexOf(self.antenna_viewer)

        # Field Viewer tab: field dumps (.h5) -> VTK (.vtr) + embedded 3D view
        from app.ui.vtk_viewer import VtkFieldViewer

        self.vtk_viewer = VtkFieldViewer(work_dir=self.settings.work_path())
        self.vtk_viewer.set_autoplay_default(
            bool(getattr(self.settings, "field_viewer_autoplay", False))
        )
        self.vtk_viewer.chk_autoplay.toggled.connect(self._on_field_autoplay_toggled)
        self.vtk_viewer.set_axes_options(
            getattr(self.settings, "field_viewer_axes", None)
        )
        self.vtk_viewer.set_mouse_options(
            getattr(self.settings, "field_viewer_mouse", None)
        )
        self.vtk_viewer.set_colors(
            getattr(self.settings, "field_viewer_colors", None)
        )
        self.vtk_viewer.on_axes_changed = self._on_field_axes_changed
        # standard view (applied on every load; picked in the viewer or Settings)
        self.vtk_viewer.set_view_default(
            str(getattr(self.settings, "field_viewer_view", "keep") or "keep")
        )
        self.vtk_viewer.on_view_changed = self._on_field_view_changed
        # vector glyphs (ParaView-style arrows; remembered across sessions)
        self.vtk_viewer.set_vector_options(
            getattr(self.settings, "field_viewer_vectors", None)
        )
        self.vtk_viewer.on_vectors_changed = self._on_field_vectors_changed
        # streamline appearance (Panel section; remembered across sessions)
        self.vtk_viewer.set_streamline_options(
            getattr(self.settings, "field_viewer_streamlines", None)
        )
        self.vtk_viewer.on_streamlines_changed = self._on_field_streamlines_changed
        # colour scale (colormap / reverse / steps; edited in Settings)
        self.vtk_viewer.set_color_scale_options(
            getattr(self.settings, "field_viewer_color_scale", None)
        )
        self.vtk_viewer.on_color_scale_changed = self._on_field_color_scale_changed
        # colour-bar title (left/position/size; migrated from the old
        # field_viewer_vectors["title_left"] checkbox)
        title_opts = getattr(self.settings, "field_viewer_title", None) or {}
        if not title_opts:
            title_opts = {
                "left": bool(
                    (getattr(self.settings, "field_viewer_vectors", None) or {}).get(
                        "title_left", False
                    )
                )
            }
        self.vtk_viewer.set_bar_title_options(title_opts)
        self.vtk_viewer.set_color_bar_options(
            getattr(self.settings, "field_viewer_color_bar", None)
        )
        self.vtk_viewer.set_layout_mode(
            getattr(self.settings, "field_viewer_layout", "panel")
        )
        self.vtk_viewer.spn_fps.setValue(
            int(getattr(self.settings, "field_viewer_fps", 4) or 4)
        )
        self.vtk_viewer.chk_loop.setChecked(
            bool(getattr(self.settings, "field_viewer_loop", True))
        )
        self.vtk_viewer.set_display_geometry(
            getattr(self.settings, "field_viewer_display_geometry", "")
        )
        self.vtk_viewer.on_display_geometry_changed = (
            self._on_display_geometry_changed
        )
        tabs.addTab(self.vtk_viewer, "Field Viewer")
        self.vtk_tab_index = tabs.indexOf(self.vtk_viewer)
        saved_tab = str(getattr(self.settings, "current_tab", "") or "")
        if saved_tab:
            for _i in range(tabs.count()):
                if tabs.tabText(_i) == saved_tab:
                    tabs.setCurrentIndex(_i)
                    break

        # Per-tab help: toolbar button (current tab) + Help on each page
        from app.ui.tab_help import inject_help_button, show_tab_help

        self._tab_title_map = {tabs.tabText(i): i for i in range(tabs.count())}
        tabs.currentChanged.connect(self._on_tab_changed_for_help)
        for i in range(tabs.count()):
            title = tabs.tabText(i)
            page = tabs.widget(i)
            if page is None:
                continue
            if page.layout() is not None:
                inject_help_button(page, title, self)
        self._on_tab_changed_for_help(tabs.currentIndex())

        self.status = QStatusBar()
        self.setStatusBar(self.status)
        # FDTD engine progress (energy / end criteria) — updated from the
        # openEMS stdout lines as they arrive (see _append_log_on_gui).
        self._engine_progress = EngineProgress()
        # Two bars SIDE BY SIDE in the status bar (TS, then energy).
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFixedWidth(150)
        self.progress.setTextVisible(True)
        self.progress.setVisible(False)
        self.progress.setToolTip("Timestep progress (TS / max TS)")
        # Second bar: residual-energy convergence toward the end criteria — the
        # run's actual stopping condition, which the timestep count alone misses.
        # 0% = energy at start (0 dB), 100% = end criterion reached (min. energy).
        self.progress_energy = PeakHoldProgressBar()
        self.progress_energy.setRange(0, 100)
        self.progress_energy.setValue(0)
        self.progress_energy.setFixedWidth(150)
        self.progress_energy.setTextVisible(True)
        self.progress_energy.setVisible(False)
        self.progress_energy.setToolTip(
            "Residual-energy convergence: 0% = energy at start (0 dB), "
            "100% = end criteria reached (minimum energy in dB).\n"
            "The marker shows the highest value reached (peak hold)."
        )
        # Cell count of the last mesh build (set in _finish_mesh_build).
        self.lbl_mesh_cells = QLabel("")
        self.lbl_mesh_cells.setVisible(False)
        self.status.addPermanentWidget(self.lbl_mesh_cells)
        self.lbl_engine = QLabel("")
        self.lbl_engine.setVisible(False)
        self.status.addPermanentWidget(self.lbl_engine)
        self.status.addPermanentWidget(self.progress)
        self.status.addPermanentWidget(self.progress_energy)
        # Current wall-clock runtime and remaining estimate from the engine.
        self.lbl_runtime = QLabel("")
        self.lbl_runtime.setVisible(False)
        self.lbl_runtime.setToolTip(
            "Current wall-clock runtime reported by the running openEMS engine."
        )
        self.status.addPermanentWidget(self.lbl_runtime)
        self.lbl_eta = QLabel("")
        self.lbl_eta.setVisible(False)
        self.lbl_eta.setToolTip(
            "Estimated remaining wall-clock time.\n"
            "~ (energy): when the energy end criterion will be reached at the "
            "current decay rate (dB per timestep, fitted to the recent energy "
            "readings) - runs normally stop here.\n"
            "max / <= (max TS): worst case, running all max_timesteps; shown "
            "alone until the energy has started to decay."
        )
        self.status.addPermanentWidget(self.lbl_eta)
        # Post-processing badge: the solver has exited but the run script is
        # still writing S-params / field slices / NF2FF.  Results are loaded
        # only when that finishes, so tell the user why the tabs are empty.
        self.lbl_postproc = QLabel("")
        self.lbl_postproc.setVisible(False)
        self.lbl_postproc.setStyleSheet(
            "QLabel { background: #fff3cd; color: #5c4400; "
            "padding: 2px 8px; border-radius: 3px; }"
        )
        self.lbl_postproc.setToolTip(
            "The FDTD solver has finished. The raw output is now being "
            "post-processed:\n"
            "  1/3  S-parameters (sparams.s1p / sparams.json)\n"
            "  2/3  field slice images\n"
            "  3/3  NF2FF far-field transform (3D antenna pattern)\n\n"
            "S-parameters are shown as soon as step 1 has written the .s1p;\n"
            "the Antenna Pattern tab is filled when NF2FF is done. NF2FF can "
            "take several minutes for a large box or many frequencies."
        )
        self.status.addPermanentWidget(self.lbl_postproc)
        self._postproc_stage: str | None = None
        self._early_sparams_run: tuple[Path, float] | None = None
        self._postproc_t0: float | None = None
        self._postproc_timer = QTimer(self)
        self._postproc_timer.setInterval(1000)
        self._postproc_timer.timeout.connect(self._show_postproc_status)
        # Security-relevant MCP state: a red badge is visible whenever an
        # MCP client can control this window (Settings -> MCP, off by default).
        self.lbl_mcp = QLabel("")
        self.lbl_mcp.setVisible(False)
        self.lbl_mcp.setStyleSheet(
            "QLabel { background: #b71c1c; color: white; font-weight: bold; "
            "padding: 2px 8px; border-radius: 3px; }"
        )
        self.status.addPermanentWidget(self.lbl_mcp)
        # Right-click on the bottom edge (status bar and its widgets) opens the
        # log-area options (show/hide the log panel, pick a log tab, …).
        for w in (
            self.status,
            self.lbl_mesh_cells,
            self.lbl_engine,
            self.progress,
            self.progress_energy,
            self.lbl_runtime,
            self.lbl_eta,
            self.lbl_mcp,
        ):
            w.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            w.customContextMenuRequested.connect(self._show_status_context_menu)
        self.status.setToolTip(
            "Right-click here for log-area options (show/hide the Log and the "
            "Project / Geometry panel)"
        )
        # Larger default window so the mesh viewer is usable
        self.resize(1440, 900)
        # left pane state from the last session (View → Project / Geometry Panel)
        self._apply_project_panel_visibility(
            bool(getattr(self.settings, "project_panel_visible", True))
        )

        self.btn_log_clear.clicked.connect(self._clear_logs)
        self.btn_log_save.clicked.connect(self._save_log)
        self.btn_log_pop.clicked.connect(self._pop_out_log)
        self.btn_log_autoscroll.toggled.connect(self._toggle_autoscroll)
        self.btn_log_timestamps.toggled.connect(self._toggle_log_timestamps)
        self.chk_log_wrap.toggled.connect(self._set_log_word_wrap)
        self.btn_log_toggle.toggled.connect(self._toggle_log_panel)
        self.btn_project_toggle.toggled.connect(self._toggle_project_panel)
        self._log_autoscroll = True
        self._log_timestamps = bool(
            getattr(self.settings, "log_timestamps", False)
        )
        self.btn_log_timestamps.blockSignals(True)
        self.btn_log_timestamps.setChecked(self._log_timestamps)
        self.btn_log_timestamps.blockSignals(False)
        self._log_word_wrap = bool(getattr(self.settings, "log_word_wrap", False))
        self.chk_log_wrap.blockSignals(True)
        self.chk_log_wrap.setChecked(self._log_word_wrap)
        self.chk_log_wrap.blockSignals(False)
        self._apply_log_word_wrap(self._log_word_wrap)
        self._script_dialog: object | None = None  # ScriptEditorDialog (modeless)

        # Mesh form ↔ Sim Params computed readout
        for w in (self.spn_f0, self.spn_fc):
            w.valueChanged.connect(self._on_mesh_form_changed)
        for w in (self.spn_start_f, self.spn_stop_f):
            w.valueChanged.connect(self._on_freq_range_changed)
        self.cmb_excite.currentIndexChanged.connect(self._on_excitation_changed)
        self.btn_excite_file.clicked.connect(self._on_pick_excitation_file)
        self.cmb_freq_unit.currentTextChanged.connect(self._on_freq_unit_changed)
        self.cmb_preset.currentTextChanged.connect(self._on_mesh_form_changed)
        self.cmb_unit.currentTextChanged.connect(self._on_mesh_form_changed)
        self.cmb_coords.currentTextChanged.connect(self._on_mesh_form_changed)
        self.sim_params.computed_changed.connect(self._on_sim_params_changed)
        self.sim_params.suggest_timesteps_requested.connect(
            self._on_suggest_timesteps
        )
        self.sim_params.btn_apply_patch.clicked.connect(self._on_apply_patch_params)
        self.sim_params.btn_fit_nf2ff.clicked.connect(self._on_fit_nf2ff)
        self.sim_params.btn_edit_nf2ff.clicked.connect(self._on_edit_nf2ff)
        self.chk_nf2ff.toggled.connect(self._on_nf2ff_toggled)

        # connections
        self.btn_new.clicked.connect(self._on_new)
        self.btn_open.clicked.connect(self._on_open)
        self.btn_save.clicked.connect(self._on_save)
        self.btn_import.clicked.connect(self._on_import)
        self.btn_freecad.clicked.connect(self._on_freecad)
        self.btn_patch.clicked.connect(self._on_load_patch)
        self.btn_yagi.clicked.connect(self._on_load_yagi)
        self.btn_pcb.clicked.connect(self._on_load_pcb)
        self.btn_pcb_bp.clicked.connect(self._on_load_pcb_bandpass)
        self.btn_pcb_hairpin.clicked.connect(self._on_load_pcb_hairpin)
        self.btn_gps.clicked.connect(self._on_load_gps_patch)
        self.btn_wr62.clicked.connect(self._on_load_wr62)
        self.btn_build_mesh.clicked.connect(self._on_build_mesh)
        self.btn_run.clicked.connect(self._on_run)
        self.btn_abort.clicked.connect(self._on_abort)
        self.btn_script.clicked.connect(self._on_edit_script)
        self.btn_settings.clicked.connect(self._on_settings)
        self.btn_sparams.clicked.connect(self._on_show_sparams)
        self.btn_sparams_popout.clicked.connect(self._on_popout_sparams)
        self.btn_antenna.clicked.connect(self._on_show_antenna)
        self.btn_antenna_popout.clicked.connect(self._on_popout_antenna)
        self.btn_edit_port.clicked.connect(self._on_edit_port)
        self.btn_del_port.clicked.connect(self._on_remove_port)
        self.port_list.itemDoubleClicked.connect(self._on_edit_port)
        self.btn_add_dump.clicked.connect(self._on_add_dump)
        self.btn_edit_nf2ff2.clicked.connect(self._on_edit_nf2ff)
        self.btn_exit.clicked.connect(self.close)
        self.btn_help.clicked.connect(self._show_current_tab_help)

        # Real menu bar over the same buttons (see _build_menu)
        self._sim_params_dlg: object | None = None  # SimParamsDialog (modeless)
        self._mesh_params_dlg: object | None = None  # MeshParamsDialog (modeless)
        self._ports_dlg: object | None = None  # PortsDumpsDialog (modeless)
        self._build_ai_dock()
        self._build_menu()

        # Cross-thread log: SimulationRunner may call from a worker thread.
        self._log_poll = QTimer(self)
        self._log_poll.setInterval(200)
        self._log_poll.timeout.connect(self._drain_log_queue)
        self._log_poll.start()

    # ----------------------------------------------------------------- menu
    # ----------------------------------------------------------------- AI
    def _build_ai_dock(self) -> None:
        """Create the optional right-side AI assistant (hidden until requested)."""
        status = find_ai_addon()
        self._ai_addon_info = status.info
        self._ai_addon_error = status.error
        if status.info is None:
            self._ai_addon_available = False
            self._ai_panel = None
            self._ai_dock = None
            return
        active, error = activate_ai_addon(status.info)
        if not active:
            self._ai_addon_available = False
            self._ai_addon_error = error
            self._ai_panel = None
            self._ai_dock = None
            return
        try:
            from app.ui.ai_panel import AiAssistantPanel
        except Exception as exc:  # noqa: BLE001 - optional add-on must not break base
            self._ai_addon_available = False
            self._ai_addon_error = f"could not load AI add-on: {exc}"
            self._ai_panel = None
            self._ai_dock = None
            return
        self._ai_addon_available = True

        self._ai_panel = AiAssistantPanel(self)
        dock = QDockWidget("AI Assistant", self)
        dock.setObjectName("ai_assistant_dock")
        dock.setWidget(self._ai_panel)
        dock.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea
            | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
        dock.setMinimumWidth(400)
        try:
            self.resizeDocks([dock], [420], Qt.Orientation.Horizontal)
        except Exception:  # noqa: BLE001 - layout hint only
            pass
        dock.hide()
        self._ai_dock = dock

        panel = self._ai_panel
        panel.send_requested.connect(self._on_ai_send_requested)
        panel.stop_requested.connect(self._on_ai_stop)
        panel.apply_fix_requested.connect(self._on_ai_apply_fix)
        panel.undo_requested.connect(self._on_ai_undo)
        panel.settings_requested.connect(self._on_ai_settings)
        panel.preview_requested.connect(self._on_ai_preview)
        panel.create_project_requested.connect(self._on_ai_create_from_source)
        panel.help_requested.connect(self._on_ai_help)
        panel.explain_requested.connect(self._on_ai_explain_last_run)
        panel.clear_requested.connect(self._on_ai_clear)
        self._refresh_ai_status()
        self._refresh_ai_context()

    def _refresh_ai_status(self) -> None:
        panel = getattr(self, "_ai_panel", None)
        if panel is None:
            return
        provider = str(getattr(self.settings, "ai_provider", "offline") or "offline")
        if provider == "offline":
            panel.set_backend_status("Offline", True)
            panel.set_status(
                "Offline mode: diagnosis and safe fixes are available; no data is "
                "sent. Choose OpenCode in AI settings to ask a language model."
            )
            return
        from app.ai.backend import OpenCodeBackend

        backend = OpenCodeBackend(
            str(getattr(self.settings, "ai_opencode_cmd", "opencode") or "opencode")
        )
        available = backend.is_available()
        model = str(getattr(self.settings, "ai_model", "") or "").strip()
        panel.set_backend_status(
            "OpenCode" + ("" if available else " · missing"), available
        )
        if available:
            panel.set_status(
                "OpenCode CLI found"
                + (f" · model {model}" if model else " · default model")
                + ". Click Explain last run or send a question; the prompt is "
                "shown first in 'What the AI sees…'."
            )
        else:
            panel.set_status(
                f"OpenCode command not found: {getattr(self.settings, 'ai_opencode_cmd', 'opencode')}. "
                "Open AI settings to set the executable path, or stay offline."
            )

    def _refresh_ai_context(self) -> None:
        panel = getattr(self, "_ai_panel", None)
        if panel is None:
            return
        name = str(getattr(self.project, "name", "") or "untitled")
        report = getattr(self, "_last_run_report", None)
        if report is None:
            message = str(getattr(self, "_last_run_message", "") or "").strip()
            run_text = (
                f"last failure: {message[:160]}"
                if message
                else "last run: no report in this session"
            )
        else:
            run_text = f"last run: {report.verdict} — {report.headline}"
        panel.set_context(f"Project: {name} · {run_text}")

    def _reset_ai_project_state(self) -> None:
        """Drop run context/session/undo when a different project is loaded."""
        self._last_run_report = None
        self._last_run_work = None
        self._last_run_log_path = None
        self._last_run_exit_code = None
        self._last_run_message = ""
        self._ai_session_id = ""
        self._ai_last_prompt = ""
        self._ai_knowledge = None
        self._ai_undo = None
        if getattr(self, "act_ai_undo", None) is not None:
            self.act_ai_undo.setEnabled(False)
        panel = getattr(self, "_ai_panel", None)
        if panel is not None:
            panel.set_undo_enabled(False)
            panel.clear_diagnosis()
            panel.clear_chat()
            panel.clear_knowledge()
        self._refresh_ai_context()

    def _build_menu(self) -> None:
        """Menu bar over the existing toolbar buttons.

        Every entry is a QAction that either delegates to a button
        (``btn.click()`` — disabled button = no-op) or to a plain slot, so the
        buttons and their tests keep working unchanged.
        """
        self.menu_btn_pairs: list[tuple[QAction, QWidget]] = []
        self.menu_view_actions: dict[str, QAction] = {}
        bar = self.menuBar()

        def add_action(
            menu,
            text: str,
            *,
            btn: QPushButton | None = None,
            slot=None,
            shortcut: str | QKeySequence | None = None,
            tip: str = "",
        ) -> QAction:
            action = QAction(text, self)
            if shortcut is not None:
                action.setShortcut(shortcut)
            if tip:
                action.setToolTip(tip)
                action.setStatusTip(tip)
            if btn is not None:
                action.triggered.connect(btn.click)
                if btn.isCheckable():
                    action.setCheckable(True)
                    action.setChecked(btn.isChecked())
                    btn.toggled.connect(action.setChecked)
                self.menu_btn_pairs.append((action, btn))
            elif slot is not None:
                action.triggered.connect(slot)
            menu.addAction(action)
            return action

        fmenu = bar.addMenu("&File")
        add_action(fmenu, "New Project", btn=self.btn_new, shortcut="Ctrl+N")
        add_action(
            fmenu,
            "New from Template\u2026",
            slot=self._on_new_project_from_template,
            tip="Create a new unsaved project from one of your saved user templates",
        )
        add_action(fmenu, "Open\u2026", btn=self.btn_open, shortcut="Ctrl+O")
        self._recent_menu = fmenu.addMenu("Recent projects")
        self._recent_menu.setStatusTip("Project files opened most recently")
        add_action(fmenu, "Save", btn=self.btn_save, shortcut="Ctrl+S")
        add_action(fmenu, "Save As\u2026", slot=self._on_save_as, shortcut="Ctrl+Shift+S")
        fmenu.addSeparator()
        fimport_menu = fmenu.addMenu("Import")
        fimport_menu.setStatusTip(
            "Import CAD/FreeCAD, PCB and EM package geometry"
        )
        add_action(
            fimport_menu,
            "Geometry\u2026",
            btn=self.btn_import,
            tip="Import CAD/FreeCAD geometry (STEP/STL/OBJ/FCStd/manifest)",
        )
        add_action(
            fimport_menu,
            "Gerber/Excellon\u2026",
            slot=self._on_import_gerber,
            tip="PCB-Gerber + Excellon (Ordner/ZIP) als Kupferpolygone und "
            "Vias importieren",
        )
        add_action(
            fimport_menu,
            "KiCad PCB\u2026",
            slot=self._on_import_kicad,
            tip="Native .kicad_pcb mit Stackup, Tracks, Pads, Zonen und "
            "exakten Via-Spans importieren",
        )
        add_action(
            fimport_menu,
            "CST Studio (.cst / Package)\u2026",
            slot=self._on_import_cst,
            tip="Import a native CST project (.cst) or a CST export package "
            "(manifest.json + one STL per solid, folder or ZIP) with materials, "
            "ports, frequency range and boundaries",
        )
        add_action(
            fimport_menu,
            "Solidcraft Package\u2026",
            slot=self._on_import_solidcraft,
            tip="Solidcraft-Handoff-Paket (Manifest + STL/Snapshot/STEP) mit "
            "EM-Materialien, Ports, Frequenz, R\u00e4ndern und Mesh importieren",
        )
        fimport_menu.addSeparator()
        add_action(
            fimport_menu,
            "FreeCAD\u2026",
            btn=self.btn_freecad,
            tip="Launch FreeCAD GUI or export FCStd/STEP \u2192 meshes for openEMS",
        )
        fexport_menu = fmenu.addMenu("Export")
        fexport_menu.setStatusTip(
            "Export geometry for CAD, CST and Solidcraft"
        )
        add_action(
            fexport_menu,
            "STEP\u2026",
            slot=self._on_export_step,
            tip="Write the current geometry (analytic primitives + meshes) as a "
            "STEP file in mm for CAD / CST Studio Suite. Object names are kept "
            "as STEP product names.",
        )
        add_action(
            fexport_menu,
            "Solidcraft Package\u2026",
            slot=self._on_export_solidcraft,
            tip="Write a parametric Solidcraft package (box/cylinder/sphere "
            "parameters + solidcraft_build.json) for the reverse direction.",
        )
        fmenu.addSeparator()
        add_action(fmenu, "Open Work Folder", slot=self._open_work_folder)
        fmenu.addSeparator()
        add_action(fmenu, "Exit", btn=self.btn_exit, shortcut="Ctrl+Q")
        self._refresh_recent_projects()

        pmenu = bar.addMenu("&Presets")
        add_action(pmenu, "Preset: Patch Antenna\u2026", btn=self.btn_patch)
        add_action(pmenu, "Preset: Yagi Antenna\u2026", btn=self.btn_yagi)
        add_action(pmenu, "Preset: PCB Filter\u2026", btn=self.btn_pcb)
        add_action(pmenu, "Preset: PCB Bandpass (5.6 GHz)\u2026", btn=self.btn_pcb_bp)
        add_action(
            pmenu,
            "Preset: PCB Hairpin Bandpass (2.4 GHz)\u2026",
            btn=self.btn_pcb_hairpin,
        )
        add_action(pmenu, "Preset: GPS L1 Patch (1.57542 GHz)\u2026", btn=self.btn_gps)
        add_action(
            pmenu,
            "Preset: WR62 Waveguide (10 GHz)\u2026",
            btn=self.btn_wr62,
            tip="Straight WR62 guide, 100 mm, TE10 at 10 GHz, E/H/J dumps",
        )
        add_action(
            pmenu,
            "Preset: WR62 Waveguide, CST-style Mode-Solver Ports\u2026",
            slot=self._on_load_wr62_mode_ports,
            tip="The WR62 guide with waveguide ports whose faces cover the whole "
            "guide end; a 2-D mode solver finds the opening and feeds TE10 "
            "(openEMS 0.37)",
        )
        pmenu.addSeparator()
        self.act_template_new = add_action(
            pmenu,
            "New project from template\u2026",
            slot=self._on_new_project_from_template,
            tip="Browse saved user templates with preview/metadata and create a "
            "new unsaved project from one",
        )
        self.act_template_save = add_action(
            pmenu,
            "Save current project as template\u2026",
            slot=self._on_save_project_template,
            tip="Store the current geometry, materials, ports, variables and "
            "mesh/solver settings as a reusable template (without results)",
        )

        # The Geometry menu mirrors the project-panel right-click "Add" menu:
        # object creation lives in one "Add" submenu, file imports in
        # "Import", the two NF2FF entries in "NF2FF". Only the frequently used
        # edit actions and the two windows stay on the top level, so the menu
        # stays short instead of listing 24 entries at once.
        gmenu = bar.addMenu("&Geometry")
        add_menu = gmenu.addMenu("Add")
        add_menu.setStatusTip("Create a geometry primitive, material, port or field dump")
        add_action(add_menu, "Box…", slot=self._on_add_prim_box)
        add_action(add_menu, "Cylinder…", slot=self._on_add_prim_cyl)
        add_action(
            add_menu,
            "Cylindrical Shell…",
            slot=self._on_add_prim_cyl_shell,
            tip="Hollow cylinder (openEMS AddCylindricalShell)",
        )
        add_action(add_menu, "Sphere…", slot=self._on_add_prim_sphere)
        add_action(
            add_menu,
            "Spherical Shell…",
            slot=self._on_add_prim_sphere_shell,
            tip="Hollow sphere (openEMS AddSphericalShell)",
        )
        add_action(
            add_menu,
            "Lumped Element (R/L/C)…",
            slot=self._on_add_prim_lumped,
            tip="openEMS AddLumpedElement: resistor/inductor/capacitor at a box/line",
        )
        add_action(add_menu, "Polygon…", slot=self._on_add_prim_polygon)
        add_action(
            add_menu,
            "Extruded Polygon\u2026",
            slot=self._on_add_prim_extruded_polygon,
            tip="Polygon mit Dicke/Prisma entlang der Normalen (CSXCAD AddLinPoly)",
        )
        add_action(
            add_menu,
            "Wire\u2026",
            slot=self._on_add_prim_wire,
            tip="3D-Polylinie mit Radius (CSXCAD AddWire)",
        )
        add_action(
            add_menu,
            "Curve\u2026",
            slot=self._on_add_prim_curve,
            tip="3D-Polylinie ohne Dicke (CSXCAD AddCurve)",
        )
        add_menu.addSeparator()
        add_action(add_menu, "Material…", slot=self._on_add_material)
        add_action(add_menu, "Assignment…", slot=self._on_add_assignment)
        self.act_add_port = add_action(
            add_menu,
            "Port…",
            slot=self._on_add_port,
            tip="Ports need the cartesian coordinate system (openEMS LumpedPort "
            "is not cylindrical-mesh aware)",
        )
        add_action(add_menu, "Field Dump…", btn=self.btn_add_dump)

        import_menu = gmenu.addMenu("Import")
        import_menu.setStatusTip("Import CAD/PCB geometry and derive ports from it")
        add_action(
            import_menu,
            "Gerber/Excellon…",
            slot=self._on_import_gerber,
            tip="PCB-Gerber + Excellon (Ordner/ZIP) als Kupferpolygone und "
            "Vias importieren",
        )
        add_action(
            import_menu,
            "KiCad PCB…",
            slot=self._on_import_kicad,
            tip="Native .kicad_pcb mit Stackup, Tracks, Pads, Zonen und "
            "exakten Via-Spans importieren",
        )
        add_action(
            import_menu,
            "CST Studio (.cst / Package)\u2026",
            slot=self._on_import_cst,
            tip="Import a native CST project (.cst) or a CST export package "
            "(manifest.json + one STL per solid, folder or ZIP) with materials, "
            "ports, frequency range and boundaries",
        )
        add_action(
            import_menu,
            "Solidcraft Package\u2026",
            slot=self._on_import_solidcraft,
            tip="Solidcraft-Handoff-Paket (Manifest + STL/Snapshot/STEP) mit "
            "EM-Materialien, Ports, Frequenz, R\u00e4ndern und Mesh importieren",
        )
        import_menu.addSeparator()
        add_action(
            import_menu,
            "Ports from KiCad nets…",
            slot=self._on_suggest_kicad_ports,
            tip="Port-Kandidaten aus KiCad-Netzen, Connector-Pads und "
            "Tracks vorschlagen und bestätigen",
        )
        add_action(
            import_menu,
            "Ports from Gerber…",
            slot=self._on_suggest_gerber_ports,
            tip="Port-Kandidaten aus Gerber-X2-Netzen/IPC-356 oder "
            "Boardkanten-Geometrie vorschlagen",
        )

        gmenu.addSeparator()
        add_action(gmenu, "Edit Selected…", slot=self._on_edit_selected_tree)
        add_action(
            gmenu,
            "Duplicate Selected",
            slot=self._on_duplicate_selected_tree,
            shortcut="Ctrl+D",
        )
        add_action(gmenu, "Delete Selected", slot=self._on_delete_selected_tree, shortcut="Del")
        gmenu.addSeparator()
        add_action(
            gmenu,
            "Variables…",
            slot=self._on_edit_variables,
            tip="Named drawing-unit values for geometry fields "
            "(e.g. L = 20, then type L/2 in Start/Stop)",
        )
        add_action(
            gmenu,
            "Ports / Dumps…",
            slot=self._on_open_ports_dumps_dialog,
            shortcut="Ctrl+Shift+D",
            tip="Ports, field dumps and NF2FF box in one window",
        )
        nf2ff_menu = gmenu.addMenu("NF2FF")
        nf2ff_menu.setStatusTip("Far-field box around the antenna")
        add_action(nf2ff_menu, "Edit NF2FF Box…", slot=self._on_edit_nf2ff)
        add_action(nf2ff_menu, "Fit NF2FF to Geometry", slot=self._on_fit_nf2ff)

        mmenu = bar.addMenu("Mes&h")
        add_action(mmenu, "Build Mesh", btn=self.btn_build_mesh, shortcut="Ctrl+M")
        add_action(
            mmenu,
            "Rebuild from scratch\u2026",
            slot=self._on_rebuild_scratch,
            tip="Discard ALL manual mesh lines and rebuild with easyMesh (asks first)",
        )
        add_action(
            mmenu,
            "Delete Mesh\u2026",
            slot=self._on_delete_mesh,
            tip="Remove the current mesh (clears the Mesh Viewer and the stored csx.xml)",
        )
        add_action(
            mmenu,
            "New Scene (no mesh)\u2026",
            slot=self._on_prepare_scene,
            tip="Show geometry + domain box + NF2FF box only (builds NO mesh) to add the lines by hand",
        )
        mmenu.addSeparator()
        add_action(
            mmenu,
            "Mesh Parameters\u2026",
            slot=self._on_open_mesh_params_dialog,
            shortcut="Ctrl+Shift+M",
            tip="All mesh parameters in one window (Apply / Close)",
        )
        # V1-V3: one submenu that mirrors the Mesh Viewer's right-click
        # submenu. The menu has no cursor, so its target is the worst open
        # finding ("worst open region"); the enablement comes from the same
        # viewer helper the right-click menu uses.
        self.menu_critical = mmenu.addMenu("Critical cells")
        self.act_critical_overlay = add_action(
            self.menu_critical,
            "Mark critical cells",
            slot=self._on_toggle_critical_overlay,
            tip="Draw the cells that cost runtime in the Mesh Viewer (same as "
            "the viewer's right-click entry; default off)",
        )
        self.act_critical_overlay.setCheckable(True)
        self.menu_critical.addSeparator()
        self.act_critical_repair = add_action(
            self.menu_critical,
            "Repair the worst open region\u2026",
            slot=self._on_repair_critical_cells,
            tip="Open the Mesh Viewer and the repair preview for the open "
            "finding with the largest runtime penalty (needs a built mesh). "
            "The rule is stored in the project, so the preview and the solver "
            "script build the same grid.",
        )
        self.act_critical_repair_all = add_action(
            self.menu_critical,
            "Repair all open regions (grouped)\u2026",
            slot=self._on_repair_all_critical_cells,
            tip="Plan one repair of every open, repairable finding at once: "
            "regions of an axis that share grading room are merged, the preview "
            "shows the whole-mesh timestep and runtime, and each region is "
            "stored as a rule so a rebuild and the solver script match. Floor "
            "'auto' keeps each region's own rule; a value applies one minimum "
            "cell to all.",
        )
        self.act_critical_remove = add_action(
            self.menu_critical,
            "Remove the offending line\u2026",
            slot=self._on_remove_worst_critical,
            tip="Delete one auto grid line of the worst open finding (stored as "
            "a Mesh Editor removal). The two cells merge; may leave a grading "
            "jump - 'Repair' re-spaces instead.",
        )
        self.act_critical_snap = add_action(
            self.menu_critical,
            "Snap onto the neighbour line\u2026",
            slot=self._on_snap_worst_critical,
            tip="Duplicate-scale slivers only (cell < 0.1 % of a normal cell): "
            "drop the auto line so only the authored coordinate remains.",
        )
        self.act_critical_accept = add_action(
            self.menu_critical,
            "Accept region (do not repair)",
            slot=self._on_accept_worst_critical,
            tip="Store the worst open region in MeshSpec.accepted_cells: the "
            "mark stays (grey) but is no longer an open finding.",
        )
        self.act_critical_explain = add_action(
            self.menu_critical,
            "Explain\u2026",
            slot=self._on_explain_worst_critical,
            tip="Cause, source, runtime penalty and what a repair would do.",
        )
        self.menu_critical.addSeparator()
        self.act_enforce_min = add_action(
            self.menu_critical,
            "Enforce min cell size (repair)",
            slot=self._on_toggle_enforce_min_cellsize,
            tip="Treat 'Min cell size' as a hard lower bound: after easyMesh a "
            "cell below it whose faces are not both authored coordinates is "
            "merged into its smaller neighbour and the grading is re-spaced. "
            "Genuine geometry gaps stay and are reported. Off = easyMesh decides.",
        )
        self.act_enforce_min.setCheckable(True)
        self.act_enforce_min.setChecked(
            bool(getattr(self.project.mesh, "enforce_min_cellsize", False))
        )
        mmenu.addSeparator()
        add_action(
            mmenu,
            "Coarsen PEC interiors…",
            slot=self._on_coarsen_pec_interiors,
            tip="Preview/remove mesh lines inside solid PEC boxes that span the "
            "full domain in the other two axes (e.g. waveguide walls). A grid "
            "line is global, so partial PEC blocks are skipped. Stores "
            "mesh_repairs rules; needs a built mesh.",
        )
        add_action(
            mmenu,
            "Clear PEC interior rules",
            slot=self._on_clear_pec_interior_rules,
            tip="Remove the stored PEC interior coarsening rules. The current "
            "grid keeps its lines until you click Build Mesh again.",
        )
        mmenu.addSeparator()
        add_action(mmenu, "Mesh Report", slot=self._show_mesh_report_tab)
        add_action(
            mmenu,
            "Mesh Timing / Feasibility…",
            slot=self._on_show_mesh_timing,
            tip="Smallest cell, the resulting timestep (CFL), cells per wavelength "
            "and the frequency resolution the mesh/settings allow — decides whether "
            "the run can work at all",
        )
        add_action(mmenu, "Show Mesh Viewer", slot=self._show_mesh_viewer)
        mmenu.addSeparator()
        add_action(mmenu, "Export CSX XML\u2026", btn=self.mesh_viewer.btn_export_xml)
        add_action(
            mmenu,
            "Export grid (JSON)\u2026",
            slot=self._on_export_grid,
            tip="Write the current mesh lines (x/y/z, in mm) as JSON so another "
            "solver (e.g. CST) can use identical cell boundaries",
        )
        add_action(
            mmenu,
            "Export mesh edits (JSON)\u2026",
            slot=self._on_export_mesh_edits,
            tip="Write the Mesh Editor's manual add/remove lines (mm) for the "
            "P0 mesh-refine workflow (--edits-in)",
        )
        add_action(
            mmenu,
            "Import mesh edits (JSON)\u2026",
            slot=self._on_import_mesh_edits,
            tip="Apply a P0 mesh-refine result (visualopenems-mesh-edits) as "
            "manual lines in the Mesh Editor",
        )
        add_action(mmenu, "Open in AppCSXCAD (3D)\u2026", btn=self.mesh_viewer.btn_appcsxcad)
        mmenu.addSeparator()
        add_action(
            mmenu,
            "Mesh2FreeCAD",
            slot=self._on_mesh2freecad,
            tip="Open the built mesh as discretised geometry in FreeCAD. Files "
            "are written to a temporary folder and deleted when FreeCAD closes.",
        )
        add_action(
            mmenu,
            "Mesh2FreeCAD Parameters\u2026",
            slot=self._on_open_mesh2freecad_params,
            tip="Choose the FCStd object type, STEP, voxel grid and sheet "
            "options. Stored in the project file.",
        )

        smenu = bar.addMenu("&Simulation")
        add_action(smenu, "Run Simulation", btn=self.btn_run, shortcut="Ctrl+R")
        self.act_run_all_ports = add_action(
            smenu,
            "Run All Ports (full S-matrix)",
            slot=self._on_run_all_ports,
            shortcut="Ctrl+Shift+R",
            tip="One FDTD run per port (one excitation each) then merge into the "
            "complete S-matrix — needs >= 2 ports",
        )
        add_action(
            smenu,
            "Variable Sweep…",
            slot=self._on_edit_sweep,
            tip="Configure a one-variable geometry sweep stored with the project",
        )
        add_action(
            smenu,
            "Run Sweep",
            slot=self._on_run_sweep,
            tip="Run the configured variable sweep as one staged result set",
        )
        add_action(
            smenu,
            "Sweep Results…",
            slot=self._on_show_sweep_results,
            tip="Inspect all points of the active/last sweep",
        )
        add_action(
            smenu,
            "Sweep Antenna Patterns…",
            slot=self._on_show_sweep_patterns,
            tip="Overlay 2D antenna cuts, plot gain/efficiency, or play the "
            "3D pattern as a film across sweep points",
        )
        add_action(smenu, "Abort", btn=self.btn_abort)
        smenu.addSeparator()
        self.act_commit_results = add_action(
            smenu,
            "Commit staged results",
            slot=self._on_commit_staged_results,
            tip="Publish the last run as a new immutable result set and make it "
            "the project's active run (old runs are kept)",
        )
        self.act_discard_results = add_action(
            smenu,
            "Discard staged results",
            slot=self._on_discard_staged_results,
            tip="Delete only the uncommitted staging folder; the active run "
            "and all committed results stay untouched",
        )
        self.act_open_staging = add_action(
            smenu,
            "Open staged results folder",
            slot=self._on_open_staged_results,
            tip="Open the staging folder in Explorer",
        )
        self.act_run_history = add_action(
            smenu,
            "Run history…",
            slot=self._on_show_run_history,
            tip="List committed runs, inspect their manifests, and switch the "
            "active result set without deleting older runs",
        )
        for _act in (
            self.act_commit_results,
            self.act_discard_results,
            self.act_open_staging,
        ):
            _act.setEnabled(False)
        smenu.addSeparator()
        add_action(
            smenu,
            "Simulation Status…",
            slot=self._on_show_sim_status,
            tip="Errors, warnings, convergence, passivity (|S11|^2+|S21|^2) and "
            "the reliability of the last run — the same block is appended to the log",
        )
        smenu.addSeparator()
        add_action(
            smenu,
            "Simulation Parameters\u2026",
            slot=self._on_open_sim_params_dialog,
            shortcut="Ctrl+Shift+P",
            tip="All simulation parameters in one window (Apply / Close)",
        )
        add_action(
            smenu,
            "Solver Parameters\u2026",
            slot=self._on_open_solver_params,
            tip="openEMS FDTD init + Run() options: engine, verbose, timestep, "
            "MaxTime, debug dumps, dump statistics, setup-only …",
        )
        add_action(smenu, "Script\u2026", btn=self.btn_script)
        smenu.addSeparator()
        add_action(smenu, "S-Params Viewer", btn=self.btn_sparams)
        add_action(
            smenu,
            "Compare with previous run",
            slot=self._on_compare_previous_run,
            tip="Load the newest committed run before the active one as a "
            "dashed S-parameter reference (does not change the active run)",
        )
        add_action(smenu, "Pop-out S-Graph", btn=self.btn_sparams_popout)
        smenu.addSeparator()
        add_action(smenu, "Antenna Pattern Viewer", btn=self.btn_antenna)
        add_action(smenu, "Pop-out Antenna Graph", btn=self.btn_antenna_popout)
        smenu.addSeparator()
        add_action(
            smenu,
            "3D Design Viewer",
            slot=self._on_show_design3d,
            tip="Embedded 3D inspection of geometry, ports and the NF2FF box",
        )
        add_action(smenu, "Field Viewer", slot=self._on_show_vtk)
        add_action(
            smenu,
            "Field Viewer (pop-out)\u2026",
            slot=self._on_popout_field_viewer,
            tip="Open the Field Viewer tab and move the 3D view to a separate window",
        )
        add_action(
            smenu,
            "Export field dumps to VTK\u2026",
            slot=self._on_export_vtk,
            tip="Convert the project's field dumps (simulation/*.h5) to VTK (.vtr) "
            "in <project>/vtk and open them in the Field Viewer",
        )
        add_action(
            smenu,
            "Export field video (MP4)\u2026",
            slot=self._on_export_field_video,
            tip="Render the Field Viewer's loaded time series to an MP4 using the "
            "current 3D settings and the fps value",
        )
        add_action(
            smenu,
            "Export field animation (GIF)\u2026",
            slot=self._on_export_field_gif,
            tip="Render the Field Viewer's loaded time series to an animated GIF "
            "using the current 3D settings and the fps value (no ffmpeg needed)",
        )

        vmenu = bar.addMenu("&View")
        for title, idx in self._tab_title_map.items():
            # NOTE: QAction.triggered(bool checked) overwrites a single lambda/
            # def argument (i=False/True -> tab 0/1) -> build a 0-arg closure.
            def _make_switch(i: int):
                def _switch() -> None:
                    self.tabs.setCurrentIndex(i)

                return _switch

            action = add_action(vmenu, title, slot=_make_switch(idx))
            action.setCheckable(True)
            self.menu_view_actions[title] = action
        vmenu.addSeparator()
        add_action(vmenu, "Log Panel", btn=self.btn_log_toggle, shortcut="Ctrl+L")
        add_action(
            vmenu,
            "Project / Geometry Panel",
            btn=self.btn_project_toggle,
            shortcut="Ctrl+B",
            tip="Show/hide the left Project / Geometry pane "
            "(hide also with a right-click on the far-left edge handle)",
        )
        vmenu.addSeparator()
        vmenu.addMenu(self.vtk_viewer.build_axes_menu(vmenu))
        vmenu.aboutToShow.connect(self._sync_view_menu)

        tmenu = bar.addMenu("&Settings")
        add_action(tmenu, "General Settings\u2026", btn=self.btn_settings)
        add_action(
            tmenu,
            "Simulation engine\u2026",
            slot=self._on_engine_settings,
            tip="Show the active openEMS/CSXCAD engine, detect a faster 0.37 "
            "installation and switch both paths together; 0.0.36 remains the "
            "fallback",
        )
        viewer_menu = tmenu.addMenu("Viewer settings")
        for label, key, tip in (
            (
                "Field Viewer\u2026",
                "field",
                "Background, geometry, axes and opacity of the Field Viewer.",
            ),
            (
                "3D Design\u2026",
                "design",
                "Background, axes, overlays and opacity of the 3D Design view.",
            ),
            (
                "3D Antenna Pattern\u2026",
                "antenna",
                "Background, surface, grid and transparency of the VTK antenna pattern.",
            ),
            (
                "Mesh-Viewer\u2026",
                "mesh",
                "Mesh Viewer overlay colours, critical threshold and the 3D "
                "Design mesh-plane colour/opacity.",
            ),
        ):
            if key == "field":
                slot = lambda _checked=False: self._on_viewer_settings()
            else:
                slot = lambda _checked=False, k=key: self._on_viewer_colors(k)
            add_action(
                viewer_menu,
                label,
                slot=slot,
                tip=tip,
            )
        tmenu.addSeparator()
        self.act_mcp_status = add_action(
            tmenu,
            "MCP: off",
            slot=self._on_settings,
            tip="MCP is off by default. Open Settings -> MCP (AI control) to "
            "enable or disable the server and the GUI live bridge.",
        )

        amenu = bar.addMenu("&AI")
        if self._ai_addon_available:
            self.act_ai_show = self._ai_dock.toggleViewAction()
            self.act_ai_show.setText("AI Assistant")
            self.act_ai_show.setShortcut(QKeySequence("Ctrl+Shift+A"))
            self.act_ai_show.setToolTip(
                "Open the error assistant: deterministic diagnosis, safe fixes and "
                "optional OpenCode explanation"
            )
            amenu.addAction(self.act_ai_show)
            add_action(
                amenu,
                "Explain last run\u2026",
                slot=self._on_ai_explain_last_run,
                tip="Diagnose the last run, offer validated fixes and ask OpenCode to "
                "explain the evidence",
            )
            add_action(
                amenu,
                "Generate project\u2026",
                slot=self._on_ai_generate_project,
                tip="Choose a template, optionally let OpenCode fill its parameters, "
                "then review the preflight before creating a new project",
            )
            add_action(
                amenu,
                "Generate from prompt / datasheet\u2026",
                slot=self._on_ai_create_from_source,
                tip="Describe the simulation or attach a datasheet/image; OpenCode "
                "proposes a complete structured project, which is preflighted and "
                "shown for review before it replaces the current project",
            )
            add_action(
                amenu,
                "Edit project with AI\u2026",
                slot=self._on_ai_edit_project,
                tip="Ask OpenCode for a structured project patch, inspect the diff "
                "and preflight, then apply or reject it",
            )
            self.act_ai_undo = add_action(
                amenu,
                "Undo AI change",
                slot=self._on_ai_undo,
                tip="Restore the project snapshot from before the last applied AI fix",
            )
            self.act_ai_undo.setEnabled(False)
            amenu.addSeparator()
            add_action(
                amenu,
                "Local knowledge sources\u2026",
                slot=self._on_ai_sources,
                tip="Inspect the local OpenEMS/CSXCAD documentation excerpts and "
                "line ranges used for the last answer; read-only, no network",
            )
            add_action(
                amenu,
                "AI settings\u2026",
                slot=self._on_ai_settings,
                tip="OpenCode CLI vs offline mode, model, timeout and context limits",
            )
            add_action(
                amenu,
                "AI help\u2026",
                slot=self._on_ai_help,
                tip="How the assistant works, what is sent, and how to read fixes",
            )
        else:
            self.act_ai_show = None
            add_action(
                amenu,
                "Install AI add-on\u2026",
                slot=self._on_ai_install_addon,
                tip="Install the optional AI ZIP (OpenCode chat and project "
                "generation) next to the EXE; the base application stays AI-free",
            )
            add_action(
                amenu,
                "AI add-on help\u2026",
                slot=self._on_ai_addon_help,
                tip="What the optional AI add-on contains, how to install/remove "
                "it and how to verify its hash",
            )
            if self._ai_addon_error:
                status = amenu.addAction(f"AI add-on: {self._ai_addon_error}")
                status.setEnabled(False)

        hmenu = bar.addMenu("&Help")
        add_action(hmenu, "Help for Current Tab", btn=self.btn_help, shortcut="F1")
        if self._ai_addon_available:
            add_action(
                hmenu,
                "AI assistant (error analysis)\u2026",
                slot=lambda: show_tab_help(self, "AI Assistant"),
                tip="What the assistant sends, how diagnosis and fixes work, and "
                "the offline/OpenCode modes",
            )
            add_action(
                hmenu,
                "AI project generation and edits\u2026",
                slot=lambda: show_tab_help(self, "AI Project Generation"),
                tip="Templates, structured project patches, preflight and undo",
            )
            add_action(
                hmenu,
                "AI implementation details\u2026",
                slot=lambda: show_tab_help(self, "AI Implementation"),
                tip="Architecture, safety gates, data flow, tests and extension points",
            )
        add_action(
            hmenu,
            "AI add-on (optional)\u2026",
            slot=self._on_ai_addon_help,
            tip="Install or remove the optional AI add-on; explains what it "
            "contains and how to verify the download",
        )
        add_action(
            hmenu,
            "Project templates (user)\u2026",
            slot=lambda: show_tab_help(self, "Project Templates"),
            tip="Save the current project as a reusable template, browse "
            "previews/metadata and create a new project from one",
        )
        add_action(
            hmenu,
            "Antenna pattern angles (illustrated)…",
            slot=lambda: self.antenna_viewer._on_help(),
            tip="θ/φ, E-/H-plane cuts and how to read the polar dBi plot",
        )
        add_action(
            hmenu,
            "Antenna Simulation (FDTD hints)…",
            slot=lambda: show_tab_help(self, "Antenna Simulation"),
        )
        add_action(
            hmenu,
            "Mesh && domain rules of thumb\u2026",
            slot=lambda: show_tab_help(self, "Mesh & Domain Rules of Thumb"),
            tip="How to choose max/min cell, grading, PML distance, port box "
            "and run settings, with a check-list",
        )
        add_action(
            hmenu,
            "Variable sweep (geometry, mesh, runs)…",
            slot=lambda: show_tab_help(self, "Variable Sweep"),
            tip="Targets, values, mesh impact, run count, S-parameters vs NF2FF",
        )
        add_action(
            hmenu,
            "Sweep antenna patterns (overlay and film)…",
            slot=lambda: show_tab_help(self, "Sweep Antenna Patterns"),
            tip="2D cut overlays, gain/efficiency curves, 3D animation and "
            "phase-sweep caveats",
        )
        add_action(
            hmenu,
            "Cylindrical (polar) mesh…",
            slot=lambda: show_tab_help(self, "Cylindrical Mesh"),
        )
        add_action(
            hmenu,
            "Mesh repair (critical cells)…",
            slot=lambda: show_tab_help(self, "Mesh Repair"),
        )
        add_action(
            hmenu,
            "PEC interiors…",
            slot=lambda: show_tab_help(self, "PEC Interiors"),
        )
        add_action(
            hmenu,
            "Waveguide port gaps…",
            slot=lambda: show_tab_help(self, "Waveguide Port Gaps"),
        )
        add_action(
            hmenu,
            "Polarization / phase center…",
            slot=lambda: show_tab_help(self, "Polarization & Phase Center"),
        )
        add_action(
            hmenu,
            "Export / interchange (STEP, grid, VTK)\u2026",
            slot=lambda: show_tab_help(self, "Export & Interchange"),
            tip="All export paths and their formats: STEP for CAD/CST, grid JSON "
            "for another FDTD solver, VTK/.pvd for fields, Touchstone for "
            "S-parameters",
        )
        hmenu.addSeparator()
        add_action(
            hmenu,
            "Documentation && tutorials…",
            slot=self._open_docs_download,
            tip="Download the separate guides/tutorial videos into the EXE "
            "folder (SHA-256 checked) or open the online copies.",
        )
        add_action(hmenu, "Open ANLEITUNG_DE.md", slot=lambda: self._open_doc("docs/ANLEITUNG_DE.md"))
        add_action(hmenu, "Open FreeCAD Workflow (Geometry → Import)", slot=lambda: self._open_doc("docs/FREECAD_WORKFLOW_DE.md"))
        add_action(hmenu, "Open README.md", slot=lambda: self._open_doc("README.md"))
        hmenu.addSeparator()
        add_action(hmenu, "About\u2026", slot=self._about)

        # Optional ODB++ add-on: attaches its menus when plugins/odbpp is
        # installed; the base executable only carries this small generic hook.
        self._install_odbpp_addon_hooks(fimport_menu, import_menu, hmenu)

        # grey out menu entries whose button is disabled (e.g. during a run)
        def _sync_enabled() -> None:
            for action, btn in self.menu_btn_pairs:
                action.setEnabled(btn.isEnabled())

        for m in (fmenu, pmenu, gmenu, mmenu, smenu, vmenu, tmenu, hmenu):
            m.aboutToShow.connect(_sync_enabled)

        # The Critical-cells submenu mirrors the viewer; refresh it whenever a
        # menu opens (marks/accept state can change without a project signal).
        mmenu.aboutToShow.connect(self._sync_mesh_menu_actions)
        self.menu_critical.aboutToShow.connect(self._sync_critical_menu)
        self._sync_mesh_menu_actions()

    def _install_odbpp_addon_hooks(self, file_menu, import_menu, help_menu) -> None:
        """Load the optional ODB++ add-on and attach its menu actions."""
        self._odbpp_addon_available = False
        self._odbpp_addon_error = ""
        self._odbpp_addon_info = None
        status = find_odbpp_addon()
        self._odbpp_addon_info = status.info
        if status.info is not None:
            active, error = activate_odbpp_addon(status.info)
            if active:
                try:
                    from app.odbpp.plugin import install_menu_actions

                    install_menu_actions(self, file_menu, import_menu, help_menu)
                    self._odbpp_addon_available = True
                    return
                except Exception as exc:  # noqa: BLE001 - optional add-on
                    self._odbpp_addon_error = (
                        f"could not load ODB++ add-on: {exc}"
                    )
            else:
                self._odbpp_addon_error = error
        else:
            self._odbpp_addon_error = status.error
        action = help_menu.addAction("Install ODB++ add-on\u2026")
        action.triggered.connect(self._on_install_odbpp_addon)
        if self._odbpp_addon_error and (
            "not installed" not in self._odbpp_addon_error.lower()
        ):
            note = help_menu.addAction(
                f"ODB++ add-on: {self._odbpp_addon_error}"
            )
            note.setEnabled(False)

    def _on_install_odbpp_addon(self) -> None:
        """Install the optional ODB++ add-on ZIP next to the EXE."""
        path, _ = QFileDialog.getOpenFileName(
            self,
            "ODB++ Add-on installieren",
            str(self.settings.work_path()),
            "ODB++ Add-on (*.zip);;Alle Dateien (*)",
        )
        if not path:
            return
        ok, message = install_odbpp_addon_zip(path)
        if ok:
            QMessageBox.information(
                self,
                "ODB++ Add-on",
                f"ODB++-Add-on installiert:\n{message}\n\nBitte VisualopenEMS "
                "neu starten, damit Import- und Port-Menüs erscheinen.",
            )
        else:
            QMessageBox.warning(self, "ODB++ Add-on", message)

    def _sync_view_menu(self) -> None:
        """Check the View entry of the tab that is currently on top."""
        try:
            cur = self.tabs.currentIndex()
        except Exception:  # noqa: BLE001
            return
        for title, action in self.menu_view_actions.items():
            action.setChecked(self._tab_title_map.get(title, -1) == cur)

    def _show_mesh_viewer(self) -> None:
        idx = self._tab_title_map.get("Mesh Viewer", -1)
        if idx >= 0:
            self.tabs.setCurrentIndex(idx)
        self._ensure_mesh_viewer_content()

    def _on_mesh_edited(self) -> None:
        """Mesh Editor edit — applied to the existing mesh (no rebuild)."""
        mesh = getattr(self.project, "mesh", None)
        if mesh is None:
            return
        add = getattr(mesh, "manual_mesh_lines", None) or {}
        rem = getattr(mesh, "manual_mesh_lines_removed", None) or {}
        na = sum(len(v or []) for v in add.values())
        nr = sum(len(v or []) for v in rem.values())
        repairs = len(getattr(mesh, "mesh_repairs", None) or [])
        accepted = len(getattr(mesh, "accepted_cells", None) or [])
        extra = ""
        if repairs:
            extra += f", {repairs} repair rule(s)"
        if accepted:
            extra += f", {accepted} accepted region(s)"
        self._log(
            f"Mesh editor: {na} added, {nr} removed{extra} (applied to the "
            "current mesh; click Build Mesh to save csx.xml)"
        )
        self._sync_mesh_menu_actions()

    # ------------------------------------------------------------------ #
    # Mesh menu: repair options (V1-V3)
    # ------------------------------------------------------------------ #
    def _on_toggle_enforce_min_cellsize(self, checked: bool) -> None:
        """Mesh menu: treat Min cell size as a hard lower bound (V2)."""
        from app.meshing.coord_diag import requested_min_cellsize

        mesh = getattr(self.project, "mesh", None)
        if mesh is None:
            return
        mesh.enforce_min_cellsize = bool(checked)
        dlg = self._mesh_params_dlg
        if dlg is not None:
            box = getattr(dlg.panel, "chk_enforce_min", None)
            if box is not None:
                box.blockSignals(True)
                box.setChecked(bool(checked))
                box.blockSignals(False)
        unit = str(getattr(mesh, "drawing_unit", "mm") or "mm")
        if checked:
            floor = requested_min_cellsize(mesh)
            if floor:
                self._log(
                    f"Min cell enforcement: ON - {float(floor):.6g} {unit} is now "
                    "a hard floor (repair pass after easyMesh; build the mesh "
                    "to apply)"
                )
            else:
                self._log(
                    "Min cell enforcement: ON but no Min cell size is set - "
                    "set it in Mesh Parameters first"
                )
        else:
            self._log("Min cell enforcement: OFF - easyMesh decides the cells")
        self._refresh_run_script_if_generated()

    def _on_toggle_critical_overlay(self, checked: bool) -> None:
        """Mesh menu: draw/hide the critical-cell marks (like right-click)."""
        self.mesh_viewer.set_critical_enabled(bool(checked))
        if checked and not self.mesh_viewer.critical_count():
            self._log("Critical cells: no marks yet - build the mesh first")

    def _on_critical_overlay_changed(self, on: bool) -> None:
        """Keep the checkable menu entry in sync with the viewer."""
        act = getattr(self, "act_critical_overlay", None)
        if act is None:
            return
        act.blockSignals(True)
        act.setChecked(bool(on))
        act.blockSignals(False)

    def _on_critical_threshold_changed(self, value: float) -> None:
        """Persist the critical-cell time-penalty threshold."""
        self.settings.mesh_critical_min_penalty = float(value)
        try:
            self.settings.save()
        except Exception as e:  # noqa: BLE001
            print("save mesh_critical_min_penalty failed:", e)

    def _tree_row_for_source(self, tag: str) -> int:
        """Tree row for a fine-cell source tag (``box:name``, ``port:name``…)."""
        tag = str(tag or "").strip()
        if not tag:
            return -1
        if tag.lower() == "nf2ff":
            kind, index = "nf2ff", 0
        else:
            kind, sep, name = tag.partition(":")
            name = name.strip()
            if not sep or not name:
                return -1
            if kind == "port":
                index = next(
                    (
                        i
                        for i, port in enumerate(
                            getattr(self.project, "ports", []) or []
                        )
                        if str(getattr(port, "name", "")) == name
                    ),
                    -1,
                )
            elif kind == "dump":
                index = next(
                    (
                        i
                        for i, dump in enumerate(
                            getattr(self.project, "dumps", []) or []
                        )
                        if str(getattr(dump, "name", "")) == name
                    ),
                    -1,
                )
            else:
                # All primitive kinds (box, lumped, polygon, stl, cylinder…)
                # share the "prim" tree kind.
                kind = "prim"
                index = next(
                    (
                        i
                        for i, prim in enumerate(self.primitives)
                        if str(prim.get("name", "")) == name
                    ),
                    -1,
                )
        if index < 0:
            return -1
        for row in range(self.tree.count()):
            item = self.tree.item(row)
            item_kind = item.data(Qt.UserRole)
            item_index = item.data(Qt.UserRole + 1)
            if str(item_kind) == kind and int(item_index) == index:
                return row
        return -1

    def _on_critical_source_requested(self, cell, tag: str) -> None:
        """Critical-cell menu: go to the authored source of a fine cell."""
        tag = str(tag or "").strip()
        if not tag:
            return
        self._show_mesh_viewer()

        if tag.lower() == "easymesh":
            self._on_open_mesh_params_dialog()
            self._log(
                "Critical cell: no authored source - easyMesh refinement "
                "(circle/arc detection, graded interface or PML); "
                "opened Mesh Parameters"
            )
            return

        if tag.lower() == "manual":
            self.mesh_viewer.chk_editor.setChecked(True)
            axis = "xyz"[int(getattr(cell, "axis", 0) or 0)] if cell is not None else "x"
            coords: list[float] = []
            if cell is not None:
                try:
                    coords = [
                        float(cell.lo[int(cell.axis)]),
                        float(cell.hi[int(cell.axis)]),
                    ]
                except (TypeError, ValueError, IndexError):
                    coords = []
            selected = self.mesh_viewer.select_manual_line(axis, coords)
            self._log(
                "Critical cell source: manual mesh line"
                if selected
                else "Critical cell source: manual mesh line (not in the "
                "current editor grid)"
            )
            return

        row = self._tree_row_for_source(tag)
        if row < 0:
            QMessageBox.information(
                self,
                "Mesh source",
                f"Source '{tag}' is not in the current Project / Geometry tree.\n\n"
                "It may belong to an older mesh or to a primitive that was "
                "removed after the mesh was built.",
            )
            return
        self.tree.setCurrentRow(row)
        # Force the highlight/focus even when the row was already current
        # (setCurrentRow emits no selection change in that case).
        self._on_tree_selection_changed()
        self._log(f"Critical cell source selected: {tag}")

    def _sync_critical_menu(self) -> None:
        """Open count + per-action enablement for the Critical-cells submenu."""
        sub = getattr(self, "menu_critical", None)
        if sub is None:
            return
        try:
            n_open = self.mesh_viewer.critical_open_count()
        except Exception:  # noqa: BLE001
            n_open = 0
        sub.setTitle(
            f"Critical cells ({n_open} open)" if n_open else "Critical cells"
        )
        cell = self._worst_open_critical()
        try:
            state = self.mesh_viewer.critical_action_state(cell)
        except Exception:  # noqa: BLE001
            state = {}
        act_all = getattr(self, "act_critical_repair_all", None)
        if act_all is not None:
            try:
                act_all.setEnabled(bool(self.mesh_viewer.open_repairable_cells()))
            except Exception:  # noqa: BLE001
                act_all.setEnabled(False)
        for name, key in (
            ("act_critical_repair", "repair"),
            ("act_critical_remove", "remove"),
            ("act_critical_snap", "snap"),
            ("act_critical_accept", "accept"),
            ("act_critical_explain", "explain"),
        ):
            act = getattr(self, name, None)
            if act is not None:
                act.setEnabled(bool(state.get(key)))

    def _sync_mesh_menu_actions(self) -> None:
        """Mirror MeshSpec + viewer state into the Mesh-menu check states."""
        act = getattr(self, "act_enforce_min", None)
        if act is not None:
            act.blockSignals(True)
            act.setChecked(
                bool(getattr(self.project.mesh, "enforce_min_cellsize", False))
            )
            act.blockSignals(False)
        self._sync_critical_menu()

    def _on_coarsen_pec_interiors(self) -> None:
        """Mesh menu: preview/apply coarsening of solid PEC box interiors."""
        viewer = getattr(self, "mesh_viewer", None)
        if viewer is None or getattr(viewer, "_csx", None) is None:
            self._log("PEC interiors: build the mesh first")
            return
        self._show_mesh_viewer()
        viewer.coarsen_pec_interiors()

    def _on_clear_pec_interior_rules(self) -> None:
        """Mesh menu: drop stored PEC interior rules (rebuild to refine)."""
        viewer = getattr(self, "mesh_viewer", None)
        if viewer is None:
            return
        removed = viewer.clear_pec_interior_rules()
        if removed:
            self._log(
                f"PEC interiors: {removed} rule(s) cleared - click Build Mesh "
                "to regenerate the grid"
            )
        else:
            self._log("PEC interiors: no stored PEC interior rules")

    def _on_repair_critical_cells(self) -> None:
        """Mesh menu: preview/repair the worst open critical cell (V1/V3)."""
        self._show_mesh_viewer()
        if not self.mesh_viewer.critical_count():
            self._log("Critical cells: no marks yet - build the mesh first")
            return
        label = self.mesh_viewer.repair_worst_open_cell()
        if label is None:
            self._log(
                "Critical cells: nothing repairable - every open region is "
                "bounded by authored coordinates (accept it instead)"
            )
        else:
            self._log(f"Critical cells: repair preview for {label}")

    def _on_repair_all_critical_cells(self) -> None:
        """Mesh menu: one grouped repair of every open critical region."""
        self._show_mesh_viewer()
        if not self.mesh_viewer.critical_count():
            self._log("Critical cells: no marks yet - build the mesh first")
            return
        done = self.mesh_viewer.repair_all_open_cells()
        if done is None:
            self._log(
                "Critical cells: nothing repairable - every open region is "
                "bounded by authored coordinates (accept it instead)"
            )
        elif done:
            self._log(f"Critical cells: grouped repair applied to {done} region(s)")
        else:
            self._log("Critical cells: grouped repair cancelled - grid unchanged")

    def _worst_open_critical(self):
        """The worst open finding (the Mesh menu has no cursor to aim with)."""
        try:
            return self.mesh_viewer.worst_open_cell()
        except Exception:  # noqa: BLE001
            return None

    def _on_remove_worst_critical(self) -> None:
        cell = self._worst_open_critical()
        if cell is None:
            self._log("Critical cells: no open region to remove")
            return
        self._show_mesh_viewer()
        self.mesh_viewer._critical_remove(cell)

    def _on_snap_worst_critical(self) -> None:
        cell = self._worst_open_critical()
        if cell is None:
            self._log("Critical cells: no open region to snap")
            return
        self._show_mesh_viewer()
        self.mesh_viewer._critical_snap(cell)

    def _on_accept_worst_critical(self) -> None:
        cell = self._worst_open_critical()
        if cell is None:
            self._log("Critical cells: no open region to accept")
            return
        self.mesh_viewer._critical_accept(cell)
        self._log(f"Critical cells: accepted {cell.label}")

    def _on_explain_worst_critical(self) -> None:
        cell = self._worst_open_critical()
        if cell is None:
            self._log("Critical cells: no open region to explain")
            return
        self._show_mesh_viewer()
        self.mesh_viewer._critical_explain(cell)

    def _on_rebuild_scratch(self) -> None:
        """Discard all manual lines and rebuild the mesh from scratch."""
        mesh = getattr(self.project, "mesh", None)
        if mesh is None:
            return
        from PySide6.QtWidgets import QMessageBox

        add = getattr(mesh, "manual_mesh_lines", None) or {}
        rem = getattr(mesh, "manual_mesh_lines_removed", None) or {}
        na = sum(len(v or []) for v in add.values())
        nr = sum(len(v or []) for v in rem.values())
        if na or nr:
            resp = QMessageBox.warning(
                self,
                "Rebuild from scratch",
                f"This discards ALL manual mesh lines ({na} added, {nr} removed) "
                "and rebuilds the mesh with easyMesh.\n\nContinue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if resp != QMessageBox.StandardButton.Yes:
                return
        mesh.manual_mesh_lines = None
        mesh.manual_mesh_lines_removed = None
        self.mesh_viewer.set_auto_grid(None)
        self._log("Mesh editor: manual lines cleared — rebuilding from scratch…")
        self._on_build_mesh()

    def _on_delete_mesh(self) -> None:
        """Delete the current mesh (viewer + stored csx.xml), with confirmation."""
        from PySide6.QtWidgets import QMessageBox

        resp = QMessageBox.warning(
            self,
            "Delete mesh",
            "Delete the current mesh?\n\n"
            "• the Mesh Viewer is cleared\n"
            "• the stored csx.xml in the project folder is removed\n\n"
            "The project, geometry and manual mesh lines are NOT touched.\n"
            "Use Build Mesh to create a new mesh.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if resp != QMessageBox.StandardButton.Yes:
            return
        try:
            self.mesh_viewer.clear_mesh()
        except Exception as e:  # noqa: BLE001
            self._log(f"Delete mesh: clearing the viewer failed: {e}")
        work = self._project_work_dir()
        # the preview PNG is written to the scratch dir; older builds left it in the
        # project folder, so clear both
        for p in (work / "csx.xml", work / "mesh_preview.png",
                  self.settings.scratch_path() / "mesh_preview.png"):
            try:
                if p.exists():
                    p.unlink()
                    self._log(f"Deleted {p}")
            except Exception as e:  # noqa: BLE001
                self._log(f"Could not delete {p}: {e}")
        self._mesh_sig = None
        self._last_csx = None
        self._last_fdtd = None
        self._mesh_deleted = True
        self._set_mesh_cell_count(None)
        self._log("Mesh deleted. Click 'Build Mesh' to recreate it.")

    def _set_mesh_cell_count(self, timing) -> None:
        """Show the cell count of the last mesh build in the status bar."""
        from app.meshing.timing import cell_count_text, cell_count_tooltip

        label = getattr(self, "lbl_mesh_cells", None)
        if label is None:
            return
        text = cell_count_text(timing)
        label.setText(text)
        label.setToolTip(cell_count_tooltip(timing))
        label.setVisible(bool(text))

    def _on_prepare_scene(self) -> None:
        """Show geometry + domain box + NF2FF box WITHOUT building a mesh.

        Lets the user add every mesh line by hand (Mesh Editor) starting from the
        domain corners; nothing is written to disk.
        """
        self._sync_project_from_form()
        try:
            self._ensure_patch_primitives()
        except Exception as e:  # noqa: BLE001
            self._log(f"Prepare scene failed: {e}")
            return
        from app.meshing.build_task import build_scene_csx

        try:
            result = build_scene_csx(
                self.project,
                list(self.primitives),
                self._project_work_dir(),
                log=self._log,
            )
        except Exception as e:  # noqa: BLE001
            self._log(f"Prepare scene failed: {e}")
            return
        self._last_csx = result.csx
        self._last_fdtd = result.fdtd
        self._set_mesh_cell_count(None)  # scene only: no mesh yet
        try:
            self.mesh_viewer.set_project_context(
                project=self.project,
                primitives=self.primitives,
                ports=self.project.ports,
                nf2ff=self.project.nf2ff,
            )
            self.mesh_viewer.set_auto_grid(result.auto_mesh_lines)
            self.mesh_viewer.set_csx(result.csx)
            self._mesh_sig = self._mesh_signature()
            self._grid_sig = self._grid_params_signature()
            self._mesh_deleted = False
            self._sync_scene_info()
            self._set_mesh_report("\n".join(result.lines))
            idx = getattr(self, "mesh_viewer_tab_index", None)
            if idx is not None and idx >= 0:
                self.tabs.setCurrentIndex(idx)
        except Exception as e:  # noqa: BLE001 — viewer must not block
            self._log(f"Prepare scene: viewer update failed: {e}")
        self._log(
            "Scene prepared: geometry + domain + NF2FF box (NO mesh). "
            "Add lines in the Mesh Editor, then Build Mesh."
        )

    def _open_work_folder(self) -> None:
        try:
            path = self.settings.work_path()
            path.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
            self._log(f"Opened work folder {path}")
        except Exception as e:  # noqa: BLE001
            self._log(f"Open work folder failed: {e}")

    def _open_docs_download(self) -> None:
        """Open the in-app docs/tutorial downloader."""
        from app.ui.docs_download_dialog import DocsDownloadDialog

        DocsDownloadDialog(self).exec()

    def _open_doc(self, rel: str) -> None:
        """Open a downloaded docs file, else its online GitHub copy.

        Documentation and tutorials are no longer bundled into the EXE.  A
        docs ZIP extracted next to the EXE is used first; without it the Help
        menu opens the versioned online copy.
        """
        from app.paths import RELEASES_URL, doc_path

        path = doc_path(rel)
        if path is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
            return

        from app import __version__

        url = (
            "https://github.com/istra711/VisualOpenEMS/blob/"
            f"v{__version__}/{Path(rel).as_posix()}"
        )
        self._log(f"Document not downloaded; opening online copy: {url}")
        if not QDesktopServices.openUrl(QUrl(url)):
            QMessageBox.information(
                self,
                "Documentation",
                "Could not open the browser.\n\n"
                f"Download the documentation and tutorials here:\n{RELEASES_URL}",
            )

    def _about(self) -> None:
        from app import APP_NAME, __version__

        QMessageBox.about(
            self,
            f"About {APP_NAME}",
            f"<b>{APP_NAME}</b><br>Version {__version__}<br><br>"
            "FreeCAD &rarr; openEMS workflow: geometry import, openEMS-conform "
            "meshing, S-parameters, NF2FF.<br>"
            "Docs: Help &rarr; Documentation &amp; tutorials (download)…",
        )

    def _current_tab_title(self) -> str:
        try:
            idx = self.sparam_tabs.currentIndex()
            if idx < 0:
                return "Tab"
            return self.sparam_tabs.tabText(idx) or "Tab"
        except Exception:  # noqa: BLE001
            return "Tab"

    def _on_tab_changed_for_help(self, _index: int) -> None:
        # Leaving the Mesh Viewer ends its temporary maximize mode.
        if (
            _index != getattr(self, "mesh_viewer_tab_index", -1)
            and getattr(self, "_mesh_viewer_maximized", False)
        ):
            self.toggle_mesh_viewer_maximized()
        title = self._current_tab_title()
        # opening the Mesh Viewer shows the last mesh (recorded or generated)
        if _index == getattr(self, "mesh_viewer_tab_index", -1):
            self._ensure_mesh_viewer_content(
                prefer_recorded=getattr(self, "_mesh_prefer_recorded", True)
            )
            first_visit = not getattr(self, "_mesh_viewer_auto_max_done", False)
            try:
                # The first visit always fits; later visits only correct a
                # view that is far larger than the mesh domain.
                if first_visit:
                    self.mesh_viewer.home_view()
                else:
                    self.mesh_viewer.fit_if_stale()
            except Exception as e:  # noqa: BLE001 - viewer must not block tabs
                print("mesh viewer auto-fit failed:", e)
            # First visit in this session: hide the log and give the plot the
            # full window height automatically.  Restore (or leaving the tab)
            # returns to the normal layout; later visits stay as chosen.
            if first_visit and not getattr(self, "_mesh_viewer_maximized", False):
                self._mesh_viewer_auto_max_done = True
                if self.btn_log_toggle.isChecked():
                    self.toggle_mesh_viewer_maximized()
            # Let Qt finish the splitter/tab layout, then force the figures to
            # the final canvas size (avoids stale axes margins after maximize).
            QTimer.singleShot(0, self._fit_log_splitter)
            QTimer.singleShot(0, self.mesh_viewer.sync_canvas)
        # opening the Antenna tab shows the current project's pattern; an
        # already loaded pattern keeps its dBi window, view, radius mode and
        # marker visibility untouched across tab switches
        if _index == getattr(self, "antenna_tab_index", -1):
            if getattr(self.antenna_viewer, "data", None) is None:
                self._refresh_antenna_viewer()
        # opening the 3D Design tab refreshes the scene but keeps the camera
        # and every view/mesh setting (fit=True is only for the explicit menu
        # action; doing it here reset the view on every tab switch).
        if _index == getattr(self, "design_tab_index", -1):
            self._ensure_design_mesh()
            self._refresh_design_viewer(fit=False)
        # opening the Field Viewer tab points it at the current project's work
        # dir; only re-push the geometry when it actually changed, otherwise
        # set_geometry() refits the camera and loses zoom/pan on every switch.
        if _index == getattr(self, "vtk_tab_index", -1):
            self._sync_field_viewer_geometry()
        try:
            self.btn_help.setText(f"Help: {title}")
            self.btn_help.setToolTip(f"Open help for the {title} tab")
        except Exception:  # noqa: BLE001
            pass

    def _show_current_tab_help(self) -> None:
        from app.ui.tab_help import show_tab_help

        show_tab_help(self, self._current_tab_title())

    def _stamp_run_log_msg(self, msg: str) -> str:
        """Prefix run output with the openEMS elapsed-time timestamp.

        openEMS prefixes its progress lines itself, but warnings, post-processing
        summaries and port reports arrive without ``[@ …]``.  During an active
        run every ordinary line gets the same elapsed-time stamp.
        """
        t0 = getattr(self, "_run_t0", None)
        if t0 is None or not isinstance(msg, str):
            return msg
        prefix = format_engine_elapsed(time.monotonic() - t0)
        out: list[str] = []
        for line in msg.splitlines() or [""]:
            stripped = line.lstrip()
            if (
                not line
                or stripped.startswith("[@")
                or stripped.startswith("###")
                or stripped.startswith("---")
            ):
                out.append(line)
            else:
                out.append(f"{prefix} {line}")
        return "\n".join(out)

    @QtCore.Slot(str)
    def _log(self, msg: str) -> None:
        """Safe log entry — always hop to GUI thread via queue."""
        try:
            if not isinstance(msg, str):
                msg = str(msg)
            # Stamp at enqueue time: the run may finish before the GUI drains
            # the queue, and post-processing lines must keep the run elapsed.
            msg = self._stamp_run_log_msg(msg)
            # Always queue: worker threads may call this; QTimer drains on GUI thread.
            self._log_queue.put(msg)
        except Exception as e:  # noqa: BLE001 — never let log UI kill the app
            print("log enqueue error:", e)

    def _drain_log_queue(self) -> None:
        try:
            while True:
                msg = self._log_queue.get_nowait()
                self._append_log_on_gui(msg)
        except Empty:
            pass

    # ----- run-log session: START banner / step lines / END banner ---------
    def _begin_run_log(self, title: str = "simulation") -> None:
        """Open a run session in the log and start the elapsed-time base."""
        self._run_t0 = time.monotonic()
        self._abort_requested = False
        self._log(format_run_start())
        self._log(f"Run: {title}")

    def _run_step(self, name: str) -> None:
        """Log the step being worked on (marked line, blank line before).

        The delta is measured from the START of the run session.
        """
        t0 = self._run_t0
        elapsed = None if t0 is None else time.monotonic() - t0
        self._log("")  # Leerzeile vor jeder Step-Markierung
        self._log(format_run_step(name, elapsed))

    def _end_run_log(self, note: str | None = None) -> None:
        """Close the run session: END banner with end time and total duration."""
        t0 = self._run_t0
        if t0 is None:
            return  # no active session (e.g. late/duplicate poll)
        elapsed = time.monotonic() - t0
        self._run_t0 = None
        self._early_sparams_run = None
        self._stop_postproc_status()
        if note:
            self._log(note)
        self._log(format_run_end(elapsed))

    def _reset_status_bar(self) -> None:
        """Clear stale run text/progress after a project or geometry change."""
        # Pending log lines can still carry engine progress and would overwrite
        # the reset a few hundred milliseconds later.  Keep them in the log,
        # but suppress their auto-result hooks during the transition.
        auto_results = self._allow_auto_results
        auto_nf2ff = self._allow_auto_nf2ff
        self._allow_auto_results = False
        self._allow_auto_nf2ff = False
        try:
            self._drain_log_queue()
        finally:
            self._allow_auto_results = auto_results
            self._allow_auto_nf2ff = auto_nf2ff
        self._reset_engine_progress()
        self._set_mesh_cell_count(None)  # the old mesh's cells no longer apply
        self.status.clearMessage()
        self.status.showMessage("Ready")

    def _reset_engine_progress(self) -> None:
        """Clear the FDTD engine progress bars and their status labels."""
        import math

        self._engine_progress.reset()
        ec = 0.0
        try:
            ec = float(getattr(self.project.sim, "end_criteria", 0.0) or 0.0)
        except Exception:  # noqa: BLE001
            ec = 0.0
        # end criterion as a positive dB drop to reach (energy ratio -> 10*log10)
        self._engine_progress.target_db = (-10.0 * math.log10(ec)) if ec > 0 else None
        self._style_engine_progress(False)
        for bar in (self.progress, self.progress_energy):
            bar.setValue(0)
            bar.setFormat("")
            bar.setVisible(False)
        self.progress_energy.reset_peak()
        self.lbl_engine.setText("")
        self.lbl_engine.setVisible(False)
        self.lbl_runtime.setText("")
        self.lbl_runtime.setVisible(False)
        self.lbl_eta.setText("")
        self.lbl_eta.setVisible(False)
        self._stop_postproc_status()

    def _style_engine_progress(self, failed: bool) -> None:
        """Red fill = the run stopped without reaching the energy criterion."""
        style = (
            "QProgressBar { color: #7f0000; } "
            "QProgressBar::chunk { background-color: #c62828; }"
            if failed
            else ""
        )
        for bar in (self.progress, self.progress_energy):
            if bar.styleSheet() != style:
                bar.setStyleSheet(style)

    def _show_engine_progress(self) -> None:
        p = self._engine_progress
        percent = p.percent
        stopped = bool(
            not p.end_criteria_hit
            and (
                p.stopped_before_criteria
                or (p.max_timesteps and p.timestep >= p.max_timesteps)
            )
        )
        self._style_engine_progress(stopped)
        self.progress.setValue(percent)
        self.progress.setFormat(
            f"TS {percent}% (max)" if stopped else f"TS {percent}%"
        )
        self.progress.setVisible(True)
        self.progress_energy.setValue(p.energy_percent)
        self.progress_energy.setFormat(f"E {p.energy_percent}%")
        self.progress_energy.setVisible(True)
        text = p.text()
        if stopped and "max TS reached" not in text:
            text = f"{text}   max TS reached" if text else "max TS reached"
        self.lbl_engine.setText(text)
        self.lbl_engine.setVisible(True)
        runtime = p.elapsed_text()
        self.lbl_runtime.setText(runtime)
        self.lbl_runtime.setVisible(bool(runtime))
        eta = p.eta_text()
        self.lbl_eta.setText(eta)
        self.lbl_eta.setVisible(bool(eta))

    def _feed_engine_progress(self, msg: str) -> None:
        """Feed openEMS stdout lines into the engine progress bar.

        Cheap pre-filter so multi-line reports (mesh, S-params) don't run the
        regexes line by line.
        """
        low = msg.lower()
        # Do not parse the app's own findings block ("[WARNING]
        # energy_vs_criteria: ... reached ... not met") as engine progress.
        if low.lstrip().startswith(("[warning]", "[info]", "[error]", "[debug]")):
            return
        if "timestep" not in low and "criteria" not in low and "energy" not in low:
            return
        for raw in msg.splitlines():
            line = raw.strip()
            if not line:
                continue
            if self._engine_progress.feed(line):
                self._show_engine_progress()

    # ----- post-processing indicator --------------------------------------
    #: (marker in the run script's output, status-bar text) in script order.
    _POSTPROC_STAGES: tuple[tuple[str, str], ...] = (
        ("post-processing started", "Post-processing results…"),
        ("[1/3] s-parameters", "Post-processing 1/3: S-parameters (.s1p)…"),
        ("[2/3] field slices", "Post-processing 2/3: field slices…"),
        ("[3/3] nf2ff: transforming", "Post-processing 3/3: NF2FF 3D pattern…"),
    )

    def _feed_postproc_status(self, msg: str) -> None:
        """Track the run script's post-processing steps in the status bar.

        Between "FDTD.Run complete" and the process exit the window has
        nothing new to show (results load at exit), which looked like a hang.
        """
        low = msg.lower()
        if "[exit code" in low:
            self._stop_postproc_status()
            return
        for marker, text in self._POSTPROC_STAGES:
            if marker not in low:
                continue
            first = self._postproc_stage is None
            self._postproc_stage = text
            if first:
                self._postproc_t0 = time.monotonic()
                self._postproc_timer.start()
                # The solver ETA no longer means anything.
                self.lbl_eta.setVisible(False)
                self._log(
                    "Solver finished - now post-processing its output: "
                    "S-parameters (.s1p), field slices and, if enabled, the "
                    "NF2FF 3D antenna pattern. S-parameters are shown as "
                    "soon as the .s1p is written; the Antenna Pattern tab "
                    "is updated when NF2FF is done."
                )
            if marker.startswith("[3/3]"):
                self._log(
                    "NF2FF far-field transform running - this is the slowest "
                    "step and can take several minutes. The 3D pattern "
                    "appears in the Antenna Pattern tab when it finishes."
                )
            self._show_postproc_status()
            break

    def _load_early_sparams(self, msg: str) -> None:
        """Show the run's .s1p the moment the script writes it.

        Only for a single Run (``_early_sparams_run`` is set in ``_on_run``):
        Run All Ports / sweeps write partial per-step files that are merged
        later.  The exit handler still reloads and validates the result.
        """
        ctx = getattr(self, "_early_sparams_run", None)
        if ctx is None:
            return
        work, run_started = ctx
        low = msg.lower()
        raw = msg[low.index("wrote touchstone:") + len("wrote touchstone:"):]
        path = Path(raw.strip().splitlines()[0].strip().strip("'\""))
        try:
            fresh = path.stat().st_mtime >= run_started - 2.0
            inside = path.resolve().is_relative_to(work.resolve())
        except (OSError, ValueError):
            return
        if not (fresh and inside):
            return
        self._early_sparams_run = None  # the script logs the line twice
        self.sparam_viewer.set_work_dir(work)
        if not self.sparam_viewer.load_path(path, show_error=False):
            self._log(
                f"Could not show S-params yet: {self.sparam_viewer.last_load_error}"
            )
            return
        if self.sparam_tab_index >= 0:
            self.sparam_tabs.setCurrentIndex(self.sparam_tab_index)
        self._log(
            f"S-parameters shown in the S-Params tab ({path.name}); "
            "post-processing continues - the 3D antenna pattern follows "
            "when NF2FF is done."
        )

    def _show_postproc_status(self) -> None:
        if self._postproc_stage is None:
            return
        text = self._postproc_stage
        if self._postproc_t0 is not None:
            secs = int(time.monotonic() - self._postproc_t0)
            text = f"{text}  ({secs // 60}m {secs % 60:02d}s)" if secs >= 60 else f"{text}  ({secs}s)"
        self.lbl_postproc.setText(text)
        self.lbl_postproc.setVisible(True)

    def _stop_postproc_status(self) -> None:
        self._postproc_stage = None
        self._postproc_t0 = None
        self._postproc_timer.stop()
        self.lbl_postproc.setText("")
        self.lbl_postproc.setVisible(False)

    def _append_log_on_gui(self, msg: str) -> None:
        try:
            raw_msg = msg
            # Classify before the timestamp/run stamps are added: the prefixes
            # would hide the engine patterns (e.g. indented setup dumps).
            category = classify_message(raw_msg)
            if getattr(self, "_log_timestamps", False):
                stamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
                lines = msg.splitlines() or [""]
                # Run lines already carry openEMS's elapsed [@ ...] stamp;
                # do not add a second timestamp in front of it.
                msg = "\n".join(
                    f"[{stamp}] {line}"
                    if line and not line.lstrip().startswith("[@")
                    else line
                    for line in lines
                )
            self._store_log_message(msg, category)
            if self._log_category_visible(category):
                self.log_view.appendPlainText(msg)
                if getattr(self, "_log_autoscroll", True):
                    sb = self.log_view.verticalScrollBar()
                    sb.setValue(sb.maximum())
            self._update_log_count()
            self.status.showMessage(
                raw_msg.splitlines()[-1] if raw_msg else ""
            )
            self._feed_engine_progress(raw_msg)
            self._feed_postproc_status(raw_msg)
            low = raw_msg.lower()
            if "wrote touchstone:" in low:
                self._load_early_sparams(raw_msg)
            # Refresh only AFTER export messages (not "simulation finished" — too early).
            if (
                "wrote touchstone" in low
                or "s-param outputs" in low
                or "wrote json" in low
                or "[exit code" in low
            ) and getattr(self, "_allow_auto_results", False):
                try:
                    # During a run this is the staging folder; never write the
                    # staging paths into the project JSON here.
                    self.sparam_viewer.set_work_dir(self._result_data_root())
                    self._auto_load_sparams_if_empty()
                except Exception as e:  # noqa: BLE001
                    print("sparam viewer refresh failed:", e)
            # NF2FF summary → refresh the antenna pattern viewer
            if "nf2ff summary" in low or "wrote json:" in low and "nf2ff" in low:
                try:
                    self.antenna_viewer.set_work_dir(self.settings.work_path())
                except Exception as e:  # noqa: BLE001
                    print("antenna viewer refresh failed:", e)
        except Exception as e:  # noqa: BLE001
            print("log append error:", e)

    # ----- log category filters -------------------------------------------
    def _store_log_message(self, msg: str, category: str) -> None:
        """Keep every message for re-rendering when a filter is toggled."""
        entries = getattr(self, "_log_entries", None)
        if entries is None:
            entries = self._log_entries = deque()
            self._log_total_lines = 0
        entries.append((msg, category))
        self._log_total_lines += len(msg.splitlines()) or 1
        # Keep the buffer bounded like the text view (200k blocks).  Drop the
        # oldest message; the view may already have trimmed its blocks.
        while self._log_total_lines > LOG_BUFFER_MAX_LINES and len(entries) > 1:
            old_msg, _old_category = entries.popleft()
            self._log_total_lines -= len(old_msg.splitlines()) or 1

    def _log_category_visible(self, category: str) -> bool:
        return bool(getattr(self, "_log_filters", {}).get(category, True))

    def _update_log_count(self) -> None:
        if not hasattr(self, "lbl_log_count"):
            return
        document = self.log_view.document()
        visible = 0 if document.isEmpty() else self.log_view.blockCount()
        total = int(getattr(self, "_log_total_lines", 0))
        if total == 0:
            text = "0 lines"
        elif all(self._log_filters.values()):
            text = f"{total} lines"
        else:
            text = f"{visible} / {total} lines"
        self.lbl_log_count.setText(text)

    def _render_log_view(self) -> None:
        """Rebuild the visible text from the buffer after a filter change."""
        entries = list(getattr(self, "_log_entries", ()))
        all_visible = all(self._log_filters.values())
        if all_visible:
            text = "\n".join(msg for msg, _category in entries)
        else:
            # Blank separator lines only make sense in the complete view.
            text = "\n".join(
                msg
                for msg, category in entries
                if self._log_filters.get(category, True) and msg.strip()
            )
        scroll = self.log_view.verticalScrollBar()
        position = scroll.value()
        self.log_view.setPlainText(text)
        if getattr(self, "_log_autoscroll", True):
            scroll.setValue(scroll.maximum())
        else:
            scroll.setValue(min(position, scroll.maximum()))
        self._update_log_count()

    def _persist_log_filters(self) -> None:
        self.settings.log_filters = dict(self._log_filters)
        try:
            self.settings.save()
        except Exception as e:  # noqa: BLE001
            print("save log_filters failed:", e)

    def _toggle_log_category(self, key: str, checked: bool) -> None:
        if key not in self._log_filters:
            return
        self._log_filters[key] = bool(checked)
        self._persist_log_filters()
        self._render_log_view()

    def _set_log_category(self, key: str, checked: bool) -> None:
        """Set a filter from the context menu and keep its button in sync."""
        button = self.log_filter_buttons.get(key)
        if button is not None and button.isChecked() != bool(checked):
            button.setChecked(bool(checked))  # emits toggled -> handler
            return
        if self._log_filters.get(key) != bool(checked):
            self._toggle_log_category(key, bool(checked))

    def _show_all_log_categories(self) -> None:
        for button in self.log_filter_buttons.values():
            if not button.isChecked():
                button.blockSignals(True)
                button.setChecked(True)
                button.blockSignals(False)
        for key, _label, _tip in LOG_CATEGORIES:
            self._log_filters[key] = True
        self._persist_log_filters()
        self._render_log_view()

    def _show_mesh_report_tab(self) -> None:
        """Show the log panel's Mesh Report tab (menu entry)."""
        self._ensure_log_visible("mesh report")
        self.log_tabs.setCurrentWidget(self.log_mesh_report)

    def _set_mesh_report(self, text: str) -> None:
        """Single source for the mesh check report (log Mesh Report tab)."""
        self.mesh_report.setPlainText(text)
        self.log_mesh_report.setPlainText(text)

    def _on_show_mesh_timing(self) -> None:
        """Mesh menu: timing / feasibility report of the last mesh build.

        Smallest cell -> Courant timestep, cells per wavelength, the frequency
        resolution the settings allow and the runtime penalty of an
        over-refined cell. Answers "can this simulation work at all?" before
        the FDTD engine is started.
        """
        from app.ui.report_dialog import show_report

        rep = getattr(self, "_last_mesh_timing", None)
        if rep is None:
            text = (
                "No mesh analysed yet.\n\n"
                "Use Mesh > Build Mesh first (Ctrl+M). The report is produced "
                "right after meshing and is also shown in the Mesh Report tab."
            )
        else:
            from app.meshing.timing import report_lines, summary_line

            parts = [summary_line(rep), *report_lines(rep)]
            coord = getattr(self, "_last_coord_diag", None)
            if coord is not None:
                from app.meshing.coord_diag import report_lines as coord_report
                from app.meshing.coord_diag import summary_line as coord_summary

                parts += [coord_summary(coord), *coord_report(coord)]
            text = "\n".join(parts)
        self._mesh_timing_dialog = show_report(
            self,
            "Mesh Timing / Feasibility",
            text,
            hint="Mesh-only estimates (no FDTD yet). The engine's exact timestep "
            "is reported in the Simulation Status after a run.",
            save_name="mesh_timing.txt",
        )

    def _sync_scene_info(self) -> None:
        """Mirror the Mesh Viewer's info text into the scene info tab."""
        text = self.mesh_viewer.info_text()
        self.mesh_viewer_scene_info.setPlainText(text)

    def _clear_logs(self) -> None:
        self._log_entries.clear()
        self._log_total_lines = 0
        self.log_view.clear()
        self._update_log_count()

    def _toggle_log_panel(self, checked: bool) -> None:
        self._apply_log_panel_visibility(checked)
        self.settings.log_panel_visible = checked
        try:
            self.settings.save()
        except Exception as e:  # noqa: BLE001
            print("save log_panel_visible failed:", e)
        self.status.showMessage(
            "Log panel shown" if checked else "Log panel hidden (Pop-out available from the Log panel)"
        )

    def _ensure_log_visible(self, reason: str = "") -> None:
        """Show log panel if hidden (mesh build / simulation). Does not fight a user hide after."""
        if not self.btn_log_toggle.isChecked():
            self.btn_log_toggle.setChecked(True)
            self._log(f"Log panel shown ({reason})")

    def _apply_log_panel_visibility(self, visible: bool) -> None:
        if not hasattr(self, "log_panel") or not hasattr(self, "right_split"):
            return
        if visible:
            self.log_panel.setMinimumHeight(0)
            self.log_panel.setMaximumHeight(16777215)
            self.log_panel.show()
            sizes = self._log_sizes or [520, 220]
            # right_split: [tabs, log_panel]
            if len(sizes) >= 2:
                self.right_split.setSizes(sizes)
        else:
            sizes = self.right_split.sizes()
            if sizes and len(sizes) >= 2 and any(s > 0 for s in sizes):
                self._log_sizes = list(sizes)
            # A hidden splitter child can keep its old height (blank strip
            # below the tabs) unless both size bounds are zero.
            self.log_panel.setMinimumHeight(0)
            self.log_panel.setMaximumHeight(0)
            self.log_panel.hide()
            # A hidden splitter child does not always give its space back until
            # the next resize; force the tabs to take the full height now.
            total = sum(sizes) if sizes else self.right_split.height()
            if total > 0:
                self.right_split.setSizes([total, 0])
            QTimer.singleShot(0, self._fit_log_splitter)

    def _set_log_visible_no_save(self, visible: bool) -> None:
        """Hide/show the log for a temporary maximized viewer (no settings write)."""
        visible = bool(visible)
        if self.btn_log_toggle.isChecked() != visible:
            self.btn_log_toggle.blockSignals(True)
            self.btn_log_toggle.setChecked(visible)
            self.btn_log_toggle.blockSignals(False)
        self._apply_log_panel_visibility(visible)

    def toggle_mesh_viewer_maximized(self) -> bool:
        """Give the Mesh Viewer the full height by hiding the log panel.

        Returns True while maximized.  The previous log visibility and splitter
        sizes are restored on the next call (and when leaving the tab).
        """
        active = bool(getattr(self, "_mesh_viewer_maximized", False))
        viewer = getattr(self, "mesh_viewer", None)
        if not active:
            self._mesh_viewer_restore_log = (
                bool(self.btn_log_toggle.isChecked()),
                list(self.right_split.sizes()),
            )
            self._mesh_viewer_maximized = True
            if self.btn_log_toggle.isChecked():
                self._set_log_visible_no_save(False)
        else:
            self._mesh_viewer_maximized = False
            visible, sizes = getattr(
                self, "_mesh_viewer_restore_log", (True, [520, 220])
            )
            if visible:
                self._set_log_visible_no_save(True)
                if len(sizes) >= 2:
                    self.right_split.setSizes(sizes)
        if viewer is not None:
            viewer.btn_maximize.setText(
                "Restore" if self._mesh_viewer_maximized else "Maximize"
            )
            # The splitter size settles after this call; sync the figure then.
            QTimer.singleShot(0, self._fit_log_splitter)
            QTimer.singleShot(0, viewer.sync_canvas)
        return self._mesh_viewer_maximized

    def _toggle_autoscroll(self, checked: bool) -> None:
        self._log_autoscroll = checked

    def _toggle_log_timestamps(self, checked: bool) -> None:
        """Enable/disable [HH:MM:SS.mmm] prefixes for new log messages."""
        self._log_timestamps = bool(checked)
        self.settings.log_timestamps = bool(checked)
        try:
            self.settings.save()
        except Exception as e:  # noqa: BLE001
            print("save log_timestamps failed:", e)

    # ----- Project / Geometry pane (left) ---------------------------------
    def _toggle_project_panel(self, checked: bool) -> None:
        self._apply_project_panel_visibility(checked)
        self.settings.project_panel_visible = bool(checked)
        try:
            self.settings.save()
        except Exception as e:  # noqa: BLE001
            print("save project_panel_visible failed:", e)
        self.status.showMessage(
            "Project / Geometry panel shown"
            if checked
            else "Project / Geometry panel hidden (View → Project / Geometry Panel, Ctrl+B)"
        )

    def _apply_project_panel_visibility(self, visible: bool) -> None:
        if not hasattr(self, "project_panel") or not hasattr(self, "main_splitter"):
            return
        if visible:
            self.project_panel.show()
            sizes = self._project_panel_sizes or [280, 700]
            if len(sizes) >= 2:
                self.main_splitter.setSizes(sizes)
        else:
            sizes = self.main_splitter.sizes()
            if sizes and len(sizes) >= 2 and any(s > 0 for s in sizes):
                self._project_panel_sizes = list(sizes)
            self.project_panel.hide()

    def _set_project_panel_visible(self, visible: bool) -> None:
        """Show/hide the pane (keeps the View menu action and the state in sync)."""
        visible = bool(visible)
        if self.btn_project_toggle.isChecked() != visible:
            self.btn_project_toggle.setChecked(visible)  # triggers the toggle
        else:
            self._toggle_project_panel(visible)

    def _add_project_panel_hide_actions(self, menu: QMenu) -> None:
        """Hide/show entries - only for the far-left edge, not the pane."""
        visible = not self.project_panel.isHidden()
        act_toggle = menu.addAction(
            "Hide Project / Geometry panel"
            if visible
            else "Show Project / Geometry panel"
        )
        act_toggle.triggered.connect(
            lambda _checked=False, on=not visible: self._set_project_panel_visible(on)
        )
        menu.addSeparator()
        head = menu.addAction(
            "Toggle also: View -> Project / Geometry Panel  (Ctrl+B)"
        )
        head.setEnabled(False)

    def _build_project_panel_edge_menu(self) -> QMenu:
        """Menu of the left content-edge splitter handle."""
        menu = QMenu(self)
        self._add_project_panel_hide_actions(menu)
        return menu

    def _show_project_panel_edge_menu(self, handle, pos) -> None:
        self._build_project_panel_edge_menu().exec(handle.mapToGlobal(pos))

    def _object_choice_entries(self) -> dict[str, list[tuple[str, int, str]]]:
        """Tree entries offered by the panel's object-selection menu."""
        geoms = [
            (
                "prim",
                i,
                f"{p.get('name') or f'prim{i}'} [{p.get('kind', 'box')}]",
            )
            for i, p in enumerate(self.primitives)
        ]
        geoms += [
            ("geom", i, f"{Path(gf.path).name} [import]")
            for i, gf in enumerate(self.project.geometry_files)
        ]
        ports = [
            ("port", i, f"{p.name} ({p.type})")
            for i, p in enumerate(self.project.ports)
        ]
        fields = [
            ("dump", i, f"{d.name} ({d.quantity})")
            for i, d in enumerate(self.project.dumps)
        ]
        nf2ff = getattr(self.project, "nf2ff", None)
        if nf2ff is not None:
            fields.append(("nf2ff", 0, "NF2FF box"))
        return {"Geometries": geoms, "Ports": ports, "Fields": fields}

    def _add_object_selection_choices(self, menu: QMenu) -> None:
        kind_cur, idx_cur = self._current_tree_entry()
        for title, entries in self._object_choice_entries().items():
            sub = menu.addMenu(title)
            if not entries:
                act_none = sub.addAction("(none)")
                act_none.setEnabled(False)
                continue
            for kind, idx, label in entries:
                act = sub.addAction(label)
                act.setCheckable(True)
                act.setChecked(kind == kind_cur and idx == idx_cur)
                act.triggered.connect(
                    lambda _checked=False, k=kind, i=idx: self._select_tree_entry(k, i)
                )

    def _add_project_panel_add_menu(self, menu: QMenu) -> None:
        """Add submenu of the panel's right-click menu."""
        add = menu.addMenu("Add")
        geometry = (
            ("Box\u2026", self._on_add_prim_box, "Add a box primitive"),
            ("Cylinder\u2026", self._on_add_prim_cyl, "Add a cylinder primitive"),
            (
                "Cylindrical Shell\u2026",
                self._on_add_prim_cyl_shell,
                "Add a hollow cylinder (AddCylindricalShell)",
            ),
            ("Sphere\u2026", self._on_add_prim_sphere, "Add a sphere primitive"),
            (
                "Spherical Shell\u2026",
                self._on_add_prim_sphere_shell,
                "Add a hollow sphere (AddSphericalShell)",
            ),
            (
                "Lumped Element (R/L/C)\u2026",
                self._on_add_prim_lumped,
                "Add an openEMS lumped element (resistor/inductor/capacitor)",
            ),
            ("Polygon\u2026", self._on_add_prim_polygon, "Add a flat polygon sheet"),
            (
                "Extruded Polygon\u2026",
                self._on_add_prim_extruded_polygon,
                "Add an extruded polygon prism (AddLinPoly)",
            ),
            ("Wire\u2026", self._on_add_prim_wire, "Add a 3-D wire (AddWire)"),
            ("Curve\u2026", self._on_add_prim_curve, "Add a 3-D curve (AddCurve)"),
        )
        for label, slot, tip in geometry:
            act = add.addAction(label)
            act.setToolTip(tip)
            act.triggered.connect(lambda _checked=False, s=slot: s())
        add.addSeparator()
        extras = (
            ("Port\u2026", self._on_add_port, "Add a port"),
            ("Assignment\u2026", self._on_add_assignment, "Add a material assignment"),
            ("Material\u2026", self._on_add_material, "Add a material"),
            ("Field Dump\u2026", self._on_add_dump, "Add a field dump"),
        )
        for label, slot, tip in extras:
            act = add.addAction(label)
            act.setToolTip(tip)
            act.triggered.connect(lambda _checked=False, s=slot: s())
        add.addSeparator()
        act_vars = add.addAction("Variables\u2026")
        act_vars.setToolTip(
            "Edit named drawing-unit values used by geometry expressions"
        )
        act_vars.triggered.connect(lambda _checked=False: self._on_edit_variables())

    def _add_project_panel_object_actions(self, menu: QMenu) -> None:
        """Selection + delete entries inside the Project / Geometry pane."""
        self._add_project_panel_add_menu(menu)
        menu.addSeparator()
        self._add_object_selection_choices(menu)
        menu.addSeparator()
        selected_names = self._selected_object_names()
        act_show = menu.addAction("Show selected objects")
        act_show.setEnabled(bool(selected_names))
        act_show.triggered.connect(
            lambda _checked=False: self._set_objects_visible(selected_names, True)
        )
        act_hide = menu.addAction("Hide selected objects")
        act_hide.setEnabled(bool(selected_names))
        act_hide.triggered.connect(
            lambda _checked=False: self._set_objects_visible(selected_names, False)
        )
        menu.addSeparator()
        kind, _idx = self._current_tree_entry()
        deletable = {
            "geom",
            "prim",
            "assign",
            "mat",
            "port",
            "dump",
            "nf2ff",
            "sweep",
        }
        act_del = menu.addAction("Delete selected")
        act_del.setEnabled(kind in deletable)
        act_del.triggered.connect(
            lambda _checked=False: self._on_delete_selected_tree()
        )

    def _build_project_panel_menu(self) -> QMenu:
        menu = QMenu(self)
        self._add_project_panel_object_actions(menu)
        return menu

    def _show_project_panel_context_menu(self, _pos=None) -> None:
        """Right-click on the Project / Geometry pane → panel options."""
        self._build_project_panel_menu().exec(QCursor.pos())

    def _apply_log_word_wrap(self, on: bool) -> None:
        mode = (
            QPlainTextEdit.LineWrapMode.WidgetWidth
            if on
            else QPlainTextEdit.LineWrapMode.NoWrap
        )
        for view in (self.log_view, self.log_mesh_report, self.mesh_viewer_scene_info):
            try:
                view.setLineWrapMode(mode)
            except Exception:  # noqa: BLE001 - a missing view must not break it
                pass

    def _set_log_word_wrap(self, on: bool) -> None:
        """Wrap the log views at the widget width, or keep long lines."""
        self._log_word_wrap = bool(on)
        self._apply_log_word_wrap(self._log_word_wrap)
        # Keep the toolbar check box and the context-menu action in sync.
        if self.chk_log_wrap.isChecked() != self._log_word_wrap:
            self.chk_log_wrap.blockSignals(True)
            self.chk_log_wrap.setChecked(self._log_word_wrap)
            self.chk_log_wrap.blockSignals(False)
        self.settings.log_word_wrap = self._log_word_wrap
        try:
            self.settings.save()
        except Exception as e:  # noqa: BLE001
            print("save log_word_wrap failed:", e)

    # ----- log area (panel + bottom edge) menu ---------------------------
    def _add_log_area_actions(self, menu: QMenu) -> None:
        """Panel switches + log tabs + auto-scroll + tools (shared by the
        status-bar right-click, the log text and the log panel)."""
        act_panel = menu.addAction("Show log panel")
        act_panel.setCheckable(True)
        act_panel.setChecked(self.btn_log_toggle.isChecked())
        act_panel.toggled.connect(self._set_log_panel_visible)
        act_proj = menu.addAction("Show Project / Geometry panel")
        act_proj.setCheckable(True)
        act_proj.setChecked(self.btn_project_toggle.isChecked())
        act_proj.toggled.connect(self._set_project_panel_visible)

        menu.addSeparator()
        head = menu.addAction("Log area tab")
        head.setEnabled(False)
        for i in range(self.log_tabs.count()):
            title = self.log_tabs.tabText(i)
            act = menu.addAction(title)
            act.setCheckable(True)
            act.setChecked(self.log_tabs.currentIndex() == i)
            act.triggered.connect(lambda _checked=False, k=i: self._show_log_tab(k))

        menu.addSeparator()
        act_wrap = menu.addAction("Word wrap")
        act_wrap.setCheckable(True)
        act_wrap.setChecked(
            self.log_view.lineWrapMode() == QPlainTextEdit.LineWrapMode.WidgetWidth
        )
        act_wrap.toggled.connect(self._set_log_word_wrap)
        act_scroll = menu.addAction("Auto-scroll")
        act_scroll.setCheckable(True)
        act_scroll.setChecked(self.btn_log_autoscroll.isChecked())
        act_scroll.toggled.connect(self._set_log_autoscroll)
        act_stamps = menu.addAction("Timestamps")
        act_stamps.setCheckable(True)
        act_stamps.setChecked(self.btn_log_timestamps.isChecked())
        act_stamps.toggled.connect(self._toggle_log_timestamps)

        menu.addSeparator()
        filters = menu.addMenu("Log filters")
        for key, label, tip in LOG_CATEGORIES:
            act_filter = filters.addAction(label)
            act_filter.setCheckable(True)
            act_filter.setChecked(bool(self._log_filters.get(key, True)))
            act_filter.setToolTip(tip)
            act_filter.toggled.connect(
                lambda checked, k=key: self._set_log_category(k, checked)
            )
        filters.addSeparator()
        filters.addAction("Show all", self._show_all_log_categories)

        menu.addSeparator()
        menu.addAction("Save log…", self._save_log)
        menu.addAction("Save full log…", self._save_full_log)
        menu.addAction("Pop out log…", self._pop_out_log)

    def _build_status_menu(self) -> QMenu:
        """Options for the log area: show/hide, log tabs, auto-scroll, tools."""
        menu = QMenu(self)
        self._add_log_area_actions(menu)
        return menu

    def _log_view_menu(self, view) -> QMenu:
        """Log text: copy/select-all (Qt's standard menu) + log-area options."""
        menu = view.createStandardContextMenu()
        menu.addSeparator()
        self._add_log_area_actions(menu)
        return menu

    def _show_log_view_context_menu(self, view, pos=None) -> None:
        """Right-click in a log text view → standard entries + log-area options."""
        menu = self._log_view_menu(view)
        if pos is None:
            menu.exec(QCursor.pos())
        else:
            menu.exec(view.viewport().mapToGlobal(pos))

    def _show_status_context_menu(self, _pos=None) -> None:
        """Right-click in the log area / at the bottom edge → log-area menu."""
        menu = self._build_status_menu()
        menu.exec(QCursor.pos())

    def _set_log_panel_visible(self, visible: bool) -> None:
        """Show/hide the whole log panel (same state as the View → Log action)."""
        visible = bool(visible)
        if self.btn_log_toggle.isChecked() != visible:
            self.btn_log_toggle.setChecked(visible)  # triggers _toggle_log_panel
        else:
            self._toggle_log_panel(visible)

    def _set_log_autoscroll(self, on: bool) -> None:
        on = bool(on)
        if self.btn_log_autoscroll.isChecked() != on:
            self.btn_log_autoscroll.setChecked(on)
        else:
            self._toggle_autoscroll(on)

    def _show_log_tab(self, index: int) -> None:
        """Show the log panel and select one of its tabs."""
        if not (0 <= index < self.log_tabs.count()):
            return
        self._set_log_panel_visible(True)
        self.log_tabs.setCurrentIndex(index)

    def _save_log(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save simulator log",
            str(self.settings.scratch_path() / "simulator_log.txt"),
            "Text (*.txt);;All (*.*)",
        )
        if not path:
            return
        Path(path).write_text(self.log_view.toPlainText(), encoding="utf-8")
        self._log(f"Log saved to {path}")

    def _save_full_log(self) -> None:
        """Write every buffered line, including categories currently hidden."""
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save complete simulator log",
            str(self.settings.scratch_path() / "simulator_log_full.txt"),
            "Text (*.txt);;All (*.*)",
        )
        if not path:
            return
        entries = list(getattr(self, "_log_entries", ()))
        Path(path).write_text(
            "\n".join(msg for msg, _category in entries), encoding="utf-8"
        )
        self._log(f"Full log saved to {path}")

    def _pop_out_log(self) -> None:
        """Detached large log window with scroll (same content as the log panel)."""
        dlg = QDialog(self)
        dlg.setWindowTitle("Simulator Log")
        dlg.resize(1100, 700)
        v = QVBoxLayout(dlg)
        bar = QHBoxLayout()
        b = QPushButton("Clear")
        b2 = QPushButton("Save…")
        b3 = QPushButton("Close")
        bar.addWidget(b)
        bar.addWidget(b2)
        bar.addStretch(1)
        bar.addWidget(b3)
        v.addLayout(bar)
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setFont(self.log_view.font())
        view.setLineWrapMode(self.log_view.lineWrapMode())
        view.setPlainText(self.log_view.toPlainText())
        v.addWidget(view, 1)

        def _sync_from_main() -> None:
            view.setPlainText(self.log_view.toPlainText())
            sb = view.verticalScrollBar()
            sb.setValue(sb.maximum())

        def _clear() -> None:
            self._clear_logs()

        def _save() -> None:
            self._save_log()
            _sync_from_main()

        b.clicked.connect(_clear)
        b2.clicked.connect(_save)
        b3.clicked.connect(dlg.reject)
        timer = QtCore.QTimer(dlg)
        timer.timeout.connect(_sync_from_main)
        timer.start(500)
        dlg.exec()

    def _on_show_sparams(self) -> None:
        # scope the browser/auto-load to the active run of the current project
        self.sparam_viewer.set_work_dir(self._result_data_root())
        recorded = self._existing_path((self.project.results or {}).get("sparams"))
        if recorded is not None and self.sparam_viewer.network is None:
            if not self.sparam_viewer.load_path(recorded, show_error=False):
                self._log(
                    "Could not load recorded S-params: "
                    f"{self.sparam_viewer.last_load_error}"
                )
        else:
            self._auto_load_sparams_if_empty()
        if (
            self.sparam_viewer.network is not None
            and self.sparam_viewer.reference_network is None
            and self.project.sparam_reference
        ):
            _reference_sync_was_suspended = self._suspend_reference_sync
            self._suspend_reference_sync = True
            try:
                self._restore_sparam_reference()
            finally:
                self._suspend_reference_sync = _reference_sync_was_suspended
        if self.sparam_tab_index >= 0:
            self.sparam_tabs.setCurrentIndex(self.sparam_tab_index)

    def _auto_load_sparams_if_empty(self) -> None:
        """Load the newest S-params of the current project (no file listing).

        The "Loaded files" list stays empty until "Scan work dir" is pressed.
        """
        if self.sparam_viewer.network is not None:
            return
        if not getattr(self, "_allow_auto_results", False):
            return
        from app.ui.sparam_viewer import find_latest_sparam_files

        try:
            files = find_latest_sparam_files(self._result_data_root())
        except Exception:  # noqa: BLE001
            files = []
        if not files:
            return
        if not self.sparam_viewer.load_path(files[0], show_error=False):
            self._log(
                f"Could not auto-load S-params: {self.sparam_viewer.last_load_error}"
            )

    def _on_popout_sparams(self) -> None:
        self.sparam_viewer.set_work_dir(self._result_data_root())
        recorded = self._existing_path((self.project.results or {}).get("sparams"))
        if recorded is not None and self.sparam_viewer.network is None:
            if not self.sparam_viewer.load_path(recorded, show_error=False):
                self._log(
                    "Could not load recorded S-params: "
                    f"{self.sparam_viewer.last_load_error}"
                )
        else:
            self._auto_load_sparams_if_empty()
        self.sparam_viewer.popout_graph()
        self._log("S-Params viewer opened")

    def _refresh_antenna_viewer(self) -> None:
        """Show the current project's pattern when the Antenna tab is opened.

        Only this project's own result is auto-loaded (never another project's
        file); the "Loaded files" list stays empty until "Scan work dir".
        """
        self.antenna_viewer.set_work_dir(self.settings.work_path())
        if self.antenna_viewer.data is not None:
            return  # keep what the user has loaded
        if not getattr(self, "_allow_auto_nf2ff", False):
            self._log(
                "Antenna pattern: no NF2FF result for this run (not loading "
                "an old nf2ff.json)"
            )
            return
        proj_dir = self._project_work_dir()
        data_dir = self._result_data_root()
        target = next(
            (
                c
                for c in (
                    self._existing_path((self.project.results or {}).get("nf2ff")),
                    self._existing_path(data_dir / "nf2ff" / "nf2ff.json"),
                    self._existing_path(proj_dir / "nf2ff" / "nf2ff.json"),
                    self._existing_path(proj_dir / "simulation" / "nf2ff" / "nf2ff.json"),
                )
                if c is not None
            ),
            None,
        )
        if target is None:
            # never auto-load another project's pattern
            self._log(f"Antenna pattern: no NF2FF result for {proj_dir.name}")
            return
        try:
            self.antenna_viewer.load_path(target)
            self._log(f"Antenna pattern: loaded {Path(target).name} ({Path(target).parent.parent.name})")
        except Exception as e:  # noqa: BLE001
            self._log(f"Could not load NF2FF {target}: {e}")

    def _on_show_antenna(self) -> None:
        self._refresh_antenna_viewer()
        if self.antenna_tab_index >= 0:
            self.tabs.setCurrentIndex(self.antenna_tab_index)
        self._log("Antenna pattern viewer opened")

    def _on_popout_antenna(self) -> None:
        self._refresh_antenna_viewer()
        self.antenna_viewer.popout_graph()
        self._log("Antenna pattern viewer opened")

    def _design_domain_box(self):
        """Exact simulation domain from the Mesh Viewer's current CSX, if any."""
        viewer = getattr(self, "mesh_viewer", None)
        if viewer is None or getattr(viewer, "_project", None) is not self.project:
            return None
        # A boundary/air-margin edit sets an override before the next CSX build.
        override = getattr(viewer, "_domain_override", None)
        if override is not None:
            return ([float(v) for v in override[0]], [float(v) for v in override[1]])
        csx = getattr(viewer, "_csx", None)
        if csx is None:
            return None
        try:
            from app.meshing.preview import get_sim_area

            area = get_sim_area(csx)
            if area is not None:
                return ([float(v) for v in area[0]], [float(v) for v in area[1]])
        except Exception:  # noqa: BLE001 — the viewer has a geometry fallback
            pass
        return None

    def _design_mesh_lines(self):
        """Built-mesh line coordinates for the 3D Design mesh-plane overlay."""
        viewer = getattr(self, "mesh_viewer", None)
        if viewer is None or getattr(viewer, "_project", None) is not self.project:
            return None
        csx = getattr(viewer, "_csx", None)
        if csx is None:
            return None
        try:
            from app.meshing.preview import mesh_lines_from_csx

            return mesh_lines_from_csx(csx)
        except Exception:  # noqa: BLE001 — the mesh plane is optional
            return None

    def _estimate_mesh_lines(self):
        """Built grid (or manual grid) for dump-size estimates, or None."""
        try:
            mesh_lines = self._design_mesh_lines()
        except Exception:  # noqa: BLE001
            mesh_lines = None
        if mesh_lines is None:
            manual = getattr(self.project.mesh, "manual_mesh_lines", None) or {}
            if manual:
                import numpy as np

                mesh_lines = {
                    key: np.asarray(manual.get(key, []), dtype=float)
                    for key in "xyz"
                    if manual.get(key)
                }
        if not mesh_lines or any(
            len(mesh_lines.get(key, [])) < 2 for key in "xyz"
        ):
            return None
        return mesh_lines

    def _dump_size_estimate_text(self, dump, mesh_lines=None) -> tuple[str, bool]:
        """Live size label for the Field Dump dialog: ``(text, warning)``."""
        from app.simulation.dump_size import estimate_dump, format_bytes

        if mesh_lines is None:
            mesh_lines = self._estimate_mesh_lines()
        if mesh_lines is None:
            return ("Build the mesh to see a size estimate", False)
        try:
            item = estimate_dump(self.project, mesh_lines, dump)
        except Exception as exc:  # noqa: BLE001
            return (f"estimate failed: {exc}", False)
        if item is None:
            return ("Dump disabled — no output", False)
        text = f"≈ {format_bytes(item.bytes)} ({item.detail})"
        try:
            import shutil

            free = int(shutil.disk_usage(self._project_work_dir()).free)
        except OSError:
            free = 0
        warn = free > 0 and item.bytes > 0.8 * free
        if warn:
            text += f" — larger than 80 % of free space ({format_bytes(free)})"
        return (text, warn)

    def _ensure_design_mesh(self) -> None:
        """Make a recorded/current mesh available for the 3D Design overlay.

        The recorded CSX is loaded lazily when the Mesh Viewer tab is opened.
        Opening the 3D Design tab directly used to leave the mesh-plane controls
        at "build mesh first" even though the project already had a mesh. Load
        the recorded mesh here too — but never start a new build from this tab.
        """
        viewer = getattr(self, "mesh_viewer", None)
        if viewer is None or getattr(self, "_mesh_deleted", False):
            return
        try:
            have_current = (
                getattr(viewer, "_csx", None) is not None
                and getattr(viewer, "_project", None) is self.project
            )
            if not have_current:
                self._load_recorded_csx()
        except Exception as e:  # noqa: BLE001 — the 3D view must not block editing
            print("3D Design mesh load failed:", e)

    def _refresh_design_viewer(self, *, fit: bool = False) -> None:
        """Push the current project snapshot into the embedded 3D Design view."""
        viewer = getattr(self, "design_viewer", None)
        if viewer is None:
            return
        try:
            prims = list(self.primitives or [])
            unit_m = (
                self.project.mesh.unit_to_meters()
                if getattr(self, "project", None) is not None
                else 1e-3
            )
            viewer.set_design(
                project=getattr(self, "project", None),
                primitives=prims,
                ports=list(getattr(self.project, "ports", []) or []),
                nf2ff=getattr(self.project, "nf2ff", None),
                unit_m=unit_m,
                domain=self._design_domain_box(),
                mesh_lines=self._design_mesh_lines(),
                fit=fit,
            )
        except Exception as e:  # noqa: BLE001 — the 3D view must not block editing
            self._log(f"3D Design refresh failed: {e}")

    def _on_show_design3d(self) -> None:
        """Switch to the embedded 3D Design tab and fit the current scene."""
        self._ensure_design_mesh()
        self._refresh_design_viewer(fit=True)
        if getattr(self, "design_tab_index", -1) >= 0:
            self.tabs.setCurrentIndex(self.design_tab_index)
        self._log("3D Design viewer opened")

    def _on_design_open_appcsxcad(self) -> None:
        """Design view -> external AppCSXCAD (same action as the Mesh Viewer)."""
        try:
            self.mesh_viewer._on_open_appcsxcad()
        except Exception as e:  # noqa: BLE001
            self._log(f"AppCSXCAD open failed: {e}")

    def _sync_field_viewer_geometry(self) -> None:
        """Push work dir/primitives to the Field Viewer only when they changed.

        ``set_geometry()`` ends with ``apply_view_preset()``, which re-fits the
        camera. Calling it on every tab switch therefore reset zoom/pan (and
        the view direction when no dump was loaded) each time the Field Viewer
        was re-opened. Keep the camera stable when nothing changed.
        """
        viewer = getattr(self, "vtk_viewer", None)
        if viewer is None:
            return
        try:
            work = (
                self._result_data_root()
                if hasattr(self, "_result_data_root")
                else self._project_work_dir()
            )
            unit = self.project.mesh.unit_to_meters() if self.project else 1e-3
            prims = list(self.primitives or [])
            same = (
                getattr(viewer, "work_dir", None) == work
                and list(getattr(viewer, "_geom_prims", []) or []) == prims
                and abs(
                    float(getattr(viewer, "_geom_unit", unit)) - float(unit)
                ) <= 1e-15
            )
            if same:
                return
            viewer.set_work_dir(work)
            viewer.set_geometry(prims, unit_m=unit)
        except Exception:  # noqa: BLE001 — the viewer must not block tab changes
            pass

    def _on_show_vtk(self) -> None:
        """Switch to the Field Viewer tab (work dir follows the current project)."""
        self._sync_field_viewer_geometry()
        if getattr(self, "vtk_tab_index", -1) >= 0:
            self.tabs.setCurrentIndex(self.vtk_tab_index)
        self._log("Field Viewer opened")

    def _on_popout_field_viewer(self) -> None:
        """Open the Field Viewer tab and show the view in a separate window."""
        self._on_show_vtk()
        try:
            if self.vtk_viewer._popout_win is None:
                self.vtk_viewer.popout()
        except Exception as e:  # noqa: BLE001 — never crash the GUI
            self._log(f"Field Viewer pop-out failed: {e}")

    def _on_export_vtk(self) -> None:
        """Convert the project's field dumps to VTK and show them."""
        try:
            from app.postproc.hdf5_check import first_broken_hdf5

            sim_dir = self._result_data_root() / "simulation"
            broken = first_broken_hdf5(sorted(sim_dir.glob("*.h5")))
            if broken is not None:
                _path, problem = broken
                self._log(f"VTK export: {problem}")
                answer = QMessageBox.warning(
                    self,
                    "Field data incomplete",
                    f"{problem}\n\n"
                    "The valid dumps can still be converted; the truncated one "
                    "will be skipped.\n\nContinue?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
        except Exception as e:  # noqa: BLE001 — the pre-check must not block
            self._log(f"VTK pre-check failed: {e}")
        try:
            self.vtk_viewer.set_work_dir(self._result_data_root())
            self.vtk_viewer.set_geometry(
                self.primitives,
                unit_m=self.project.mesh.unit_to_meters() if self.project else 1e-3,
            )
        except Exception:  # noqa: BLE001
            pass
        if getattr(self, "vtk_tab_index", -1) >= 0:
            self.tabs.setCurrentIndex(self.vtk_tab_index)
        try:
            self.vtk_viewer.export_and_load()
        except Exception as e:  # noqa: BLE001 — never crash the GUI
            self._log(f"VTK export failed: {e}")

    def _raise_field_viewer(self) -> None:
        """Raise the Field Viewer tab so its GL window is current/rendered."""
        if getattr(self, "vtk_tab_index", -1) >= 0:
            self.tabs.setCurrentIndex(self.vtk_tab_index)
            QApplication.processEvents()

    def _on_export_field_video(self) -> None:
        """Export the Field Viewer's sequence to MP4 with the current view.

        The Field Viewer tab is raised first: its GL window must be current
        (and not zero-sized) for the frames to contain the rendered scene.
        """
        self._raise_field_viewer()
        try:
            self.vtk_viewer.open_video_export_dialog(fmt="mp4")
        except Exception as e:  # noqa: BLE001 — never crash the GUI
            self._log(f"Field video export failed: {e}")
            QMessageBox.warning(self, "Save video", f"Video export failed:\n{e}")

    def _on_export_field_gif(self) -> None:
        """Export the Field Viewer's sequence to an animated GIF."""
        self._raise_field_viewer()
        try:
            self.vtk_viewer.open_video_export_dialog(fmt="gif")
        except Exception as e:  # noqa: BLE001 — never crash the GUI
            self._log(f"Field GIF export failed: {e}")
            QMessageBox.warning(self, "Save animation", f"GIF export failed:\n{e}")

    def _refresh_materials(self) -> None:
        self._tree_rebuilding = True
        try:
            self.mat_list.clear()
            for m in self.project.materials:
                self.mat_list.addItem(f"{m.name} ({m.kind})")
        finally:
            self._tree_rebuilding = False
        if getattr(self, "tree", None) is not None:
            self._refresh_tree()

    def _on_material_selection_changed(self) -> None:
        """Materials are not scene objects — selecting one clears the highlight.

        Only *Prim* and *Port* entries select something in the Mesh Viewer.
        """
        if self._tree_rebuilding:
            return
        self._highlight_in_viewer([], [], "", focus=False)

    # ----- highlight the Project / Geometry selection in the Mesh Viewer ----
    def _tree_selection_highlight(self, kind: str, idx: int) -> tuple[list, list, str]:
        """(boxes, names, label) for the entry selected in the tree.

        Only real scene objects — **Prim** and **Port** — are highlighted.
        Materials, assignments, imported geometry files, dumps and the NF2FF
        box are not objects the user placed; selecting them leaves the viewer
        unhighlighted.
        """
        if kind == "prim" and 0 <= idx < len(self.primitives):
            pr = self.primitives[idx]
            name = str(pr.get("name") or "")
            # Prefer the real polygon plane over a possibly stale/larger CAD
            # start/stop box (a flat trace at z=1.651 was focused at 0.8255).
            from app.meshing.bounds import primitive_view_bbox

            box = primitive_view_bbox(pr)
            if box is None:
                box = (pr.get("start"), pr.get("stop"))
            return [box], [name], f"Prim: {name}"
        if kind == "port" and 0 <= idx < len(self.project.ports):
            p = self.project.ports[idx]
            return [(p.start, p.stop)], [p.name], f"Port: {p.name}"
        return [], [], ""

    def _highlight_in_viewer(
        self, boxes, names, label: str, focus: bool = True
    ) -> None:
        viewer = getattr(self, "mesh_viewer", None)
        if viewer is None or not hasattr(viewer, "set_highlight"):
            return
        try:
            if hasattr(viewer, "set_primitives"):
                viewer.set_primitives(self.primitives)
            viewer.set_highlight(boxes=boxes, names=names, label=label, focus=focus)
        except Exception as e:  # noqa: BLE001 — never break the GUI on a highlight
            print("mesh viewer highlight failed:", e)
        design = getattr(self, "design_viewer", None)
        if design is not None and hasattr(design, "set_highlight"):
            try:
                design.set_highlight(
                    boxes=boxes, names=names, label=label, focus=focus
                )
            except Exception as e:  # noqa: BLE001 — never break the GUI on a highlight
                print("3D design highlight failed:", e)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - Qt API
        """Click on the free tree area below the entries -> clear everything."""
        if obj is getattr(self, "tree", None) or (
            getattr(self, "tree", None) is not None and obj is self.tree.viewport()
        ):
            if (
                event.type() == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.LeftButton
            ):
                try:
                    pos = event.position().toPoint()
                except AttributeError:  # older Qt
                    pos = event.pos()
                if self.tree.itemAt(pos) is None:
                    self._clear_project_selection()
        return super().eventFilter(obj, event)

    def _clear_project_selection(self) -> None:
        """Deselect the tree and every viewer highlight."""
        self.tree.clearSelection()
        self.tree.setCurrentRow(-1)
        for name in ("mat_list", "port_list"):
            widget = getattr(self, name, None)
            if widget is not None and hasattr(widget, "clearSelection"):
                widget.clearSelection()
        self._highlight_in_viewer([], [], "", focus=False)

    def _on_tree_selection_changed(self) -> None:
        """Highlight the object selected in the Project / Geometry list.

        The slice plane jumps to the middle of the object (see
        ``MeshGeometryViewer.focus_highlight``) — but only for a real click: the
        tree is rebuilt after every edit and re-selects the same row, which must
        not pull the plane back while working.
        """
        self._tree_selection_serial += 1
        items = self.tree.selectedItems()
        if not items:
            self._highlight_in_viewer([], [], "", focus=False)  # no highlight
            return
        boxes: list = []
        names: list[str] = []
        labels: list[str] = []
        for item in items:
            k_raw = item.data(Qt.UserRole)
            i_raw = item.data(Qt.UserRole + 1)
            kind = "" if k_raw is None else str(k_raw)
            idx = -1 if i_raw is None else int(i_raw)
            b, n, label = self._tree_selection_highlight(kind, idx)
            boxes.extend(b)
            names.extend(n)
            if label:
                labels.append(label)
        # A real single-row click focuses the slice on the object's middle so
        # a trace that does not cross the current plane becomes visible.  A
        # programmatic tree rebuild re-selects the old row and must NOT move
        # the plane (the user may be working at a different height).
        self._highlight_in_viewer(
            boxes,
            names,
            ", ".join(labels),
            focus=not self._tree_rebuilding and len(items) == 1,
        )

    def _on_tree_item_clicked(self, item) -> None:
        """A repeat click on the selected row toggles the viewer mark.

        The row itself stays selected (the tree selection is the user's
        working selection). Only the mark in the Mesh Viewer is cleared /
        restored, so a second click does not make the row disappear.
        """
        if str(item.data(Qt.UserRole) or "") == "group":
            return  # group headings only select / toggle their checkbox
        now = time.monotonic()
        last = getattr(self, "_tree_last_click", 0.0)
        self._tree_last_click = now
        changed = self._tree_selection_serial != self._tree_last_click_serial
        self._tree_last_click_serial = self._tree_selection_serial
        if changed:
            return  # this click changed the selection: the mark was just set
        if now - last < 0.30:
            return  # second click of a double-click (opens the editor)
        k = item.data(Qt.UserRole)
        i = item.data(Qt.UserRole + 1)
        kind = "" if k is None else str(k)
        idx = -1 if i is None else int(i)
        boxes, names, label = self._tree_selection_highlight(kind, idx)
        current = getattr(self.mesh_viewer, "highlight", lambda: {})()
        if label and current.get("label") == label:
            self._highlight_in_viewer([], [], "", focus=False)
        elif label:
            self._highlight_in_viewer(boxes, names, label, focus=False)

    def _refresh_ports(self) -> None:
        self.port_list.clear()
        for p in self.project.ports:
            off = "" if bool(getattr(p, "active", True)) else "  [off]"
            rev = "  [rev]" if bool(getattr(p, "reverse", False)) else ""
            self.port_list.addItem(
                f"{p.name}: {p.type}{self._port_width_text(p, short=True)} "
                f"{p.start} -> {p.stop} R={p.resistance}{rev}{off}"
            )
        if getattr(self, "tree", None) is not None:
            self._refresh_tree()

    def _on_toggle_port_active(self) -> None:
        """Switch the selected port on/off (it stays in the project)."""
        idx = self._selected_port_index()
        if idx < 0:
            self._log("Select a port to switch it on/off (double-click a row)")
            return
        p = self.project.ports[idx]
        p.active = not bool(getattr(p, "active", True))
        self._refresh_ports()
        if idx < self.port_list.count():
            self.port_list.setCurrentRow(idx)
        self.mesh_viewer.set_ports(self.project.ports)
        state = "active" if p.active else "inactive (not simulated)"
        self._log(f"Port {p.name}: {state}")

    def _freq_unit(self) -> str:
        return getattr(self, "_freq_unit_name", None) or getattr(
            self, "cmb_freq_unit", None
        ).currentText()

    def _freq_factor(self) -> float:
        from app.ui.freq_units import FREQ_UNITS

        return float(FREQ_UNITS.get(self._freq_unit(), 1.0))

    def _hz_from_spin(self, spin) -> float:
        return float(spin.value()) * self._freq_factor()

    def _set_spin_hz(self, spin, hz: float) -> None:
        from app.ui.freq_units import set_spin_hz

        set_spin_hz(spin, hz, self._freq_unit())

    def _on_freq_unit_changed(self, unit: str) -> None:
        """Re-display mesh frequencies in the newly selected unit (value stays Hz)."""
        from app.ui.freq_units import FREQ_UNITS, configure_freq_spin, set_spin_hz

        if unit not in FREQ_UNITS:
            return
        old_unit = getattr(self, "_freq_unit_name", None)
        if old_unit == unit:
            return
        old_factor = float(FREQ_UNITS.get(old_unit or "GHz", 1e9))
        f0_hz = float(self.spn_f0.value()) * old_factor
        fc_hz = float(self.spn_fc.value()) * old_factor
        start_hz = float(self.spn_start_f.value()) * old_factor
        stop_hz = float(self.spn_stop_f.value()) * old_factor
        self._freq_unit_name = unit
        self._freq_unit_factor = float(FREQ_UNITS[unit])

        guard = getattr(self, "_freq_guard", False)
        self._freq_guard = True
        try:
            for sp in (self.spn_f0, self.spn_fc, self.spn_start_f, self.spn_stop_f):
                configure_freq_spin(sp, unit)
            set_spin_hz(self.spn_f0, f0_hz, unit)
            set_spin_hz(self.spn_fc, fc_hz, unit)
            set_spin_hz(self.spn_start_f, start_hz, unit)
            set_spin_hz(self.spn_stop_f, stop_hz, unit)
        finally:
            self._freq_guard = guard
        self.sim_params.refresh_computed(self.project)
        self._log(f"Frequency display unit: {unit} (values stored in Hz)")

    def _sync_mesh_freqs_from_widgets(self, source: str = "f0fc") -> None:
        """Write frequency widgets → project.mesh (always stored in Hz).

        source="f0fc": start/stop derived as f0±fc (excitation-centric).
        source="range": start/stop are authoritative; f0/fc updated to stay consistent.
        """
        if getattr(self, "_freq_guard", False):
            return
        self._freq_guard = True
        try:
            self.project.mesh.preset = self.cmb_preset.currentText()  # type: ignore[assignment]
            self.project.mesh.drawing_unit = self.cmb_unit.currentText()  # type: ignore[assignment]
            if hasattr(self, "cmb_coords"):
                self.project.mesh.coord_system = self.cmb_coords.currentText()  # type: ignore[assignment]
            f0 = self._hz_from_spin(self.spn_f0)
            fc = self._hz_from_spin(self.spn_fc)
            start = self._hz_from_spin(self.spn_start_f)
            stop = self._hz_from_spin(self.spn_stop_f)
            if source == "f0fc":
                start = f0 - fc
                stop = f0 + fc
                if stop <= start:
                    stop = start + max(1e5, 0.05 * start)
                self._set_spin_hz(self.spn_start_f, start)
                self._set_spin_hz(self.spn_stop_f, stop)
                self.project.mesh.start_frequency = start
                self.project.mesh.stop_frequency = stop
                self.project.mesh.target_frequency = f0
            else:
                if stop <= start:
                    stop = start + max(1e5, 0.05 * start)
                    self._set_spin_hz(self.spn_stop_f, stop)
                self.project.mesh.start_frequency = start
                self.project.mesh.stop_frequency = stop
                if f0 < start or f0 > stop:
                    f0 = 0.5 * (start + stop)
                    self._set_spin_hz(self.spn_f0, f0)
                fc = 0.5 * (stop - start)
                self._set_spin_hz(self.spn_fc, fc)
                self.project.mesh.target_frequency = f0
        finally:
            self._freq_guard = False

    def _set_nf2ff_box_mode(self, mode: str) -> None:
        """Keep the project and the Sim Params combo in sync (no signal loop)."""
        mode = "manual" if mode == "manual" else "auto"
        self.project.nf2ff.box_mode = mode
        panel = getattr(self, "sim_params", None)
        combo = getattr(panel, "cmb_nf2ff_box_mode", None)
        if combo is not None:
            from PySide6.QtCore import QSignalBlocker

            with QSignalBlocker(combo):
                idx = combo.findData(mode)
                if idx >= 0:
                    combo.setCurrentIndex(idx)

    def _on_nf2ff_toggled(self, checked: bool) -> None:
        """Mirror the Ports/Dumps NF2FF checkbox immediately into the viewer."""
        self.project.sim.nf2ff_enabled = bool(checked)
        self.project.nf2ff.enabled = bool(checked)
        self.sim_params.chk_nf2ff_enabled.setChecked(bool(checked))
        if (
            checked
            and str(getattr(self.project.nf2ff, "box_mode", "auto")) == "auto"
            and self.primitives
        ):
            # Switching the box on should not leave the old/default 2 mm box:
            # fit it to the geometry + air margin right away.
            self._on_fit_nf2ff()
            return
        if getattr(self.mesh_viewer, "_csx", None) is not None:
            self._update_viewer_nf2ff()

    def _on_sparam_markers_changed(self) -> None:
        """Mirror S-param marker edits into the project JSON model."""
        if not hasattr(self, "project") or not hasattr(self, "sparam_viewer"):
            return
        # With no loaded network the viewer is empty; do not erase markers
        # restored from the project JSON just because the results are missing.
        if getattr(self.sparam_viewer, "network", None) is None:
            return
        self.project.sparam_markers = self.sparam_viewer.marker_state()

    def _on_sparam_reference_changed(self) -> None:
        """Mirror the viewer's reference into the project JSON model."""
        if getattr(self, "_suspend_reference_sync", False):
            return
        if not hasattr(self, "project") or not hasattr(self, "sparam_viewer"):
            return
        # Clearing the viewer because the project has no results must not erase
        # a saved reference descriptor (same rule as S-param markers).
        if getattr(self.sparam_viewer, "network", None) is None:
            return
        desc = self.sparam_viewer.reference_descriptor()
        self.project.sparam_reference = desc
        self._sparam_reference_missing = None
        if desc:
            label = str(desc.get("label") or desc.get("path") or "reference")
            self._log(f"S-param reference: {label}")
        else:
            self._log("S-param reference cleared")

    @staticmethod
    def _read_run_manifest(run: Path) -> dict:
        import json

        try:
            return json.loads((Path(run) / "manifest.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}

    def _restore_sparam_reference(self) -> None:
        """Load the reference recorded in the project JSON, if it still exists."""
        desc = self.project.sparam_reference
        if not isinstance(desc, dict) or not str(desc.get("path") or "").strip():
            self._sparam_reference_missing = None
            self.sparam_viewer.clear_reference()
            return
        if self.sparam_viewer.network is None:
            # No current S-parameters: keep the descriptor in the project and
            # do not show a reference without anything to compare it to.
            self.sparam_viewer.clear_reference()
            return
        raw_path = str(desc.get("path") or "")
        path = self._existing_path(raw_path)
        if path is None:
            self.sparam_viewer.clear_reference()
            if self._sparam_reference_missing != raw_path:
                self._sparam_reference_missing = raw_path
                self._log(f"S-param reference missing: {raw_path}")
            return
        try:
            from app.ui.sparam_viewer import load_network_from_path

            ntwk = load_network_from_path(path)
        except Exception as e:  # noqa: BLE001
            self.sparam_viewer.clear_reference()
            self._log(f"Could not load S-param reference {path}: {e}")
            return
        try:
            self.sparam_viewer.set_reference(
                ntwk,
                path,
                label=str(desc.get("label") or path.name),
                meta=desc,
            )
        except Exception as e:  # noqa: BLE001
            self.sparam_viewer.clear_reference()
            self._log(f"Could not apply S-param reference {path}: {e}")
            return
        self._sparam_reference_missing = None
        self._log(f"S-param reference restored: {path}")

    def _use_run_as_sparam_reference(self, run: Path) -> bool:
        """Compare the current S-params with one committed run (read-only)."""
        run = Path(run)
        ref_path = find_sparams_in_run(run)
        if ref_path is None:
            QMessageBox.information(
                self,
                "No S-parameters in run",
                f"The run {run.name} has no sparams.s*p / sparams.json.",
            )
            return False
        self._on_show_sparams()
        if self.sparam_viewer.network is None:
            QMessageBox.information(
                self,
                "Compare S-parameters",
                "Load the current S-parameters first, then choose a run reference.",
            )
            return False
        manifest = self._read_run_manifest(run)
        project_dir = self._project_work_dir()
        try:
            from app.postproc.result_identity import identity_label

            label = identity_label(ref_path)
        except Exception:  # noqa: BLE001
            label = f"{project_dir.name} / {run.name}"
        meta = {
            "kind": "run",
            "run_id": run.name,
            "project_id": str(self.project.project_id or ""),
            "project_name": str(self.project.name or project_dir.name),
            "status": str(manifest.get("status") or "complete"),
            "created": str(manifest.get("created") or ""),
            "path": str(ref_path),
        }
        if not self.sparam_viewer.load_reference_path(
            ref_path,
            label=label,
            meta=meta,
        ):
            return False
        if self.sparam_tab_index >= 0:
            self.sparam_tabs.setCurrentIndex(self.sparam_tab_index)
        return True

    def _on_compare_previous_run(self) -> None:
        """Use the newest committed run before the current one as reference."""
        self._on_show_sparams()
        runs = self._project_store().list_runs()
        if not runs:
            QMessageBox.information(
                self,
                "Previous run",
                "No committed runs yet. Commit a run first (Simulation → "
                "Commit staged results).",
            )
            return
        active = self._active_run_dir()
        if self._staged_run_dir is not None:
            # The staged run is the newest one; its predecessor is the active
            # committed run (or the newest committed run if none is active).
            if active is None:
                candidates = list(runs)
            else:
                candidates = [active] + [
                    run for run in runs if not self._same_path(run, active)
                ]
        elif active is not None:
            # "Previous" means older than the active run, not simply the
            # newest other run (the user may have switched to an older run).
            index = next(
                (
                    i
                    for i, run in enumerate(runs)
                    if self._same_path(run, active)
                ),
                -1,
            )
            candidates = list(runs[index + 1 :]) if index >= 0 else list(runs)
        else:
            candidates = list(runs)
        if not candidates:
            QMessageBox.information(
                self,
                "Previous run",
                "There is no earlier committed run to compare with.",
            )
            return
        for run in candidates:
            if find_sparams_in_run(run) is not None:
                self._use_run_as_sparam_reference(run)
                return
        QMessageBox.information(
            self,
            "Previous run",
            "The earlier committed run(s) have no S-parameter files.",
        )

    def _sync_project_from_form(self) -> None:
        # Prefer explicit start/stop widgets if they differ from f0±fc
        start_w = self._hz_from_spin(self.spn_start_f)
        stop_w = self._hz_from_spin(self.spn_stop_f)
        f0 = self._hz_from_spin(self.spn_f0)
        fc = self._hz_from_spin(self.spn_fc)
        if abs(start_w - (f0 - fc)) < 1.0 and abs(stop_w - (f0 + fc)) < 1.0:
            self._sync_mesh_freqs_from_widgets("f0fc")
        else:
            self._sync_mesh_freqs_from_widgets("range")
        self.sim_params.write_to_project(self.project)
        self.project.sim.nf2ff_enabled = self.chk_nf2ff.isChecked()
        self.project.nf2ff.enabled = self.chk_nf2ff.isChecked()
        self.project.sim.field_dumps_enabled = self.chk_dumps.isChecked()
        self._on_sparam_markers_changed()
        # Keep the hidden Sim Params panel's NF2FF toggle in step with the
        # Ports / Dumps checkbox (both edit project.sim.nf2ff_enabled).
        self.sim_params.chk_nf2ff_enabled.setChecked(bool(self.chk_nf2ff.isChecked()))

    def _sync_form_from_project(self) -> None:
        m = self.project.mesh
        f0 = m.target_frequency or (0.5 * (m.start_frequency + m.stop_frequency))
        fc = max(1e5, 0.5 * abs(m.stop_frequency - m.start_frequency))
        # Display in current unit (default GHz if unset)
        if not getattr(self, "_freq_unit_name", None):
            from app.ui.freq_units import suggest_freq_unit

            unit = suggest_freq_unit(f0)
            if hasattr(self, "cmb_freq_unit"):
                self.cmb_freq_unit.setCurrentText(unit)
            self._freq_unit_name = unit
        self._set_spin_hz(self.spn_start_f, float(m.start_frequency))
        self._set_spin_hz(self.spn_stop_f, float(m.stop_frequency))
        self._set_spin_hz(self.spn_f0, f0)
        self._set_spin_hz(self.spn_fc, fc)
        from app.simulation.excitation import normalize_kind

        self._sync_excite_combo(normalize_kind(getattr(m, "excitation", "gauss")))
        self.edt_excite_file.setText(str(getattr(m, "excitation_file", "") or ""))
        self._update_excitation_state()
        self.cmb_preset.setCurrentText(m.preset)
        self.cmb_unit.setCurrentText(m.drawing_unit)
        self._sync_mesh_menu_actions()
        if hasattr(self, "cmb_coords"):
            self.cmb_coords.setCurrentText(
                str(getattr(m, "coord_system", "cartesian") or "cartesian")
            )
        _polar = bool(getattr(m, "coord_system", "cartesian") == "cylindrical")
        self.chk_nf2ff.setEnabled(not _polar)
        self.chk_nf2ff.setToolTip(
            "NF2FF far-field is not supported in cylindrical mode."
            if _polar
            else ""
        )
        self.chk_nf2ff.setChecked(self.project.nf2ff.enabled and not _polar)
        self.chk_dumps.setChecked(self.project.sim.field_dumps_enabled)
        if hasattr(self, "act_add_port"):
            self.act_add_port.setEnabled(not _polar)
            self.act_add_port.setToolTip(
                "Ports are not supported in cylindrical mode (openEMS LumpedPort "
                "produces NaN fields there). Switch Mesh Parameters -> Coordinate "
                "system to cartesian to use ports."
                if _polar
                else "Ports need the cartesian coordinate system (openEMS "
                "LumpedPort is not cylindrical-mesh aware)"
            )
        self.sim_params.sync_from_project(self.project)

    def _on_mesh_form_changed(self, *_args: object) -> None:
        self._sync_mesh_freqs_from_widgets("f0fc")
        self.sim_params.refresh_computed(self.project)

    # --- excitation waveform (Mesh tab) --------------------------------
    def _on_excitation_changed(self, *_args: object) -> None:
        if getattr(self, "_excite_guard", False):
            return
        kind = self.cmb_excite.currentData() or "gauss"
        self.project.mesh.excitation = str(kind)
        self.project.mesh.excitation_file = self.edt_excite_file.text().strip()
        self._update_excitation_state()
        self.sim_params.refresh_computed(self.project)

    def _on_pick_excitation_file(self) -> None:
        from app.simulation.excitation import read_custom_waveform

        start = self.edt_excite_file.text().strip() or str(self._project_work_dir())
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Custom excitation waveform",
            start,
            "Waveform (*.csv *.txt *.dat);;All (*.*)",
        )
        if not path:
            return
        try:
            times, values = read_custom_waveform(path)
        except ValueError as e:
            QMessageBox.warning(self, "Invalid waveform", str(e))
            return
        self.edt_excite_file.setText(path)
        self.project.mesh.excitation_file = path
        self.project.mesh.excitation = "custom"
        self._sync_excite_combo("custom")
        self._update_excitation_state()
        self._log(
            f"Custom excitation: {Path(path).name} "
            f"({len(times)} samples, {times[-1] * 1e9:.3g} ns)"
        )
        self.sim_params.refresh_computed(self.project)

    def _sync_excite_combo(self, kind: str) -> None:
        """Select ``kind`` in the combo without firing the change handler."""
        idx = self.cmb_excite.findData(str(kind or "gauss"))
        if idx < 0:
            idx = 0
        self._excite_guard = True
        try:
            self.cmb_excite.setCurrentIndex(idx)
        finally:
            self._excite_guard = False

    def _update_excitation_state(self) -> None:
        kind = self.cmb_excite.currentData() or "gauss"
        gauss = kind == "gauss"
        self.spn_fc.setEnabled(gauss)
        if gauss:
            self.spn_fc.setToolTip(
                "Gauss corner frequency (bandwidth/2) — used by the Gauss excitation only.\n"
                "Editing f0/fc updates Start/Stop as f0±fc."
            )
        else:
            self.spn_fc.setToolTip(
                f"Not used by the '{self.cmb_excite.currentText()}' excitation.\n"
                "Start/Stop still define the mesh and the S-param band."
            )
        custom = kind == "custom"
        self.wdg_excite_file.setEnabled(custom)
        self.btn_excite_file.setEnabled(custom)
        self.btn_excite_file.setToolTip(
            "Choose the custom excitation CSV file" if custom else
            "Only used by the 'Custom waveform' excitation"
        )

    def _on_freq_range_changed(self, *_args: object) -> None:
        self._sync_mesh_freqs_from_widgets("range")
        self.sim_params.refresh_computed(self.project)

    def _suggest_timesteps_for(self, panel, *, apply: bool) -> None:
        """Recommend NrTS from the current mesh's DFT/timestep analysis."""
        rep = getattr(self, "_last_mesh_timing", None)
        if rep is None:
            panel.set_ts_suggestion(
                "Build the mesh first: the suggestion needs the smallest cell "
                "and the DFT window."
            )
            if apply:
                self._log(
                    "Timestep suggestion: build the mesh first "
                    "(Mesh → Build Mesh)."
                )
            return
        from app.meshing.timing import suggested_nr_ts

        n, why = suggested_nr_ts(rep)
        n = max(1_000, min(int(n), int(panel.spn_max_ts.maximum())))
        if apply:
            panel.spn_max_ts.setValue(n)
            self.project.sim.max_timesteps = n
            self._log(f"Suggested NrTS = {n:,} ({why})")
        panel.set_ts_suggestion(f"Suggested NrTS = {n:,} — {why}")

    def _on_suggest_timesteps(self) -> None:
        self._suggest_timesteps_for(self.sim_params, apply=True)

    def _on_sim_params_changed(self) -> None:
        # Form values live in Sim Params widgets; mesh tab may already hold f0/fc.
        start_w = self._hz_from_spin(self.spn_start_f)
        stop_w = self._hz_from_spin(self.spn_stop_f)
        f0 = self._hz_from_spin(self.spn_f0)
        fc = self._hz_from_spin(self.spn_fc)
        self._sync_mesh_freqs_from_widgets(
            "range" if abs(start_w - (f0 - fc)) > 1.0 else "f0fc"
        )
        # The hidden Sim Params panel also carries the NF2FF toggle.  Mirror an
        # immediate change so the mesh-viewer frame disappears/appears without
        # waiting for the next run.
        nf_on = bool(self.sim_params.chk_nf2ff_enabled.isChecked())
        box_mode = self.sim_params._current_nf2ff_box_mode()
        was_on = bool(self.project.sim.nf2ff_enabled)
        was_mode = str(getattr(self.project.nf2ff, "box_mode", "auto"))
        self.project.nf2ff.box_mode = box_mode
        if (
            bool(self.project.sim.nf2ff_enabled) != nf_on
            or bool(self.project.nf2ff.enabled) != nf_on
        ):
            self.project.sim.nf2ff_enabled = nf_on
            self.project.nf2ff.enabled = nf_on
            # Keep the Ports/Dumps checkbox (read by _sync_project_from_form
            # before a run) in step with the Simulation Parameters tab.
            from PySide6.QtCore import QSignalBlocker

            with QSignalBlocker(self.chk_nf2ff):
                self.chk_nf2ff.setChecked(nf_on)
            if nf_on and box_mode == "auto" and self.primitives:
                self._on_fit_nf2ff()
            else:
                self._update_viewer_nf2ff()
        elif nf_on and box_mode == "auto" and was_on and was_mode != "auto" and self.primitives:
            # The user switched the box from Manual back to Automatic.
            self._on_fit_nf2ff()
        self.sim_params.refresh_computed(self.project)
        # Air margin / boundary changed -> redraw the domain box immediately,
        # without rebuilding the mesh.  Use the panel's current values (the
        # standalone dialog may not have written them into self.project yet).
        try:
            preview = self.sim_params.build_temp_project(self.project)
        except Exception:  # noqa: BLE001
            preview = self.project
        self._update_viewer_domain(preview)

    def _update_viewer_domain(self, project=None) -> None:
        """Refresh the Mesh Viewer's domain outline from the current boundary."""
        viewer = getattr(self, "mesh_viewer", None)
        if viewer is None or not hasattr(viewer, "set_domain_area"):
            return
        if not self.primitives:
            viewer.set_domain_area(None)
            return
        from app.meshing.bounds import domain_box_units

        area = domain_box_units(project or self.project, self.primitives)
        viewer.set_domain_area(area)
        design = getattr(self, "design_viewer", None)
        if design is not None and design.isVisible():
            self._refresh_design_viewer()

    def _preview_domain_from_panel(self, panel) -> None:
        """Live domain preview while the Simulation Parameters dialog is edited."""
        if panel is None:
            return
        try:
            preview = panel.build_temp_project(self.project)
        except Exception:  # noqa: BLE001 — a preview must never block editing
            preview = self.project
        self._update_viewer_domain(preview)

    # --- Simulation menu: standalone parameter window -------------------
    def _on_open_sim_params_dialog(self) -> None:
        """Open (or re-use) the modeless Simulation Parameters window."""
        from app.ui.sim_params import SimParamsDialog

        if self._sim_params_dlg is None:
            dlg = SimParamsDialog(self)
            dlg.apply_requested.connect(self._apply_sim_params_dialog)
            dlg.panel.suggest_timesteps_requested.connect(
                lambda p=dlg.panel: self._suggest_timesteps_for(p, apply=True)
            )
            dlg.panel.btn_fit_nf2ff.clicked.connect(self._on_fit_nf2ff)
            dlg.panel.btn_edit_nf2ff.clicked.connect(self._on_edit_nf2ff)
            dlg.panel.btn_apply_patch.clicked.connect(
                self._on_apply_patch_params_from_dialog
            )
            # Live preview: the domain box follows edits in the dialog before
            # Apply (the project itself is only changed by Apply).
            dlg.panel.computed_changed.connect(
                lambda p=dlg.panel: self._preview_domain_from_panel(p)
            )
            self._sim_params_dlg = dlg
        dlg = self._sim_params_dlg
        dlg.load(
            self.project,
            patch_visible=self.sim_params.patch_group_visible,
            patch_params=self.sim_params.patch_params,
        )
        dlg.show()

    def _on_open_solver_params(self) -> None:
        """Open the Solver Parameters dialog (openEMS init + Run() options)."""
        from app.ui.solver_params import SolverParamsDialog

        self._sync_project_from_form()
        dlg = SolverParamsDialog(self, self.project)
        if dlg.exec():
            self._log(
                f"Solver parameters: engine={self.project.sim.engine or 'default'}, "
                f"verbose={self.project.sim.verbose}, setup_only={self.project.sim.setup_only}, "
                f"cleanup={self.project.sim.cleanup}"
            )
            self._sync_form_from_project()
        dlg.raise_()
        dlg.activateWindow()

    def _apply_sim_params_dialog(self) -> None:
        """Push the dialog's values into project + hidden Sim Params panel."""
        dlg = self._sim_params_dlg
        if dlg is None:
            return
        dlg.panel.write_to_project(self.project)
        # mirror into the hidden Sim Params panel (run/save re-sync from it)
        self.sim_params.sync_from_project(self.project)
        # antenna mode may have changed the mesh preset — keep the Mesh-tab
        # combo in step, otherwise Build would write the old preset back.
        self.cmb_preset.setCurrentText(self.project.mesh.preset or "high")
        # keep the Ports / Dumps NF2FF checkbox in step with the dialog
        self.chk_nf2ff.setChecked(bool(self.project.nf2ff.enabled))
        if (
            self.project.nf2ff.enabled
            and str(getattr(self.project.nf2ff, "box_mode", "auto")) == "auto"
            and self.primitives
        ):
            self._on_fit_nf2ff()
        else:
            self._update_viewer_nf2ff()
        self.sim_params.set_patch_group_visible(dlg.panel.patch_group_visible)
        if dlg.panel.patch_group_visible:
            self.sim_params.patch_params = dict(dlg.panel.patch_params)
        self._on_sim_params_changed()
        self._check_mesh_outdated_after_apply("Simulation Parameters")
        self._log(
            "Simulation parameters applied: "
            f"end_criteria={self.project.sim.end_criteria:g}, "
            f"max_timesteps={self.project.sim.max_timesteps}, "
            f"boundary={self.project.boundary.xmin}/{self.project.boundary.ymin}"
            f"/{self.project.boundary.zmin}"
            + (
                f", antenna mode ON (preset={self.project.mesh.preset}, "
                f"air_margin={self.project.boundary.air_margin[0]:.4g})"
                if getattr(self.project.sim, "antenna_mode", False)
                else ""
            )
        )
        self._refresh_run_script_if_generated()

    def _on_open_mesh_params_dialog(self) -> None:
        """Open (or re-use) the modeless Mesh Parameters window."""
        from app.ui.mesh_params import MeshParamsDialog

        if self._mesh_params_dlg is None:
            dlg = MeshParamsDialog(self)
            dlg.apply_requested.connect(self._apply_mesh_params_dialog)
            self._mesh_params_dlg = dlg
        dlg = self._mesh_params_dlg
        dlg.load(self.project)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _apply_mesh_params_dialog(self) -> None:
        """Push the dialog's values into project + Mesh tab widgets."""
        dlg = self._mesh_params_dlg
        if dlg is None:
            return
        dlg.panel.write_to_project(self.project)
        self._sync_mesh_menu_actions()
        # mirror into the Mesh tab widgets (build re-syncs from that panel)
        m = self.project.mesh
        self._freq_guard = True
        try:
            self.cmb_preset.setCurrentText(m.preset or "high")
            self.cmb_unit.setCurrentText(m.drawing_unit or "mm")
            if hasattr(self, "cmb_coords"):
                self.cmb_coords.setCurrentText(
                    str(getattr(m, "coord_system", "cartesian") or "cartesian")
                )
            self._set_spin_hz(self.spn_start_f, float(m.start_frequency))
            self._set_spin_hz(self.spn_stop_f, float(m.stop_frequency))
            self._set_spin_hz(self.spn_f0, float(m.target_frequency))
            fc = max(1e5, 0.5 * abs(m.stop_frequency - m.start_frequency))
            self._set_spin_hz(self.spn_fc, fc)
            from app.simulation.excitation import normalize_kind

            self._sync_excite_combo(normalize_kind(getattr(m, "excitation", "gauss")))
            self.edt_excite_file.setText(str(getattr(m, "excitation_file", "") or ""))
        finally:
            self._freq_guard = False
        self._update_excitation_state()
        # re-sync the hidden panel too: antenna mode mirrors the mesh preset
        self.sim_params.sync_from_project(self.project)
        self._log(
            "Mesh parameters applied: "
            f"preset={m.preset}, unit={m.drawing_unit}, "
            f"start={m.start_frequency:.6g}, stop={m.stop_frequency:.6g}, "
            f"target={(m.target_frequency or 0.0):.6g}"
        )
        self._check_mesh_outdated_after_apply("Mesh Parameters")
        self._refresh_run_script_if_generated()

    def _refresh_run_script_if_generated(self) -> None:
        """Regenerate work/project_run.py after parameter changes (Apply).

        Only when a script already exists (project was saved/built/run before);
        the first generation still happens via Run Simulation or the Script
        editor. Hand-edits are backed up as usual (_generate_script /
        _note_script_backup). A visible Script editor reloads the file unless
        it holds unsaved edits.
        """
        work = self._project_work_dir()
        if not (work / "project_run.py").exists():
            return
        try:
            script = self._generate_script(work)
        except Exception as e:  # noqa: BLE001 — Apply must not fail on this
            self._log(f"WARNING: run script could not be refreshed: {e}")
            return
        self._log(f"Run script updated: {script}")
        dlg = self._script_dialog
        if dlg is not None and dlg.isVisible():
            dlg.show_path(script)  # reloads unless the editor has unsaved edits

    def _on_open_ports_dumps_dialog(self) -> None:
        """Open (or re-use) the modeless Ports / Dumps window (Geometry menu)."""
        from app.ui.ports_dumps import PortsDumpsDialog

        if self._ports_dlg is None:
            self._ports_dlg = PortsDumpsDialog(self._ports_form, self)
        self._refresh_ports()
        self._ports_dlg.show()
        self._ports_dlg.raise_()
        self._ports_dlg.activateWindow()

    def _on_apply_patch_params_from_dialog(self) -> None:
        """Patch rebuild using the dialog's values (then re-sync the dialog)."""
        dlg = self._sim_params_dlg
        if dlg is None:
            return
        self.sim_params.patch_params = dict(dlg.panel.patch_params)
        self._on_apply_patch_params()
        # the rebuild replaced self.project -> re-sync the dialog to it
        dlg.load(
            self.project,
            patch_visible=self.sim_params.patch_group_visible,
            patch_params=self.sim_params.patch_params,
        )

    def _on_apply_patch_params(self) -> None:
        from app.ui.sim_params import DEFAULT_PATCH_PARAMS

        pp = {**DEFAULT_PATCH_PARAMS, **self.sim_params.patch_params}
        kwargs = {k: float(pp[k]) for k in DEFAULT_PATCH_PARAMS}
        self.project, self.primitives = patch_antenna_primitives(**kwargs)
        self.project.patch_params = dict(pp)
        self.sim_params.patch_params = dict(pp)
        self._set_spin_hz(self.spn_f0, kwargs["f0"])
        self._set_spin_hz(self.spn_fc, kwargs["fc"])
        self._sync_form_from_project()
        self._refresh_tree()
        self._refresh_ports()
        self.geom_info.setPlainText(
            "Patch antenna rebuilt from Sim Params dialog values.\n"
            "Press 'Build Mesh' then 'Run Simulation'."
        )
        self._log(
            f"Patch geometry applied: W={kwargs['patch_width']} L={kwargs['patch_length']} "
            f"εr={kwargs['substrate_eps']} h={kwargs['substrate_thickness']} "
            f"ground={kwargs['ground_thickness']} feed={kwargs['feed_pos']}"
        )
        if hasattr(self.sim_params, "set_patch_group_visible"):
            self.sim_params.set_patch_group_visible(True)
        self._log_computed_summary()

    def _log_computed_summary(self) -> None:
        try:
            self._sync_project_from_form()
            from app.meshing.rules import air_margin_units, compute_targets

            t = compute_targets(self.project.mesh)
            air = air_margin_units(
                self.project.mesh, self.project.boundary.air_margin, t
            )
            self._log(
                f"Computed: λ_air={t.lambda_min_units:.4g} mm, "
                f"max_cell={t.max_cell_units:.4g} mm, "
                f"target_cell={t.target_cell_units:.4g} mm, "
                f"air_margin={air[0]:.4g} mm, "
                f"NrTS={self.project.sim.max_timesteps}, "
                f"end_criteria={self.project.sim.end_criteria:g}, "
                f"boundary={self.project.boundary.as_openems_list()}"
            )
        except Exception as e:  # noqa: BLE001
            self._log(f"Computed summary failed: {e}")

    def _clear_result_viewers(
        self, reason: str = "", *, include_mesh: bool = True
    ) -> None:
        """Empty the result viewers so no stale data from another project shows."""
        for name, viewer in (
            ("mesh", getattr(self, "mesh_viewer", None)),
            ("S-params", getattr(self, "sparam_viewer", None)),
            ("NF2FF", getattr(self, "antenna_viewer", None)),
            ("field", getattr(self, "vtk_viewer", None)),
        ):
            if viewer is None or (name == "mesh" and not include_mesh):
                continue
            try:
                # mesh viewer has cached scene/domain data and a drawn figure:
                # clear() alone would leave the previous project on screen.
                if name == "mesh" and hasattr(viewer, "reset_view"):
                    viewer.reset_view()
                else:
                    viewer.clear()
            except Exception as e:  # noqa: BLE001 - never crash on a reset
                print(f"{name} viewer clear failed: {e}")
        if include_mesh and hasattr(self, "mesh_viewer_scene_info"):
            try:
                self._sync_scene_info()
            except Exception as e:  # noqa: BLE001
                print("scene info clear failed:", e)
        if reason:
            self._log(f"Result viewers cleared ({reason})")

    def _discard_result_state(
        self, reason: str, *, include_mesh: bool = False
    ) -> None:
        """Clear the viewers before a new run, but keep committed results.

        The active run pointed to by ``project.results`` is intentionally not
        cleared: a failed/aborted new run must leave the last good result
        intact.  Only the staging folder and the viewer contents are
        transient.
        """
        self._allow_auto_results = False
        self._allow_auto_nf2ff = False
        self._last_sim_report_text = ""
        self._last_run_report = None
        self._last_run_work = None
        self._last_run_log_path = None
        self._last_run_exit_code = None
        self._last_run_message = ""
        self._refresh_ai_context()
        self._clear_result_viewers(reason, include_mesh=include_mesh)

    def _prepare_preset_project(self, reason: str) -> None:
        """Drop transient result state after a preset replaces the project.

        Presets are a complete project replacement.  Committed runs of the
        previous project stay on disk, but the Field/S-Params/NF2FF and mesh
        viewers must not keep showing the old project's results.
        """
        self._current_file_path = None
        self.project.primitives = list(self.primitives)
        self.project.results = {}
        self.project.sparam_reference = None
        self._project_store_obj = None
        self._staged_run_dir = None
        self._staged_run_status = ""
        self._staged_run_kind = "single"
        self._last_sweep_json = None
        self._sweep_points = []
        self._sweep_spec = None
        self._sweep_work = None
        self._mesh_sig = None
        self._viewer_geometry_sig = None
        self._mesh_deleted = False
        self._mesh_prefer_recorded = False
        self._mesh_build_generation += 1
        self._allow_auto_results = False
        self._allow_auto_nf2ff = False
        self._reset_ai_project_state()
        self._discard_result_state(reason, include_mesh=True)
        self._reset_status_bar()
        self._update_run_actions()
        self._schedule_mesh_viewer_refresh(prefer_recorded=False)

    def _confirm_replace_staged_run(self) -> bool:
        """A new run replaces only an *uncommitted* staging folder."""
        staged = self._staged_run_dir
        if staged is None or not Path(staged).is_dir():
            return True
        reply = QMessageBox.question(
            self,
            "Uncommitted staged results",
            "A previous run is still staged and has not been committed.\n\n"
            "Discard it and start the new run? The active committed run is "
            "not affected.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return False
        self._discard_staged_run(reason="replaced by a new run")
        return True

    def _on_new(self) -> None:
        self.project = Project.new_default("untitled")
        self.project.results = {}
        self.primitives = []
        self._current_file_path = None
        self._staged_run_dir = None
        self._staged_run_status = ""
        self._staged_run_kind = "single"
        self._last_sweep_json = None
        self._sweep_points = []
        self._sweep_spec = None
        self._sweep_work = None
        self._project_store_obj = None
        # forget the previous project's mesh signature: a new project starts
        # empty and must not reuse a leftover work/untitled/csx.xml
        self._mesh_sig = None
        self._viewer_geometry_sig = None
        self._mesh_deleted = False
        self._mesh_prefer_recorded = True
        self._mesh_build_generation += 1
        self._allow_auto_results = False
        self._allow_auto_nf2ff = False
        self._last_sim_report_text = ""
        self._reset_ai_project_state()
        self._clear_result_viewers("new project")
        self.tree.clear()
        self.geom_info.clear()
        self._refresh_materials()
        self._refresh_ports()
        self._sync_form_from_project()
        if hasattr(self.sim_params, "set_patch_group_visible"):
            self.sim_params.set_patch_group_visible(False)
        self._refresh_tree()
        self._update_window_title()
        self._mark_project_saved()
        self._reset_status_bar()
        self._update_run_actions()
        self._log("New project created (generic — not patch-specific)")
        self._log_engine_hint()

    def _on_open(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open project", str(self.settings.work_path()), "Project (*.fcsim.json *.json)"
        )
        if not path:
            return
        self._open_project_path(path)

    def _open_project_path(self, path: Path | str) -> None:
        """Load a project file and restore the viewers from its last results."""
        try:
            self._current_file_path = Path(path)
            self._staged_run_dir = None
            self._staged_run_status = ""
            self._staged_run_kind = "single"
            self._last_sweep_json = None
            self._sweep_points = []
            self._sweep_spec = None
            self._sweep_work = None
            self._project_store_obj = None
            self._mesh_sig = None  # different project -> loaded CSX is unknown
            self._mesh_prefer_recorded = True
            self._mesh_build_generation += 1
            self.project = Project.load(path)
            self._reset_ai_project_state()
            self._reset_status_bar()
            # Layout rule (see _project_work_dir): the JSON sits one level above
            # its data folder: <base>/<stem>.fcsim.json + <base>/<stem>/.  The
            # old layout (<base>/<stem>/<stem>.fcsim.json) is still understood,
            # but the data folder is then the JSON's own folder.
            _p = Path(path)
            _stem = _p.name
            for _suffix in (".fcsim.json", ".json"):
                if _stem.endswith(_suffix):
                    _stem = _stem[: -len(_suffix)]
                    break
            if _p.parent.name == _stem:
                _msg = (
                    f"NOTE: legacy layout — '{_p.name}' is inside its data folder "
                    f"'{_p.parent}'. New projects use "
                    f"'{_p.parent.parent / (_stem + '.fcsim.json')}' next to "
                    f"'{_p.parent}'."
                )
                print(_msg)
                try:
                    self.log_view.appendPlainText(_msg)
                except Exception:  # noqa: BLE001 - logging must never block a load
                    pass
            # Rebuild primitives from saved project.primitives / mesh_path / patch preset
            self.primitives = []
            import numpy as np  # noqa: F401

            if self.project.primitives:
                self.primitives = [dict(p) for p in self.project.primitives]
            if not self.primitives:
                for gf in self.project.geometry_files:
                    mp = getattr(gf, "mesh_path", "") or ""
                    if mp and Path(mp).exists():
                        for name in gf.object_names or [Path(gf.path).stem]:
                            self.primitives.append(
                                {
                                    "kind": "stl",
                                    "name": name,
                                    "material": "copper",
                                    "priority": 10,
                                    "path": mp,
                                }
                            )
            if self.project.patch_params and not self.primitives:
                from app.ui.sim_params import DEFAULT_PATCH_PARAMS

                kwargs = {k: float(v) for k, v in {**DEFAULT_PATCH_PARAMS, **self.project.patch_params}.items()}
                self.project, self.primitives = patch_antenna_primitives(**kwargs)
                self.sim_params.patch_params = dict(self.project.patch_params)
            self._sync_form_from_project()
            if hasattr(self.sim_params, "set_patch_group_visible"):
                self.sim_params.set_patch_group_visible(bool(self.project.patch_params))
            self._resolve_loaded_variables()
            self._refresh_tree()
            self.geom_info.setPlainText(
                f"Opened {path}\n"
                f"Primitives: {len(self.primitives)}, ports: {len(self.project.ports)}, "
                f"materials: {len(self.project.materials)}"
            )
            self._refresh_materials()
            self._refresh_ports()
            self._log(f"Opened {path}")
            self._update_window_title()
            self._log_computed_summary()
            # remember for File → Recent projects (persisted in the settings)
            try:
                self.settings.remember_project(self._current_file_path or path)
                self.settings.save()
                self._refresh_recent_projects()
            except Exception as e:  # noqa: BLE001
                print("recent projects update failed:", e)
            self._load_last_results()
            self._mark_project_saved()
            self._update_run_actions()
            self._schedule_mesh_viewer_refresh()
            try:
                if QApplication.platformName().lower() not in ("offscreen", "minimal"):
                    self._recover_staged_runs()
            except Exception:  # noqa: BLE001
                pass
        except Exception as e:
            import traceback

            tb = traceback.format_exc()
            self._log(f"ERROR opening {path}: {e}")
            self._log(tb)
            QMessageBox.warning(
                self,
                "Open failed",
                f"Could not open project:\n{path}\n\n{e}\n\nSee Log tab for details.",
            )

    def _refresh_recent_projects(self) -> None:
        """Rebuild File → Recent projects from the settings MRU list."""
        menu = getattr(self, "_recent_menu", None)
        if menu is None:
            return
        menu.clear()
        items = self.settings.recent_projects_existing()
        if not items:
            empty = menu.addAction("(no recent projects)")
            empty.setEnabled(False)
            return
        for p in items:
            path = Path(p)
            act = menu.addAction(path.name)
            act.setToolTip(p)
            act.setStatusTip(p)
            act.triggered.connect(
                lambda _checked=False, pp=path: self._open_recent_project(pp)
            )
        menu.addSeparator()
        menu.addAction("Clear list").triggered.connect(self._clear_recent_projects)

    def _replace_project_from_bridge(
        self, project_data: dict, primitives: list[dict]
    ) -> None:
        """Replace the in-memory project with an MCP-patched version.

        The project file is not written and the saved baseline is not touched,
        so the GUI reports unsaved changes and the user can review/save them.
        """
        self.project = Project.from_dict(dict(project_data))
        self.primitives = [dict(item) for item in primitives]
        self.project.primitives = list(self.primitives)
        self._mesh_sig = None
        self._viewer_geometry_sig = None
        self._mesh_prefer_recorded = False
        self._mesh_build_generation += 1
        self._sync_form_from_project()
        self._refresh_tree()
        self._refresh_materials()
        self._refresh_ports()
        self._update_window_title()
        self._update_run_actions()
        self.statusBar().showMessage(
            "MCP updated the project in memory - save it to keep the changes",
            8000,
        )

    def _open_recent_project(self, path: Path) -> None:
        if not Path(path).exists():
            self._log(f"Recent project no longer exists: {path}")
            self.settings.recent_projects = [
                p for p in self.settings.recent_projects if Path(p).exists()
            ]
            self.settings.save()
            self._refresh_recent_projects()
            return
        self._open_project_path(path)

    def _clear_recent_projects(self) -> None:
        self.settings.recent_projects = []
        self.settings.save()
        self._refresh_recent_projects()
        self._log("Recent projects list cleared")

    def _ensure_project_dir(self) -> Path:
        """Create the project folder (and the result subfolders) if needed.

        Called whenever the project is saved so the layout is in place before
        the first run/build: ``<work>/<project>/{sparams,fields,nf2ff}``.
        """
        d = self._project_work_dir()
        try:
            for sub in (d, d / "sparams", d / "fields", d / "nf2ff"):
                sub.mkdir(parents=True, exist_ok=True)
        except Exception as e:  # noqa: BLE001
            self._log(f"Could not create project folder {d}: {e}")
        return d

    def _project_work_dir(self) -> Path:
        """Data folder for the current project.

        Strict layout: the project JSON is a *sibling* of its data folder::

            <base>/<stem>.fcsim.json
            <base>/<stem>/{simulation,sparams,fields,nf2ff,vtk,...}

        ``<base>`` is the folder the project was opened/saved in (not the
        global work directory), so two projects with the same name in different
        folders can never share results.  Legacy projects whose JSON already
        sits inside its own data folder (``<base>/<stem>/<stem>.fcsim.json``)
        keep using that folder.
        """
        if self._current_file_path:
            path = Path(self._current_file_path)
            stem = path.name
            for suffix in (".fcsim.json", ".json"):
                if stem.endswith(suffix):
                    stem = stem[: -len(suffix)]
                    break
            base = path.parent
            # compatibility: old layout has the JSON *inside* the data folder
            if base.name == stem:
                return base
            return base / stem
        name = str(self.project.name or "").strip() or "project"
        return self.settings.work_path() / name

    def _project_file_path(self) -> Path:
        """Expected location of the project JSON (one level above the data)."""
        if self._current_file_path:
            return Path(self._current_file_path)
        work = self._project_work_dir()
        return work.parent / f"{work.name}.fcsim.json"

    # ------------------------------------------------- transactional storage
    def _project_store(self) -> ProjectStore:
        """Store for the current project data folder (staging/runs/meshes)."""
        root = self._project_work_dir()
        if self._project_store_obj is None or self._project_store_obj.root != root:
            self._project_store_obj = ProjectStore(root)
        return self._project_store_obj

    def _active_run_dir(self) -> Path | None:
        """Committed run the project JSON points at (if it still exists)."""
        try:
            run = self._project_store().active_run_dir(self.project.results)
        except Exception:  # noqa: BLE001
            return None
        if run is None:
            return None
        return run if self._path_within(run, self._project_work_dir()) else None

    def _result_data_root(self) -> Path:
        """Folder whose results the viewers should show.

        Staged results (if any) win while they are being inspected; after a
        commit/discard the committed active run or the legacy root is used.
        """
        staged = self._staged_run_dir
        if staged is not None and Path(staged).is_dir():
            return Path(staged)
        return self._active_run_dir() or self._project_work_dir()

    def _fresh_staged_run(self) -> Path:
        """Create the staging folder for a Build/Run; old runs are untouched."""
        if self._staged_run_dir is not None and Path(self._staged_run_dir).exists():
            raise RuntimeError(
                "There are staged results that have not been committed or "
                "discarded yet."
            )
        staging = self._project_store().new_staging("run")
        self._staged_run_dir = staging
        self._staged_run_status = "running"
        self._staged_run_kind = "single"
        self._update_run_actions()
        return staging

    def _run_metadata(self) -> dict:
        metadata = {
            "project_id": str(self.project.project_id or ""),
            "project_name": str(self.project.name or ""),
            "status": str(self._staged_run_status or "complete"),
            "source": str(self._staged_run_dir or ""),
            "run_kind": str(self._staged_run_kind or "single"),
        }
        if self._staged_run_kind == "sweep":
            try:
                sweep_file = Path(self._staged_run_dir or "") / "sweep.json"
                if sweep_file.is_file():
                    payload = json.loads(sweep_file.read_text(encoding="utf-8"))
                    metadata["sweep"] = payload.get("spec")
                else:
                    from dataclasses import asdict

                    spec = getattr(self.project, "sweep", None)
                    if spec is not None:
                        metadata["sweep"] = asdict(spec)
            except Exception:  # noqa: BLE001
                pass
        return metadata

    def _result_paths_for_run(
        self, root: Path, run_dir: Path, status: str = "complete"
    ) -> dict:
        """Result record for a committed run folder (relative active pointer)."""
        root = Path(root)
        run_dir = Path(run_dir)
        rec: dict = {
            # Keep absolute in memory; Project.save() turns it into a path
            # relative to the project JSON (like every other results entry).
            "active_run": str(run_dir),
            "run_id": run_dir.name,
            "status": str(status or "complete"),
            "project_dir": str(root),
            "sim_dir": str(run_dir),
            "time": datetime.now().isoformat(timespec="seconds"),
        }
        csx = run_dir / "csx.xml"
        if csx.exists():
            rec["csx_xml"] = str(csx)
        sparams = self._find_sparams_files(root, run_dir)
        if sparams:
            rec["sparams"] = str(sparams[-1])
        nf2ff = run_dir / "nf2ff" / "nf2ff.json"
        if nf2ff.exists():
            rec["nf2ff"] = str(nf2ff)
        sweep = run_dir / "sweep.json"
        if sweep.exists():
            rec["sweep"] = str(sweep)
            try:
                payload = json.loads(sweep.read_text(encoding="utf-8"))
                for point in payload.get("points") or []:
                    rel = str(point.get("sparams") or "").strip()
                    if rel:
                        candidate = run_dir / rel
                        if candidate.exists():
                            rec["sparams"] = str(candidate)
                            break
            except Exception:  # noqa: BLE001
                pass
        return rec

    def _set_active_run_results(self, run_dir: Path, status: str = "complete") -> None:
        """Point the project at a committed run and refresh the result paths."""
        self.project.results = self._result_paths_for_run(
            self._project_work_dir(), Path(run_dir), status=status
        )

    def _update_run_actions(self) -> None:
        """Enable/disable the explicit staging actions."""
        staged = self._staged_run_dir
        has_staged = bool(staged is not None and Path(staged).is_dir())
        busy = bool(
            self.runner.is_running() or getattr(self, "_multi_plans", None) is not None
        )
        for name in ("act_commit_results", "act_discard_results", "act_open_staging"):
            action = getattr(self, name, None)
            if action is not None:
                action.setEnabled(has_staged and not busy)
        if has_staged:
            self.statusBar().showMessage(
                "Staged run ready — Simulation → Commit staged results"
            )
        elif self._active_run_dir() is not None:
            self.statusBar().showMessage("Ready (committed run active)")
        else:
            self.statusBar().showMessage("Ready")

    def _discard_staged_run(self, *, reason: str = "discarded") -> None:
        """Delete only the staging folder; committed runs stay untouched."""
        staging = self._staged_run_dir
        self._staged_run_dir = None
        self._staged_run_status = ""
        self._staged_run_kind = "single"
        if staging is not None and Path(staging).exists():
            try:
                self._project_store().discard(staging)
                self._log(f"Staged results {reason}: {staging}")
            except Exception as e:  # noqa: BLE001
                self._log(f"Could not remove staged results {staging}: {e}")
        self._update_run_actions()

    def _commit_staged_run(self) -> Path | None:
        """Publish staging as a new immutable run and make it the active run."""
        staging = self._staged_run_dir
        if staging is None or not Path(staging).is_dir():
            QMessageBox.information(
                self, "Commit results", "There are no staged results to commit."
            )
            return None
        if self._current_file_path is None:
            self._log(
                "Commit results: save the project first so the run has a home."
            )
            self._on_save_as()
            return None
        status = str(self._staged_run_status or "complete")
        try:
            run_dir = self._project_store().commit(
                staging,
                kind="run",
                metadata=self._run_metadata(),
            )
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Commit results failed", str(e))
            self._log(f"Commit results failed: {e}")
            return None
        self._staged_run_dir = None
        self._staged_run_status = ""
        self._set_active_run_results(run_dir, status=status)
        # Committing is an explicit save of the result pointer + definition.
        self.project.primitives = list(self.primitives)
        try:
            self.project.save(self._current_file_path)
            self._ensure_project_dir()
            self._mark_project_saved()
        except Exception as e:  # noqa: BLE001
            self._log(f"WARNING: project JSON could not be saved after commit: {e}")
        self._log(f"Committed run: {run_dir} (active)")
        self._update_run_actions()
        self._load_last_results()
        return run_dir

    def _on_commit_staged_results(self) -> None:
        if self.runner.is_running() or getattr(self, "_multi_plans", None) is not None:
            QMessageBox.warning(self, "Busy", "A simulation is still running.")
            return
        if self._staged_run_dir is None or not Path(self._staged_run_dir).is_dir():
            return
        if self._staged_run_status == "failed":
            reply = QMessageBox.question(
                self,
                "Commit failed run?",
                "The staged run is marked as failed/aborted.\n\n"
                "Commit it anyway for later inspection? The active result set "
                "will be replaced in the project pointer.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        if self._current_file_path is None:
            self._log(
                "Commit results: the project has no file yet — choose Save As first."
            )
            self._on_save_as()
            return
        self._commit_staged_run()

    def _on_discard_staged_results(self) -> None:
        if self.runner.is_running() or getattr(self, "_multi_plans", None) is not None:
            QMessageBox.warning(self, "Busy", "A simulation is still running.")
            return
        if self._staged_run_dir is None:
            return
        reply = QMessageBox.question(
            self,
            "Discard staged results",
            f"Delete the uncommitted staging folder?\n\n{self._staged_run_dir}\n\n"
            "Committed runs and the active project results are not touched.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._discard_staged_run(reason="discarded by the user")
        self._load_last_results()

    def _on_open_staged_results(self) -> None:
        staged = self._staged_run_dir
        if staged is None or not Path(staged).exists():
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(staged)))

    def _on_show_run_history(self) -> None:
        """List immutable runs; switch the active run without deleting any."""
        import json

        store = self._project_store()
        runs = store.list_runs()
        if not runs:
            QMessageBox.information(
                self,
                "Run history",
                "No committed runs yet. Run a simulation and use "
                "'Commit staged results'.",
            )
            return
        active = self._active_run_dir()
        dlg = QDialog(self)
        dlg.setWindowTitle("Run history")
        dlg.resize(620, 380)
        layout = QVBoxLayout(dlg)
        listing = QListWidget()
        for run in runs:
            manifest: dict = {}
            try:
                manifest = json.loads(
                    (run / "manifest.json").read_text(encoding="utf-8")
                )
            except Exception:  # noqa: BLE001
                pass
            status = str(manifest.get("status") or "?")
            kind = str(manifest.get("run_kind") or "")
            created = str(manifest.get("created") or "")[:19].replace("T", " ")
            mark = "● " if active is not None and run == active else "  "
            tag = f"{status} · sweep" if kind == "sweep" else status
            item = QListWidgetItem(
                f"{mark}{run.name}  [{tag}]  {created}"
            )
            item.setData(Qt.ItemDataRole.UserRole, str(run))
            item.setToolTip(str(run))
            listing.addItem(item)
            if active is not None and run == active:
                listing.setCurrentItem(item)
        layout.addWidget(listing, 1)
        row = QHBoxLayout()
        btn_ref = QPushButton("Use as S-param reference")
        btn_ref.setToolTip(
            "Compare the current S-parameters with this run without switching "
            "the active run."
        )
        btn_active = QPushButton("Set as active")
        btn_open = QPushButton("Open folder")
        btn_close = QPushButton("Close")
        row.addWidget(btn_ref)
        row.addWidget(btn_active)
        row.addWidget(btn_open)
        row.addStretch(1)
        row.addWidget(btn_close)
        layout.addLayout(row)

        def _selected() -> Path | None:
            item = listing.currentItem()
            if item is None:
                return None
            raw = item.data(Qt.ItemDataRole.UserRole)
            return Path(str(raw)) if raw else None

        def _update_ref_button() -> None:
            run = _selected()
            btn_ref.setEnabled(
                run is not None and find_sparams_in_run(run) is not None
            )

        def _set_active() -> None:
            run = _selected()
            if run is None or not run.is_dir():
                return
            manifest: dict = {}
            try:
                manifest = json.loads(
                    (run / "manifest.json").read_text(encoding="utf-8")
                )
            except Exception:  # noqa: BLE001
                pass
            self._set_active_run_results(
                run, status=str(manifest.get("status") or "complete")
            )
            self.project.primitives = list(self.primitives)
            try:
                if self._current_file_path:
                    self.project.save(self._current_file_path)
                    self._mark_project_saved()
            except Exception as e:  # noqa: BLE001
                self._log(f"WARNING: could not save active run pointer: {e}")
            self._load_last_results()
            self._update_run_actions()
            self._log(f"Active run switched to {run.name}")
            dlg.accept()

        def _open() -> None:
            run = _selected()
            if run is not None:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(run)))

        def _use_ref() -> None:
            run = _selected()
            if run is not None and self._use_run_as_sparam_reference(run):
                dlg.accept()

        btn_ref.clicked.connect(_use_ref)
        btn_active.clicked.connect(_set_active)
        btn_open.clicked.connect(_open)
        btn_close.clicked.connect(dlg.reject)
        listing.currentItemChanged.connect(lambda *_: _update_ref_button())
        _update_ref_button()
        dlg.exec()

    def _staging_status(self, staging: Path | str) -> str:
        """Best-effort status of a staging folder left by an earlier session."""
        path = Path(staging)
        markers = (
            path / "sparams",
            path / "sparams.json",
            path / "nf2ff",
            path / "vtk",
            path / "fields",
            path / "sweep.json",
        )
        return "complete" if any(marker.exists() for marker in markers) else "failed"

    def _adopt_staged_run(self, staging: Path | str, status: str) -> None:
        """Make a recovered staging folder the current (uncommitted) run."""
        path = Path(staging)
        self._staged_run_dir = path
        self._staged_run_status = str(status or self._staging_status(path))
        self._staged_run_kind = "sweep" if (path / "sweep.json").is_file() else "single"
        self._update_run_actions()
        self._load_last_results()

    def _recover_staged_runs(self) -> None:
        """Offer to load/commit/discard staging folders from an earlier session."""
        try:
            stale = [
                p
                for p in self._project_store().list_staging()
                if self._staged_run_dir is None or p != self._staged_run_dir
            ]
        except Exception:  # noqa: BLE001
            return
        if not stale:
            return
        # Prefer the newest folder that contains actual result files; fall back
        # to the newest folder (a crashed run may only hold a log/script).
        with_results = [p for p in stale if self._staging_status(p) == "complete"]
        candidate = (
            max(with_results, key=lambda p: p.stat().st_mtime)
            if with_results
            else max(stale, key=lambda p: p.stat().st_mtime)
        )
        status = self._staging_status(candidate)
        names = ", ".join(p.name for p in stale[:4])
        if len(stale) > 4:
            names += ", …"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Staged results from an earlier session")
        box.setText(
            "Simulation results from an earlier session are still in the "
            "project's staging folder and are not part of the saved project:"
        )
        box.setInformativeText(
            f"{names}\n\nNewest: {candidate.name}\n\n"
            "Load for inspection shows the staged data without publishing it. "
            "Commit and load publishes the newest run and makes it active. "
            "Discard deletes the staging folder(s). Cancel keeps them on disk."
        )
        load_btn = box.addButton(
            "Load for inspection", QMessageBox.ButtonRole.AcceptRole
        )
        commit_btn = box.addButton(
            "Commit and load", QMessageBox.ButtonRole.ActionRole
        )
        discard_btn = box.addButton(
            "Discard staging", QMessageBox.ButtonRole.DestructiveRole
        )
        cancel_btn = box.addButton(QMessageBox.StandardButton.Cancel)
        commit_btn.setEnabled(
            status == "complete" and self._current_file_path is not None
        )
        box.setDefaultButton(load_btn)
        box.setEscapeButton(cancel_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is None or clicked is cancel_btn:
            return
        if clicked is discard_btn:
            for path in stale:
                try:
                    self._project_store().discard(path)
                except Exception as exc:  # noqa: BLE001
                    self._log(f"Could not discard stale staging {path}: {exc}")
            self._log("Discarded staged results from an earlier session.")
            return
        self._adopt_staged_run(candidate, status)
        if clicked is commit_btn:
            run = self._commit_staged_run()
            if run is None:
                self._load_last_results()
            else:
                self._log(f"Committed recovered staged run: {run} (active)")
        else:
            self._log(
                f"Loaded staged results for inspection: {candidate} — use "
                "Simulation → Commit staged results to publish them."
            )

    def _backup_project_before_run(self) -> Path | None:
        """Copy the current project JSON to ``<stem>.fcsim.json.bak``.

        Called before every GUI simulation run, so the previous state is always
        recoverable even though the run overwrites all result folders.
        """
        import shutil

        src = Path(self._current_file_path) if self._current_file_path else None
        if src is None or not src.exists():
            return None
        dst = Path(str(src) + ".bak")
        try:
            shutil.copy2(src, dst)
            self._log(f"Project backup: {dst}")
            return dst
        except OSError as e:
            self._log(f"WARNING: project backup failed ({src} -> {dst}): {e}")
            return None

    def _clean_project_data(self, work: Path) -> None:
        """Remove the previous run's artifacts before a new simulation.

        The folder layout is strict, so stale dumps, VTK files, S-params or the
        old ``simulation_<timestamp>`` folder must not survive a rerun.  Scripts
        (``project_run.py`` and its backups) are kept; they are regenerated /
        compared by the run logic.
        """
        import shutil

        work.mkdir(parents=True, exist_ok=True)
        patterns = (
            "simulation",
            "simulation_*",
            "sparams",
            "fields",
            "nf2ff",
            "vtk",
            "multi",
            "csx.xml",
            "geometry_primitives.json",
            "project_copy.json",
        )
        removed: list[str] = []
        failed: list[str] = []
        for pattern in patterns:
            for path in work.glob(pattern):
                try:
                    if path.is_dir():
                        shutil.rmtree(path)
                    else:
                        path.unlink()
                    removed.append(path.name)
                except OSError as e:
                    failed.append(f"{path.name}: {e}")
        if removed:
            self._log("Cleared old run data: " + ", ".join(sorted(removed)))
        if failed:
            self._log(
                "WARNING: could not clear all old run data — close open viewers "
                "and retry: " + "; ".join(failed)
            )

    # ------------------------------------------------------------------ results
    @staticmethod
    def _existing_path(value) -> Path | None:
        """Existing path from a recorded string, else None.

        NOTE: ``Path("")`` is the cwd (``.``) and *does* exist — an empty
        recorded string must never be turned into a path.
        """
        s = str(value or "").strip()
        if not s:
            return None
        p = Path(s)
        return p if p.exists() else None

    @staticmethod
    def _same_path(a: Path | str, b: Path | str) -> bool:
        """Case/normalisation-tolerant path comparison (Windows friendly)."""
        try:
            return Path(a).resolve() == Path(b).resolve()
        except OSError:
            return Path(a) == Path(b)

    @classmethod
    def _path_within(cls, child: Path | str, parent: Path | str) -> bool:
        """True when ``child`` is inside ``parent`` (no cross-project reads)."""
        try:
            Path(child).resolve().relative_to(Path(parent).resolve())
            return True
        except (OSError, ValueError):
            return False

    def _find_sparams_files(self, project_dir: Path, sim_dir: Path | None = None) -> list[Path]:
        """``sparams.*`` of a project — new ``<project>/sparams`` layout first,
        then ``<project>/simulation``.

        The old name-based ``<work>/<Project.name>/simulation`` folder is only
        used for projects that record no results at all: a stale/generic
        ``Project.name`` (e.g. "untitled") must never pull in another project's
        data when the real results were deleted.
        """
        # An explicit sim_dir is the active committed run (or the staging
        # folder during a run) and must win over legacy files in the root.
        dirs = []
        if sim_dir is not None:
            # A committed run keeps its S-params in <run>/sparams; the legacy
            # simulation folder keeps them directly in <sim>/.
            dirs.extend([Path(sim_dir) / "sparams", Path(sim_dir)])
        dirs.extend([Path(project_dir) / "sparams", Path(project_dir) / "simulation"])
        for d in dirs:
            for pat in ("sparams.s*p", "sparams.json"):
                hits = sorted(d.glob(pat))
                if hits:
                    return hits
        return []

    def _collect_result_paths(self, project_dir: Path | None = None) -> dict:
        """Paths of the project's artifacts (only those that exist).

        New layout: ``<work>/<project>/{csx.xml, sparams/, fields/, nf2ff/}``;
        the legacy ``<project>/simulation/`` location is still searched.
        """
        project_dir = Path(project_dir) if project_dir else self._project_work_dir()
        sim_dir = project_dir / "simulation"  # legacy layout
        active = self._active_run_dir()
        if active is not None:
            sim_dir = active
        out: dict[str, Any] = {
            "project_dir": str(project_dir),
            "sim_dir": str(sim_dir),
        }
        if active is not None:
            out["active_run"] = str(active)
            out["run_id"] = active.name
        # A run's CSX lives in its own folder; a Build Mesh may also write the
        # project-root csx.xml.  Keep them separate so a rebuild cannot make
        # an older committed run look like the current one.
        run_csx = sim_dir / "csx.xml"
        if run_csx.exists():
            out["csx_xml"] = str(run_csx)
        mesh_csx = project_dir / "csx.xml"
        if mesh_csx.exists() and (not run_csx.exists() or mesh_csx != run_csx):
            out["mesh_xml"] = str(mesh_csx)
        if "csx_xml" not in out and mesh_csx.exists():
            out["csx_xml"] = str(mesh_csx)
        sparams = self._find_sparams_files(project_dir, sim_dir)
        if sparams:
            out["sparams"] = str(sparams[-1])
        nf2ff = sim_dir / "nf2ff" / "nf2ff.json"
        if not nf2ff.exists():
            nf2ff = project_dir / "nf2ff" / "nf2ff.json"
        if nf2ff.exists():
            out["nf2ff"] = str(nf2ff)
        sweep = sim_dir / "sweep.json"
        if not sweep.exists():
            sweep = project_dir / "sweep.json"
        if sweep.exists():
            out["sweep"] = str(sweep)
            try:
                payload = json.loads(sweep.read_text(encoding="utf-8"))
                for point in payload.get("points") or []:
                    rel = str(point.get("sparams") or "").strip()
                    if rel:
                        candidate = Path(sim_dir) / rel
                        if candidate.exists():
                            out["sparams"] = str(candidate)
                            break
            except Exception:  # noqa: BLE001
                pass
        return out

    def _record_results(
        self,
        sim_dir: Path | None = None,
        save: bool = True,
        *,
        only: set[str] | None = None,
    ) -> None:
        """Store the last run's artifact paths in the project JSON.

        ``save`` writes the project file (if it has one) so a later
        *File → Open* can restore the Mesh Viewer / S-param Viewer straight from
        the recorded paths.  ``only`` limits the scan (e.g. a newly built mesh
        records only ``csx_xml`` and must not import old S-params from a reused
        work folder).
        """
        try:
            paths = self._collect_result_paths(sim_dir)
            if only is not None:
                paths = {
                    k: v
                    for k, v in paths.items()
                    if k in only or k in ("project_dir", "sim_dir")
                }
            self.project.results = paths
            self.project.results["time"] = datetime.now().isoformat(timespec="seconds")
            if save and self._current_file_path and self._current_file_path.exists():
                self.project.primitives = list(self.primitives)
                self.project.save(self._current_file_path)
            keys = [k for k in ("csx_xml", "sparams", "nf2ff") if k in self.project.results]
            self._log(f"Recorded results in project ({', '.join(keys) or 'none'})")
        except Exception as e:  # noqa: BLE001
            print("record results failed:", e)

    def _load_recorded_csx(self) -> bool:
        """Load the CSX recorded in the project JSON into the Mesh Viewer.

        Prefers the last simulation's mesh (``csx_xml``), falls back to the
        mesh built by *Build Mesh* (``mesh_xml``).
        """
        rec = self.project.results or {}
        # A never-saved "untitled" project must not inherit a mesh from
        # work/untitled/csx.xml left behind by an earlier session.
        if self._current_file_path is None and not rec:
            return False
        # An empty project has nothing to draw, even if a csx.xml exists.
        if not (self.primitives or self.project.geometry_files):
            return False
        # recorded mesh -> fixed locations (new project folder, legacy
        # simulation/ folder); never another project's folder
        project_dir = self._project_work_dir()
        staged = self._staged_run_dir
        candidates: list = []
        if (
            staged is not None
            and Path(staged).is_dir()
            and self._path_within(Path(staged), project_dir)
        ):
            candidates.append(Path(staged) / "csx.xml")
        candidates += [rec.get("csx_xml"), rec.get("mesh_xml")]
        rec_sim = self._existing_path(rec.get("sim_dir"))
        if rec_sim is not None and self._path_within(rec_sim, project_dir):
            candidates.append(rec_sim / "csx.xml")
        candidates += [
            project_dir / "csx.xml",
            project_dir / "simulation" / "csx.xml",
        ]
        for cand in candidates:
            xml = self._existing_path(cand)
            if xml is None or not self._path_within(xml, project_dir):
                continue
            try:
                from CSXCAD import ContinuousStructure

                csx = ContinuousStructure()
                csx.ReadFromXML(str(xml))
                self.mesh_viewer.set_project_context(
                    project=self.project,
                    primitives=self.primitives,
                    ports=self.project.ports,
                    nf2ff=self.project.nf2ff,
                )
                self.mesh_viewer.set_csx(csx)
                self._mesh_sig = self._mesh_signature()
                self._grid_sig = self._grid_params_signature()
                self._log(f"Mesh Viewer: loaded recorded mesh {xml}")
                return True
            except Exception as e:  # noqa: BLE001
                self._log(f"Could not load recorded mesh {xml}: {e}")
        return False

    def _mesh_signature(self) -> str:
        """Hash of everything that shapes the CSX/mesh of the current project.

        Used to detect that the Mesh Viewer's CSX is stale after geometry,
        port, dump or mesh-parameter changes.
        """
        import hashlib
        import json as _json
        from dataclasses import asdict

        def _plain(obj):
            try:
                return asdict(obj)
            except Exception:  # noqa: BLE001
                return repr(obj)

        payload = {
            "primitives": self.primitives,
            "materials": [_plain(m) for m in self.project.materials],
            "assignments": [_plain(a) for a in self.project.assignments],
            "ports": [_plain(p) for p in self.project.ports],
            "dumps": [_plain(d) for d in self.project.dumps],
            "nf2ff": _plain(self.project.nf2ff),
            "mesh": _plain(self.project.mesh),
            "boundary": _plain(self.project.boundary),
        }
        blob = _json.dumps(payload, sort_keys=True, default=str)
        return hashlib.sha1(blob.encode("utf-8")).hexdigest()

    def _grid_params_signature(self) -> str:
        """Hash of the parameter-dialog settings that shape the grid/domain.

        Frequencies, mesh preset, boundary, PML, air margin, symmetry and the
        antenna-mode knobs: exactly what Simulation/Mesh Parameters -> Apply
        can change without touching geometry.  Recorded at every build, so an
        Apply that changes it can mark the drawn grid as outdated.
        """
        import hashlib
        import json as _json
        from dataclasses import asdict

        sim = self.project.sim
        payload = {
            "mesh": asdict(self.project.mesh),
            "boundary": asdict(self.project.boundary),
            "antenna": [
                bool(getattr(sim, "antenna_mode", False)),
                getattr(sim, "antenna_pml_lambda", None),
                getattr(sim, "antenna_cells_per_wavelength", None),
            ],
        }
        blob = _json.dumps(payload, sort_keys=True, default=str)
        return hashlib.sha1(blob.encode("utf-8")).hexdigest()

    def _check_mesh_outdated_after_apply(self, source: str) -> None:
        """After a parameter Apply: flag the drawn grid if it no longer fits."""
        viewer = getattr(self, "mesh_viewer", None)
        if viewer is None or getattr(viewer, "_csx", None) is None:
            return
        built = getattr(self, "_grid_sig", None)
        try:
            now = self._grid_params_signature()
        except Exception:  # noqa: BLE001 — a hint must never break Apply
            return
        if built is None or built == now:
            if built == now and hasattr(viewer, "set_mesh_outdated"):
                viewer.set_mesh_outdated("")
            return
        if hasattr(viewer, "set_mesh_outdated"):
            viewer.set_mesh_outdated(source)
        self._log(
            f"{source} changed the domain/mesh settings: the Mesh Viewer still "
            "shows the grid of the last build (lines can lie outside the new "
            "domain). Click Build Mesh before Fit NF2FF / Run."
        )

    def _ensure_mesh_viewer_content(self, prefer_recorded: bool = True) -> None:
        """Show the last mesh when the Mesh Viewer is opened.

        Rebuilds when the loaded CSX no longer matches the project (geometry,
        ports, dumps or mesh parameters changed); otherwise keeps it. Prefers
        recorded results only when nothing is loaded at all. The view type, slice
        plane and zoom the user set are kept across such a rebuild.

        ``prefer_recorded=False`` forces a fresh build (used after a preset
        replaces the project, so an old ``csx.xml`` in the preset's work folder
        cannot be shown as if it belonged to the new geometry).
        """
        if getattr(self, "_mesh_building", False):
            return  # background build already running for this/previous state
        try:
            current = self._mesh_signature()
        except Exception:  # noqa: BLE001
            current = None
        if self._mesh_deleted:
            self._log("Mesh Viewer: mesh deleted - click Build Mesh to recreate it")
            return
        if self.mesh_viewer._csx is not None and self._mesh_sig == current:
            return  # up to date
        if (
            prefer_recorded
            and self.mesh_viewer._csx is None
            and self._load_recorded_csx()
        ):
            return
        if not (self.primitives or self.project.geometry_files):
            self._log("Mesh Viewer: nothing to show yet (no geometry/primitives)")
            return
        if self.mesh_viewer._csx is not None:
            self._log("Mesh Viewer: geometry changed — rebuilding the mesh…")
        else:
            self._log("Mesh Viewer: no recorded mesh — building the mesh now…")
        build_func = getattr(self, "_build_and_validate", None)
        # Tests and callers may replace _build_and_validate with a lightweight
        # stub; keep those synchronous.  A real easyMesh build can take minutes
        # on large PCB pours, so run it through the background worker instead
        # of freezing the GUI thread on Mesh Viewer entry.
        stubbed = (
            getattr(build_func, "__func__", None)
            is not MainWindow._build_and_validate
        )
        try:
            self._auto_mesh_build = True  # entering the tab: keep the current view
            if stubbed:
                self._build_and_validate()
            else:
                self._on_build_mesh()
                if not getattr(self, "_mesh_building", False):
                    self._auto_mesh_build = False
        except Exception as e:  # noqa: BLE001
            self._auto_mesh_build = False
            self._log(f"Mesh Viewer: automatic meshing failed: {e}")
        finally:
            if stubbed:
                self._auto_mesh_build = False

    def _schedule_mesh_viewer_refresh(self, *, prefer_recorded: bool = True) -> None:
        """Refresh an already-open Mesh Viewer after a project replacement.

        The tab-change handler only runs when the user *enters* the Mesh Viewer.
        A preset/open while that tab is already current used to leave the
        cleared viewer blank until the user switched away and back.
        """
        QTimer.singleShot(
            0,
            lambda p=prefer_recorded: self._refresh_open_mesh_viewer(p),
        )

    def _refresh_open_mesh_viewer(self, prefer_recorded: bool = True) -> None:
        idx = getattr(self, "mesh_viewer_tab_index", None)
        if idx is None or idx < 0 or self.tabs.currentIndex() != idx:
            return
        if getattr(self, "_mesh_building", False):
            return
        self._ensure_mesh_viewer_content(prefer_recorded=prefer_recorded)
        try:
            self.mesh_viewer.fit_if_stale()
        except Exception as e:  # noqa: BLE001 - a refresh must not block the load
            print("mesh viewer refresh after project change failed:", e)
        QTimer.singleShot(0, self.mesh_viewer.sync_canvas)

    def _maybe_refresh_viewer_geometry(self) -> None:
        """Show geometry edits in the Mesh Viewer right away (no mesh rebuild).

        Called after the project list changed (add/edit/remove/import): the
        viewer gets a freshly built scene CSX (geometry + domain, no easyMesh)
        with the current view/plane/zoom and the grid of the last build. The mesh
        itself is stale afterwards, so the next tab entry or Build Mesh refreshes
        it.
        """
        viewer = getattr(self, "mesh_viewer", None)
        if viewer is None or getattr(viewer, "_csx", None) is None:
            return  # nothing shown yet — entering the tab prepares it
        if not (self.primitives or self.project.geometry_files):
            return
        try:
            sig = self._mesh_signature()
        except Exception:  # noqa: BLE001
            return
        if sig == getattr(self, "_viewer_geometry_sig", None):
            return  # the viewer already shows this state
        self._viewer_geometry_sig = sig
        self._update_viewer_scene()

    def _update_viewer_scene(self) -> None:
        """Swap a scene CSX (geometry only) into the Mesh Viewer, view kept."""
        from app.meshing.build_task import build_scene_csx
        from app.meshing.preview import mesh_lines_from_csx

        viewer = self.mesh_viewer
        try:
            result = build_scene_csx(
                self.project, list(self.primitives), self._project_work_dir()
            )
        except Exception as e:  # noqa: BLE001
            self._log(f"Mesh Viewer: geometry update failed: {e}")
            return
        # carry the grid lines of the last build over, so the picture does not
        # jump to a coarse default grid while the mesh is stale
        try:
            old = getattr(viewer, "_csx", None)
            if old is not None:
                lines = mesh_lines_from_csx(old)
                grid = result.csx.GetGrid()
                for d, axis in enumerate("xyz"):
                    arr = lines.get(axis)
                    if arr is not None and len(arr) >= 2:
                        grid.SetLines(d, [float(v) for v in arr])
        except Exception as e:  # noqa: BLE001
            print("mesh viewer grid carry-over failed:", e)
        try:
            viewer.set_project_context(
                project=self.project,
                primitives=self.primitives,
                ports=self.project.ports,
                nf2ff=self.project.nf2ff,
            )
            old_csx = getattr(viewer, "_csx", None)
            viewer.set_csx(result.csx, keep_view=True)
        except Exception as e:  # noqa: BLE001
            self._log(f"Mesh Viewer: geometry update failed: {e}")
            return
        # CSXCAD/openEMS objects free their C++ side on destruction; a viewer or
        # matplotlib reference into a freed object hard-crashes the GUI, so both
        # the replaced CSX and the new scene FDTD are parked (like a mesh build).
        self._park_retired(old_csx)
        self._park_retired(result.csx, getattr(result, "fdtd", None))
        # the mesh grid is from the previous build now -> rebuild on next entry
        self._mesh_sig = None
        self._log(
            "Mesh Viewer: geometry updated (mesh grid from the last build — "
            "Build Mesh (Ctrl+M) refreshes it)"
        )

    def _park_retired(self, csx=None, fdtd=None) -> None:
        """Keep CSXCAD/openEMS objects alive (their destructor can crash the GUI)."""
        for name, obj in (("_retired_csx", csx), ("_retired_fdtd", fdtd)):
            if obj is None:
                continue
            lst = getattr(self, name, None)
            if not isinstance(lst, list):
                lst = []
                setattr(self, name, lst)
            lst.append(obj)
            if len(lst) > 4:  # bound memory
                del lst[:-4]

    def _find_field_series(self, project_dir: Path) -> Path | None:
        """Newest exported field dump under ``<project>/vtk/``, or ``None``.

        New exports write one subfolder per dump (``vtk/<stem>/<stem>.vtr``);
        the legacy flat files are still found. Prefers the first step of the
        newest series (``<stem>_0000.vtr``) so the film starts at the beginning.
        """
        import re

        vtk_dir = Path(project_dir) / "vtk"
        if not vtk_dir.is_dir():
            return None
        vtrs = sorted(
            vtk_dir.rglob("*.vtr"), key=lambda p: p.stat().st_mtime, reverse=True
        )
        if not vtrs:
            return None
        m = re.match(r"(?P<base>.+)_(?P<idx>\d+)$", vtrs[0].stem)
        if m:
            first = vtrs[0].parent / f"{m.group('base')}_0000.vtr"
            if first.exists():
                return first
        return vtrs[0]

    def _load_last_results(self) -> None:
        """Restore the viewers from the project's results — or empty them.

        Prefers the paths recorded in the project JSON (``Project.results``,
        written after every run) and falls back to the project folder
        (``<work>/<project>/{csx.xml, sparams/, vtk/}``) plus the legacy
        ``<project>/simulation/`` location for older projects.

        A viewer with *no* data for the opened project (e.g. the results were
        deleted) is cleared, so nothing from the previously opened project
        stays on screen.
        """
        rec = dict(self.project.results or {})
        expected_dir = self._project_work_dir()
        staged = self._staged_run_dir
        using_staged = bool(
            staged is not None
            and Path(staged).is_dir()
            and self._path_within(Path(staged), expected_dir)
        )
        if using_staged:
            # While inspecting a staged run, never mix in paths recorded for
            # the committed active run.
            rec = {}
        rec_dir = self._existing_path(rec.get("project_dir"))
        # Strict scoping: a recorded path from another folder/name is stale and
        # must not pull a different simulation's results into this project.
        if rec_dir is not None and not self._same_path(rec_dir, expected_dir):
            self._log(
                f"Ignoring recorded results from another project folder: {rec_dir}"
            )
            rec = {}
        project_dir = expected_dir
        data_dir = self._result_data_root()
        active_run = self._active_run_dir()
        sim_dir = (
            data_dir
            if data_dir != project_dir
            else (active_run or project_dir / "simulation")
        )
        loaded: list[str] = []
        cleared: list[str] = []

        # --- Mesh Viewer: the meshed CSX of that run (or the last build) ----
        if self._load_recorded_csx():
            loaded.append("mesh")
        else:
            try:
                if hasattr(self.mesh_viewer, "reset_view"):
                    self.mesh_viewer.reset_view()
                else:
                    self.mesh_viewer.clear()
                self._sync_scene_info()
            except Exception as e:  # noqa: BLE001
                print("mesh viewer clear failed:", e)
            cleared.append("mesh")

        # --- S-param Viewer: recorded file, else newest of THIS project -----
        # The reference is restored below; suspend its change signal so a
        # project switch cannot overwrite the NEW project's descriptor with
        # the old viewer state.
        _reference_sync_was_suspended = self._suspend_reference_sync
        self._suspend_reference_sync = True
        try:
            self.sparam_viewer.clear_reference()
            self.sparam_viewer.set_work_dir(data_dir)
            recorded = self._existing_path(rec.get("sparams"))
            if recorded is not None and not self._path_within(recorded, project_dir):
                self._log(f"Ignoring S-params outside the project folder: {recorded}")
                recorded = None
            cands = [recorded] if recorded is not None else self._find_sparams_files(project_dir, sim_dir)
            ok = False
            if cands:
                if self.sparam_viewer.load_path(cands[-1], show_error=False):
                    loaded.append(f"S-params ({cands[-1]})")
                    ok = True
                else:
                    self._log(
                        f"Could not restore S-params {cands[-1].name}: "
                        f"{self.sparam_viewer.last_load_error}"
                    )
            if not ok:
                self.sparam_viewer.clear()
                cleared.append("S-params")
            else:
                try:
                    self.sparam_viewer.set_marker_state(
                        self.project.sparam_markers or []
                    )
                except Exception as e:  # noqa: BLE001 - markers are optional state
                    self._log(f"Could not restore S-param markers: {e}")
                self._restore_sparam_reference()
        finally:
            self._suspend_reference_sync = _reference_sync_was_suspended

        # --- Antenna pattern (NF2FF): recorded, else this project's file ----
        self.antenna_viewer.set_work_dir(self.settings.work_path())
        nf2ff = next(
            (
                c
                for c in (
                    self._existing_path(rec.get("nf2ff")),
                    self._existing_path(data_dir / "nf2ff" / "nf2ff.json"),
                    self._existing_path(project_dir / "nf2ff" / "nf2ff.json"),
                    self._existing_path(sim_dir / "nf2ff" / "nf2ff.json"),
                )
                if c is not None and self._path_within(c, project_dir)
            ),
            None,
        )
        ok = False
        if nf2ff is not None:
            try:
                self.antenna_viewer.load_path(nf2ff)
                loaded.append(f"NF2FF ({nf2ff})")
                ok = True
            except Exception as e:  # noqa: BLE001
                self._log(f"Could not restore NF2FF {nf2ff.name}: {e}")
        if not ok:
            self.antenna_viewer.clear()
            cleared.append("NF2FF")

        # --- Field Viewer (VTK): newest exported dump of THIS project -------
        self.vtk_viewer.set_work_dir(data_dir)
        try:
            # The work-dir fallback geometry may be stale or absent; the opened
            # project owns the authoritative primitive list.
            self.vtk_viewer.set_geometry(
                self.primitives,
                unit_m=self.project.mesh.unit_to_meters(),
            )
        except Exception as e:  # noqa: BLE001 - never block a project load
            self._log(f"Field Viewer geometry update failed: {e}")
        series = self._find_field_series(data_dir)
        ok = False
        if series is not None:
            try:
                self.vtk_viewer.load(series)
                loaded.append(f"field ({series})")
                ok = True
            except Exception as e:  # noqa: BLE001
                self._log(f"Could not restore field dump {series.name}: {e}")
        if not ok:
            self.vtk_viewer.clear()
            cleared.append("field")

        if loaded:
            self._log(f"Restored last results from {project_dir}: " + ", ".join(loaded))
        if cleared:
            self._log(
                f"No results for {project_dir}: " + ", ".join(cleared)
                + " — viewer(s) cleared"
            )
        # An explicitly opened project may use the legacy "newest file in this
        # project folder" lookup.  A new/untitled project does not.
        self._allow_auto_results = True
        self._allow_auto_nf2ff = True

    def _offer_commit_staged_after_save(self) -> bool:
        """Ask whether a staged run should be published right after Save.

        Returns True when no staged run remains (committed, discarded or none).
        A successful run defaults to Commit; a failed run defaults to Keep.
        """
        staged = self._staged_run_dir
        if staged is None or not Path(staged).is_dir():
            return True
        if self.runner.is_running():
            self._log(
                "Staged results are still being written; not offering a commit "
                "during the active run."
            )
            return False
        failed = self._staged_run_status == "failed"
        if failed:
            text = (
                "The project file is saved. The staged run is marked as failed "
                "or aborted and is not part of the project yet.\n\n"
                "Commit it anyway for later inspection?"
            )
            default = QMessageBox.StandardButton.No
        else:
            text = (
                "The project file is saved. The successful simulation result is "
                "still staged and is not part of the saved project yet.\n\n"
                "Commit it now as an immutable run and make it the active "
                "result? If you choose No, the files stay in the staging folder "
                "and you can commit them later via Simulation."
            )
            default = QMessageBox.StandardButton.Yes
        reply = QMessageBox.question(
            self,
            "Commit staged results?",
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            default,
        )
        if reply != QMessageBox.StandardButton.Yes:
            self._log(
                "Staged results were not committed — use Simulation → "
                "Commit staged results when they are ready."
            )
            return False
        run = self._commit_staged_run()
        return run is not None

    def _on_save(self) -> None:
        self._sync_project_from_form()
        self.project.primitives = list(self.primitives)
        if self._current_file_path and self._current_file_path.exists():
            saved = self.project.save(self._current_file_path)
            self._ensure_project_dir()
            self._update_window_title()
            self._mark_project_saved()
            self._log(f"Saved {saved}")
            self._update_run_actions()
            if self._staged_run_dir is not None and not self.runner.is_running():
                self._offer_commit_staged_after_save()
            return
        # No known file yet — behave like Save As
        self._on_save_as()

    def _unsaved_save_path(self) -> Path:
        """Default path for a project that has no file/name yet.

        A fresh project is repeatedly called "untitled"; using an existing
        ``work/untitled.fcsim.json`` made the native Save dialog ask to
        overwrite an old project before the user had chosen a name.  Pick the
        first free ``untitled*.fcsim.json`` instead.  Once the project has a
        real name/path, normal overwrite confirmation applies again.
        """
        from app.models.project import project_file_stem

        work = self.settings.work_path()
        name = project_file_stem(str(self.project.name or "untitled")) or "untitled"
        if name.lower() == "untitled":
            candidate = work / "untitled.fcsim.json"
            if not candidate.exists():
                return candidate
            for n in range(1, 1000):
                candidate = work / f"untitled_{n}.fcsim.json"
                if not candidate.exists():
                    return candidate
        return work / f"{name}.fcsim.json"

    def _on_save_as(self) -> None:
        self._sync_project_from_form()
        self.project.primitives = list(self.primitives)
        if self.runner.is_running():
            QMessageBox.warning(
                self,
                "Save As",
                "A simulation is running. Abort it before saving under a new name.",
            )
            return
        initial = str(
            self._current_file_path
            if self._current_file_path
            else self._unsaved_save_path()
        )
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save project as",
            initial,
            "Project (*.fcsim.json)",
        )
        if not path:
            return
        from app.models.project import normalized_project_path, project_file_stem

        # "antenna.fcsim" typed in the dialog came back as
        # "antenna.fcsim.fcsim.json": always <stem>.fcsim.json.
        new_path = normalized_project_path(path)
        if (
            new_path != Path(path)
            and new_path.exists()
            and not (
                self._current_file_path is not None
                and self._same_path(new_path, self._current_file_path)
            )
        ):
            # The dialog confirmed the name as typed, not this one.
            answer = QMessageBox.question(
                self,
                "Save As",
                f"'{new_path.name}' already exists. Replace it?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        if self._current_file_path is not None and self._same_path(
            new_path, self._current_file_path
        ):
            self._on_save()
            return

        project_name = project_file_stem(new_path.name)
        new_root = new_path.parent / (project_name or "project")
        old_store = self._project_store()
        staged = self._staged_run_dir
        new_results: dict = {}
        published: Path | None = None
        old_staging = staged
        status = str(self._staged_run_status or "complete")
        import uuid

        new_project_id = uuid.uuid4().hex
        if staged is not None and Path(staged).is_dir():
            try:
                new_store = ProjectStore(new_root)
                metadata = self._run_metadata()
                metadata["project_id"] = new_project_id
                metadata["project_name"] = project_name or "project"
                published = new_store.publish_copy(
                    staged, kind="run", metadata=metadata
                )
                new_results = self._result_paths_for_run(
                    new_root, published, status
                )
            except Exception as e:  # noqa: BLE001
                QMessageBox.critical(
                    self, "Save As failed", f"Could not copy staged results:\n{e}"
                )
                self._log(f"Save As: staged result copy failed: {e}")
                return
        else:
            new_store = None

        # Only now touch the open project: the old project file and its data
        # folder are left exactly as they were.
        self._current_file_path = new_path
        self.project.name = project_name or self.project.name
        self.project.project_id = new_project_id
        self._project_store_obj = new_store
        self.project.results = new_results
        try:
            saved = self.project.save(new_path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Save As failed", str(e))
            self._log(f"Save As failed: {e}")
            return
        self._ensure_project_dir()
        if old_staging is not None and Path(old_staging).exists():
            try:
                old_store.discard(old_staging)
            except Exception as e:  # noqa: BLE001
                self._log(f"Could not discard old staging {old_staging}: {e}")
        self._staged_run_dir = None
        self._staged_run_status = ""
        self._update_window_title()
        self._mark_project_saved()
        self._log(
            f"Saved As {saved}"
            + (
                f" — staged run copied as {published}"
                if published is not None
                else " — new project starts without results (no staged run)"
            )
        )
        try:
            self.settings.remember_project(saved)
            self.settings.save()
            self._refresh_recent_projects()
        except Exception as e:  # noqa: BLE001
            print("recent projects update failed:", e)
        if published is not None:
            self._load_last_results()
        else:
            # A definition-only Save As must not pick up legacy result files
            # that happen to exist in the new folder.
            self._clear_result_viewers("save as (no staged results)")
            self._mesh_sig = None
            self.sparam_viewer.set_work_dir(self._project_work_dir())
        self._update_run_actions()

    def _object_names_for_dialog(self) -> list[str]:
        names: list[str] = []
        for gf in self.project.geometry_files:
            names.extend(gf.object_names or [])
            if gf.path and Path(gf.path).stem not in names:
                names.append(Path(gf.path).stem)
        for a in self.project.assignments:
            if a.object_name and a.object_name not in names:
                names.append(a.object_name)
        for pr in self.primitives:
            if pr.get("name") and pr["name"] not in names:
                names.append(str(pr["name"]))
        return names

    # ----- per-object Mesh Viewer display (edited in the object dialogs) ----
    def _object_display(self, name: str) -> dict:
        """Mesh Viewer appearance of one object (defaults when none are set)."""
        store = getattr(self.project, "object_display", None)
        raw = store.get(name) if isinstance(store, dict) else None
        return normalize_display(raw)

    def _store_object_display(self, name: str, values: dict | None) -> None:
        """Store the display options of one object and repaint the Mesh Viewer."""
        name = str(name or "").strip()
        if not name:
            return
        if not isinstance(getattr(self.project, "object_display", None), dict):
            self.project.object_display = {}
        self.project.object_display[name] = normalize_display(values)
        viewer = getattr(self, "mesh_viewer", None)
        if viewer is not None:
            try:
                viewer.refresh_view()  # colour / transparency / visibility
            except Exception as e:  # noqa: BLE001 - never block the edit
                print("mesh viewer display refresh failed:", e)

    def _rename_object_display(self, old: str, new: str) -> None:
        """Keep the display settings when an object is renamed."""
        store = getattr(self.project, "object_display", None)
        if not isinstance(store, dict) or not old or not new or old == new:
            return
        if old in store:
            store[new] = store.pop(old)

    def _material_names(self) -> list[str]:
        return [m.name for m in self.project.materials] or ["copper", "substrate", "vacuum"]

    def _on_import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Import FreeCAD geometry (STEP/STL/OBJ/FCStd/manifest)",
            "",
            "CAD / FreeCAD meshes (*.step *.stp *.stl *.obj *.fcstd *.json);;All files (*)",
        )
        if not path:
            return
        self._import_geometry_path(path)

    def _on_import_gerber(self) -> None:
        """Pick a Gerber/Excellon ZIP/file or a fabrication folder."""
        box = QMessageBox(self)
        box.setWindowTitle("Gerber/Excellon importieren")
        box.setText("Gerber-/Excellon-Daten auswählen:")
        box.setInformativeText(
            "Ein vollständiger Fertigungssatz enthält alle Kupferlayer, den "
            "Board-Umriss und die PTH/NPTH-Bohrdateien."
        )
        file_btn = box.addButton(
            "ZIP / Einzeldatei…", QMessageBox.ButtonRole.AcceptRole
        )
        folder_btn = box.addButton("Ordner…", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        clicked = box.clickedButton()
        path = ""
        if clicked is file_btn:
            path, _ = QFileDialog.getOpenFileName(
                self,
                "Gerber/Excellon (ZIP oder Einzeldatei)",
                str(self.settings.work_path()),
                "PCB-Daten (*.zip *.gbr *.ger *.gtl *.gbl *.gts *.gbs "
                "*.gto *.gbo *.gko *.drl *.xln *.nc);;Alle Dateien (*)",
            )
        elif clicked is folder_btn:
            path = QFileDialog.getExistingDirectory(
                self,
                "Gerber-/Excellon-Ordner auswählen",
                str(self.settings.work_path()),
            )
        if path:
            self._import_gerber_path(path)

    def _import_gerber_path(self, path: str) -> None:
        """Inspect, configure stackup, then merge the PCB into the project."""
        from app.freecad_io.gerber_import import (
            apply_gerber_to_project,
            import_gerber_set,
            inspect_gerber_set,
        )
        from app.models.project import GerberSpec
        from app.ui.gerber_import_dialog import GerberStackupDialog

        spec = getattr(self.project, "gerber", None) or GerberSpec()
        inspection = inspect_gerber_set(
            path, board_thickness_mm=float(spec.board_thickness_mm)
        )
        if not inspection.ok:
            message = "\n".join(inspection.warnings) or "Unbekannter Fehler"
            QMessageBox.warning(self, "Gerber-Import", message)
            self._log(f"Gerber import failed: {path}")
            for warning in inspection.warnings:
                self._log(f"WARNING: {warning}")
            return

        dialog = GerberStackupDialog(
            self, self.project, inspection, spec, source=path
        )
        if not dialog.exec():
            return
        spec = dialog.result_spec()

        try:
            result = import_gerber_set(path, spec.import_options())
        except Exception as exc:  # noqa: BLE001 - GUI must report, not crash
            QMessageBox.critical(
                self, "Gerber-Import", f"Import fehlgeschlagen:\n{exc}"
            )
            self._log(f"Gerber import failed: {exc}")
            return
        if not result.ok:
            message = "\n".join(result.warnings) or "Unbekannter Fehler"
            QMessageBox.warning(self, "Gerber-Import", message)
            self._log(f"Gerber import failed: {path}")
            for warning in result.warnings:
                self._log(f"WARNING: {warning}")
            return

        summary = apply_gerber_to_project(self.project, result, path, spec)
        self.primitives = [dict(p) for p in (self.project.primitives or [])]
        self._sync_assignment_materials_to_primitives()
        self._reset_status_bar()
        self._refresh_materials()
        self._refresh_ports()
        self._refresh_tree()

        lines = [
            f"Gerber/Excellon: {Path(path).name}",
            f"Kupferlayer: {result.copper_layer_count}",
            f"Vias: {result.via_count}",
            f"Slots: {result.slot_count}",
            f"Lötstoppmasken: {result.mask_layer_count}",
            f"Primitive: {len(result.primitives)} "
            f"(neu {summary['added']}, ersetzt {summary['replaced']})",
        ]
        for layer in result.layers:
            lines.append(
                f"  {layer['side']}: z={layer['z_mm']:.3f} mm, "
                f"Fläche={layer['area_mm2']:.2f} mm², "
                f"{layer['primitive_count']} Primitive"
            )
        if result.warnings:
            lines.append("")
            lines.extend(f"WARNUNG: {warning}" for warning in result.warnings)
        self.geom_info.setPlainText("\n".join(lines))
        self._log(
            f"Gerber importiert: {path} "
            f"({result.copper_layer_count} Kupferlayer, "
            f"{result.via_count} Vias, {summary['added']} Primitive)"
        )
        for warning in result.warnings:
            self._log(f"WARNING: {warning}")
        if spec.suggest_ports:
            self._suggest_gerber_ports(path, notify_empty=False)

    def _on_suggest_gerber_ports(self) -> None:
        source = str(getattr(getattr(self.project, "gerber", None), "source", "") or "")
        if not source or not Path(source).exists():
            source, _ = QFileDialog.getOpenFileName(
                self,
                "Gerber/Excellon für Port-Vorschläge",
                str(self.settings.work_path()),
                "PCB-Daten (*.zip *.gbr *.ger *.gtl *.gbl *.drl *.xln *.nc);;"
                "Alle Dateien (*)",
            )
            if not source:
                source = QFileDialog.getExistingDirectory(
                    self,
                    "Gerber-/Excellon-Ordner auswählen",
                    str(self.settings.work_path()),
                )
        if source:
            self._suggest_gerber_ports(source)

    def _suggest_gerber_ports(self, path: str, *, notify_empty: bool = True) -> None:
        from app.freecad_io.gerber_ports import suggest_gerber_ports
        from app.freecad_io.kicad_ports import apply_port_candidates
        from app.models.project import GerberSpec
        from app.ui.kicad_ports_dialog import KiCadPortsDialog

        source = Path(path)
        if not source.exists():
            self._log(f"Gerber port suggestions: source not found: {source}")
            return
        spec = getattr(self.project, "gerber", None) or GerberSpec()
        try:
            candidates = suggest_gerber_ports(source, spec.import_options())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(
                self, "Gerber Ports", f"Port-Vorschläge fehlgeschlagen:\n{exc}"
            )
            self._log(f"Gerber port suggestions failed: {exc}")
            return
        if not candidates:
            if notify_empty:
                QMessageBox.information(
                    self,
                    "Gerber Ports",
                    "Keine passenden Port-Kandidaten gefunden.\n\n"
                    "Tipp: Gerber X2 mit Netznamen (RF_IN/RF_OUT/ANT) oder "
                    "eine IPC-356-Netlist mit exportieren. Ohne Netzdaten "
                    "bleibt nur die Boardkanten-Heuristik.",
                )
            self._log("Gerber port suggestions: none found")
            return

        dialog = KiCadPortsDialog(self, candidates)
        if not dialog.exec():
            self._log("Gerber port suggestions cancelled")
            return
        selected = dialog.result_candidates()
        added = apply_port_candidates(self.project, selected)
        self._refresh_ports()
        self._refresh_tree()
        self._log(
            f"Gerber port suggestions: {len(candidates)} found, {added} added "
            f"({len(selected) - added} skipped/duplicate)"
        )
        if added:
            self._log(
                "  Ports: " + ", ".join(p.name for p in self.project.ports[-added:])
            )

    def _on_import_kicad(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "KiCad PCB importieren",
            str(self.settings.work_path()),
            "KiCad PCB (*.kicad_pcb);;Alle Dateien (*)",
        )
        if path:
            self._import_kicad_path(path)

    def _import_kicad_path(self, path: str) -> None:
        """Inspect a native KiCad board, configure, then merge it."""
        from app.freecad_io.kicad_import import (
            apply_kicad_to_project,
            import_kicad_pcb,
            inspect_kicad_pcb,
        )
        from app.models.project import KiCadSpec
        from app.ui.kicad_import_dialog import KiCadImportDialog

        spec = getattr(self.project, "kicad", None) or KiCadSpec()
        inspection = inspect_kicad_pcb(path)
        if not inspection.ok:
            message = "\n".join(inspection.warnings) or "Unbekannter Fehler"
            QMessageBox.warning(self, "KiCad-Import", message)
            self._log(f"KiCad import failed: {path}")
            for warning in inspection.warnings:
                self._log(f"WARNING: {warning}")
            return

        dialog = KiCadImportDialog(self, self.project, inspection, spec)
        if not dialog.exec():
            return
        spec = dialog.result_spec()

        try:
            mesh_dir = self.settings.work_path() / "imported" / Path(path).stem
            result = import_kicad_pcb(
                path, spec.import_options(), mesh_dir=mesh_dir
            )
        except Exception as exc:  # noqa: BLE001 - GUI must report, not crash
            QMessageBox.critical(
                self, "KiCad-Import", f"Import fehlgeschlagen:\n{exc}"
            )
            self._log(f"KiCad import failed: {exc}")
            return
        if not result.ok:
            message = "\n".join(result.warnings) or "Unbekannter Fehler"
            QMessageBox.warning(self, "KiCad-Import", message)
            self._log(f"KiCad import failed: {path}")
            for warning in result.warnings:
                self._log(f"WARNING: {warning}")
            return

        summary = apply_kicad_to_project(self.project, result, path, spec)
        self.primitives = [dict(p) for p in (self.project.primitives or [])]
        self._sync_assignment_materials_to_primitives()
        self._reset_status_bar()
        self._refresh_materials()
        self._refresh_ports()
        self._refresh_tree()

        lines = [
            f"KiCad PCB: {Path(path).name}",
            f"Kupferlayer: {len(result.layers)}",
            f"Vias: {result.via_count}",
            f"PTH-Pad-Bohrungen: {result.pad_barrel_count}",
            f"Pads: {result.pad_count}, Tracks: {result.track_count}, "
            f"Zonen: {result.zone_count}",
            f"Primitive: {len(result.primitives)} "
            f"(neu {summary['added']}, ersetzt {summary['replaced']})",
        ]
        for layer in result.layers:
            lines.append(
                f"  {layer['name']}: z={layer['z_mm']:.3f} mm, "
                f"Fläche={layer['area_mm2']:.2f} mm², "
                f"{layer['primitive_count']} Primitive"
            )
        if result.warnings:
            lines.append("")
            lines.extend(f"WARNUNG: {warning}" for warning in result.warnings)
        self.geom_info.setPlainText("\n".join(lines))
        self._log(
            f"KiCad importiert: {path} "
            f"({len(result.layers)} Kupferlayer, {result.via_count} Vias, "
            f"{summary['added']} Primitive)"
        )
        for warning in result.warnings:
            self._log(f"WARNING: {warning}")
        if spec.suggest_ports:
            self._suggest_kicad_ports(path, notify_empty=False)

    def _on_import_cst(self) -> None:
        """Pick a native .cst project, or a CST export package folder, manifest.json or ZIP."""
        box = QMessageBox(self)
        box.setWindowTitle("Import CST Studio")
        box.setText("Choose a CST project or export package:")
        box.setInformativeText(
            "A native .cst project (CST 2020 or later) is read directly; its "
            "STEP geometry is tessellated with FreeCAD. Alternatively, a folder "
            "or ZIP with manifest.json and one STL per solid."
        )
        cst_btn = box.addButton(
            ".cst project\u2026", QMessageBox.ButtonRole.AcceptRole
        )
        file_btn = box.addButton(
            "ZIP / manifest.json\u2026", QMessageBox.ButtonRole.AcceptRole
        )
        folder_btn = box.addButton("Ordner\u2026", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        clicked = box.clickedButton()
        path = ""
        if clicked is cst_btn:
            path, _ = QFileDialog.getOpenFileName(
                self,
                "CST project (.cst)",
                str(self.settings.work_path()),
                "CST project (*.cst);;All files (*)",
            )
        elif clicked is file_btn:
            path, _ = QFileDialog.getOpenFileName(
                self,
                "CST-Exportpaket (ZIP oder manifest.json)",
                str(self.settings.work_path()),
                "CST-Exportpaket (*.zip *.json);;Alle Dateien (*)",
            )
        elif clicked is folder_btn:
            path = QFileDialog.getExistingDirectory(
                self,
                "CST-Exportpaket-Ordner auswählen",
                str(self.settings.work_path()),
            )
        if path:
            self._import_cst_path(path)

    def _import_cst_path(self, path: str) -> None:
        """Inspect, configure and merge a CST export package."""
        from app.freecad_io.cst_import import (
            apply_cst_to_project,
            import_cst_package,
            inspect_cst_package,
        )
        from app.models.project import CstSpec
        from app.ui.cst_import_dialog import CstImportDialog

        spec = getattr(self.project, "cst", None) or CstSpec()
        work_root = self.settings.work_path() / "imported"
        native = Path(path).suffix.lower() == ".cst"
        if native:
            self._log(
                f"CST: reading native project {Path(path).name} "
                "(FreeCAD tessellates the STEP geometry)\u2026"
            )
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            QApplication.processEvents()
        try:
            inspection = inspect_cst_package(
                path,
                work_dir=work_root / "cst_packages",
                freecad_cmd=self.settings.freecad_cmd,
            )
        except Exception as exc:  # noqa: BLE001 - GUI must report, not crash
            QMessageBox.critical(
                self, "CST-Import", f"Paket konnte nicht gelesen werden:\n{exc}"
            )
            self._log(f"CST import failed: {exc}")
            return
        finally:
            if native:
                QApplication.restoreOverrideCursor()
        if not inspection.ok:
            message = "\n".join(inspection.warnings) or "Unbekannter Fehler"
            QMessageBox.warning(self, "CST-Import", message)
            self._log(f"CST import failed: {path}")
            for warning in inspection.warnings:
                self._log(f"WARNING: {warning}")
            return

        dialog = CstImportDialog(
            self,
            self.project,
            inspection,
            spec,
            source=path,
            target_unit=str(self.project.mesh.drawing_unit or "mm"),
        )
        if not dialog.exec():
            return
        spec = dialog.result_spec()

        try:
            package_name = Path(inspection.root).name or Path(path).stem
            mesh_dir = work_root / f"{package_name}_cst_meshes"
            result = import_cst_package(
                inspection,
                spec.import_options(
                    target_unit=str(self.project.mesh.drawing_unit or "mm")
                ),
                out_dir=mesh_dir,
            )
        except Exception as exc:  # noqa: BLE001 - GUI must report, not crash
            QMessageBox.critical(
                self, "CST-Import", f"Import fehlgeschlagen:\n{exc}"
            )
            self._log(f"CST import failed: {exc}")
            return
        if not result.ok:
            message = "\n".join(result.warnings) or "Unbekannter Fehler"
            QMessageBox.warning(self, "CST-Import", message)
            self._log(f"CST import failed: {path}")
            for warning in result.warnings:
                self._log(f"WARNING: {warning}")
            return

        # A manifest.json and its containing folder are the same package for
        # re-import purposes; keep one stable source key.
        source_key = path
        if Path(path).is_file() and Path(path).suffix.lower() == ".json":
            source_key = str(inspection.root)
        summary = apply_cst_to_project(self.project, result, source_key, spec)
        self.primitives = [dict(p) for p in (self.project.primitives or [])]
        self._sync_assignment_materials_to_primitives()
        self._reset_status_bar()
        self._refresh_materials()
        self._refresh_ports()
        self._refresh_tree()
        if spec.include_frequency:
            self._sync_form_from_project()

        frequency = result.frequency
        freq_text = (
            f"{frequency.start_hz / 1e9:g} \u2013 "
            f"{frequency.stop_hz / 1e9:g} GHz"
            if frequency is not None
            else "unver\u00e4ndert"
        )
        lines = [
            f"CST Studio Paket: {Path(path).name}",
            f"Projekt: {inspection.project_name or Path(path).stem}",
            f"Geometrie: {result.object_count} Objekte "
            f"(neu {summary['added']}, ersetzt {summary['replaced']})",
            f"Materialien: {len(result.materials)} "
            f"(neu {summary['materials_added']})",
            f"Ports: {len(result.ports)} "
            f"(neu {summary['ports_added']}, ersetzt {summary['ports_replaced']})",
            f"Frequenz: {freq_text}",
            f"R\u00e4nder: "
            + (", ".join(f"{k}={v}" for k, v in sorted(result.boundaries.items()))
               or "unver\u00e4ndert"),
            (
                "Randabst\u00e4nde: "
                + ", ".join(f"{v:g}" for v in result.air_margin)
                + f" {self.project.mesh.drawing_unit}"
                if len(result.air_margin) == 6
                else "Randabst\u00e4nde: Projektwert beibehalten"
            ),
            f"Ziel-Einheit: {self.project.mesh.drawing_unit}",
        ]
        if result.warnings:
            lines.append("")
            lines.extend(f"WARNUNG: {warning}" for warning in result.warnings)
        self.geom_info.setPlainText("\n".join(lines))
        self._log(
            f"CST importiert: {path} ({result.object_count} Objekte, "
            f"{len(result.ports)} Ports, {summary['added']} Primitive)"
        )
        for warning in result.warnings:
            self._log(f"WARNING: {warning}")

    def _on_import_solidcraft(self) -> None:
        """Pick a Solidcraft handoff folder, manifest or ZIP."""
        box = QMessageBox(self)
        box.setWindowTitle("Solidcraft-Paket importieren")
        box.setText("Solidcraft-Handoff-Paket auswählen:")
        box.setInformativeText(
            "Erwartet wird ein Ordner, eine solidcraft_openems.json oder ein "
            "ZIP mit Manifest und STL/Snapshot/STEP."
        )
        file_btn = box.addButton(
            "ZIP / Manifest\u2026", QMessageBox.ButtonRole.AcceptRole
        )
        folder_btn = box.addButton("Ordner\u2026", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        clicked = box.clickedButton()
        path = ""
        if clicked is file_btn:
            path, _ = QFileDialog.getOpenFileName(
                self,
                "Solidcraft-Paket (ZIP oder Manifest)",
                str(self.settings.work_path()),
                "Solidcraft-Paket (*.zip *.json);;Alle Dateien (*)",
            )
        elif clicked is folder_btn:
            path = QFileDialog.getExistingDirectory(
                self,
                "Solidcraft-Paket-Ordner auswählen",
                str(self.settings.work_path()),
            )
        if path:
            self._import_solidcraft_path(path)

    def _import_solidcraft_path(self, path: str) -> None:
        """Inspect, configure and merge a Solidcraft handoff package."""
        from app.freecad_io.solidcraft_import import (
            apply_solidcraft_to_project,
            import_solidcraft_package,
            inspect_solidcraft_package,
        )
        from app.models.project import SolidcraftSpec
        from app.ui.solidcraft_import_dialog import SolidcraftImportDialog

        work_root = self.settings.work_path() / "imported"
        try:
            inspection = inspect_solidcraft_package(
                path, work_dir=work_root / "solidcraft_packages"
            )
        except Exception as exc:  # noqa: BLE001 - GUI must report, not crash
            QMessageBox.critical(
                self,
                "Solidcraft-Import",
                f"Paket konnte nicht gelesen werden:\n{exc}",
            )
            self._log(f"Solidcraft import failed: {exc}")
            return
        if not inspection.ok:
            message = "\n".join(inspection.errors or inspection.warnings)
            QMessageBox.warning(self, "Solidcraft-Import", message)
            self._log(f"Solidcraft import failed: {path}")
            for warning in inspection.errors:
                self._log(f"ERROR: {warning}")
            return

        spec = getattr(self.project, "solidcraft", None) or SolidcraftSpec()
        if not spec.material_map:
            spec.material_map = dict(
                getattr(self.settings, "solidcraft_material_map", {}) or {}
            )
        dialog = SolidcraftImportDialog(
            self,
            self.project,
            inspection,
            spec,
            source=path,
        )
        if not dialog.exec():
            return
        options = dialog.result_options()
        if options.import_mode == "replace_all":
            answer = QMessageBox.question(
                self,
                "Solidcraft-Import",
                "Replace all ersetzt alle vorhandenen Bodies und Ports. "
                "Fortfahren?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        package_name = Path(inspection.root).name or Path(path).stem
        mesh_dir = work_root / f"{package_name}_solidcraft_meshes"
        try:
            result = import_solidcraft_package(
                self.project,
                inspection,
                options,
                mesh_dir=mesh_dir,
                freecad_cmd=str(self.settings.freecad_cmd or ""),
            )
        except Exception as exc:  # noqa: BLE001 - GUI must report, not crash
            QMessageBox.critical(
                self,
                "Solidcraft-Import",
                f"Import fehlgeschlagen:\n{exc}",
            )
            self._log(f"Solidcraft import failed: {exc}")
            return
        if not result.ok:
            message = "\n".join(result.warnings) or "Unbekannter Fehler"
            QMessageBox.warning(self, "Solidcraft-Import", message)
            self._log(f"Solidcraft import failed: {path}")
            for warning in result.warnings:
                self._log(f"WARNING: {warning}")
            return

        summary = apply_solidcraft_to_project(self.project, result)
        self.primitives = [dict(p) for p in (self.project.primitives or [])]
        self._sync_assignment_materials_to_primitives()
        self._reset_status_bar()
        self._refresh_materials()
        self._refresh_ports()
        self._refresh_tree()
        self._sync_form_from_project()
        if options.material_map:
            remembered = dict(
                getattr(self.settings, "solidcraft_material_map", {}) or {}
            )
            remembered.update(options.material_map)
            self.settings.solidcraft_material_map = remembered
            try:
                self.settings.save()
            except Exception as exc:  # noqa: BLE001 - import already succeeded
                self._log(f"Solidcraft material mapping not saved: {exc}")

        frequency = inspection.frequency or {}
        freq_text = "unverändert"
        try:
            start_hz = float(frequency.get("start_hz", 0.0))
            stop_hz = float(frequency.get("stop_hz", 0.0))
            if start_hz > 0.0 and stop_hz > start_hz:
                freq_text = f"{start_hz / 1e9:g} – {stop_hz / 1e9:g} GHz"
        except (TypeError, ValueError):
            pass
        lines = [
            f"Solidcraft-Paket: {Path(path).name}",
            f"Geometrie: {len(result.object_names)} Bodies "
            f"(neu {summary.get('added', 0)}, ersetzt {summary.get('replaced', 0)})",
            f"Materialien: {len(result.materials)} "
            f"(neu {summary.get('materials_added', 0)})",
            f"Ports: {len(result.ports)} "
            f"(neu {summary.get('ports_added', 0)}, ersetzt {summary.get('ports_replaced', 0)})",
            f"Frequenz: {freq_text}",
            f"Geometriemodus: {inspection.geometry.get('mode', '?')}",
        ]
        if result.warnings:
            lines.append("")
            lines.extend(f"WARNUNG: {warning}" for warning in result.warnings)
        self.geom_info.setPlainText("\n".join(lines))
        self._log(
            f"Solidcraft importiert: {path} ({len(result.object_names)} Bodies, "
            f"{len(result.ports)} Ports, {summary.get('added', 0)} Primitive)"
        )
        for warning in result.warnings:
            self._log(f"WARNING: {warning}")

    def _on_suggest_kicad_ports(self) -> None:
        source = str(getattr(getattr(self.project, "kicad", None), "source", "") or "")
        if not source or not Path(source).exists():
            source, _ = QFileDialog.getOpenFileName(
                self,
                "KiCad PCB für Port-Vorschläge",
                str(self.settings.work_path()),
                "KiCad PCB (*.kicad_pcb);;Alle Dateien (*)",
            )
        if source:
            self._suggest_kicad_ports(source)

    def _suggest_kicad_ports(self, path: str, *, notify_empty: bool = True) -> None:
        from app.freecad_io.kicad_ports import (
            apply_port_candidates,
            suggest_kicad_ports,
        )
        from app.models.project import KiCadSpec
        from app.ui.kicad_ports_dialog import KiCadPortsDialog

        source = Path(path)
        if not source.exists():
            self._log(f"KiCad port suggestions: file not found: {source}")
            return
        spec = getattr(self.project, "kicad", None) or KiCadSpec()
        try:
            candidates = suggest_kicad_ports(source, spec.import_options())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(
                self, "KiCad Ports", f"Port-Vorschläge fehlgeschlagen:\n{exc}"
            )
            self._log(f"KiCad port suggestions failed: {exc}")
            return
        if not candidates:
            if notify_empty:
                QMessageBox.information(
                    self,
                    "KiCad Ports",
                    "Keine passenden Port-Kandidaten gefunden.\n\n"
                    "Tipp: Netze wie RF_IN / RF_OUT / ANT oder Footprint-Properties "
                    "openems_port / openems_port_type setzen.",
                )
            self._log("KiCad port suggestions: none found")
            return

        dialog = KiCadPortsDialog(self, candidates)
        if not dialog.exec():
            self._log("KiCad port suggestions cancelled")
            return
        selected = dialog.result_candidates()
        added = apply_port_candidates(self.project, selected)
        self._refresh_ports()
        self._refresh_tree()
        self._log(
            f"KiCad port suggestions: {len(candidates)} found, {added} added "
            f"({len(selected) - added} skipped/duplicate)"
        )
        if added:
            self._log(
                "  Ports: " + ", ".join(p.name for p in self.project.ports[-added:])
            )

    def _on_freecad(self) -> None:
        """Launch FreeCAD GUI or export FCStd/STEP → openEMS meshes."""
        from app.ui.freecad_tools import FreeCADToolsDialog

        work = self.settings.work_path()
        default_src = ""
        for gf in self.project.geometry_files:
            if gf.path and Path(gf.path).exists():
                default_src = gf.path
                break
        if not default_src:
            yagi = work / "yagi_antenna" / "yagi_2p45.step"
            if yagi.exists():
                default_src = str(yagi)

        dlg = FreeCADToolsDialog(
            self,
            freecad_cmd=self.settings.freecad_cmd,
            freecad_gui=getattr(self.settings, "freecad_gui", ""),
            work_dir=str(work),
            default_source=default_src,
        )
        if not dlg.exec():
            return
        if dlg.last_action == "launch":
            self._log(dlg.status.text() or "FreeCAD launched")
            self._log(
                "FreeCAD: draw solids (clear names) → File → Export → STEP "
                "(or save FCStd), then use FreeCAD… → Export CAD…"
            )
            return
        if dlg.last_action == "export":
            self._log(f"FreeCAD export done: {dlg.result_out_dir}")
            self._log(dlg.status.text())
            src = dlg.result_source
            if dlg.result_import and src:
                self._log(f"Importing FreeCAD export into project: {src}")
                self._import_geometry_path(src)
            elif src:
                self._log(
                    f"Export ready (import skipped). Use Import Geometry… for: {src}"
                )

    def _on_open_mesh2freecad_params(self) -> None:
        """Edit the project's Mesh2FreeCAD export options."""
        from app.ui.mesh2freecad_params import Mesh2FreeCADParamsDialog

        self._sync_project_from_form()
        dlg = Mesh2FreeCADParamsDialog(self, self.project)
        accepted = bool(dlg.exec())
        if not accepted:
            return
        spec = self.project.mesh2freecad
        self._log(
            "Mesh2FreeCAD parameters: "
            f"type={spec.fcstd_object_type}, step={spec.export_step}, "
            f"voxel_grid={spec.voxel_grid} ({spec.voxel_grid_mode}), "
            f"sheets={spec.include_sheets}, ports={spec.export_ports}, "
            f"keep_temp={spec.keep_temp} (stored in the project file)"
        )

    def _on_mesh2freecad(self) -> None:
        """Open the built mesh as discretised geometry in the FreeCAD GUI.

        The export runs through the integrated discretised exporter: one
        mesh-cell solid per object (cell-centre rule), optionally a STEP file
        and the OpenEMS cell wireframe. Everything is written to a temporary
        folder which is removed when FreeCAD (or VisualopenEMS) closes.
        """
        from app.freecad_io.mesh2freecad import Mesh2FreeCADOptions, export_and_open

        csx = self.mesh_viewer.current_csx()
        if csx is None:
            QMessageBox.information(
                self,
                "Mesh2FreeCAD",
                "No mesh loaded — build the mesh first (Mesh → Build Mesh).",
            )
            return
        if getattr(self.project.mesh, "is_cylindrical", False):
            QMessageBox.information(
                self,
                "Mesh2FreeCAD",
                "Mesh2FreeCAD supports Cartesian meshes only.\n\n"
                "The discretised cell export needs an x/y/z grid.",
            )
            return
        prims = self.primitives or (self.project.primitives or [])
        if not prims:
            QMessageBox.information(
                self,
                "Mesh2FreeCAD",
                "No geometry to export. Import a CAD file or add primitives first.",
            )
            return

        spec = self.project.mesh2freecad
        options = Mesh2FreeCADOptions(
            export_step=bool(spec.export_step),
            fcstd_object_type=str(spec.fcstd_object_type),
            voxel_grid=bool(spec.voxel_grid),
            voxel_grid_mode=str(spec.voxel_grid_mode),
            include_sheets=bool(spec.include_sheets),
            export_ports=bool(spec.export_ports),
            keep_temp=bool(spec.keep_temp),
        )
        name = "".join(
            c if c not in '<>:"/\\|?*' else "_"
            for c in (str(self.project.name or "project").strip() or "project")
        )
        self._log(f"Mesh2FreeCAD: exporting mesh to a temporary FreeCAD document…")
        last_pct = [-1]

        def _progress(pct: int, msg: str) -> None:
            if pct >= 0:
                if pct >= last_pct[0] + 5:
                    last_pct[0] = pct
                    self._log(f"Mesh2FreeCAD: {pct}% {msg}")
            elif msg:
                self._log(f"Mesh2FreeCAD: {msg}")
            QApplication.processEvents()

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        QApplication.processEvents()
        try:
            result = export_and_open(
                self.project,
                prims,
                csx,
                options=options,
                freecad_cmd=self.settings.freecad_cmd,
                freecad_gui=self.settings.freecad_gui,
                name=name,
                progress=_progress,
            )
        except Exception as e:  # noqa: BLE001 — an export must never kill the app
            result = None
            self._log(f"Mesh2FreeCAD failed: {type(e).__name__}: {e}")
        finally:
            QApplication.restoreOverrideCursor()

        if result is None:
            QMessageBox.warning(
                self, "Mesh2FreeCAD", "Mesh2FreeCAD failed — see the log."
            )
            return
        for warning in result.warnings:
            self._log(f"Mesh2FreeCAD: {warning}")
        if result.log.strip():
            self._log(result.log.strip())
        if result.ok:
            self._log(f"Mesh2FreeCAD: {result.message}")
            return
        self._log(f"Mesh2FreeCAD failed: {result.message}")
        QMessageBox.warning(self, "Mesh2FreeCAD", result.message)

    def _on_export_mesh_edits(self) -> None:
        """Export the Mesh Editor's manual lines for the P0 study XML."""
        default_dir = self._project_work_dir()
        self.mesh_viewer.export_mesh_edits(default_dir=default_dir)

    def _on_import_mesh_edits(self) -> None:
        """Import P0 gap-refine suggestions as manual Mesh Editor lines."""
        default_dir = self._project_work_dir()
        self.mesh_viewer.import_mesh_edits(default_dir=default_dir)

    def _on_export_grid(self) -> None:
        """Write the current FDTD grid lines as JSON (mm) for another solver.

        The Mesh Viewer holds the mesh that was actually built, so exporting from
        there means the file matches what openEMS would run — not a re-derived
        estimate.
        """
        from app.meshing.grid_export import export_grid_json
        from app.meshing.preview import get_sim_area, mesh_lines_from_csx

        csx = self.mesh_viewer.current_csx()
        if csx is None:
            QMessageBox.information(
                self, "Export grid", "No mesh loaded — build the mesh first."
            )
            return
        lines = mesh_lines_from_csx(csx)
        if not any(len(v) for v in lines.values()):
            QMessageBox.information(
                self, "Export grid", "The grid has no lines yet — build the mesh first."
            )
            return

        default = self._project_work_dir() / f"{self.project.name or 'project'}_grid.json"
        path, _ = QFileDialog.getSaveFileName(
            self, "Export grid (JSON)", str(default), "JSON (*.json)"
        )
        if not path:
            return
        out = Path(path)
        if out.suffix.lower() != ".json":
            out = out.with_suffix(".json")
        try:
            written = export_grid_json(
                lines,
                out,
                unit=self.project.mesh.drawing_unit,
                coord_system=(
                    "cylindrical" if self.project.mesh.is_cylindrical else "cartesian"
                ),
                domain=get_sim_area(csx),
            )
        except Exception as e:  # noqa: BLE001 — an export must never kill the app
            self._log(f"Grid export failed: {e}")
            QMessageBox.warning(self, "Export grid", f"Export failed:\n{e}")
            return
        cells = " x ".join(str(max(0, len(lines.get(k, [])) - 1)) for k in "xyz")
        self._log(f"Grid written: {written} ({cells} cells, mm)")

    def _on_export_step(self) -> None:
        """Export the current geometry as a STEP file in mm for CAD / CST.

        The geometry is the *effective* primitive list — the same one the
        simulation script builds — so the STEP file shows exactly what openEMS
        would simulate: boxes, cylinders, spheres, extruded polygons and
        imported meshes, with the project's drawing unit converted to mm.
        """
        from app.freecad_io.step_export import export_step

        work = self.settings.work_path()
        self._prepare_run_state(work)  # patch-preset fallback + "no geometry" warning
        prims = self.primitives or (self.project.primitives or [])
        if not prims:
            QMessageBox.information(
                self,
                "Export STEP",
                "No geometry to export.\n\n"
                "Import a CAD file (Import Geometry… / FreeCAD…) or add "
                "primitives first.",
            )
            return

        default = work / f"{self.project.name or 'project'}.step"
        path, _ = QFileDialog.getSaveFileName(
            self, "Export STEP", str(default), "STEP (*.step *.stp)"
        )
        if not path:
            return
        out = Path(path)
        if out.suffix.lower() not in {".step", ".stp"}:
            out = out.with_suffix(".step")

        self._log(f"Exporting STEP (FreeCADCmd): {out}")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        QApplication.processEvents()
        try:
            ok, log, warnings = export_step(
                prims,
                out,
                unit=self.project.mesh.drawing_unit,
                freecad_cmd=self.settings.freecad_cmd,
            )
        except Exception as e:  # noqa: BLE001 — an export must never kill the app
            ok, log, warnings = False, f"{type(e).__name__}: {e}", []
        finally:
            QApplication.restoreOverrideCursor()

        for w in warnings:
            self._log(f"STEP export: {w}")
        if ok:
            self._log(f"STEP written: {out} ({out.stat().st_size} bytes)")
            return
        self._log(f"STEP export failed:\n{log[-1500:]}")
        QMessageBox.warning(
            self, "Export STEP", f"Export failed:\n\n{log[-1500:] or 'unknown error'}"
        )

    def _on_export_solidcraft(self) -> None:
        """Write a parametric Solidcraft package (primitives only)."""
        from app.freecad_io.solidcraft_export import export_primitive_package

        work = self.settings.work_path()
        self._prepare_run_state(work)
        if not (self.primitives or self.project.primitives):
            QMessageBox.information(
                self,
                "Export Solidcraft",
                "No geometry to export. Add box/cylinder/sphere primitives first.",
            )
            return
        default = work / f"{self.project.name or 'project'}_solidcraft"
        folder = QFileDialog.getExistingDirectory(
            self,
            "Solidcraft-Paket exportieren",
            str(default.parent),
        )
        if not folder:
            return
        out = Path(folder) / default.name
        self._log(f"Exporting Solidcraft primitive package: {out}")
        try:
            manifest, script, warnings, exported = export_primitive_package(
                self.project,
                out,
                primitives=self.primitives or self.project.primitives,
            )
        except Exception as exc:  # noqa: BLE001 - export must not kill the app
            QMessageBox.warning(
                self, "Export Solidcraft", f"Export failed:\n\n{exc}"
            )
            self._log(f"Solidcraft export failed: {exc}")
            return
        for warning in warnings:
            self._log(f"Solidcraft export: {warning}")
        self._log(
            f"Solidcraft package written: {manifest} + {script} "
            f"({len(exported)} primitives)"
        )
        message = (
            f"Paket geschrieben:\n{manifest}\n{script}\n\n"
            f"{len(exported)} Box/Zylinder/Kugel-Primitive."
        )
        if warnings:
            message += "\n\nWarnungen:\n" + "\n".join(warnings[:10])
        QMessageBox.information(self, "Export Solidcraft", message)

    def _import_geometry_path(self, path: str) -> None:
        import json as _json
        import numpy as np

        from app.freecad_io.freecad_mesh import tessellate_cad_to_meshes
        from app.freecad_io.port_marks import find_manifest_ports, parse_ports_payload, ports_to_port_defs
        from app.models.project import GeometryFile

        fmt = Path(path).suffix.lower().lstrip(".")
        if not fmt and Path(path).is_dir():
            # FreeCAD export folder (stl/ with per-object meshes)
            fmt = "stl"
        obj_dir = self.settings.work_path() / "imported" / Path(path).stem
        obj_dir.mkdir(parents=True, exist_ok=True)
        object_names: list[str] = []
        mesh_paths: list[str] = []
        lines: list[str] = []
        warnings: list[str] = []
        freecad_ports: list = []

        imported_meshes: list = []
        if fmt in {"step", "stp", "fcstd"}:
            # FreeCAD BREP → triangle meshes for openEMS
            lines.append(
                f"Tessellating FreeCAD CAD ({fmt}) via FreeCADCmd → {obj_dir}"
            )
            mesh_result = tessellate_cad_to_meshes(
                path,
                freecad_cmd=self.settings.freecad_cmd,
                out_dir=obj_dir,
            )
            warnings.extend(mesh_result.warnings)
            imported_meshes = mesh_result.objects
            freecad_ports = list(getattr(mesh_result, "ports", None) or [])
            if not mesh_result.ok:
                lines.append("ERROR: FreeCAD tessellation failed — check FreeCADCmd in Settings.")
                for w in mesh_result.warnings:
                    lines.append(f"WARNING: {w}")
        else:
            # STL/OBJ/manifest/folder: read FreeCAD mesh objects directly
            from app.freecad_io.stl_import import load_stl_meshes

            mesh_res = load_stl_meshes(path, out_dir=obj_dir)
            warnings.extend(mesh_res.warnings)
            if mesh_res.objects:
                lines.append(
                    f"FreeCAD meshes ({len(mesh_res.objects)} objects) → {obj_dir}"
                )
                imported_meshes = list(mesh_res.objects)
            else:
                # fallback: single mesh file / CAD bounds via importer
                result = load_geometry_file(
                    path,
                    freecad_cmd=self.settings.freecad_cmd,
                    work_dir=obj_dir,
                )
                warnings.extend(result.warnings)
                for o in result.objects:
                    tris = getattr(o, "triangles", None)
                    npy = ""
                    stl = ""
                    if tris is not None and len(tris):
                        npy_path = obj_dir / f"{o.name}.npy"
                        stl_path = obj_dir / f"{o.name}.stl"
                        np.save(str(npy_path), tris)
                        npy = str(npy_path)
                        stl = str(stl_path)
                        # also write binary STL for external tools
                        try:
                            n = len(tris)
                            import struct

                            with open(stl_path, "wb") as f:
                                f.write(b"stl".ljust(80, b" ")[:80])
                                f.write(struct.pack("<I", n))
                                for t in tris:
                                    f.write(struct.pack("<3f", 0.0, 0.0, 0.0))
                                    for p in t:
                                        f.write(struct.pack("<3f", float(p[0]), float(p[1]), float(p[2])))
                                    f.write(struct.pack("<H", 0))
                        except Exception:
                            pass

                    class _M:
                        pass

                    m = _M()
                    m.name = o.name
                    m.format = o.format
                    m.source_path = o.path
                    m.npy_path = npy
                    m.stl_path = stl
                    m.bounds_min = o.bounds_min
                    m.bounds_max = o.bounds_max
                    m.triangle_count = int(len(tris)) if tris is not None else 0
                    m.notes = o.notes
                    imported_meshes.append(m)

        for m in imported_meshes:
            name = m.name
            object_names.append(name)
            bmin = m.bounds_min
            bmax = m.bounds_max
            pd = getattr(m, "primitive", None)
            if pd is not None:
                lines.append(
                    f"{name} [{m.format}] analytic={pd.get('kind', '?')} "
                    f"bounds={bmin}..{bmax}"
                )
            else:
                lines.append(
                    f"{name} [{m.format}] triangles={getattr(m, 'triangle_count', 0)} "
                    f"bounds={bmin}..{bmax}"
                )

            # Re-import: refresh a primitive that came from this same source
            # file (legacy entries without source_file match on kind=stl).
            dup = next(
                (
                    i
                    for i, pr in enumerate(self.primitives)
                    if pr.get("name") == name
                    and (
                        pr.get("source_file") == path
                        or (not pr.get("source_file") and pr.get("kind") == "stl")
                    )
                ),
                None,
            )
            # Material/priority: existing assignment (preset/manual) wins, then
            # the material already on a re-imported primitive (persists across
            # re-imports), then the copper PEC default.
            assign = next(
                (a for a in self.project.assignments if a.object_name == name), None
            )
            if assign is not None and assign.role != "ignore":
                mat = assign.material or (
                    "copper" if assign.role in ("pec", "conducting_sheet") else ""
                )
                pri = int(assign.priority)
            elif dup is not None:
                mat = self.primitives[dup].get("material") or "copper"
                pri = int(self.primitives[dup].get("priority", 10))
            else:
                mat, pri = "copper", 10

            if pd is not None:
                # Native openEMS primitive (box/cylinder/sphere/polygon) —
                # exact geometry, no STL. No auto-assignment: assignments are
                # created from presets or manually, so a re-import keeps the
                # user's material choices instead of re-adding copper rows.
                prim = {"kind": str(pd.get("kind") or ""), "name": name}
                for key, val in pd.items():
                    if key != "kind":
                        prim[key] = val
                # bbox start/stop for the viewer slice rect (sphere/polygon
                # params themselves carry no bbox)
                prim.setdefault("start", list(bmin) if bmin else [0, 0, 0])
                prim.setdefault("stop", list(bmax) if bmax else [0, 0, 0])
                prim["material"] = mat
                prim["priority"] = pri
                prim["source_format"] = getattr(m, "format", "") or fmt
                prim["source_file"] = path
                if dup is None:
                    self.primitives.append(prim)
                else:
                    # re-import: replace in place (an old stl prim of this
                    # object gets upgraded to the analytic primitive)
                    self.primitives[dup] = prim
                    lines.append(f"updated existing mesh primitive: {name}")
                continue

            mesh_path = ""
            npy = getattr(m, "npy_path", "") or ""
            if npy and Path(npy).exists():
                mesh_path = npy
                mesh_paths.append(mesh_path)
            elif getattr(m, "stl_path", "") and Path(m.stl_path).exists():
                # load stl → npy for CSX.AddMesh
                tris = None
                try:
                    from app.freecad_io.freecad_mesh import load_stl_or_obj_triangles

                    tris = load_stl_or_obj_triangles(m.stl_path)
                except Exception:
                    tris = None
                if tris is not None and len(tris):
                    npy_path = obj_dir / f"{name}.npy"
                    np.save(str(npy_path), tris)
                    mesh_path = str(npy_path)
                    mesh_paths.append(mesh_path)

            if mesh_path:
                stl_out = ""
                if getattr(m, "stl_path", "") and Path(m.stl_path).exists():
                    stl_out = str(m.stl_path)
                else:
                    stl_candidate = obj_dir / f"{name}.stl"
                    if stl_candidate.exists():
                        stl_out = str(stl_candidate)
                prim = {
                    "kind": "stl",
                    "name": name,
                    "material": mat,
                    "priority": pri,
                    "path": mesh_path,
                    "mesh_path": mesh_path,
                    "stl_path": stl_out,
                    "start": list(bmin) if bmin else [0, 0, 0],
                    "stop": list(bmax) if bmax else [0, 0, 0],
                    "source_format": getattr(m, "format", "") or fmt,
                    "source_file": path,
                }
                if dup is None:
                    self.primitives.append(prim)
                else:
                    # re-import: refresh mesh in place
                    self.primitives[dup] = {**self.primitives[dup], **prim}
                    lines.append(f"updated existing mesh primitive: {name}")
            else:
                warnings.append(f"No simulation mesh for {name} (no triangles)")

        # --- FreeCAD port marks → PortDef (Settings → port defaults) ---
        port_defaults = self.settings.port_defaults()
        if not freecad_ports:
            # STEP import may sit next to openems_export.json
            for cand in (
                Path(path).parent / "openems_export.json",
                obj_dir / "openems_export.json",
            ):
                freecad_ports = find_manifest_ports(str(cand), port_defaults)
                if freecad_ports:
                    lines.append(f"Ports from manifest: {cand}")
                    break
        if freecad_ports:
            new_defs = ports_to_port_defs(
                parse_ports_payload(freecad_ports, port_defaults),
                port_defaults,
            )
            existing = {p.name.lower() for p in self.project.ports}
            added = 0
            for pd in new_defs:
                if pd.name.lower() in existing:
                    continue
                self.project.ports.append(pd)
                existing.add(pd.name.lower())
                added += 1
            lines.append(
                f"FreeCAD ports detected: {len(new_defs)} (added {added}); "
                f"defaults type={port_defaults.get('type')} "
                f"R={port_defaults.get('resistance')} "
                f"excite={port_defaults.get('excite_port')}"
            )
            self._log(
                f"FreeCAD ports detected: {len(new_defs)} (added {added}) "
                f"[defaults type={port_defaults.get('type')} "
                f"R={port_defaults.get('resistance')}]"
            )
            for pd in new_defs:
                self._log(
                    f"  Port {pd.name}: {pd.type} {pd.start}→{pd.stop} R={pd.resistance} "
                    f"dir={pd.direction} excite={pd.excite_port}"
                )
            if added:
                self._log(
                    "  Edit ports: double-click in Ports / Dumps "
                    "(defaults: Settings -> Port defaults)"
                )

        gf = GeometryFile(
            path=path,
            format=fmt,
            unit="mm",
            mesh_path=mesh_paths[0] if mesh_paths else "",
            object_names=object_names,
        )
        existing_gf = next(
            (i for i, g in enumerate(self.project.geometry_files) if g.path == path), None
        )
        if existing_gf is None:
            self.project.geometry_files.append(gf)
        else:
            self.project.geometry_files[existing_gf] = gf
        # Remember tessellated mesh directory for script_gen fallback
        note = f"import_mesh_dir={obj_dir}"
        if note not in (self.project.notes or ""):
            self.project.notes = (self.project.notes + "\n" if self.project.notes else "") + note
        self._sync_assignment_materials_to_primitives()
        self._reset_status_bar()

        for w in warnings:
            lines.append(f"WARNING: {w}")
        self.geom_info.setPlainText("\n".join(lines) or "No objects")
        self._log(f"Imported {path}")
        if mesh_paths:
            self._log(f"Simulation meshes (.npy): {len(mesh_paths)} object(s)")
        for w in warnings:
            self._log(f"WARNING: {w}")
        if fmt in {"step", "stp", "fcstd"}:
            self._log(
                "Tip: FreeCAD → mark ports (PORT_x_start/stop points or openems_port_* props) "
                "→ Export CAD… / Import; ports are auto-added."
            )
        elif fmt in {"stl", "obj", "json"} or Path(path).is_dir():
            self._log(
                "Tip: STL meshes are simulated as Polyhedron surfaces; "
                "change material/role via Assignment."
            )
        self._refresh_ports()
        self._refresh_materials()
        self._refresh_tree()

    def _sync_assignment_materials_to_primitives(self) -> None:
        """Keep primitive materials in sync with Geometry assignment dialogs."""
        for a in self.project.assignments:
            if a.role == "ignore":
                continue
            mat = (a.material or "").strip()
            if not mat:
                mat = "copper" if a.role == "pec" else a.role
            for pr in self.primitives:
                if pr.get("name") == a.object_name:
                    pr["material"] = mat
                    pr["priority"] = int(a.priority)

    def _on_load_patch(self) -> None:
        from app.ui.sim_params import DEFAULT_PATCH_PARAMS

        self._current_file_path = None
        if self.project.patch_params:
            self.sim_params.patch_params = {
                **DEFAULT_PATCH_PARAMS,
                **{k: float(v) for k, v in self.project.patch_params.items()},
            }
        else:
            self.sim_params.patch_params = dict(DEFAULT_PATCH_PARAMS)
        kwargs = {k: float(self.sim_params.patch_params[k]) for k in DEFAULT_PATCH_PARAMS}
        self.project, self.primitives = patch_antenna_primitives(**kwargs)
        self.project.patch_params = dict(self.sim_params.patch_params)
        self._prepare_preset_project("preset: patch antenna")
        self._sync_form_from_project()
        self.sim_params.set_patch_group_visible(True)
        self._refresh_tree()
        self._refresh_ports()
        self.geom_info.setPlainText(
            "Patch antenna PRESET loaded (not required for other antennas/PCBs).\n"
            "Use File -> Import -> Geometry / Add Primitive / Add Port for "
            "custom structures.\n"
            "Simulation Parameters window holds patch overrides when this preset is active."
        )
        self._update_window_title()
        self._log("Patch antenna preset loaded")
        self._log_computed_summary()

    def _on_load_yagi(self) -> None:
        """Load 2.45 GHz Yagi-Uda preset + generate FreeCAD model if possible."""
        from app.csxcad_builder.primitives import yagi_antenna_primitives
        from app.models.project import GeometryFile

        self._current_file_path = None

        project, primitives = yagi_antenna_primitives()
        self.project = project
        self.primitives = primitives
        self.project.primitives = list(primitives)
        self._prepare_preset_project("preset: Yagi antenna")
        if hasattr(self.sim_params, "set_patch_group_visible"):
            self.sim_params.set_patch_group_visible(False)
        self._sync_form_from_project()
        self._refresh_tree()
        self._refresh_ports()
        self._refresh_materials()

        work = self.settings.work_path() / "yagi_antenna"
        work.mkdir(parents=True, exist_ok=True)
        lines = [
            "Yagi-Uda PRESET loaded (2.45 GHz, 5 elements + boom).",
            "X=elements, Y=boom, Z=up. Lumped 50 Ω port at driven dipole gap.",
            f"Work dir: {work}",
        ]
        model_info = {"ok": False}
        try:
            from examples.run_yagi_example import generate_freecad_model

            model_info = generate_freecad_model(work, freecad_cmd=Path(self.settings.freecad_cmd))
            if model_info.get("ok") and Path(model_info["step"]).exists():
                # Analytic primitives already define the full geometry. Do NOT
                # register the STEP in geometry_files — that would make script_gen
                # tessellate it and add 14 duplicate STL primitives next to the
                # analytic cylinders (boom, reflector, driven_*, director_*).
                lines += [
                    f"FreeCAD model (reference only): {model_info['fcstd']}",
                    f"STEP: {model_info['step']}",
                    f"STL: {model_info['stl']}",
                    f"Params: {model_info['params']}",
                    "Simulation uses the analytic primitives below (STEP is reference only).",
                ]
            else:
                lines.append(model_info.get("log") or "FreeCAD model not generated (check FreeCADCmd path).")
        except Exception as e:  # noqa: BLE001
            lines.append(f"FreeCAD model generation error: {e}")
            self._log(f"Yagi FreeCAD model error: {e}")

        self.geom_info.setPlainText("\n".join(lines))
        self._log("Yagi antenna preset loaded")
        for ln in lines:
            self._log(ln)
        self._log_computed_summary()
        self._update_window_title()

    def _on_load_pcb(self, use_freecad: bool = True) -> None:
        self._current_file_path = None
        """Load the 2-port microstrip notch filter preset.

        Default path: FreeCADCmd builds the board as named solids, the export
        turns them into per-object STL meshes and the simulation runs on those
        meshes (same as Import Geometry). Analytic boxes only as fallback when
        FreeCAD is unavailable.
        """
        from app.csxcad_builder.primitives import pcb_filter_primitives

        work = self.settings.work_path() / "pcb_filter"
        work.mkdir(parents=True, exist_ok=True)

        project = None
        prims: list[dict] = []
        source_lines: list[str] = []
        if use_freecad:
            try:
                from examples.run_pcb_filter_example import prepare_freecad_project

                self._log("PCB filter preset: building FreeCAD model (please wait) ...")
                project, prims, info = prepare_freecad_project(
                    work, freecad_cmd=Path(self.settings.freecad_cmd)
                )
                if project is None:
                    self._log(f"FreeCAD PCB model failed: {info.get('error')}")
                else:
                    port_txt = ", ".join(
                        f"{p.name}{' [exc]' if p.excite_port else ''}"
                        for p in project.ports
                    )
                    source_lines = [
                        f"FreeCAD model: {info.get('fcstd')}",
                        f"STEP: {info.get('step')}",
                        f"Mesh manifest: {info.get('manifest')}",
                        "FreeCAD solids -> STL meshes: "
                        + ", ".join(info.get("objects") or []),
                        f"Ports (FreeCAD marks): {port_txt}",
                    ]
            except Exception as e:  # noqa: BLE001
                self._log(f"FreeCAD PCB model error: {e}")
                project = None

        if project is None:
            project, prims = pcb_filter_primitives()
            source_lines = [
                "FreeCAD path unavailable - analytic boxes (fallback).",
                "Set FreeCADCmd in Settings to build the board in FreeCAD instead.",
            ]

        self.project = project
        self.primitives = prims
        self.project.primitives = list(prims)
        self._prepare_preset_project("preset: PCB filter")
        if hasattr(self.sim_params, "set_patch_group_visible"):
            self.sim_params.set_patch_group_visible(False)
        self._sync_form_from_project()
        self._refresh_tree()
        self._refresh_ports()
        self._refresh_materials()

        stub = next((p for p in prims if p.get("name") == "msl_stub"), None)
        stub_len = (stub["stop"][1] - stub["start"][1]) if stub else 0.0
        lines = [
            "PCB filter PRESET loaded: 2-port microstrip notch filter on FR4 1.6 mm.",
            f"50 Ω line + open λg/4 stub ({stub_len:.2f} mm) -> stop band at 2.45 GHz.",
            *source_lines,
            "Two lumped edge ports: one run measures one S-matrix column — "
            "examples/run_pcb_filter_example.py runs both and merges them to S2P.",
            f"Work dir: {work}",
        ]
        self.geom_info.setPlainText("\n".join(lines))
        self._update_window_title()
        self._log("PCB filter preset loaded")
        for ln in lines:
            self._log(ln)
        self._log_computed_summary()

    def _on_load_pcb_bandpass(self) -> None:
        """Load the 5.6 GHz 5-pole stub band-pass preset (PTFE, no vias)."""
        from app.csxcad_builder.primitives import pcb_bandpass_stub_primitives

        self._current_file_path = None
        work = self.settings.work_path() / "pcb_bandpass"
        work.mkdir(parents=True, exist_ok=True)

        project, prims = pcb_bandpass_stub_primitives()
        project.ports[0].excite_port = True
        project.ports[1].excite_port = False
        self.project = project
        self.primitives = prims
        self.project.primitives = list(prims)
        self._prepare_preset_project("preset: PCB band-pass")
        if hasattr(self.sim_params, "set_patch_group_visible"):
            self.sim_params.set_patch_group_visible(False)
        self._sync_form_from_project()
        self._refresh_tree()
        self._refresh_ports()
        self._refresh_materials()

        saved = project.save(work / "pcb_bandpass.fcsim.json")
        stubs = [p for p in prims if str(p.get("name", "")).startswith("stub_")]
        stub_txt = ", ".join(
            f"{(s['stop'][0] - s['start'][0]):.2f}x{(s['stop'][1] - s['start'][1]):.1f} mm"
            for s in stubs
        )
        lines = [
            "PCB band-pass PRESET loaded: 5-pole Chebyshev, 0.1 dB ripple, "
            "f0 = 5.6 GHz.",
            "PTFE (Teflon) 0.254 mm, eps_r 2.1, tan_d 0.0002 — five open "
            "lambda/2 stubs, no vias.",
            f"Stubs (width x length): {stub_txt}",
            "lambda/4 connecting lines act as impedance inverters; ~30 % "
            "bandwidth, |S11| < -10 dB from 4.9 to 6.45 GHz.",
            "Two lumped edge ports: one run measures one S-matrix column — "
            "examples/run_pcb_bandpass_example.py runs both and merges to S2P.",
            f"Project: {saved}",
        ]
        self.geom_info.setPlainText("\n".join(lines))
        self._update_window_title()
        self._log("PCB band-pass preset loaded")
        for ln in lines:
            self._log(ln)
        self._log_computed_summary()

    def _on_load_pcb_hairpin(self) -> None:
        """Load the compact 2.4 GHz 5-pole hairpin band-pass preset (RT/duroid)."""
        from app.csxcad_builder.hairpin import (
            HAIRPIN_BANDPASS_DESIGN,
            hairpin_bandpass_design,
            pcb_hairpin_primitives,
        )

        self._current_file_path = None
        work = self.settings.work_path() / "pcb_hairpin"
        work.mkdir(parents=True, exist_ok=True)

        project, prims = pcb_hairpin_primitives()
        project.ports[0].excite_port = True
        project.ports[1].excite_port = False
        self.project = project
        self.primitives = prims
        self.project.primitives = list(prims)
        self._prepare_preset_project("preset: PCB hairpin band-pass")
        if hasattr(self.sim_params, "set_patch_group_visible"):
            self.sim_params.set_patch_group_visible(False)
        self._sync_form_from_project()
        self._refresh_tree()
        self._refresh_ports()
        self._refresh_materials()

        saved = project.save(work / "pcb_hairpin.fcsim.json")
        des = hairpin_bandpass_design()
        mat = HAIRPIN_BANDPASS_DESIGN
        lines = [
            "PCB hairpin band-pass PRESET loaded: 5-pole Chebyshev, 0.1 dB ripple, "
            "f0 = 2.4 GHz.",
            f"RT/duroid 6010LM: eps_r {mat['eps_r']}, tan_d {mat['tand']}, "
            f"{mat['h']} mm, 35 um copper — five folded half-wave resonators "
            "(alternating folds) with tapped 50 ohm feeds, no vias.",
            f"50 ohm line {des['w50']:.2f} mm, resonator arm {des['arm']:.2f} mm, "
            "internal coupling gaps "
            + ", ".join(f"{g:.3f}" for g in des["gaps"][1:-1])
            + f" mm; feeds tapped at {des['tap_frac'] * 100:.0f} % of the arm.",
            f"~{mat['fbw'] * 100:.0f} % bandwidth around 2.4 GHz; tapped feeds "
            "and folded resonators keep the layout compact.",
            "Two lumped edge ports: one run measures one S-matrix column — "
            "examples/run_pcb_hairpin_example.py runs both and merges to S2P.",
            f"Project: {saved}",
        ]
        self.geom_info.setPlainText("\n".join(lines))
        self._update_window_title()
        self._log("PCB hairpin band-pass preset loaded")
        for ln in lines:
            self._log(ln)
        self._log_computed_summary()

    def _on_load_wr62(self) -> None:
        """Load the straight WR62 waveguide preset (E/H/J field dumps)."""
        self._load_wr62_preset("rect_waveguide")

    def _on_load_wr62_mode_ports(self) -> None:
        """Load the WR62 preset with CST-style 2-D mode-solver ports."""
        self._load_wr62_preset("waveguide")

    def _load_wr62_preset(self, port_type: str) -> None:
        from app.csxcad_builder.primitives import wr62_waveguide_primitives

        mode_ports = port_type == "waveguide"
        self._current_file_path = None
        folder = "wr62_waveguide_modeports" if mode_ports else "wr62_waveguide"
        work = self.settings.work_path() / folder
        work.mkdir(parents=True, exist_ok=True)

        project, prims = wr62_waveguide_primitives(
            f0=10.0e9, length=100.0, excite="in", port_type=port_type
        )
        self.project = project
        self.primitives = prims
        self.project.primitives = list(prims)
        self._prepare_preset_project("preset: WR62 waveguide")
        if hasattr(self.sim_params, "set_patch_group_visible"):
            self.sim_params.set_patch_group_visible(False)
        self._sync_form_from_project()
        self._refresh_tree()
        self._refresh_ports()
        self._refresh_materials()

        saved = project.save(work / f"{folder}.fcsim.json")
        try:
            self.vtk_viewer.set_work_dir(work)
            self.vtk_viewer.set_geometry(prims, unit_m=1e-3)
        except Exception:  # noqa: BLE001 — viewer may not exist in early tests
            pass

        lines = [
            "WR62 rectangular waveguide PRESET loaded: TE10 at 10 GHz.",
            "Cross-section 15.7988 x 7.8994 mm, ports 100 mm apart, four 2 mm "
            "PEC walls; PML at both x ends.",
            "f_c(TE10) = 9.488 GHz, lambda_g = 94.9 mm at 10 GHz.",
            "Field dumps: Et, Ht, Jt (10 GHz) — open them in the Field Viewer.",
            "Two rect_waveguide ports (in excited, out passive); "
            "Run All Ports (Ctrl+Shift+R) completes the 2x2 S-matrix.",
            f"Project: {saved}",
        ]
        if mode_ports:
            lines[4] = (
                "Two CST-style waveguide ports (2-D mode solver): each port face "
                "covers the whole guide end, walls included; the solver finds the "
                "opening and its modes. Build Mesh shows the port modes "
                f"({work / 'port_modes'}); a run feeds TE10 from mode files "
                "(openEMS 0.37). Run All Ports completes the 2x2 S-matrix."
            )
        self.geom_info.setPlainText("\n".join(lines))
        self._update_window_title()
        self._log("WR62 waveguide preset loaded")
        for ln in lines:
            self._log(ln)
        self._log_computed_summary()

    def _on_load_gps_patch(self) -> None:
        """Load the 1.57542 GHz GPS L1 circularly polarised patch preset."""
        from app.csxcad_builder.gps_patch import gps_patch_primitives

        self._current_file_path = None
        work = self.settings.work_path() / "gps_patch"
        work.mkdir(parents=True, exist_ok=True)

        project, prims = gps_patch_primitives()
        self.project = project
        self.primitives = prims
        self.project.primitives = list(prims)
        self._prepare_preset_project("preset: GPS L1 patch")
        if hasattr(self.sim_params, "set_patch_group_visible"):
            self.sim_params.set_patch_group_visible(False)
        self._sync_form_from_project()
        self._refresh_tree()
        self._refresh_ports()
        self._refresh_materials()

        saved = project.save(work / "gps_patch.fcsim.json")
        poly = next(p for p in prims if p["kind"] == "polygon")
        pts = poly["points"]
        lines = [
            "GPS L1 circularly polarised patch PRESET loaded: 1.57542 GHz, "
            "one 50 ohm probe feed, RHCP.",
            "FR4 1.6 mm (eps_r 4.4, tan_d 0.02), 75 mm ground; patch 44.10 mm "
            "square with two opposite 5.0 mm corner chamfers.",
            f"Chamfer as a {len(pts)}-point polygon (1.0 mm staircase): CSXCAD "
            "rasterises polygons at the cell centre, a 45 deg edge would be "
            "all-metal or all-air inside one 5 mm cell.",
            "Probe on the patch centre line, 10.9 mm inset - the centre line "
            "excites both split modes with equal amplitude (a diagonal feed is "
            "linear).",
            "Converged run: S11 -12.4 dB, axial ratio 1.70 dB at 1.57542 GHz, "
            "D 7.3-7.9 dBi, gain 1.7-3.2 dBi, efficiency 27-34 % (pattern peak "
            "~22 deg off boresight; the far-field spread is the NF2FF box size).",
            "Set NF2FF to a frequency list (e.g. 1.55 ... 1.60 GHz) to see the "
            "axial-ratio dip; the CP bandwidth is only ~1 %.",
            f"Project: {saved}",
        ]
        self.geom_info.setPlainText("\n".join(lines))
        self._update_window_title()
        self._log("GPS L1 patch preset loaded")
        for ln in lines:
            self._log(ln)
        self._log_computed_summary()

    def _on_save_project_template(self) -> None:
        """Save the current project as a reusable user template."""
        if self.runner.is_running():
            QMessageBox.warning(
                self,
                "Save template",
                "A simulation is running. Abort it before saving a template.",
            )
            return
        try:
            self._sync_project_from_form()
            self.project.primitives = list(self.primitives)
        except Exception:  # noqa: BLE001 - template save is best effort
            self.project.primitives = list(self.primitives)
        from app.ui.project_template_dialogs import SaveProjectTemplateDialog

        dlg = SaveProjectTemplateDialog(
            self.project, self.primitives, self.settings, self
        )
        if not dlg.exec():
            return
        info = dlg.template_info
        if info is None:
            return
        self._log(f"Project template saved: {info.name} -> {info.path}")
        self.statusBar().showMessage(f"Template saved: {info.name}", 5000)

    def _on_new_project_from_template(self) -> None:
        """Browse user templates and create a new unsaved project from one."""
        from app.ui.project_template_dialogs import ProjectTemplateDialog

        dlg = ProjectTemplateDialog(self.settings, self)
        if not dlg.exec():
            return
        info = dlg.selected_template()
        if info is None:
            return
        from app.project_templates import TemplateError, load_project_template

        try:
            loaded = load_project_template(info.path)
        except (TemplateError, OSError, ValueError) as exc:
            QMessageBox.warning(
                self, "Project template", f"Could not load the template:\n{exc}"
            )
            return
        except Exception as exc:  # noqa: BLE001 - never crash on a bad file
            QMessageBox.warning(
                self, "Project template", f"Could not load the template:\n{exc}"
            )
            return
        if not self._confirm_replace_project(
            "New project from template",
            f"The template '{loaded.info.name}' creates a new unsaved project. "
            "It will replace the current editor content. Use File -> Save As "
            "to keep it.",
        ):
            return
        self._install_template_project(loaded)

    def _install_template_project(self, loaded) -> None:
        """Install a loaded template as a fresh, unsaved project."""
        project = loaded.project
        name = str(loaded.info.name or project.name or "template").strip()
        project.name = name or project.name
        self.project = project
        self.primitives = list(loaded.primitives)
        self.project.primitives = list(self.primitives)
        self._prepare_preset_project(f"project template: {name}")
        try:
            self._sync_form_from_project()
            if hasattr(self.sim_params, "set_patch_group_visible"):
                self.sim_params.set_patch_group_visible(bool(project.patch_params))
            self._refresh_tree()
            self._refresh_ports()
            self._refresh_materials()
            self._update_viewer_domain(self.project)
        except Exception as exc:  # noqa: BLE001 - UI refresh must not lose project
            self._log(f"Template UI refresh failed: {exc}")
        self._update_window_title()
        # A template is a new unsaved project: closing must ask before losing it.
        self._saved_project_sig = "__template_unsaved__"
        self._update_run_actions()
        text = (
            loaded.summary()
            + "\n\nNew unsaved project created from a template. "
            "Use File -> Save As to keep it."
        )
        self.geom_info.setPlainText(text)
        self.statusBar().showMessage(f"New project from template: {name}", 6000)
        self._log(f"New project created from template '{name}': {loaded.path}")
        self._refresh_ai_context()

    def _on_add_assignment(self) -> None:
        from app.ui.geometry_editors import AssignmentDialog

        dlg = AssignmentDialog(
            self._object_names_for_dialog(),
            self._material_names(),
            self,
            display_for=self._object_display,
        )
        if dlg.exec() and dlg.result:
            a = dlg.result
            # replace existing assignment for same object
            self.project.assignments = [
                x for x in self.project.assignments if x.object_name != a.object_name
            ]
            self.project.assignments.append(a)
            self._store_object_display(a.object_name, dlg.display_values())
            self._sync_assignment_materials_to_primitives()
            self._refresh_tree()
            self._log(f"Assignment: {a.object_name} -> {a.role}/{a.material}")

    def _on_add_material(self) -> None:
        from app.ui.geometry_editors import MaterialDialog

        dlg = MaterialDialog(self)
        if dlg.exec() and dlg.result:
            m = dlg.result
            self.project.materials = [x for x in self.project.materials if x.name != m.name]
            self.project.materials.append(m)
            self._refresh_materials()
            self._log(f"Material: {m.name} ({m.kind}, εr={m.epsilon})")

    def _expression_maps(self) -> list[dict]:
        """All persisted expression maps (primitives/ports/dumps/NF2FF)."""
        maps: list[dict] = []
        for prim in self.primitives or []:
            expressions = prim.get("expressions") if isinstance(prim, dict) else None
            if isinstance(expressions, dict):
                maps.append(expressions)
        for obj in (
            *self.project.ports,
            *self.project.dumps,
            self.project.nf2ff,
        ):
            expressions = getattr(obj, "expressions", None)
            if isinstance(expressions, dict):
                maps.append(expressions)
        return maps

    def _variable_usage_counts(self) -> dict[str, int]:
        from app.models.variables import expression_references

        names = [v.name for v in self.project.variables]
        counts: dict[str, int] = {}
        for expressions in self._expression_maps():
            for name, count in expression_references(expressions, names).items():
                key = name.casefold()
                counts[key] = counts.get(key, 0) + count
        # Variables used only by another variable's formula still affect the
        # resolved geometry through that dependent variable.
        variable_expressions = {
            f"variable[{i}]": str(getattr(variable, "expression", "") or "")
            for i, variable in enumerate(self.project.variables)
            if str(getattr(variable, "expression", "") or "").strip()
        }
        for name, count in expression_references(
            variable_expressions, names
        ).items():
            key = name.casefold()
            counts[key] = counts.get(key, 0) + count
        return counts

    def _variable_candidates(self, definitions, renames):
        """Deep-copied geometry, resolved definitions and validation errors.

        Renaming happens before evaluation, in one pass, so a name swap in the
        table follows the original variable identity.
        """
        import copy as _copy

        from app.models.variables import (
            rename_expression,
            rename_expression_map,
            resolve_dump,
            resolve_nf2ff,
            resolve_port,
            resolve_primitive,
            resolve_variable_defs,
        )

        def _field(definition, name, default=""):
            if isinstance(definition, dict):
                return definition.get(name, default)
            return getattr(definition, name, default)

        def _set_field(definition, name, value):
            if isinstance(definition, dict):
                definition[name] = value
            else:
                setattr(definition, name, value)

        effective_definitions = _copy.deepcopy(list(definitions))
        if renames:
            for definition in effective_definitions:
                expression = str(_field(definition, "expression", "") or "").strip()
                if expression:
                    _set_field(
                        definition,
                        "expression",
                        rename_expression(expression, renames),
                    )

        values, errors = resolve_variable_defs(effective_definitions)
        if errors:
            return None, errors, effective_definitions
        for definition in effective_definitions:
            name = str(_field(definition, "name", "") or "").strip()
            if name in values:
                _set_field(definition, "value", values[name])

        primitives: list[dict] = []
        for prim in self.primitives or []:
            candidate = _copy.deepcopy(prim)
            expressions = candidate.get("expressions")
            if renames and isinstance(expressions, dict):
                candidate["expressions"] = rename_expression_map(expressions, renames)
            resolved, prim_errors = resolve_primitive(candidate, values)
            primitives.append(resolved)
            errors.extend(prim_errors)

        ports = []
        for port in self.project.ports:
            candidate = _copy.deepcopy(port)
            candidate.expressions = rename_expression_map(
                getattr(candidate, "expressions", {}), renames
            )
            resolved, port_errors = resolve_port(candidate, values)
            ports.append(resolved)
            errors.extend(port_errors)

        dumps = []
        for dump in self.project.dumps:
            candidate = _copy.deepcopy(dump)
            candidate.expressions = rename_expression_map(
                getattr(candidate, "expressions", {}), renames
            )
            resolved, dump_errors = resolve_dump(candidate, values)
            dumps.append(resolved)
            errors.extend(dump_errors)

        nf = _copy.deepcopy(self.project.nf2ff)
        nf.expressions = rename_expression_map(
            getattr(nf, "expressions", {}), renames
        )
        nf, nf_errors = resolve_nf2ff(nf, values)
        errors.extend(nf_errors)

        return (primitives, ports, dumps, nf), errors, effective_definitions

    def _validate_variable_update(self, definitions, renames) -> list[str]:
        """Variable-table callback: validate against every geometry expression."""
        _candidates, errors, _definitions = self._variable_candidates(
            definitions, renames
        )
        return errors

    def _apply_variable_update(self, definitions, renames) -> bool:
        """Apply a table edit and re-evaluate every expression-backed field."""
        import copy as _copy

        candidates, errors, resolved_definitions = self._variable_candidates(
            definitions, renames
        )
        if candidates is None or errors:
            shown = errors[:12]
            text = "\n".join(f"• {e}" for e in shown)
            if len(errors) > len(shown):
                text += f"\n… and {len(errors) - len(shown)} more."
            QMessageBox.warning(
                self,
                "Variables",
                "The variable change was not applied:\n\n" + text,
            )
            return False

        primitives, ports, dumps, nf = candidates
        self.project.variables = _copy.deepcopy(list(resolved_definitions))
        self.primitives = primitives
        self.project.primitives = list(primitives)
        self.project.ports = ports
        self.project.dumps = dumps
        self.project.nf2ff = nf
        self._mesh_sig = None
        self._refresh_ports()
        if getattr(nf, "expressions", None):
            self._update_viewer_nf2ff()
        self._log(
            f"Geometry variables updated: {len(self.project.variables)} defined; "
            "all expression-backed fields re-evaluated"
        )
        return True

    def _resolve_loaded_variables(self) -> None:
        """Make numeric geometry match saved expressions without blocking load."""
        has_variable_expressions = any(
            str(getattr(variable, "expression", "") or "").strip()
            for variable in self.project.variables
        )
        if not any(self._expression_maps()) and not has_variable_expressions:
            return
        candidates, errors, resolved_definitions = self._variable_candidates(
            self.project.variables, {}
        )
        if candidates is None or errors:
            for error in errors[:8]:
                self._log(f"Variable warning: {error}")
            if errors:
                self._log(
                    "Variable warning: saved numeric geometry kept for unresolved fields"
                )
            return
        primitives, ports, dumps, nf = candidates
        self.project.variables = list(resolved_definitions)
        self.primitives = primitives
        self.project.primitives = list(primitives)
        self.project.ports = ports
        self.project.dumps = dumps
        self.project.nf2ff = nf

    def _on_edit_variables(self) -> None:
        from app.ui.variable_table import VariableTableDialog

        dlg = VariableTableDialog(
            self,
            variables=self.project.variables,
            usage=self._variable_usage_counts(),
            validate=self._validate_variable_update,
        )
        if dlg.exec():
            self._apply_variable_update(dlg.variables(), dlg.renames)

    def _on_edit_sweep(self) -> None:
        from app.ui.sweep_dialog import SweepDialog

        dlg = SweepDialog(
            self.project,
            self.primitives,
            usage=self._variable_usage_counts(),
            parent=self,
        )
        if dlg.exec():
            self.project.sweep = dlg.spec()
            self._refresh_tree()
            spec = self.project.sweep
            if spec is None:
                self._log("Variable sweep cleared")
            else:
                state = "enabled" if spec.enabled else "disabled"
                self._log(f"Variable sweep {state}: {spec.summary()}")

    def _on_run_sweep(self) -> None:
        spec = getattr(self.project, "sweep", None)
        if spec is None or not spec.is_runnable():
            QMessageBox.information(
                self,
                "Variable sweep",
                "Configure an enabled variable sweep first "
                "(Simulation → Variable Sweep…).",
            )
            self._on_edit_sweep()
            return
        target = str(spec.target_name() or "").strip()
        phase_target = bool(spec.is_phase())
        if phase_target:
            active_names = {
                str(getattr(p, "name", "") or "").strip().casefold()
                for p in self.project.ports
                if bool(getattr(p, "active", True))
            }
            if target.casefold() not in active_names:
                QMessageBox.warning(
                    self,
                    "Variable sweep",
                    f"Port '{target}' is not an active project port.",
                )
                return
            if not spec.collect_nf2ff:
                QMessageBox.warning(
                    self,
                    "Variable sweep",
                    "A port-phase sweep needs NF2FF; S-parameters do not "
                    "change with the excitation phase.",
                )
                return
        elif self._variable_usage_counts().get(target.casefold(), 0) <= 0:
            QMessageBox.warning(
                self,
                "Variable sweep",
                f"Variable '{target}' is not used by any geometry, port, "
                "dump or NF2FF field. The sweep would not change the "
                "simulation.",
            )
            return
        self._ensure_log_visible("simulation")
        self._sync_project_from_form()
        if self.runner.is_running() or self._multi_plans is not None:
            QMessageBox.warning(self, "Busy", "A simulation is already running.")
            return
        if not self._check_engine_capabilities():
            return
        if not self._confirm_replace_staged_run():
            return
        self._discard_result_state("new variable sweep")
        self._begin_run_log("Variable Sweep")
        self._run_step("Preparing sweep (staging folder, geometry)")
        try:
            work = self._fresh_staged_run()
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Sweep preparation failed", str(e))
            self._log(f"Sweep preparation failed: {e}")
            self._end_run_log("Sweep preparation failed")
            return
        self._staged_run_kind = "sweep"
        self._prepare_run_state(work)
        if phase_target:
            self._log(
                f"Sweep port phase '{target}': geometry/mesh is unchanged; "
                "NF2FF is collected for every phase."
            )
        else:
            self._log(
                f"Sweep variable '{target}' is used by "
                f"{self._variable_usage_counts().get(target.casefold(), 0)} field(s); "
                "geometry/mesh is rebuilt for every point/run."
            )
        from app.simulation.sweep import plan_sweep_runs

        self._run_step(f"Planning {len(spec.values)} sweep point(s)")
        try:
            points, steps = plan_sweep_runs(
                self.project, self.primitives, work, spec
            )
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Sweep setup failed", str(e))
            self._log(f"Sweep setup failed: {e}")
            self._discard_staged_run(reason="sweep setup failed")
            self._end_run_log("Variable sweep failed to start")
            return
        if not steps:
            self._discard_staged_run(reason="sweep had no run steps")
            self._end_run_log("Variable sweep had no run steps")
            return
        self._multi_plans = steps
        self._multi_pos = 0
        self._multi_kind = "sweep"
        self._sweep_points = points
        self._sweep_spec = spec
        self._sweep_work = work
        self._log(
            f"Variable sweep: {len(points)} point(s), {len(steps)} FDTD run(s) "
            f"under {work / 'sweep'}"
        )
        self._start_next_multi_run()

    def _active_sweep_json(self) -> Path | None:
        candidates = [
            self._existing_path((self.project.results or {}).get("sweep")),
        ]
        if self._staged_run_dir is not None:
            candidates.append(Path(self._staged_run_dir) / "sweep.json")
        candidates.append(self._last_sweep_json)
        candidates.append(self._project_work_dir() / "sweep.json")
        return next(
            (Path(c) for c in candidates if c is not None and Path(c).is_file()),
            None,
        )

    def _on_show_sweep_results(self) -> None:
        path = self._active_sweep_json()
        if path is None:
            QMessageBox.information(
                self,
                "Sweep results",
                "No sweep results found. Run a variable sweep first.",
            )
            return
        from app.ui.sweep_results import SweepResultsDialog

        dlg = SweepResultsDialog(
            path,
            viewer=self.sparam_viewer,
            parent=self,
        )
        dlg.exec()

    def _on_show_sweep_patterns(self) -> None:
        path = self._active_sweep_json()
        if path is None:
            QMessageBox.information(
                self,
                "Sweep antenna patterns",
                "No sweep results found. Run a variable sweep first.",
            )
            return
        from app.ui.sweep_patterns import SweepPatternsDialog

        dlg = SweepPatternsDialog(path, parent=self)
        dlg.exec()

    def _on_add_prim_box(self) -> None:
        from app.ui.geometry_editors import PrimitiveBoxDialog

        dlg = PrimitiveBoxDialog(self, coord_system=self.project.mesh.coord_system)
        if dlg.exec() and dlg.result:
            pr = dlg.result
            self.primitives = [p for p in self.primitives if p.get("name") != pr["name"]]
            self.primitives.append(pr)
            self._store_object_display(pr["name"], dlg.display_values())
            self._log(f"Box primitive: {pr['name']} {pr['material']} {pr['start']}→{pr['stop']}")
            self._refresh_tree()

    def _on_add_prim_cyl(self) -> None:
        from app.ui.geometry_editors import PrimitiveCylinderDialog

        dlg = PrimitiveCylinderDialog(self, coord_system=self.project.mesh.coord_system)
        if dlg.exec() and dlg.result:
            pr = dlg.result
            self.primitives = [p for p in self.primitives if p.get("name") != pr["name"]]
            self.primitives.append(pr)
            self._store_object_display(pr["name"], dlg.display_values())
            self._log(
                f"Cylinder primitive: {pr['name']} r={pr['radius']} "
                f"{pr['start']}→{pr['stop']}"
            )
            self._refresh_tree()

    def _on_add_prim_cyl_shell(self) -> None:
        from app.ui.geometry_editors import PrimitiveCylindricalShellDialog

        if self._polar_prim_blocked("cylindrical_shell"):
            return
        dlg = PrimitiveCylindricalShellDialog(
            self, coord_system=self.project.mesh.coord_system
        )
        if dlg.exec() and dlg.result:
            pr = dlg.result
            self.primitives = [p for p in self.primitives if p.get("name") != pr["name"]]
            self.primitives.append(pr)
            self._store_object_display(pr["name"], dlg.display_values())
            self._log(
                f"Cylindrical shell: {pr['name']} r_in={pr['radius']} "
                f"wall={pr['shell_width']} {pr['start']}→{pr['stop']}"
            )
            self._refresh_tree()

    def _polar_prim_blocked(self, kind: str) -> bool:
        """Cylindrical mesh: refuse primitives that only exist on a cartesian grid.

        openEMS primitives other than box/cylinder (and STL meshes) cannot be
        placed on a polar grid — csxcad_builder.meshing.polar rejects them at
        run time; block the dialogs early with a clear message instead.
        """
        if self.project.mesh.coord_system == "cylindrical" and kind not in {
            "box",
            "cylinder",
        }:
            self._log(
                f"'{kind}' primitives are not supported in cylindrical mode. "
                "Switch Mesh Parameters -> Coordinate system to cartesian."
            )
            return True
        return False

    def _on_add_prim_sphere(self) -> None:
        from app.ui.geometry_editors import PrimitiveSphereDialog

        if self._polar_prim_blocked("sphere"):
            return
        dlg = PrimitiveSphereDialog(self, coord_system=self.project.mesh.coord_system)
        if dlg.exec() and dlg.result:
            pr = dlg.result
            self.primitives = [p for p in self.primitives if p.get("name") != pr["name"]]
            self.primitives.append(pr)
            self._store_object_display(pr["name"], dlg.display_values())
            self._log(
                f"Sphere primitive: {pr['name']} r={pr['radius']} center={pr['center']}"
            )
            self._refresh_tree()

    def _on_add_prim_sphere_shell(self) -> None:
        from app.ui.geometry_editors import PrimitiveSphericalShellDialog

        if self._polar_prim_blocked("spherical_shell"):
            return
        dlg = PrimitiveSphericalShellDialog(
            self, coord_system=self.project.mesh.coord_system
        )
        if dlg.exec() and dlg.result:
            pr = dlg.result
            self.primitives = [p for p in self.primitives if p.get("name") != pr["name"]]
            self.primitives.append(pr)
            self._store_object_display(pr["name"], dlg.display_values())
            self._log(
                f"Spherical shell: {pr['name']} r_in={pr['radius']} "
                f"wall={pr['shell_width']} center={pr['center']}"
            )
            self._refresh_tree()

    def _on_add_prim_lumped(self) -> None:
        from app.ui.geometry_editors import PrimitiveLumpedElementDialog

        if self._polar_prim_blocked("lumped"):
            return
        dlg = PrimitiveLumpedElementDialog(
            self, coord_system=self.project.mesh.coord_system
        )
        if dlg.exec() and dlg.result:
            pr = dlg.result
            self.primitives = [p for p in self.primitives if p.get("name") != pr["name"]]
            self.primitives.append(pr)
            self._store_object_display(pr["name"], dlg.display_values())
            self._log(
                f"Lumped element: {pr['name']} dir={pr['direction']} "
                f"R={pr['resistance']:g}Ω L={pr['inductance'] * 1e9:g}nH "
                f"C={pr['capacitance'] * 1e12:g}pF "
                f"{pr['start']}→{pr['stop']}"
            )
            self._refresh_tree()

    def _on_add_prim_polygon(self) -> None:
        self._add_primitive_polygon(extruded=False)

    def _on_add_prim_extruded_polygon(self) -> None:
        self._add_primitive_polygon(extruded=True)

    def _add_primitive_polygon(self, *, extruded: bool) -> None:
        from app.ui.geometry_editors import PrimitivePolygonDialog

        if self._polar_prim_blocked("polygon"):
            return
        dlg = PrimitivePolygonDialog(
            self,
            coord_system=self.project.mesh.coord_system,
            unit=self.project.mesh.drawing_unit,
            size=self._dialog_size("primitive_polygon"),
            extruded=extruded,
        )
        ok = dlg.exec()
        self._remember_dialog_size("primitive_polygon", dlg)
        if ok and dlg.result:
            pr = dlg.result
            self.primitives = [p for p in self.primitives if p.get("name") != pr["name"]]
            self.primitives.append(pr)
            self._store_object_display(pr["name"], dlg.display_values())
            shape = (
                "Extruded polygon" if float(pr.get("length") or 0.0) > 0.0
                else "Polygon"
            )
            self._log(
                f"{shape} primitive: {pr['name']} axis={pr['axis']} "
                f"coord={pr['coord']} length={pr['length']} "
                f"({len(pr['points'])} points)"
            )
            self._refresh_tree()

    def _on_add_prim_wire(self) -> None:
        self._add_primitive_polyline("wire")

    def _on_add_prim_curve(self) -> None:
        self._add_primitive_polyline("curve")

    def _add_primitive_polyline(self, kind: str) -> None:
        from app.ui.geometry_editors import PrimitivePolylineDialog

        kind = "curve" if str(kind).lower() == "curve" else "wire"
        if self._polar_prim_blocked(kind):
            return
        dlg = PrimitivePolylineDialog(
            self,
            kind=kind,
            coord_system=self.project.mesh.coord_system,
            unit=self.project.mesh.drawing_unit,
            size=self._dialog_size(f"primitive_{kind}"),
        )
        ok = dlg.exec()
        self._remember_dialog_size(f"primitive_{kind}", dlg)
        if ok and dlg.result:
            pr = dlg.result
            self.primitives = [
                p for p in self.primitives if p.get("name") != pr["name"]
            ]
            self.primitives.append(pr)
            self._store_object_display(pr["name"], dlg.display_values())
            self._log(
                f"{kind.capitalize()} primitive: {pr['name']} "
                f"({len(pr['points'])} points)"
                + (
                    f" radius={pr['radius']}"
                    if kind == "wire" and "radius" in pr
                    else ""
                )
            )
            self._refresh_tree()

    def _polar_ports_blocked(self) -> bool:
        """Cylindrical mode: refuse port dialogs (openEMS LumpedPort is NaN).

        The installed openEMS LumpedPort is not cylindrical-mesh aware: its
        Capacity computation returns NaN on a polar grid, which poisons the
        excitation and the whole field. The cylindrical-aware CoaxialPort
        exists only in openEMS >= 0.37.
        """
        if getattr(self.project.mesh, "coord_system", "cartesian") == "cylindrical":
            self._log(
                "Ports are not supported in cylindrical mode (openEMS LumpedPort "
                "produces NaN fields there). Remove the port or switch Mesh "
                "Parameters -> Coordinate system to cartesian."
            )
            return True
        return False

    def _on_add_port(self) -> None:
        from app.ui.geometry_editors import PortDialog

        if self._polar_ports_blocked():
            return

        from app.models.project import PortDef as _PD

        # New port starts from Settings → port defaults (empty geometry)
        pd = self.settings.port_defaults()
        seed = _PD(
            name="in1",
            type=pd.get("type", "lumped"),  # type: ignore[arg-type]
            resistance=float(pd.get("resistance", 50.0)),
            excite_port=bool(pd.get("excite_port", True)),
            mesh_dirs=str(pd.get("mesh_dirs") or "xyz"),
            direction=str(pd.get("direction") or "z"),
        )
        dlg = PortDialog(
            self,
            port=seed,
            coord_system=self.project.mesh.coord_system,
            width_preview=self._port_width_preview,
        )
        if dlg.exec() and dlg.result_port:
            port = dlg.result_port
            self._apply_port_width(port, previous=seed.lumped_width)
            self.project.ports.append(port)
            self._refresh_ports()
            self.mesh_viewer.set_ports(self.project.ports)
            self._log(
                f"Port {port.name}: {port.type}{self._port_width_text(port)} "
                f"{port.start}→{port.stop} R={port.resistance}"
            )

    def _on_mesh_port_mode_changed(self, on: bool) -> None:
        """Port mode toggled in the Mesh Viewer's right-click menu."""
        if on:
            self._log(
                "Port mode ON — left-click in a slice view (XY/XZ/YZ) to place a "
                "port at exactly those coordinates (no snapping); right-click → "
                "'Port mode' turns it off."
            )
        else:
            self._log("Port mode OFF")

    def _on_mesh_port_type_changed(self, kind: str, orientation: str) -> None:
        """Port type / width axis chosen in the Mesh Viewer's menu."""
        axis = str(orientation or "").upper()
        if str(kind) == "msl":
            self._log(
                f"Port type: MSL — width follows the clicked metal along "
                f"{axis or '?'}; the line runs along the other in-plane axis"
            )
        elif axis:
            self._log(
                f"Port type: Lumped, area — as wide as the clicked metal along "
                f"{axis}, zero thickness towards the other in-plane axis"
            )
        else:
            self._log("Port type: Lumped (line from the clicked metal to the next)")

    def _on_mesh_snap_sensitivity_changed(
        self, band_frac: float, min_band: float, use_view: bool = True
    ) -> None:
        """Snap sensitivity chosen in the Mesh Viewer's right-click menu."""
        frac = max(0.0, float(band_frac))
        if frac <= 0.0:
            self._log("Mesh editor: edge snapping OFF")
            return
        if use_view:
            text = f"{frac * 100:g} % of the visible axis span (zoom-relative)"
        else:
            text = f"{frac * 100:g} % of the simulation domain"
            if float(min_band) > 0.0:
                text += f", at least {float(min_band):g} mm"
        self._log(f"Mesh editor: edge snapping {text}")

    def _primitive_list(self) -> list:
        return list(self.primitives or (self.project.primitives or []) or [])

    def _primitive_span(self, name: str, axis: str) -> tuple[float, float] | None:
        """Extent of the project primitive ``name`` along ``axis`` (None if unknown).

        Used by "width = metal" to (re-)derive a lumped area port's width after
        the mode was changed in the Port dialog.
        """
        letter = str(axis or "").strip().lower()
        if not name or letter not in PORT_WIDTH_AXES:
            return None
        for pr in self._primitive_list():
            if str(pr.get("name") or "") != str(name):
                continue
            return primitive_span(pr, letter)
        return None

    def _metal_primitive_names(self) -> set[str]:
        """Names of primitives that the CSX builder treats as metal/PEC."""
        kinds = {
            str(getattr(mat, "name", "") or "").casefold(): str(
                getattr(mat, "kind", "") or ""
            ).casefold()
            for mat in (self.project.materials or [])
        }
        roles = {
            str(getattr(assign, "object_name", "") or ""): str(
                getattr(assign, "role", "") or ""
            ).casefold()
            for assign in (self.project.assignments or [])
        }
        metal_like = {
            "copper",
            "pec",
            "ground",
            "aluminum",
            "aluminium",
            "gold",
            "silver",
            "metal",
        }
        names: set[str] = set()
        for pr in self._primitive_list():
            name = str(pr.get("name") or "")
            if not name:
                continue
            material = str(pr.get("material") or "").strip()
            kind = kinds.get(material.casefold(), "")
            if kind:
                is_metal = kind in ("pec", "conducting_sheet")
            elif not material:
                is_metal = roles.get(name, "") in ("pec", "conducting_sheet")
            else:
                lowered = material.casefold()
                is_metal = (
                    lowered in metal_like
                    or "copper" in lowered
                    or "ground" in lowered
                    or "metal" in lowered
                )
            if is_metal:
                names.add(name)
        return names

    def _port_width_span(
        self, metal: str, start, stop, direction: str, mode: str
    ) -> tuple[tuple[float, float] | None, str]:
        """``(span, metal)`` for a width mode, resolving the metal if needed."""
        span = self._primitive_span(metal, mode) if metal else None
        if span is not None and span[1] - span[0] > 1e-9:
            return span, metal
        resolved = metal_name_at_port(
            self._primitive_list(),
            self._metal_primitive_names(),
            start,
            stop,
            direction,
            mode,
        )
        if resolved:
            span = self._primitive_span(resolved, mode)
            if span is not None and span[1] - span[0] > 1e-9:
                return span, resolved
        return span, metal

    def _port_width_preview(
        self, mode: str, start, stop, direction: str = "z", metal: str = ""
    ):
        """New Start/Stop for the Port dialog's live width preview."""
        axis = str(direction or "z").strip().lower()
        if axis not in PORT_WIDTH_AXES:
            axis = "z"
        width_mode = normalize_port_width(mode, axis)
        span = None
        resolved = str(metal or "")
        if width_mode != "line":
            span, resolved = self._port_width_span(
                resolved, start, stop, axis, width_mode
            )
        box = rebuild_port_width_box(start, stop, axis, width_mode, span)
        if box is None:
            return None
        return box[0], box[1], resolved

    @staticmethod
    def _drop_port_expressions(port, axes):
        """Formulas for ``axes`` are dropped after a width rebuild overwrote them."""
        expressions = getattr(port, "expressions", None)
        if not isinstance(expressions, dict):
            return expressions
        dropped_axes = {int(index) for index in axes}
        dropped = {f"start.{index}" for index in dropped_axes} | {
            f"stop.{index}" for index in dropped_axes
        }
        return {key: value for key, value in expressions.items() if key not in dropped}

    def _apply_port_width(self, port, previous: str = "line") -> None:
        """Match a lumped port's box to its width mode.

        ``"line"`` collapses the two axes across the excitation direction to the
        middle of the box (a 1-D port); an axis letter widens it to the extent of
        the metal it was placed on and keeps the other transverse axis at the
        middle (a zero-thickness sheet = area port).

        The box is rebuilt when the mode changed and also when an area mode still
        has a line box (old projects, manual entry).  A hand-edited non-zero
        width is left alone.  Without a saved metal name the metal under Start is
        looked up, so "as wide as the metal" also works for manual/imported
        ports.
        """
        mode = str(getattr(port, "lumped_width", "line") or "line").strip().lower()
        if str(port.type) != "lumped":
            port.lumped_width = "line"
            return
        direction = str(port.direction or "z").strip().lower()
        if direction not in PORT_WIDTH_AXES:
            direction = "z"
        normalized = normalize_port_width(mode, direction)
        if mode in PORT_WIDTH_AXES and mode == direction:
            self._log(
                f"  Port {port.name}: width axis {mode.upper()} is the excitation "
                "direction — using a line instead"
            )
        elif mode not in PORT_WIDTH_AXES and mode != "line":
            self._log(f"  Port {port.name}: unknown width '{mode}' — using a line")
        port.lumped_width = normalized
        previous_mode = normalize_port_width(previous, direction)
        direction_index = PORT_WIDTH_AXES.index(direction)

        if normalized == "line":
            if normalized == previous_mode:
                return  # unchanged: do not touch a hand-edited box
            box = rebuild_port_width_box(port.start, port.stop, direction, "line")
            if box is None:
                return
            port.start = list(box[0])
            port.stop = list(box[1])
            port.expressions = self._drop_port_expressions(
                port, [index for index in range(3) if index != direction_index]
            )
            return

        width_index = PORT_WIDTH_AXES.index(normalized)
        other_index = 3 - direction_index - width_index
        span, metal = self._port_width_span(
            str(getattr(port, "metal", "") or ""),
            port.start,
            port.stop,
            direction,
            normalized,
        )
        if span is not None and span[1] - span[0] > 1e-9:
            current_width = abs(
                float(port.stop[width_index]) - float(port.start[width_index])
            )
            if normalized != previous_mode or current_width <= 1e-9:
                box = rebuild_port_width_box(
                    port.start, port.stop, direction, normalized, span
                )
                if box is not None:
                    port.start = list(box[0])
                    port.stop = list(box[1])
                    port.expressions = self._drop_port_expressions(
                        port,
                        [index for index in range(3) if index != direction_index],
                    )
                    if metal and metal != str(getattr(port, "metal", "") or ""):
                        port.metal = metal
                        self._log(
                            f"  Port {port.name}: width taken from metal "
                            f"'{metal}' along {normalized.upper()}"
                        )
            return

        if normalized == previous_mode:
            return
        # No usable metal width: keep the chosen width axis but make a sheet
        # towards the other in-plane axis (the old fallback behaviour).
        port.start[other_index] = port.stop[other_index] = 0.5 * (
            float(port.start[other_index]) + float(port.stop[other_index])
        )
        port.expressions = self._drop_port_expressions(port, [other_index])
        self._log(
            f"  Port {port.name}: metal '{getattr(port, 'metal', '') or '?'}' "
            f"has no extent along {normalized.upper()} — keep the box, widen it "
            "by hand"
        )

    def _on_mesh_port_place(self, request) -> None:
        """A click in the Mesh Viewer's port mode: configure a port there.

        ``request`` comes from the viewer and already holds the computed box: the
        port runs along the slice normal from the bottom face of the clicked metal
        to the top face of the next metal surface (lumped area/MSL: as wide as
        the clicked metal along the chosen in-plane axis; MSL is also one mesh
        cell long along the line). The dialog opens prefilled and the port is
        appended on OK.
        """
        viewer = self.mesh_viewer
        if self._polar_ports_blocked():  # lumped ports need a cartesian mesh
            viewer.clear_port_marker()
            return

        from app.models.project import PortDef as _PD
        from app.ui.geometry_editors import PortDialog

        req = dict(request or {})
        start = [float(v) for v in (req.get("start") or [0.0, 0.0, 0.0])]
        stop = [float(v) for v in (req.get("stop") or start)]
        kind = str(req.get("type") or "lumped")
        width_axis = str(req.get("width_axis") or "").strip().lower()
        pd = self.settings.port_defaults()
        seed = _PD(
            name=f"in{len(self.project.ports) + 1}",
            type=kind if kind in ("lumped", "msl") else "lumped",  # type: ignore[arg-type]
            start=list(start),
            stop=list(stop),
            resistance=float(pd.get("resistance", 50.0)),
            excite_port=bool(pd.get("excite_port", True)),
            mesh_dirs=str(pd.get("mesh_dirs") or "xyz"),
            direction=str(req.get("direction") or pd.get("direction") or "z"),
            prop_direction=str(req.get("prop_direction") or ""),
            exc_direction=str(req.get("exc_direction") or ""),
            lumped_width=(width_axis if kind == "lumped" else "line") or "line",
            metal=str(req.get("metal") or ""),
        )
        where_extra = ""
        if req.get("metal") or req.get("partner"):
            side = "below" if req.get("side") == "below" else "above"
            where_extra = (
                f" [{req.get('metal') or '?'} → {req.get('partner') or '?'} ({side})]"
            )
        if kind == "msl" or (kind == "lumped" and width_axis):
            where_extra += f" width along {width_axis.upper()}"
        self._log(
            f"Placed {kind.upper()} port candidate at "
            f"x={start[0]:.4g}, y={start[1]:.4g}, z={start[2]:.4g}"
            f"{where_extra}"
        )
        if req.get("warning"):
            self._log(f"  {req['warning']}")
        dlg = PortDialog(
            self,
            port=seed,
            coord_system=self.project.mesh.coord_system,
            width_preview=self._port_width_preview,
        )
        try:
            while dlg.exec():
                port = dlg.result_port
                if port is None or port.start != port.stop:
                    break
                QMessageBox.warning(
                    self,
                    "Port",
                    "Start and Stop are identical - the port has no length.\n"
                    "Give it a gap (e.g. change one end) so openEMS can excite it.",
                )
        finally:
            viewer.clear_port_marker()
        port = dlg.result_port
        if port is None or port.start == port.stop:
            return  # cancelled / still degenerate
        self._apply_port_width(port, previous=seed.lumped_width)
        self.project.ports.append(port)
        self._refresh_ports()
        self.mesh_viewer.set_ports(self.project.ports)
        self._log(
            f"Port {port.name}: {port.type}{self._port_width_text(port)} "
            f"{port.start}→{port.stop} R={port.resistance}"
            + ("  [reversed: Start/Stop swapped]" if getattr(port, "reverse", False) else "")
        )

    @staticmethod
    def _port_width_text(port, short: bool = False) -> str:
        """``", area along Y"`` for a lumped area port, ``", line"`` for a line.

        ``short`` drops the "line" marker (compact port list).
        """
        if str(getattr(port, "type", "")) != "lumped":
            return ""
        mode = str(getattr(port, "lumped_width", "line") or "line").lower()
        if mode in ("x", "y", "z"):
            return f", area along {mode.upper()}"
        return "" if short else ", line"

    def _selected_port_index(self) -> int:
        row = self.port_list.currentRow()
        if row < 0 or row >= len(self.project.ports):
            return -1
        return row

    def _on_edit_port(self, _item=None) -> None:
        from app.ui.geometry_editors import PortDialog

        if self._polar_ports_blocked():
            return

        idx = self._selected_port_index()
        if idx < 0:
            self._log("Select a port to edit (double-click a row)")
            return
        old = self.project.ports[idx]
        old_mode = str(getattr(old, "lumped_width", "line") or "line").lower()
        dlg = PortDialog(
            self,
            port=old,
            coord_system=self.project.mesh.coord_system,
            width_preview=self._port_width_preview,
        )
        if dlg.exec() and dlg.result_port:
            new_port = dlg.result_port
            self._apply_port_width(new_port, previous=old_mode)
            self.project.ports[idx] = new_port
            self._refresh_ports()
            self.mesh_viewer.set_ports(self.project.ports)
            if idx < self.port_list.count():
                self.port_list.setCurrentRow(idx)
            self._log(
                f"Port updated: {new_port.name} {new_port.type}"
                f"{self._port_width_text(new_port)} "
                f"{new_port.start}→{new_port.stop} "
                f"R={new_port.resistance} dir={new_port.direction} "
                f"excite={new_port.excite_port} reverse={new_port.reverse}"
            )

    def _on_remove_port(self) -> None:
        idx = self._selected_port_index()
        if idx < 0:
            self._log("Select a port to remove")
            return
        p = self.project.ports.pop(idx)
        self._refresh_ports()
        self._log(f"Port removed: {p.name}")

    def _default_dump_box(self):
        """A non-degenerate default field-dump box: geometry bbox + ~10 % margin.

        A dump defaulting to [0,0,0]→[0,0,0] is a single point and produces an
        empty result — so seed the dialog with the structure's extent instead.
        """
        import math

        from app.meshing.bounds import cartesian_primitive_bbox

        lo = [math.inf] * 3
        hi = [-math.inf] * 3
        for pr in self.primitives or []:
            bb = cartesian_primitive_bbox(pr)
            if bb is None:
                continue
            for i in range(3):
                lo[i] = min(lo[i], float(bb[0][i]))
                hi[i] = max(hi[i], float(bb[1][i]))
        if not all(math.isfinite(v) for v in lo):
            return None
        span = max(hi[i] - lo[i] for i in range(3)) or 1.0
        pad = 0.1 * span
        return [lo[i] - pad for i in range(3)], [hi[i] + pad for i in range(3)]

    def _dump_fit_boxes(self):
        """(geometry bbox, NF2FF box) as ((lo,hi)|None, (lo,hi)|None) for the dump dialog."""
        fit = self._default_dump_box()
        nf = self.project.nf2ff
        nf_box = None
        try:
            lo = [float(v) for v in nf.start]
            hi = [float(v) for v in nf.stop]
            if any(abs(hi[i] - lo[i]) > 1e-9 for i in range(3)):
                nf_box = (lo, hi)
        except Exception:  # noqa: BLE001
            nf_box = None
        return fit, nf_box

    def _on_add_dump(self) -> None:
        from app.models.project import DumpDef
        from app.ui.geometry_editors import DumpDialog

        fit, nf_box = self._dump_fit_boxes()
        seed = None
        if fit is not None:
            f0 = float(getattr(self.project.mesh, "target_frequency", 0) or 2.45e9)
            seed = DumpDef(
                name="Et", quantity="E", start=fit[0], stop=fit[1], frequency=f0
            )
        mesh_lines = self._estimate_mesh_lines()

        def _size(dump, _lines=mesh_lines):
            return self._dump_size_estimate_text(dump, _lines)

        dlg = DumpDialog(
            self,
            dump=seed,
            coord_system=self.project.mesh.coord_system,
            fit_box=fit,
            nf2ff_box=nf_box,
            size_estimate=_size,
        )
        if dlg.exec() and dlg.result:
            d = dlg.result
            self.project.dumps = [x for x in self.project.dumps if x.name != d.name]
            self.project.dumps.append(d)
            self._log(f"Field dump: {d.name} ({d.quantity}) {d.start}→{d.stop}")
            self._refresh_tree()

    def _update_viewer_nf2ff(self) -> None:
        """Push a changed NF2FF box to the Mesh Viewer so the frame updates now."""
        try:
            if getattr(self.mesh_viewer, "_csx", None) is None:
                self._log("(Mesh Viewer: build mesh first — the NF2FF frame is drawn from the built mesh)")
                self._refresh_design_viewer(fit=False)
                return
            nf = self.project.nf2ff
            enabled = bool(
                getattr(self.project.sim, "nf2ff_enabled", False)
                and getattr(nf, "enabled", False)
            )
            self.mesh_viewer.set_nf2ff(nf if enabled else None)
            self._refresh_design_viewer(fit=False)
        except Exception as e:  # noqa: BLE001 — viewer must not block editing
            print(f"viewer NF2FF refresh failed: {e}")

    def _on_edit_nf2ff(self) -> None:
        from app.ui.geometry_editors import NF2FFBoxDialog

        if self.project.mesh.is_cylindrical:
            self._log(
                "NF2FF far-field is not supported in cylindrical mode — box editing disabled "
                "(S-params and field dumps still work)"
            )
            return
        n = self.project.nf2ff
        dlg = NF2FFBoxDialog(
            self,
            start=n.start,
            stop=n.stop,
            center=n.center,
            expressions=getattr(n, "expressions", {}),
        )
        if dlg.exec() and dlg.result_start and dlg.result_stop:
            n.start = dlg.result_start
            n.stop = dlg.result_stop
            n.expressions = dict(getattr(dlg, "result_expressions", {}) or {})
            n.center = [
                0.5 * (dlg.result_start[i] + dlg.result_stop[i]) for i in range(3)
            ]
            n.enabled = True
            self._set_nf2ff_box_mode("manual")
            self.project.sim.nf2ff_enabled = True
            self.chk_nf2ff.setChecked(True)
            self._log(f"NF2FF box: {n.start} → {n.stop}")
            self._refresh_tree()
            self._update_viewer_nf2ff()

    def _on_fit_nf2ff(self) -> None:
        if self.project.mesh.is_cylindrical:
            self._log(
                "Fit NF2FF: far-field is not supported in cylindrical mode — skipped"
            )
            return
        xs: list[float] = []
        ys: list[float] = []
        zs: list[float] = []
        from app.meshing.bounds import cartesian_primitive_bbox

        for pr in self.primitives:
            bb = cartesian_primitive_bbox(pr)
            if bb is None:
                continue
            lo, hi = bb
            xs += [lo[0], hi[0]]
            ys += [lo[1], hi[1]]
            zs += [lo[2], hi[2]]
        for gf in self.project.geometry_files:
            # bounds not always stored on GeometryFile; skip
            del gf
        if not xs:
            self._log("Fit NF2FF: no primitives/geometry bounds found")
            return
        from app.meshing.bounds import nf2ff_fit_box, nf2ff_fit_margin_units
        from app.meshing.rules import compute_targets

        t = compute_targets(self.project.mesh)
        margin = nf2ff_fit_margin_units(
            self.project.mesh, self.project.sim, self.project.boundary, t
        )
        start, stop = nf2ff_fit_box(
            [min(xs), min(ys), min(zs)], [max(xs), max(ys), max(zs)], margin
        )
        n = self.project.nf2ff
        n.start = [float(v) for v in start]
        n.stop = [float(v) for v in stop]
        n.center = [0.5 * (start[i] + stop[i]) for i in range(3)]
        n.expressions = {}
        n.enabled = True
        self._set_nf2ff_box_mode("auto")
        self.project.sim.nf2ff_enabled = True
        self.chk_nf2ff.setChecked(True)
        self._log(f"NF2FF fitted to geometry + air margin≈{margin:.3g}: {n.start} → {n.stop}")
        from app.meshing.bounds import (
            NF2FF_RECOMMENDED_CLEARANCE_LAMBDA,
            nf2ff_air_margin_advice,
        )

        quarter = NF2FF_RECOMMENDED_CLEARANCE_LAMBDA * float(t.lambda_min_units)
        if margin < quarter * (1.0 - 1e-6):
            # The fit is capped by the PML rule (λ/4 + 2 cells kept to the
            # PML): pressing Fit again gives the same box, so say what to
            # enlarge instead of leaving the pre-run warning unexplained.
            advice = nf2ff_air_margin_advice(self.project.mesh, self.project.sim, t)
            self._log(
                f"WARNING NF2FF: the box is only {margin:.4g} from the geometry "
                f"(< lambda/4 = {quarter:.4g}) because the air margin leaves no "
                f"more room before the PML; needed air margin ≈ "
                f"{advice['air_margin']:.4g}. Fix: {advice['text']}."
            )
        self._refresh_tree()
        self._update_viewer_nf2ff()

    def _tree_item(
        self, text: str, kind: str, index: int, *, depth: int = 0
    ) -> QListWidgetItem:
        it = QListWidgetItem(text)
        it.setData(Qt.UserRole, kind)
        it.setData(Qt.UserRole + 1, index)
        it.setData(Qt.UserRole + 2, int(depth))
        it.setToolTip(
            "Double-click to edit"
            if kind not in ("geom", "vars")
            else (
                "Double-click to edit named geometry variables"
                if kind == "vars"
                else "Imported geometry (read-only) - edit in FreeCAD"
            )
        )
        return it

    def _group_visibility_state(self, names: list[str]):
        """Aggregate Mesh-Viewer visibility of a primitive group."""
        if not names:
            return Qt.CheckState.Checked
        visible = [
            bool(self._object_display(name).get("visible", True))
            for name in names
        ]
        if all(visible):
            return Qt.CheckState.Checked
        if not any(visible):
            return Qt.CheckState.Unchecked
        return Qt.CheckState.PartiallyChecked

    def _group_display_label(self, item) -> str:
        key = str(item.data(Qt.UserRole + 3) or "")
        label = str(item.data(Qt.UserRole + 4) or "")
        if not label and key:
            label = key.split(":", 1)[-1]
        return label or key or "group"

    def _group_arrow_icon(self, collapsed: bool):
        """Native Qt expand/collapse arrow (avoids missing Unicode glyphs)."""
        style = self.style()
        pixmap = (
            QStyle.StandardPixmap.SP_ArrowRight
            if collapsed
            else QStyle.StandardPixmap.SP_ArrowDown
        )
        return style.standardIcon(pixmap)

    def _on_tree_item_changed(self, item: QListWidgetItem) -> None:
        """Toggle visibility of all objects when a group checkbox changes."""
        if getattr(self, "_tree_rebuilding", False):
            return
        if str(item.data(Qt.UserRole) or "") != "group":
            return
        if str(item.data(Qt.UserRole + 5) or "") != "visibility":
            return
        key = str(item.data(Qt.UserRole + 3) or "")
        names = list(getattr(self, "_tree_group_names", {}).get(key, []))
        if not names:
            return
        visible = item.checkState() != Qt.CheckState.Unchecked
        label = self._group_display_label(item)
        self._set_objects_visible(
            names,
            visible,
            describe=f"group '{label}' ({len(names)} object(s))",
        )

    def _update_tree_visibility_marks(self) -> None:
        """Refresh group checkboxes and hidden-child styling after a toggle."""
        if getattr(self, "_tree_rebuilding", False):
            return
        self._tree_rebuilding = True
        try:
            for row in range(self.tree.count()):
                item = self.tree.item(row)
                kind = str(item.data(Qt.UserRole) or "")
                if kind == "group":
                    if str(item.data(Qt.UserRole + 5) or "") != "visibility":
                        continue
                    key = str(item.data(Qt.UserRole + 3) or "")
                    names = getattr(self, "_tree_group_names", {}).get(key, [])
                    item.setCheckState(self._group_visibility_state(names))
                elif kind == "prim":
                    try:
                        idx = int(item.data(Qt.UserRole + 1))
                    except (TypeError, ValueError):
                        continue
                    if not (0 <= idx < len(self.primitives)):
                        continue
                    name = str(self.primitives[idx].get("name") or "")
                    hidden = not bool(
                        self._object_display(name).get("visible", True)
                    )
                    item.setData(
                        Qt.ItemDataRole.ForegroundRole,
                        QColor("#888888") if hidden else None,
                    )
        finally:
            self._tree_rebuilding = False

    def _refresh_tree(self) -> None:
        # a rebuild re-selects the previous row: that must not move the slice
        # plane (only a real click in the list focuses the object)
        self._tree_rebuilding = True
        prev: tuple[str, int] = ("", -1)
        prev_group_key = ""
        cur = self.tree.currentItem()
        if cur is not None:
            k_raw = cur.data(Qt.UserRole)
            i_raw = cur.data(Qt.UserRole + 1)
            prev = (
                "" if k_raw is None else str(k_raw),
                -1 if i_raw is None else int(i_raw),
            )
            prev_group_key = str(cur.data(Qt.UserRole + 3) or "")
        self.tree.clear()
        self._tree_group_names = {}
        restore_row = -1

        group_ordinal = 0

        def _add(
            text: str,
            kind: str,
            index: int,
            *,
            depth: int = 0,
            hidden: bool = False,
        ) -> None:
            nonlocal restore_row
            item = self._tree_item(text, kind, index, depth=depth)
            self.tree.addItem(item)
            item.setHidden(bool(hidden))
            if kind == prev[0] and index == prev[1]:
                restore_row = self.tree.count() - 1

        def _add_group_header(
            key: str,
            label: str,
            count: int,
            *,
            depth: int = 0,
            visibility_names: list[str] | None = None,
            hidden: bool = False,
        ) -> bool:
            """Append one bold group heading; return True when collapsed."""
            nonlocal restore_row, group_ordinal
            expanded = getattr(self, "_tree_expanded_groups", set())
            collapsed = key not in expanded
            header = QListWidgetItem(f"{label} ({count})")
            header.setIcon(self._group_arrow_icon(collapsed))
            header.setData(Qt.UserRole, "group")
            header.setData(Qt.UserRole + 1, int(group_ordinal))
            group_ordinal += 1
            header.setData(Qt.UserRole + 2, int(depth))
            header.setData(Qt.UserRole + 3, key)
            header.setData(Qt.UserRole + 4, label)
            is_visibility = visibility_names is not None
            header.setData(
                Qt.UserRole + 5, "visibility" if is_visibility else "section"
            )
            flags = (
                header.flags()
                | Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
            )
            if is_visibility:
                flags |= Qt.ItemFlag.ItemIsUserCheckable
                header.setFlags(flags)
                header.setCheckState(
                    self._group_visibility_state(list(visibility_names or []))
                )
                header.setToolTip(
                    f"{label} ({len(visibility_names or [])} object(s))\n"
                    "Checkbox: show/hide these objects in the Mesh Viewer and "
                    "3D Design (display only - simulation is unchanged).\n"
                    "Double-click: collapse/expand this group."
                )
            else:
                header.setFlags(flags)
                header.setToolTip(
                    f"{label} ({count} entries)\n"
                    "Double-click: collapse/expand this group."
                )
            font = header.font()
            font.setBold(True)
            header.setFont(font)
            self.tree.addItem(header)
            header.setHidden(bool(hidden))
            if prev[0] == "group" and prev_group_key == key:
                restore_row = self.tree.count() - 1
            return collapsed
        # File-level entries are flat; primitives, materials and ports are
        # grouped into collapsible sections below.

        if self.project.variables:
            parts = []
            for v in self.project.variables[:4]:
                try:
                    value_text = f"{float(v.value):g}"
                except (TypeError, ValueError):
                    value_text = str(v.value)
                parts.append(f"{v.name}={value_text}")
            if len(self.project.variables) > 4:
                parts.append("…")
            _add(f"Vars: {', '.join(parts)}", "vars", 0)
        sweep = getattr(self.project, "sweep", None)
        if sweep is None:
            _add("Sweep: off", "sweep", 0)
        else:
            state = "on" if bool(getattr(sweep, "enabled", False)) else "off"
            text = f"Sweep: {state} · {sweep.summary()}"
            if bool(getattr(sweep, "full_smatrix", False)):
                text += " · full S"
            _add(text, "sweep", 0)
        for i, gf in enumerate(self.project.geometry_files):
            _add(f"Geom: {Path(gf.path).name} [{gf.format}]", "geom", i)
        def _primitive_text(index: int, pr: dict) -> str:
            kind = pr.get("kind", "box")
            if kind == "lumped":
                try:
                    detail = (
                        f"R={float(pr.get('resistance', 0.0)):g}Ω "
                        f"L={float(pr.get('inductance', 0.0)) * 1e9:g}nH "
                        f"C={float(pr.get('capacitance', 0.0)) * 1e12:g}pF"
                    )
                except (TypeError, ValueError):
                    detail = "R/L/C"
                return f"Prim: {pr.get('name')} (lumped {detail})"
            return (
                f"Prim: {pr.get('name')} ({kind}/{pr.get('material', '?')})"
            )

        groups = _group_primitive_indices(list(self.primitives))
        for group_key, group_label, indices in groups:
            names = [
                str(self.primitives[i].get("name") or "")
                for i in indices
                if str(self.primitives[i].get("name") or "")
            ]
            self._tree_group_names[group_key] = names
            collapsed = _add_group_header(
                group_key,
                group_label,
                len(indices),
                depth=0,
                visibility_names=names,
            )
            for i in indices:
                pr = self.primitives[i]
                item = self._tree_item(
                    _primitive_text(i, pr), "prim", i, depth=1
                )
                name = str(pr.get("name") or "")
                if name and not self._object_display(name).get("visible", True):
                    item.setData(
                        Qt.ItemDataRole.ForegroundRole, QColor("#888888")
                    )
                self.tree.addItem(item)
                item.setHidden(bool(collapsed))
                if prev[0] == "prim" and prev[1] == i:
                    restore_row = self.tree.count() - 1
        for i, a in enumerate(self.project.assignments):
            _add(
                f"Assign: {a.object_name} -> {a.role}/{a.material}",
                "assign",
                i,
            )

        materials = list(self.project.materials or [])
        if materials:
            collapsed_materials = _add_group_header(
                "section:materials", "Materials", len(materials), depth=0
            )
            material_entries: list[tuple[str, str, int]] = []
            for i, m in enumerate(materials):
                mkind = str(getattr(m, "kind", "other") or "other").lower()
                ml = _MATERIAL_KIND_GROUP_LABELS.get(
                    mkind, mkind.replace("_", " ").title() or "Other"
                )
                material_entries.append((f"materials:{mkind}", ml, i))
            for sub_key, sub_label, sub_indices in _group_entries_by_key(
                material_entries
            ):
                collapsed_sub = _add_group_header(
                    sub_key,
                    sub_label,
                    len(sub_indices),
                    depth=1,
                    hidden=collapsed_materials,
                )
                for i in sub_indices:
                    m = materials[i]
                    _add(
                        f"Mat: {m.name} ({m.kind})",
                        "mat",
                        i,
                        depth=2,
                        hidden=collapsed_materials or collapsed_sub,
                    )

        ports = list(self.project.ports or [])
        if ports:
            collapsed_ports = _add_group_header(
                "section:ports", "Ports", len(ports), depth=0
            )
            port_entries: list[tuple[str, str, int]] = []
            for i, p in enumerate(ports):
                ptype = str(getattr(p, "type", "lumped") or "lumped").lower()
                pl = _PORT_TYPE_GROUP_LABELS.get(
                    ptype, f"{ptype.replace('_', ' ').title()} Ports"
                )
                port_entries.append((f"ports:{ptype}", pl, i))
            for sub_key, sub_label, sub_indices in _group_entries_by_key(
                port_entries
            ):
                collapsed_sub = _add_group_header(
                    sub_key,
                    sub_label,
                    len(sub_indices),
                    depth=1,
                    hidden=collapsed_ports,
                )
                for i in sub_indices:
                    p = ports[i]
                    off = (
                        "" if bool(getattr(p, "active", True)) else " [off]"
                    )
                    rev = (
                        " [rev]"
                        if bool(getattr(p, "reverse", False))
                        else ""
                    )
                    _add(
                        f"Port: {p.name} {p.type}"
                        f"{self._port_width_text(p, short=True)} "
                        f"{p.start}→{p.stop}{rev}{off}",
                        "port",
                        i,
                        depth=2,
                        hidden=collapsed_ports or collapsed_sub,
                    )
        for i, d in enumerate(self.project.dumps):
            _add(f"Dump: {d.name} ({d.quantity})", "dump", i)
        n = self.project.nf2ff
        _add(
            f"NF2FF: {'on' if n.enabled else 'off'} {n.start}→{n.stop}",
            "nf2ff",
            0,
        )
        if restore_row >= 0:
            self.tree.setCurrentRow(restore_row)
        self._tree_rebuilding = False
        # geometry edits (add / edit / remove / import) become visible in the
        # Mesh Viewer right away — the list refresh is the common end point of
        # all those actions
        self._maybe_refresh_viewer_geometry()
        # Keep the embedded 3D design view in sync with the same edits; the
        # camera is preserved unless the tab is opened explicitly.
        self._refresh_design_viewer(fit=False)

    def _tree_key_press(self, event) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self._on_delete_selected_tree()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._on_edit_selected_tree()
            event.accept()
            return
        QListWidget.keyPressEvent(self.tree, event)

    def _current_tree_entry(self) -> tuple[str, int]:
        item = self.tree.currentItem()
        if item is None:
            return "", -1
        kind_raw = item.data(Qt.UserRole)
        idx_raw = item.data(Qt.UserRole + 1)
        kind = "" if kind_raw is None else str(kind_raw)
        idx = -1 if idx_raw is None else int(idx_raw)
        return kind, idx

    def _on_edit_selected_tree(self) -> None:
        kind, idx = self._current_tree_entry()
        if not kind:
            self._log("Select a tree entry to edit (double-click also works)")
            return
        self._edit_tree_entry(kind, idx)

    def _on_delete_selected_tree(self) -> None:
        kind, idx = self._current_tree_entry()
        if not kind:
            self._log("Select a tree entry to remove (Delete key or Geometry menu)")
            return
        if kind == "group":
            self._log(
                "Group headings cannot be removed - remove or edit the "
                "entries inside (or collapse the group)."
            )
            return
        if kind == "vars":
            self._log("Variables are edited as a table (Geometry -> Variables…)")
            return
        if kind == "sweep":
            if self.project.sweep is None:
                self._log("Sweep is already off")
                return
            reply = QMessageBox.question(
                self,
                "Remove sweep",
                "Remove the project's variable-sweep definition? "
                "The variables themselves are kept.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply == QMessageBox.StandardButton.Yes:
                self.project.sweep = None
                self._refresh_tree()
                self._log("Variable sweep removed")
            return
        if kind == "geom":
            gf = (
                self.project.geometry_files[idx]
                if 0 <= idx < len(self.project.geometry_files)
                else None
            )
            name = Path(gf.path).name if gf else "?"
            self.project.geometry_files.pop(idx)
            self._log(f"Geometry file removed from project: {name}")
            self._refresh_tree()
            return
        if kind == "nf2ff":
            n = self.project.nf2ff
            n.enabled = False
            n.start = [-20, -20, -20]
            n.stop = [20, 20, 20]
            n.center = [0, 0, 0]
            n.expressions = {}
            self.project.sim.nf2ff_enabled = False
            self.chk_nf2ff.setChecked(False)
            self._log("NF2FF disabled and reset")
            self._refresh_tree()
            return
        self._remove_tree_entry(kind, idx)

    def _on_duplicate_selected_tree(self) -> None:
        """Insert a deep copy of the selected tree entry right after it.

        Copies get a unique ``… (copy)`` name (prim/mat/port/dump); the copy
        is selected afterwards, so repeated duplication chains naturally.
        """
        kind, idx = self._current_tree_entry()
        if not kind:
            self._log("Select a tree entry to duplicate (right-click → Duplicate)")
            return
        if kind not in DUP_TREE_KINDS:
            self._log(f"'{kind}' entries cannot be duplicated")
            return
        import copy as _copy
        import re as _re

        def _uniq(base: object, taken) -> str:
            base = _re.sub(r" \(copy( \d+)?\)$", "", str(base or "item"))
            names = {str(t) for t in taken if t}
            cand = f"{base} (copy)"
            n = 2
            while cand in names:
                cand = f"{base} (copy {n})"
                n += 1
            return cand

        if kind == "prim":
            if not (0 <= idx < len(self.primitives)):
                return
            pr = _copy.deepcopy(self.primitives[idx])
            pr["name"] = _uniq(pr.get("name"), [p.get("name") for p in self.primitives])
            self.primitives.insert(idx + 1, pr)
            label = f"Primitive duplicated: {pr['name']}"
            self._refresh_tree()
        elif kind == "assign":
            if not (0 <= idx < len(self.project.assignments)):
                return
            a = _copy.deepcopy(self.project.assignments[idx])
            self.project.assignments.insert(idx + 1, a)
            self._sync_assignment_materials_to_primitives()
            label = f"Assignment duplicated: {a.object_name} -> {a.role}/{a.material}"
            self._refresh_tree()
        elif kind == "mat":
            if not (0 <= idx < len(self.project.materials)):
                return
            m = _copy.deepcopy(self.project.materials[idx])
            m.name = _uniq(m.name, [x.name for x in self.project.materials])
            self.project.materials.insert(idx + 1, m)
            label = f"Material duplicated: {m.name}"
            self._refresh_materials()  # also refreshes the tree
        elif kind == "port":
            if not (0 <= idx < len(self.project.ports)):
                return
            p = _copy.deepcopy(self.project.ports[idx])
            p.name = _uniq(p.name, [x.name for x in self.project.ports])
            self.project.ports.insert(idx + 1, p)
            label = f"Port duplicated: {p.name}"
            self._refresh_ports()  # also refreshes the tree
        elif kind == "dump":
            if not (0 <= idx < len(self.project.dumps)):
                return
            d = _copy.deepcopy(self.project.dumps[idx])
            d.name = _uniq(d.name, [x.name for x in self.project.dumps])
            self.project.dumps.insert(idx + 1, d)
            label = f"Field dump duplicated: {d.name}"
            self._refresh_tree()
        else:  # pragma: no cover - guarded by DUP_TREE_KINDS
            return
        self._select_tree_entry(kind, idx + 1)
        self._log(label)

    def _select_tree_entry(self, kind: str, idx: int) -> None:
        """Move the current-row cursor to the (kind, idx) tree entry."""
        for i in range(self.tree.count()):
            it = self.tree.item(i)
            if it.data(Qt.UserRole) == kind and it.data(Qt.UserRole + 1) == idx:
                self.tree.setCurrentRow(i)
                self.tree.scrollToItem(it)
                self.tree.setFocus()
                return

    def _on_tree_double_clicked(self, item: QListWidgetItem) -> None:
        kind_raw = item.data(Qt.UserRole)
        idx_raw = item.data(Qt.UserRole + 1)
        kind = "" if kind_raw is None else str(kind_raw)
        idx = 0 if idx_raw is None else int(idx_raw)
        if kind == "group":
            key = str(item.data(Qt.UserRole + 3) or "")
            if key:
                expanded = getattr(self, "_tree_expanded_groups", set())
                if key in expanded:
                    expanded.discard(key)
                else:
                    expanded.add(key)
                self._refresh_tree()
            return
        self._edit_tree_entry(kind, idx)

    def _selected_object_names(self) -> list[str]:
        """Scene-object names for all selected Prim/group entries (unique)."""
        names: list[str] = []
        for item in self.tree.selectedItems():
            k_raw = item.data(Qt.UserRole)
            i_raw = item.data(Qt.UserRole + 1)
            kind = "" if k_raw is None else str(k_raw)
            idx = -1 if i_raw is None else int(i_raw)
            if kind == "group":
                key = str(item.data(Qt.UserRole + 3) or "")
                for name in getattr(self, "_tree_group_names", {}).get(key, []):
                    if name and name not in names:
                        names.append(name)
            elif kind == "prim" and 0 <= idx < len(self.primitives):
                name = str(self.primitives[idx].get("name") or "")
                if name and name not in names:
                    names.append(name)
        return names

    def _set_objects_visible(
        self, names: list[str], visible: bool, *, describe: str = ""
    ) -> None:
        if not names:
            return
        if not isinstance(getattr(self.project, "object_display", None), dict):
            self.project.object_display = {}
        for name in names:
            d = self._object_display(name)
            d["visible"] = bool(visible)
            self.project.object_display[name] = normalize_display(d)
        self._update_tree_visibility_marks()
        viewer = getattr(self, "mesh_viewer", None)
        if viewer is not None:
            try:
                viewer.refresh_view()
            except Exception as e:  # noqa: BLE001
                print("mesh viewer visibility refresh failed:", e)
        self._refresh_design_viewer(fit=False)
        self._log(
            f"{'Shown' if visible else 'Hidden'} {len(names)} object(s): "
            + (describe or ", ".join(names))
        )

    def _on_tree_context_menu(self, pos) -> None:
        from PySide6.QtWidgets import QMenu

        item = self.tree.itemAt(pos)
        if item is None:
            # empty space below the tree: panel options (hide the pane)
            self._build_project_panel_menu().exec(self.tree.viewport().mapToGlobal(pos))
            return
        kind_raw = item.data(Qt.UserRole)
        idx_raw = item.data(Qt.UserRole + 1)
        kind = "" if kind_raw is None else str(kind_raw)
        idx = 0 if idx_raw is None else int(idx_raw)
        # A right-click on a selected row keeps the multi-selection; a
        # right-click on another row starts a new single selection.
        if item not in self.tree.selectedItems():
            self.tree.clearSelection()
            item.setSelected(True)
            self.tree.setCurrentItem(item)
        menu = QMenu(self)
        selected_names = self._selected_object_names()
        act_show = menu.addAction("Show selected objects")
        act_show.setEnabled(bool(selected_names))
        act_hide = menu.addAction("Hide selected objects")
        act_hide.setEnabled(bool(selected_names))
        act_toggle_group = None
        if kind == "group":
            menu.addSeparator()
            group_key = str(item.data(Qt.UserRole + 3) or "")
            group_label = self._group_display_label(item)
            collapsed = group_key not in getattr(
                self, "_tree_expanded_groups", set()
            )
            act_toggle_group = menu.addAction(
                f"Expand '{group_label}'"
                if collapsed
                else f"Collapse '{group_label}'"
            )
        menu.addSeparator()
        act_edit = menu.addAction("Edit…")
        act_edit.setEnabled(kind not in ("geom", "group"))
        act_dup = menu.addAction("Duplicate")
        act_dup.setEnabled(kind in DUP_TREE_KINDS)
        act_del = menu.addAction("Remove")
        act_del.setEnabled(kind in {"geom", "prim", "assign", "mat", "port", "dump", "nf2ff"})
        menu.addSeparator()
        self._add_project_panel_add_menu(menu)
        menu.addSeparator()
        self._add_object_selection_choices(menu)
        chosen = menu.exec(self.tree.viewport().mapToGlobal(pos))
        if chosen is act_show:
            self._set_objects_visible(selected_names, True)
        elif chosen is act_hide:
            self._set_objects_visible(selected_names, False)
        elif act_toggle_group is not None and chosen is act_toggle_group:
            group_key = str(item.data(Qt.UserRole + 3) or "")
            if group_key:
                expanded = getattr(self, "_tree_expanded_groups", set())
                if group_key in expanded:
                    expanded.discard(group_key)
                else:
                    expanded.add(group_key)
                self._refresh_tree()
        elif chosen is act_edit:
            self._edit_tree_entry(kind, idx)
        elif chosen is act_dup:
            self._on_duplicate_selected_tree()
        elif chosen is act_del:
            self._on_delete_selected_tree()

    def _edit_tree_entry(self, kind: str, idx: int) -> None:
        if kind == "group":
            self._log(
                "Group heading: double-click to collapse/expand; geometry "
                "groups can be shown/hidden with their checkbox."
            )
            return
        if kind == "vars":
            self._on_edit_variables()
            return
        if kind == "sweep":
            self._on_edit_sweep()
            return
        if kind == "geom":
            gf = self.project.geometry_files[idx] if 0 <= idx < len(self.project.geometry_files) else None
            if gf:
                self._log(
                    f"Geometry file: {gf.path} [{gf.format}] — "
                    "edit in FreeCAD, then re-import (FreeCAD... / Import Geometry...)"
                )
            return
        if kind == "prim":
            if not (0 <= idx < len(self.primitives)):
                return
            pr = self.primitives[idx]
            ptype = str(pr.get("kind", "box"))
            if ptype in {
                "box",
                "cylinder",
                "cylindrical_shell",
                "sphere",
                "spherical_shell",
                "polygon",
                "wire",
                "curve",
                "lumped",
            }:
                if ptype in {
                    "cylindrical_shell",
                    "sphere",
                    "spherical_shell",
                    "polygon",
                    "wire",
                    "curve",
                    "lumped",
                } and self._polar_prim_blocked(ptype):
                    return
                from app.ui.geometry_editors import (
                    PrimitiveBoxDialog,
                    PrimitiveCurveDialog,
                    PrimitiveCylinderDialog,
                    PrimitiveCylindricalShellDialog,
                    PrimitiveLumpedElementDialog,
                    PrimitivePolygonDialog,
                    PrimitiveSphereDialog,
                    PrimitiveSphericalShellDialog,
                    PrimitiveWireDialog,
                )

                dialog_cls = {
                    "box": PrimitiveBoxDialog,
                    "cylinder": PrimitiveCylinderDialog,
                    "cylindrical_shell": PrimitiveCylindricalShellDialog,
                    "sphere": PrimitiveSphereDialog,
                    "spherical_shell": PrimitiveSphericalShellDialog,
                    "polygon": PrimitivePolygonDialog,
                    "wire": PrimitiveWireDialog,
                    "curve": PrimitiveCurveDialog,
                    "lumped": PrimitiveLumpedElementDialog,
                }[ptype]
                kwargs: dict[str, object] = {
                    "prim": pr,
                    "coord_system": self.project.mesh.coord_system,
                    "display": self._object_display(str(pr.get("name") or "")),
                }
                if ptype in ("polygon", "wire", "curve"):
                    # unit-labelled point editors
                    kwargs["unit"] = self.project.mesh.drawing_unit
                    kwargs["size"] = self._dialog_size(f"primitive_{ptype}")
                dlg = dialog_cls(self, **kwargs)
                ok = dlg.exec()
                if ptype in ("polygon", "wire", "curve"):
                    self._remember_dialog_size(f"primitive_{ptype}", dlg)
                if ok and dlg.result:
                    old_name = pr.get("name")
                    self.primitives[idx] = dlg.result
                    new_name = dlg.result.get("name")
                    if old_name and new_name and old_name != new_name:
                        self._rename_primitive(old_name, new_name)
                    self._store_object_display(new_name, dlg.display_values())
                    spec = (
                        dlg.result.get("material")
                        or dlg.result.get("kind")
                        or "prim"
                    )
                    self._log(
                        f"Primitive updated: {new_name} {spec} "
                        f"{dlg.result.get('start')}→{dlg.result.get('stop')}"
                    )
                    self._refresh_tree()
                return
            # stl / imported mesh — material + priority only
            self._edit_stl_primitive(idx)
            return
        if kind == "assign":
            if not (0 <= idx < len(self.project.assignments)):
                return
            from app.ui.geometry_editors import AssignmentDialog

            a = self.project.assignments[idx]
            dlg = AssignmentDialog(
                self._object_names_for_dialog(),
                self._material_names(),
                self,
                assignment=a,
                display_for=self._object_display,
            )
            if dlg.exec() and dlg.result:
                old_obj = a.object_name
                new = dlg.result
                # keep stable identity: don't allow silent second row for same object
                self.project.assignments = [
                    x
                    for x in self.project.assignments
                    if x is not a and x.object_name != new.object_name
                ]
                self.project.assignments.append(new)
                if old_obj != new.object_name:
                    for pr in self.primitives:
                        if pr.get("name") == old_obj:
                            pr["name"] = new.object_name
                self._store_object_display(new.object_name, dlg.display_values())
                self._sync_assignment_materials_to_primitives()
                self._log(
                    f"Assignment updated: {new.object_name} -> {new.role}/{new.material}"
                )
                self._refresh_tree()
            return
        if kind == "mat":
            if not (0 <= idx < len(self.project.materials)):
                return
            from app.ui.geometry_editors import MaterialDialog

            m = self.project.materials[idx]
            dlg = MaterialDialog(self, material=m)
            if dlg.exec() and dlg.result:
                old = m.name
                new = dlg.result
                self.project.materials = [
                    x for x in self.project.materials if x is not m and x.name != new.name
                ]
                self.project.materials.append(new)
                if old != new.name:
                    for a in self.project.assignments:
                        if a.material == old:
                            a.material = new.name
                    for pr in self.primitives:
                        if pr.get("material") == old:
                            pr["material"] = new.name
                self._refresh_materials()
                self._log(f"Material updated: {new.name} ({new.kind}, εr={new.epsilon})")
                self._refresh_tree()
            return
        if kind == "port":
            if not (0 <= idx < len(self.project.ports)):
                return
            if self._polar_ports_blocked():
                return
            from app.ui.geometry_editors import PortDialog

            p = self.project.ports[idx]
            old_mode = str(getattr(p, "lumped_width", "line") or "line").lower()
            dlg = PortDialog(
                self,
                port=p,
                coord_system=self.project.mesh.coord_system,
                width_preview=self._port_width_preview,
            )
            if dlg.exec() and dlg.result_port:
                new_port = dlg.result_port
                self._apply_port_width(new_port, previous=old_mode)
                self.project.ports[idx] = new_port
                self._refresh_ports()
                self.mesh_viewer.set_ports(self.project.ports)
                self._log(
                    f"Port updated: {new_port.name} {new_port.type}"
                    f"{self._port_width_text(new_port)} "
                    f"{new_port.start}→{new_port.stop} "
                    f"R={new_port.resistance}"
                )
                self._refresh_tree()
            return
        if kind == "dump":
            if not (0 <= idx < len(self.project.dumps)):
                return
            from app.ui.geometry_editors import DumpDialog

            d = self.project.dumps[idx]
            fit, nf_box = self._dump_fit_boxes()
            mesh_lines = self._estimate_mesh_lines()

            def _size(dump, _lines=mesh_lines):
                return self._dump_size_estimate_text(dump, _lines)

            dlg = DumpDialog(
                self,
                dump=d,
                coord_system=self.project.mesh.coord_system,
                fit_box=fit,
                nf2ff_box=nf_box,
                size_estimate=_size,
            )
            if dlg.exec() and dlg.result:
                self.project.dumps[idx] = dlg.result
                self._log(f"Field dump updated: {dlg.result.name} ({dlg.result.quantity})")
                self._refresh_tree()
            return
        if kind == "nf2ff":
            self._on_edit_nf2ff()
            self._refresh_tree()

    def _edit_stl_primitive(self, idx: int) -> None:
        from PySide6.QtWidgets import (
            QComboBox,
            QDialog,
            QDialogButtonBox,
            QFormLayout,
            QSpinBox,
        )

        pr = self.primitives[idx]
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Mesh: {pr.get('name', '')}")
        form = QFormLayout(dlg)
        ed_name = QLineEdit(str(pr.get("name", "")))
        ed_name.setReadOnly(True)
        cmb_mat = QComboBox()
        cmb_mat.setEditable(True)
        names = self._material_names() or ["copper", "substrate", "vacuum"]
        cmb_mat.addItems(names)
        cmb_mat.setCurrentText(str(pr.get("material", "copper")))
        spn_pri = QSpinBox()
        spn_pri.setRange(0, 200)
        spn_pri.setValue(int(pr.get("priority", 10)))
        align_input_left(spn_pri)
        form.addRow("Name (imported)", ed_name)
        form.addRow("Material", cmb_mat)
        form.addRow("Priority", spn_pri)
        display = DisplayOptionsWidget(
            self._object_display(str(pr.get("name", ""))), dlg
        )
        form.addRow(display)
        bb = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        form.addRow(bb)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        if not dlg.exec():
            return
        pr["material"] = cmb_mat.currentText().strip() or "copper"
        pr["priority"] = spn_pri.value()
        # keep assignment in sync for this object
        name = pr.get("name")
        self._store_object_display(name, display.values())
        for a in self.project.assignments:
            if a.object_name == name and a.role != "ignore":
                a.material = pr["material"]
                a.priority = pr["priority"]
        self._sync_assignment_materials_to_primitives()
        self._log(f"Mesh material updated: {name} -> {pr['material']} pri={pr['priority']}")
        self._refresh_tree()

    def _rename_primitive(self, old: str, new: str) -> None:
        if not old or not new or old == new:
            return
        for a in self.project.assignments:
            if a.object_name == old:
                a.object_name = new
        for gf in self.project.geometry_files:
            if old in (gf.object_names or []):
                gf.object_names = [new if n == old else n for n in gf.object_names]
        self._rename_object_display(old, new)

    def _remove_tree_entry(self, kind: str, idx: int) -> None:
        if kind == "prim":
            if 0 <= idx < len(self.primitives):
                pr = self.primitives.pop(idx)
                self._log(f"Primitive removed: {pr.get('name')}")
        elif kind == "assign":
            if 0 <= idx < len(self.project.assignments):
                a = self.project.assignments.pop(idx)
                self._log(f"Assignment removed: {a.object_name}")
                self._sync_assignment_materials_to_primitives()
        elif kind == "mat":
            if 0 <= idx < len(self.project.materials):
                m = self.project.materials.pop(idx)
                self._log(f"Material removed: {m.name}")
                self._refresh_materials()
        elif kind == "port":
            if 0 <= idx < len(self.project.ports):
                p = self.project.ports.pop(idx)
                self._log(f"Port removed: {p.name}")
                self._refresh_ports()
        elif kind == "dump":
            if 0 <= idx < len(self.project.dumps):
                d = self.project.dumps.pop(idx)
                self._log(f"Field dump removed: {d.name}")
        else:
            return
        self._refresh_tree()

    def _on_build_mesh(self) -> None:
        if getattr(self, "_mesh_building", False) or (
            getattr(self, "_mesh_thread", None) is not None
            and self._mesh_thread.isRunning()
        ):
            self._log("Mesh build already running — ignored.")
            return
        if not getattr(self, "_auto_mesh_build", False):
            self._ensure_log_visible("mesh build")
        self._sync_project_from_form()
        try:
            self._ensure_patch_primitives()
        except Exception as e:  # noqa: BLE001
            self._set_mesh_report(f"ERROR: {e}")
            self._log(f"Mesh build failed: {e}")
            return
        self._log_computed_summary()
        self._mesh_building = True
        self.btn_build_mesh.setEnabled(False)
        self._log("Building mesh in the background (easyMesh + validators)…")
        from app.ui.mesh_worker import MeshBuildThread

        thread = MeshBuildThread(
            self.project, list(self.primitives), self._project_work_dir(), self
        )
        generation = int(getattr(self, "_mesh_build_generation", 0))
        thread.log.connect(self._log)
        thread.done.connect(
            lambda result, g=generation: self._on_mesh_built(result, g)
        )
        thread.failed.connect(
            lambda message, g=generation: self._on_mesh_build_failed(message, g)
        )
        self._mesh_thread = thread
        thread.start()

    def _on_mesh_built(self, result, generation: int | None = None) -> None:
        """GUI-thread slot: finish a background mesh build."""
        stale = (
            generation is not None
            and generation != int(getattr(self, "_mesh_build_generation", 0))
        )
        try:
            if stale:
                self._log(
                    "Mesh build finished for a replaced project — result discarded"
                )
            else:
                self._finish_mesh_build(result)
                if str(getattr(self, "_last_run_message", "")).startswith(
                    "Mesh build failed"
                ):
                    self._last_run_message = ""
                    self._refresh_ai_context()
        except Exception as e:  # noqa: BLE001
            self._set_mesh_report(f"ERROR: {e}")
            self._log(f"Mesh build failed: {e}\n{traceback.format_exc()}")
        finally:
            self._mesh_building = False
            self.btn_build_mesh.setEnabled(True)
            self._mesh_thread = None
        if stale:
            self._schedule_mesh_viewer_refresh(
                prefer_recorded=getattr(self, "_mesh_prefer_recorded", True)
            )

    def _on_mesh_build_failed(
        self, message: str, generation: int | None = None
    ) -> None:
        """GUI-thread slot: the background mesh build raised."""
        stale = (
            generation is not None
            and generation != int(getattr(self, "_mesh_build_generation", 0))
        )
        try:
            if stale:
                self._log(
                    "Mesh build failed for a replaced project — result discarded"
                )
            else:
                self._set_mesh_report(f"ERROR: {message}")
                self._log(f"Mesh build failed: {message}")
                self._last_run_report = None
                self._last_run_work = None
                self._last_run_log_path = None
                self._last_run_message = f"Mesh build failed: {message}"
                self._refresh_ai_context()
        finally:
            self._mesh_building = False
            self._auto_mesh_build = False
            self.btn_build_mesh.setEnabled(True)
            self._mesh_thread = None
        if stale:
            self._schedule_mesh_viewer_refresh(
                prefer_recorded=getattr(self, "_mesh_prefer_recorded", True)
            )

    def _ensure_patch_primitives(self) -> None:
        """Patch-preset fallback: derive primitives from patch_params if empty."""
        if not self.primitives and self.project.patch_params:
            self.project, self.primitives = patch_antenna_primitives(
                **{k: float(v) for k, v in self.project.patch_params.items()}
            )
            self.sim_params.patch_params = dict(self.project.patch_params)
            self._sync_form_from_project()

    def _build_and_validate(self) -> str:
        """Synchronous mesh build (tests and explicit synchronous callers).

        The Build action (:meth:`_on_build_mesh`) runs the same core on a worker
        thread; automatic Mesh-Viewer entry uses the same background worker
        path for real builds.  This blocking method stays for tests that stub
        it and for direct synchronous callers.
        """
        from app.meshing.build_task import build_mesh_and_validate

        self._ensure_patch_primitives()
        result = build_mesh_and_validate(
            self.project, self.primitives, self._project_work_dir(), log=self._log
        )
        return self._finish_mesh_build(result)

    def _finish_mesh_build(self, result) -> str:
        """GUI-thread finish: preview PNG, report, viewer swap, result record.

        Must run on the GUI thread — matplotlib preview, the Mesh Viewer CSX
        swap and the retired-object bookkeeping are not worker-safe.
        """
        auto = bool(getattr(self, "_auto_mesh_build", False))
        self._auto_mesh_build = False
        self._mesh_deleted = False  # a fresh build re-enables the auto-show
        lines = list(result.lines)

        # Backend-safe PNG export (does not switch matplotlib backend).
        try:
            from app.meshing.preview import save_mesh_preview

            preview = save_mesh_preview(
                result.csx, self.settings.scratch_path() / "mesh_preview.png", "Mesh cells"
            )
            lines.append(f"Preview: {preview}")
        except Exception as e:  # noqa: BLE001
            lines.append(f"(preview export failed: {e})")

        CSX = result.csx
        FDTD = result.fdtd

        # Keep previous CSX/FDTD alive until the viewer has switched to the new
        # ones. Freeing FDTD while the viewer still holds its CSX causes an
        # access violation on the 2nd Build Mesh click (CSXCAD parent freed).
        old_csx = getattr(self, "_last_csx", None)
        old_fdtd = getattr(self, "_last_fdtd", None)
        self._last_csx = CSX
        self._last_fdtd = FDTD

        # Feed interactive mesh/geometry viewer (new CSX only)
        try:
            self.mesh_viewer.set_project_context(
                project=self.project,
                primitives=self.primitives,
                ports=self.project.ports,
                nf2ff=self.project.nf2ff,
            )
            self.mesh_viewer.set_auto_grid(result.auto_mesh_lines)
            # keep the view type, slice plane and zoom across a rebuild (the
            # user's settings must survive leaving/entering the tab or a build)
            self.mesh_viewer.set_csx(CSX, keep_view=True)
            self._mesh_sig = self._mesh_signature()
            self._viewer_geometry_sig = self._mesh_sig
            self._grid_sig = self._grid_params_signature()
            self._sync_scene_info()
            if auto:
                # The auto build runs in the background; if an object was
                # selected while it was running (e.g. critical-cell source
                # navigation), keep the slice focused on that highlight.
                hl = self.mesh_viewer.highlight()
                if hl and (
                    hl.get("boxes") or hl.get("names") or hl.get("label")
                ):
                    self.mesh_viewer.focus_highlight()
            # the 3D Design mesh-plane overlay follows the newly built grid
            self._refresh_design_viewer(fit=False)
            if not auto:
                # Switch to the viewer tab so the user sees the new mesh
                idx = getattr(self, "mesh_viewer_tab_index", None)
                if idx is not None and idx >= 0:
                    self.tabs.setCurrentIndex(idx)
        except Exception as e:  # noqa: BLE001 — viewer must not block mesh build
            lines.append(f"(viewer update failed: {e})")

        # Delay old-object destruction: park them until next build / shutdown.
        # Immediate del/GC of FDTD while Qt is painting can hard-crash.
        if not hasattr(self, "_retired_csx"):
            self._retired_csx = []
        if not hasattr(self, "_retired_fdtd"):
            self._retired_fdtd = []
        if old_csx is not None:
            self._retired_csx.append(old_csx)
        if old_fdtd is not None:
            self._retired_fdtd.append(old_fdtd)
        # Bound memory: keep only the last few retired objects
        if len(self._retired_csx) > 4:
            self._retired_csx = self._retired_csx[-4:]
        if len(self._retired_fdtd) > 4:
            self._retired_fdtd = self._retired_fdtd[-4:]

        text = "\n".join(lines)
        self._set_mesh_report(text)
        self._last_mesh_timing = getattr(result, "timing", None)
        self._set_mesh_cell_count(self._last_mesh_timing)
        self._last_coord_diag = getattr(result, "coord_diag", None)
        if self._last_mesh_timing is not None:
            from app.meshing.timing import summary_line

            self._log(summary_line(self._last_mesh_timing))
            self._suggest_timesteps_for(self.sim_params, apply=False)
            dlg = getattr(self, "_sim_params_dlg", None)
            if dlg is not None:
                self._suggest_timesteps_for(dlg.panel, apply=False)
        if self._last_coord_diag is not None:
            from app.meshing.coord_diag import summary_line as coord_summary_line

            self._log(coord_summary_line(self._last_coord_diag))
        # Hand the flagged cells to the Mesh Viewer (right-click toggles them).
        try:
            crit = getattr(result, "critical_cells", None)
            self.mesh_viewer.set_critical_cells(crit)
            if crit:
                from app.meshing.critical_cells import summary_line as crit_summary

                self._log(crit_summary(crit) + " - marked in the Mesh Viewer")
        except Exception as e:  # noqa: BLE001 — a mark must not fail the build
            self._log(f"Mesh Viewer critical cells failed: {e}")
        # A new/aborted project must not pick up old S-params or NF2FF files
        # from a reused work folder just because the mesh is rebuilt.
        # If a committed run is active, only note the interactive mesh in a
        # separate ``mesh_xml`` entry: the run's csx.xml stays authoritative.
        if self._active_run_dir() is not None:
            self.project.results = dict(self.project.results or {})
            mesh_xml = self._project_work_dir() / "csx.xml"
            if mesh_xml.exists():
                self.project.results["mesh_xml"] = str(mesh_xml)
        else:
            self._record_results(
                save=False,
                only=None if self._allow_auto_results else {"csx_xml"},
            )
        return text

    def _prepare_run_state(self, work: Path) -> None:
        """Work dir + patch-preset fallback — shared by Run Simulation and Script…."""
        work.mkdir(parents=True, exist_ok=True)
        if not self.primitives and self.project.patch_params:
            from app.ui.sim_params import DEFAULT_PATCH_PARAMS

            pp = {**DEFAULT_PATCH_PARAMS, **(self.project.patch_params or {})}
            kwargs = {k: float(pp[k]) for k in DEFAULT_PATCH_PARAMS}
            self.project, self.primitives = patch_antenna_primitives(**kwargs)
            self.sim_params.patch_params = dict(pp)
            self._sync_form_from_project()
        if not self.primitives:
            self._log(
                "WARNING: no primitives/geometry — Import STEP/STL/OBJ from FreeCAD, "
                "or add boxes/cylinders first"
            )

    def _check_run_disk_space(self, work: Path) -> bool:
        """Warn/abort when the enabled field dumps cannot fit on disk.

        A full 3D time-domain dump is easily hundreds of GB.  openEMS does not
        abort when the disk fills; it leaves truncated HDF5 files, so the NF2FF
        pattern and the VTK conversion silently have no data.  Estimate the
        output *before* starting, using the built mesh (or the manual grid).
        """
        from app.simulation.dump_size import estimate_run_disk_usage, format_bytes

        mesh_lines = self._estimate_mesh_lines()
        if mesh_lines is None:
            self._log(
                "Disk preflight: no built mesh/manual grid — dump sizes not estimated"
            )
            return True

        import shutil

        try:
            free = int(shutil.disk_usage(work).free)
        except OSError:
            free = None
        try:
            estimate = estimate_run_disk_usage(
                self.project, mesh_lines, free_bytes=free
            )
        except Exception as exc:  # noqa: BLE001
            self._log(f"Disk preflight failed: {exc}")
            return True

        self._log(
            f"Disk preflight: ~{format_bytes(estimate.total_bytes)} estimated, "
            f"{format_bytes(estimate.free_bytes)} free"
        )
        if estimate.fits:
            return True

        lines = estimate.summary_lines()
        lines += [
            "",
            "The run can fill the disk and leave truncated HDF5 files:",
            "no NF2FF antenna pattern and no VTK field conversion.",
            "",
            "Disable the 3D time-domain Et dump, use a plane dump or a coarser",
            "sub-sampling, or free space first.",
            "",
            "Continue anyway?",
        ]
        answer = QMessageBox.warning(
            self,
            "Not enough disk space for field dumps",
            "\n".join(lines),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            self._log("Run aborted by the disk-space preflight")
            self._discard_staged_run(reason="disk space preflight aborted")
            self._end_run_log("Aborted: field dumps do not fit on disk")
            return False
        self._log(
            "WARNING: continuing although the dump estimate exceeds free space"
        )
        return True

    def _check_engine_capabilities(self) -> bool:
        """Block a run when the selected engine cannot provide used features.

        Most projects use the shared 0.36/0.37 API and skip the probe entirely.
        Only projects with extended ports pay for the subprocess probe; the
        result is cached until the engine paths change.
        """
        from app.simulation.capabilities import needs_extended_probe

        if not needs_extended_probe(self.project):
            return True
        key = (
            str(self.settings.simulation_python or ""),
            str(self.settings.openems_root or ""),
        )
        caps = None
        if self._capabilities_cache is not None and self._capabilities_cache[0] == key:
            caps = self._capabilities_cache[1]
        if caps is None:
            from app.simulation.capabilities import probe_external

            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                caps = probe_external(
                    self.settings.simulation_python, self.settings.openems_root
                )
            finally:
                QApplication.restoreOverrideCursor()
            self._capabilities_cache = (key, caps)

        error = str(getattr(caps, "error", "") or "")
        if error:
            self._log(f"Engine capability probe failed: {error}")
            QMessageBox.warning(
                self,
                "openEMS capability check failed",
                "The project uses a port that needs openEMS 0.37, but the "
                "selected simulation Python could not be probed:\n\n"
                f"{error}\n\n"
                "Check Settings → Paths → Simulation Python and the openEMS "
                "root, then use Settings → Simulation engine → Check "
                "environment….",
            )
            return False

        missing = caps.missing_for_project(self.project)
        if missing:
            self._log("Run blocked: " + ", ".join(missing))
            QMessageBox.warning(
                self,
                "openEMS 0.37 required",
                "This project uses features that the selected simulation "
                "engine cannot provide:\n\n"
                + "\n".join(f"• {item}" for item in missing)
                + "\n\nSelected engine: "
                + caps.summary()
                + "\n\nSwitch Settings → Simulation engine to openEMS 0.37, "
                "or change the port type.",
            )
            return False
        self._log(f"Engine capabilities: {caps.summary()}")
        return True

    def _generate_script(self, work: Path) -> Path:
        """Write ``work/project_run.py`` without touching the project file.

        The run gets its own snapshot (``project_copy.json``) inside the
        staging folder.  The user's project JSON is only written by an explicit
        Save / Commit, so starting a run cannot modify the saved project.
        Hand-edits of the previous script are detected via the pristine
        project_run.py.lastgen copy and backed up to project_run_edited.py.
        """
        project_path = self._project_file_path()
        previous = _read_text(work / "project_run.py")
        script = generate_run_script(
            self.project, project_path, work, primitives=self.primitives
        )
        self._note_script_backup(work, previous)
        return script

    def _note_script_backup(self, work: Path, previous: str | None) -> None:
        current = _read_text(work / "project_run.py")
        if current is None:
            return
        lastgen_path = work / "project_run.py.lastgen"
        lastgen = _read_text(lastgen_path)
        # lastgen is the pristine output of the previous generation: a difference
        # between the script we just overwrote and it means the user edited by hand.
        edited = previous is not None and lastgen is not None and previous != lastgen
        try:
            lastgen_path.write_text(current, encoding="utf-8", newline="\n")
        except OSError:
            return
        if not edited:
            return
        backup = work / "project_run_edited.py"
        try:
            backup.write_text(previous, encoding="utf-8", newline="\n")
        except OSError:
            return
        self._log(f"NOTE: your edited script was backed up to {backup} (Run regenerates it)")

    def _ensure_script_baseline(self, work: Path, script_path: Path) -> None:
        """Record the current script as pristine so later hand-edits are detected."""
        lastgen = work / "project_run.py.lastgen"
        if _read_text(lastgen) is not None:
            return
        text = _read_text(script_path)
        if text is None:
            return
        try:
            lastgen.write_text(text, encoding="utf-8", newline="\n")
        except OSError:
            pass

    def _on_edit_script(self) -> None:
        """View / edit work/<project>/project_run.py in a modeless editor."""
        from app.ui.script_editor import ScriptEditorDialog

        self._sync_project_from_form()
        work = self._project_work_dir()
        self._prepare_run_state(work)
        script_path = work / "project_run.py"
        error: str | None = None
        if not script_path.exists():
            try:
                script_path = self._generate_script(work)
            except Exception as e:  # noqa: BLE001 — editor must still open
                error = str(e)
                self._log(f"Script generation failed: {e}")
        self._ensure_script_baseline(work, script_path)

        def _regenerate() -> Path:
            # resolve the work dir at call time (project may have been renamed)
            return self._generate_script(
                self._project_work_dir()
            )

        dlg = self._script_dialog
        if dlg is None or not dlg.isVisible():
            dlg = ScriptEditorDialog(script_path, regenerate_cb=_regenerate, parent=self)
            self._script_dialog = dlg
            dlg.show()
        else:
            dlg.show_path(script_path)
        if error:
            dlg.lbl_status.setText(f"Generation failed: {error}")
        self._log(f"Script editor: {script_path}")

    def _script_has_edits(self, work: Path) -> bool:
        current = _read_text(work / "project_run.py")
        lastgen = _read_text(work / "project_run.py.lastgen")
        return current is not None and lastgen is not None and current != lastgen

    def _run_script_for(self, work: Path) -> Path:
        """Regenerate project_run.py, or keep hand-edits when the user wants that.

        The Script… editor edits the project-level ``project_run.py``.  A new
        run always regenerates into its staging folder; if the project script
        was hand-edited, the user is asked and (on "No") the edited file is
        copied into the run staging folder unchanged.
        """
        project_script = self._project_work_dir() / "project_run.py"
        script_path = work / "project_run.py"
        if self._script_has_edits(self._project_work_dir()) and project_script.exists():
            answer = QMessageBox.question(
                self,
                "Edited script",
                "project_run.py was edited by hand.\n\n"
                "Yes — regenerate it from the project (your edits are backed up to "
                "project_run_edited.py; run them manually with the simulation Python).\n"
                "No — run your edited script as it is.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer == QMessageBox.StandardButton.No:
                # The project-level script has WORK_DIR pointing at the
                # project root; retarget it to this run's staging folder so an
                # edited script cannot write into the committed data folder.
                try:
                    text = project_script.read_text(encoding="utf-8")
                    text = text.replace(
                        str(self._project_work_dir()), str(work)
                    )
                    script_path.write_text(text, encoding="utf-8", newline="\n")
                except OSError:
                    pass
                self._log(f"Running your edited script as-is: {script_path}")
                return script_path
            try:
                import shutil

                backup = self._project_work_dir() / "project_run_edited.py"
                shutil.copy2(project_script, backup)
                self._log(f"Edited script backed up: {backup}")
            except OSError:
                pass
        script = self._generate_script(work)
        self._log(f"Generated script: {script}")
        return script

    def _on_run(self) -> None:
        self._ensure_log_visible("simulation")
        self._sync_project_from_form()
        if self.runner.is_running() or self._multi_plans is not None:
            QMessageBox.warning(self, "Busy", "A simulation is already running.")
            return
        if not self._check_engine_capabilities():
            return
        if not self._preflight_run_checks():
            return
        if not self._confirm_replace_staged_run():
            return
        self._discard_result_state("new simulation")
        self._begin_run_log("Run Simulation")
        self._run_step("Preparing run (staging folder, geometry)")
        try:
            work = self._fresh_staged_run()
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Run preparation failed", str(e))
            self._log(f"Run preparation failed: {e}")
            self._end_run_log("Run preparation failed")
            return
        self._prepare_run_state(work)
        if not self._check_run_disk_space(work):
            return
        f0 = self.project.mesh.target_frequency or 2.45e9
        self._log_computed_summary()
        self._run_step("Generating run script")
        try:
            script = self._run_script_for(work)
        except Exception as e:  # noqa: BLE001 — e.g. locked old simulation folder
            QMessageBox.critical(self, "Run preparation failed", str(e))
            self._log(f"Run preparation failed: {e}")
            self._discard_staged_run(reason="run preparation failed")
            self._end_run_log("Run preparation failed")
            return
        self._log(
            f"Sim settings: f0={f0/1e9:.3f} GHz, max_timesteps={self.project.sim.max_timesteps}, "
            f"end_criteria={self.project.sim.end_criteria}, "
            f"boundary={self.project.boundary.as_openems_list()}"
        )
        self._reset_engine_progress()
        self._run_step("Starting openEMS (FDTD)")
        # Timestamp for post-processing: only files written by THIS run may be
        # loaded.  A failed run must not resurrect an old sparams/nf2ff file
        # from the reused project folder.
        run_started = time.time()
        # Lets _append_log_on_gui show this run's .s1p as soon as the script
        # writes it, instead of waiting for field slices / NF2FF to finish.
        self._early_sparams_run = (Path(work), run_started)
        try:
            # _log is thread-safe (queue only) — do not pass Signal.emit
            self.runner.start(script, log_cb=self._log)
            self._update_run_actions()
            self._log("Simulation started")
        except Exception as e:  # noqa: BLE001
            self._last_run_report = None
            self._last_run_work = None
            self._last_run_log_path = None
            self._last_run_message = f"Run failed to start: {e}"
            self._refresh_ai_context()
            self._ai_problem_box("Run failed", str(e))
            self._log(f"Run failed: {e}")
            self._staged_run_status = "failed"
            self._update_run_actions()
            self._end_run_log("Run failed to start")

        # poll for finished sim and open S-param viewer (GUI thread only)
        def _check() -> None:
            try:
                if self.runner.is_running():
                    return
                timer.stop()
                self._early_sparams_run = None
                exit_code = getattr(self.runner, "last_exit", None)
                log_path = getattr(self.runner, "log_path", None)
                self._run_step("openEMS finished — loading results")

                def _fresh(path: Path) -> bool:
                    try:
                        return path.stat().st_mtime >= run_started - 2.0
                    except OSError:
                        return False

                files = [f for f in self._find_sparams_files(work) if _fresh(f)]
                found = files[-1] if files else None
                # Antenna pattern (NF2FF) — load alongside the S-params result
                nf2ff_json: Path | None = work / "nf2ff" / "nf2ff.json"
                if not nf2ff_json.exists():
                    legacy = work / "simulation" / "nf2ff" / "nf2ff.json"
                    nf2ff_json = legacy if legacy.exists() else None
                if nf2ff_json is not None and not _fresh(nf2ff_json):
                    self._log(
                        f"Antenna pattern ignored (old file from an earlier run): "
                        f"{nf2ff_json}"
                    )
                    nf2ff_json = None
                if nf2ff_json is not None:
                    try:
                        self.antenna_viewer.set_work_dir(self.settings.work_path())
                        self.antenna_viewer.load_path(nf2ff_json)
                        self._allow_auto_nf2ff = True
                        self._log(f"Antenna pattern ready: {nf2ff_json}")
                    except Exception as e:  # noqa: BLE001
                        self._allow_auto_nf2ff = False
                        self._log(f"Antenna pattern load failed: {e}")
                run_ok = exit_code in (0, None)
                if found:
                    # The file belongs to THIS run (fresh timestamp).  Load it
                    # even when the solver crashed, but mark it clearly as
                    # untrusted instead of claiming that no S-params exist.
                    self.sparam_viewer.set_work_dir(work)
                    if self.sparam_viewer.load_path(found, show_error=False):
                        self._allow_auto_results = True
                        if self.sparam_tab_index >= 0:
                            self.sparam_tabs.setCurrentIndex(self.sparam_tab_index)
                        if not run_ok:
                            note = (
                                f"UNTRUSTED — simulation exit code {exit_code}; "
                                "the run did not finish successfully"
                            )
                            self.sparam_viewer.set_untrusted(note)
                            self._log(
                                f"WARNING: S-param file written by failed run "
                                f"(exit {exit_code}); loaded as UNTRUSTED: {found}"
                            )
                        else:
                            self._log(f"S-param results ready (staged): {found}")
                    else:
                        self.sparam_viewer.clear()
                        self._allow_auto_results = False
                        self._log(
                            "Could not load generated S-params: "
                            f"{self.sparam_viewer.last_load_error}"
                        )
                        found = None
                # Publish before the failure message boxes so their "Explain
                # with AI" action sees this run's report, not the previous one.
                self._publish_sim_report(
                    work, exit_code, log_path, include_sparams=bool(found)
                )
                if not found:
                    self.sparam_viewer.clear()
                    self._allow_auto_results = False
                    self._log(f"S-param results MISSING under: {work}")
                    self._log(f"Simulation exit code: {exit_code}")
                    if log_path:
                        self._log(f"Full simulation log: {log_path}")
                    self._log(
                        "Look for: S-param postproc FAILED / CalcPort failed / mesh validation failed"
                    )
                    if self.sparam_tab_index >= 0:
                        self.sparam_tabs.setCurrentIndex(self.sparam_tab_index)
                    self._ai_problem_box(
                        "S-params missing",
                        f"No sparams.s1p / sparams.json under:\n{work}\n\n"
                        f"Exit code: {exit_code}\n"
                        f"Log: {log_path}\n\n"
                        "Check the simulator log for CalcPort / export / mesh errors.",
                    )
                elif not run_ok:
                    # A failed run with a generated file is not "missing" - it
                    # is loaded and marked UNTRUSTED in the viewer.
                    if log_path:
                        self._log(f"Full simulation log: {log_path}")
                    self._ai_problem_box(
                        "Simulation failed - results are untrusted",
                        f"The simulation ended with exit code {exit_code}.\n\n"
                        f"The generated S-param file was loaded for inspection:\n"
                        f"{found}\n\n"
                        "It is marked UNTRUSTED because the run did not finish "
                        "successfully. See the simulation status/report for details.\n\n"
                        f"Log: {log_path}",
                    )
                h5_broken = None
                try:
                    from app.postproc.hdf5_check import first_broken_hdf5

                    h5_broken = first_broken_hdf5(
                        sorted((work / "simulation").glob("*.h5"))
                    )
                except Exception as exc:  # noqa: BLE001
                    self._log(f"HDF5 integrity check skipped: {exc}")
                if h5_broken is not None:
                    _h5_path, _h5_problem = h5_broken
                    self._log(
                        f"WARNING: incomplete field/NF2FF output — {_h5_problem}"
                    )
                    self._log(
                        "S-parameters are still valid; NF2FF and VTK conversion "
                        "will skip the truncated dump(s)."
                    )
                if run_ok and found:
                    self._staged_run_status = "partial" if h5_broken else "complete"
                elif found:
                    self._staged_run_status = "failed"
                else:
                    self._staged_run_status = "failed"
                if h5_broken is not None:
                    self._ai_problem_box(
                        "Run output incomplete",
                        "The solver finished, but at least one HDF5 dump is "
                        "truncated:\n\n"
                        f"{_h5_problem}\n\n"
                        "S-parameters are available. NF2FF and VTK field "
                        "conversion cannot use the affected dump. Free space, "
                        "reduce or disable the large dump, and rerun.",
                    )
                self._update_run_actions()
                if self._staged_run_dir is not None:
                    self._log(
                        f"Results are STAGED at {self._staged_run_dir} — use "
                        "Simulation → Commit staged results to make them the "
                        "active project result (old runs are kept)."
                    )
                self._end_run_log()
            except Exception as e:  # noqa: BLE001
                print("post-sim viewer error:", e)
                self._log(f"Post-sim viewer error: {e}")
                self._end_run_log(f"Run ended with a post-processing error: {e}")

        timer = QTimer(self)
        timer.timeout.connect(_check)
        timer.start(1000)

    def _on_run_all_ports(self) -> None:
        """Run one FDTD simulation per port and merge the full S-matrix.

        One run measures one S-matrix column; running every port excited once
        and merging (``app/simulation/multirun.py``) yields the complete matrix
        / ``.sNp``. Needs >= 2 ports — otherwise it falls back to a normal run.
        """
        self._ensure_log_visible("simulation")
        self._sync_project_from_form()
        if self.runner.is_running() or self._multi_plans is not None:
            QMessageBox.warning(self, "Busy", "A simulation is already running.")
            return
        if not self._check_engine_capabilities():
            return
        nports = len(self.project.ports)
        if nports < 2:
            self._log("Run All Ports: fewer than 2 ports — running the normal simulation")
            self._on_run()
            return
        if not self._confirm_replace_staged_run():
            return
        self._discard_result_state("new simulation (all ports)")
        self._begin_run_log("Run All Ports")
        self._run_step("Preparing run (staging folder, geometry)")
        try:
            work = self._fresh_staged_run()
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Run preparation failed", str(e))
            self._log(f"Run preparation failed: {e}")
            self._end_run_log("Run preparation failed")
            return
        self._staged_run_kind = "ports"
        self._prepare_run_state(work)
        from app.simulation.multirun import plan_port_runs

        self._run_step(f"Planning {nports} port run(s)")
        try:
            plans = plan_port_runs(self.project, self.primitives, work)
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Multi-run setup failed", str(e))
            self._log(f"Multi-run setup failed: {e}")
            self._discard_staged_run(reason="multi-run setup failed")
            self._end_run_log("Run All Ports failed to start")
            return
        self._multi_plans = plans
        self._multi_pos = 0
        self._multi_kind = "ports"
        self._sweep_points = []
        self._sweep_spec = None
        self._sweep_work = None
        self._log(
            f"Run All Ports: {nports} ports → {nports} FDTD runs (one excitation "
            f"each) under {work / 'multi'}"
        )
        self._start_next_multi_run()

    def _start_next_multi_run(self) -> None:
        plans = self._multi_plans or []
        if self._multi_pos >= len(plans):
            self._finish_multi_run()
            return
        plan = plans[self._multi_pos]
        label = str(
            getattr(plan, "label", "")
            or getattr(plan, "port_name", "")
            or "run"
        )
        self._run_step(
            f"Multi-run {self._multi_pos + 1}/{len(plans)}: {label}"
        )
        self._reset_engine_progress()
        try:
            self.runner.start(
                plan.script_path,
                log_cb=lambda line, _n=label: self._log(f"[{_n}] {line}"),
            )
            self._update_run_actions()
        except Exception as e:  # noqa: BLE001
            self._log(f"Multi-run start failed ({label}): {e}")
            self._last_run_report = None
            self._last_run_work = None
            self._last_run_log_path = None
            self._last_run_message = f"Run failed to start: {e}"
            self._refresh_ai_context()
            self._ai_problem_box("Run failed", str(e))
            self._multi_plans = None
            self._multi_kind = None
            self._staged_run_status = "failed"
            self._update_run_actions()
            self._end_run_log("Run All Ports failed to start")
            return
        if self._multi_timer is None:
            self._multi_timer = QTimer(self)
            self._multi_timer.timeout.connect(self._poll_multi_run)
        self._multi_timer.start(1000)

    def _poll_multi_run(self) -> None:
        if self.runner.is_running():
            return
        self._multi_timer.stop()
        plans = self._multi_plans or []
        plan = plans[self._multi_pos]
        exit_code = getattr(self.runner, "last_exit", None)
        label = str(
            getattr(plan, "label", "")
            or getattr(plan, "port_name", "")
            or "run"
        )
        self._log(
            f"Multi-run {self._multi_pos + 1}/{len(plans)} "
            f"({label}) exit code {exit_code}"
        )
        if getattr(self, "_abort_requested", False):
            self._log("Multi-run aborted by the user")
            self._multi_pos = len(plans)  # do not schedule the remaining runs
            self._finish_multi_run()
            return
        if (
            self._multi_kind == "sweep"
            and getattr(self._sweep_spec, "stop_on_error", False)
            and exit_code not in (0, None)
        ):
            self._log(
                "Sweep stopped after a failed run; collecting the completed points"
            )
            self._multi_pos = len(plans)
            self._finish_multi_run()
            return
        self._multi_pos += 1
        self._start_next_multi_run()

    def _finish_multi_run(self) -> None:
        if self._multi_kind == "sweep":
            self._finish_sweep_run()
            return
        from app.simulation.multirun import merge_port_runs, summarise_table

        plans = self._multi_plans or []
        self._multi_plans = None
        self._multi_kind = None
        work = self._staged_run_dir or self._project_work_dir()
        if getattr(self, "_abort_requested", False):
            self._log(
                "Run All Ports aborted by the user — partial results remain in "
                f"staging: {work}"
            )
            self._staged_run_status = "failed"
            self._update_run_actions()
            self.sparam_viewer.clear()
            self._allow_auto_results = False
            self._end_run_log("Run All Ports aborted")
            return
        self._run_step("Merging port runs")
        try:
            result = merge_port_runs(work, plans)
        except Exception as e:  # noqa: BLE001
            self._log(f"Multi-run merge failed: {e}")
            QMessageBox.warning(self, "Merge failed", str(e))
            self._staged_run_status = "failed"
            self._update_run_actions()
            self.sparam_viewer.clear()
            self._allow_auto_results = False
            self._end_run_log("Run All Ports failed while merging")
            return
        if result["missing"]:
            self._log(
                f"WARNING: no sparams.json for port(s) {result['missing']} — "
                "those columns stay empty"
            )
        self._log("Merged S-matrix:")
        for line in summarise_table(result["table"]):
            self._log(line)
        self._log(f"Merged outputs: {result['written']}")
        self._staged_run_status = "partial" if result["missing"] else "complete"
        try:
            found = self._find_sparams_files(work)
            if found:
                self.sparam_viewer.set_work_dir(work)
                if self.sparam_viewer.load_path(found[-1], show_error=False):
                    self._allow_auto_results = True
                    if self.sparam_tab_index >= 0:
                        self.sparam_tabs.setCurrentIndex(self.sparam_tab_index)
                    self._log(f"S-param results ready (staged): {found[-1]}")
                else:
                    self._allow_auto_results = False
                    self._log(
                        "S-param viewer update failed: "
                        f"{self.sparam_viewer.last_load_error}"
                    )
            else:
                self.sparam_viewer.clear()
                self._allow_auto_results = False
        except Exception as e:  # noqa: BLE001 — merge succeeded, viewer is best-effort
            self._allow_auto_results = False
            self._log(f"S-param viewer update failed: {e}")
        self._update_run_actions()
        if self._staged_run_dir is not None:
            self._log(
                f"Merged S-matrix is STAGED at {self._staged_run_dir} — use "
                "Simulation → Commit staged results (old runs are kept)."
            )
        self._publish_sim_report(
            work, getattr(self.runner, "last_exit", None),
            getattr(self.runner, "log_path", None),
        )
        self._end_run_log()

    def _finish_sweep_run(self) -> None:
        from app.simulation.sweep import finish_sweep

        points = list(self._sweep_points or [])
        spec = self._sweep_spec
        work = self._sweep_work or self._staged_run_dir or self._project_work_dir()
        self._multi_plans = None
        self._multi_kind = None
        if self._multi_timer is not None:
            self._multi_timer.stop()
        if spec is None:
            self._staged_run_status = "failed"
            self._update_run_actions()
            self._end_run_log("Variable sweep failed (missing specification)")
            return
        self._run_step("Collecting sweep results")
        try:
            result = finish_sweep(work, points, spec)
        except Exception as e:  # noqa: BLE001
            self._log(f"Sweep result collection failed: {e}")
            QMessageBox.warning(self, "Sweep results failed", str(e))
            self._staged_run_status = "failed"
            self._update_run_actions()
            self._end_run_log("Variable sweep failed while collecting results")
            return
        self._staged_run_status = str(result.get("status") or "partial")
        self._last_sweep_json = result.get("path")
        self._sweep_points = []
        self._sweep_spec = None
        self._sweep_work = None
        self._log(f"Sweep status: {self._staged_run_status}")
        for point in points:
            self._log(
                f"  Point {point.index + 1}/{len(points)} · {point.label} · "
                f"{point.status}"
                + (f" · {point.error}" if point.error else "")
            )
        primary = result.get("primary_sparams")
        if primary:
            try:
                self.sparam_viewer.set_work_dir(work)
                if self.sparam_viewer.load_path(primary, show_error=False):
                    self._allow_auto_results = True
                    if self.sparam_tab_index >= 0:
                        self.sparam_tabs.setCurrentIndex(self.sparam_tab_index)
                    self._log(
                        f"Sweep point 1 loaded in S-Params; all points via "
                        f"Simulation → Sweep Results…: {result.get('path')}"
                    )
                else:
                    self._allow_auto_results = False
                    self._log(
                        "Sweep point viewer update failed: "
                        f"{self.sparam_viewer.last_load_error}"
                    )
            except Exception as e:  # noqa: BLE001
                self._log(f"Sweep point viewer update failed: {e}")
        else:
            self.sparam_viewer.clear()
            self._allow_auto_results = False
        self._update_run_actions()
        if self._staged_run_dir is not None:
            self._log(
                f"Sweep results are STAGED at {self._staged_run_dir} — use "
                "Simulation → Commit staged results."
            )
        self._end_run_log()

    def _publish_sim_report(
        self, work: Path, exit_code, log_path, *, include_sparams: bool = True
    ) -> str:
        """Post-run status report: append it to the log, keep it for the menu.

        Collects solver errors/warnings, convergence, the engine's timing facts
        and the passivity (``|S11|^2 + |S21|^2``) of the measured S-parameters,
        so a finished run can be judged without reading the whole log.
        ``include_sparams=False`` is used for a failed run: files left from an
        earlier run must not be reported as this run's result.
        """
        text = ""
        log_text = ""
        p: Path | None = None
        rep = None
        try:
            from app.simulation.report import build_report, render

            log_text = ""
            p = Path(log_path) if log_path else None
            if p is not None and p.is_file():
                log_text = p.read_text(encoding="utf-8", errors="replace")
            sparams = None
            sp_path = ""
            files = self._find_sparams_files(work) if include_sparams else []
            # _find_sparams_files prefers the merged Touchstone; the passivity
            # check needs the JSON, so look for that separately.
            json_cands = (
                [f for f in files if f.suffix.lower() == ".json"]
                if include_sparams
                else []
            )
            if include_sparams and not json_cands:
                for sub in ("sparams", "simulation"):
                    cand = Path(work) / sub / "sparams.json"
                    if cand.is_file():
                        json_cands.append(cand)
            if json_cands:
                from app.postproc.sparams import load_sparams_json

                sp_path = str(json_cands[-1])
                try:
                    sparams = load_sparams_json(json_cands[-1])
                except Exception as e:  # noqa: BLE001 — report without the S-params
                    self._log(f"Simulation status: S-params unreadable ({e})")
            elif files:
                sp_path = str(files[-1])
            rep = build_report(
                log_text=log_text,
                exit_code=exit_code,
                sparams=sparams,
                sparams_path=sp_path,
                log_path=str(p) if p is not None else "",
                band_hz=(
                    self.project.mesh.start_frequency,
                    self.project.mesh.stop_frequency,
                ),
                target_hz=self.project.mesh.target_frequency,
                end_criteria=self.project.sim.end_criteria,
                timing=getattr(self, "_last_mesh_timing", None),
                results_found=bool(files or json_cands),
            )
            text = render(rep)
        except Exception as e:  # noqa: BLE001 — a report must never break a run
            text = f"Simulation status report failed: {e}"
        self._last_sim_report_text = text
        # Keep the structured report and paths for the AI error assistant.
        self._last_run_report = rep
        self._last_run_work = Path(work) if work else None
        self._last_run_log_path = p
        self._last_run_exit_code = exit_code
        self._last_run_message = "" if rep is not None else text
        self._refresh_ai_context()
        for line in text.splitlines():
            self._log(line)
        # After a run the engine names the cell that sets the timestep: mark it
        # in the Mesh Viewer (the "cells the simulation flagged" part).
        if log_text:
            try:
                from app.meshing.critical_cells import parse_engine_cell
                from app.meshing.preview import mesh_lines_from_csx

                lines_by_axis = (
                    mesh_lines_from_csx(self._last_csx)
                    if getattr(self, "_last_csx", None) is not None
                    else {}
                )
                cell = parse_engine_cell(log_text, lines_by_axis)
                if cell is not None:
                    self.mesh_viewer.add_critical_cell(cell)
                    self._log(f"Mesh Viewer: {cell.label} marked")
            except Exception as e:  # noqa: BLE001 — never break the report
                self._log(f"Mesh Viewer engine-cell mark failed: {e}")
        return text

    def _preflight_run_checks(self) -> bool:
        """Ask about conditions that can hide the antenna pattern.

        Runs before the staging folder is created, so Abort leaves the
        project and the previous run untouched.  The mode is stored in
        ``sim.run_check_mode`` (Simulation Parameters -> Pre-run checks).
        """
        from app.simulation.run_checks import (
            apply_repairs,
            check_run,
            issue_summary,
            normalize_run_check_mode,
            repair_plan,
        )

        mode = normalize_run_check_mode(
            getattr(self.project.sim, "run_check_mode", "ask")
        )
        if mode == "ignore":
            return True
        result = check_run(
            self.project,
            self.primitives,
            getattr(self, "_last_mesh_timing", None),
        )
        self._last_run_check = result
        if not result.issues:
            return True
        for issue in result.issues:
            self._log(
                f"Pre-run check [{issue.severity}] {issue.title}: {issue.detail}"
            )
        if mode == "warn":
            self._log(
                "Pre-run check: continuing because 'Warn in log and continue' "
                "is selected."
            )
            return True
        if mode == "abort":
            QMessageBox.warning(
                self,
                "Simulation aborted",
                "The pre-run check refused the run:\n\n"
                f"{issue_summary(result)}\n\n"
                "Fix the settings, or change Simulation Parameters -> "
                "Pre-run checks to 'Ask before starting' or 'Warn in log and "
                "continue'.",
            )
            self._log("Simulation aborted by the pre-run check (mode=abort).")
            return False

        from app.ui.run_check_dialog import RunCheckDialog

        # Compute the exact safe changes without touching the project: the
        # dialog shows them and only its "Apply fixes" choice applies them.
        plan = repair_plan(self.project, self.primitives, result)
        if plan:
            self._log(
                "Pre-run check: available repair (not applied yet): "
                + "; ".join(plan)
            )
        dlg = RunCheckDialog(result, self, repair_plan=plan)
        if not dlg.exec() or dlg.choice == "abort":
            self._log("Simulation cancelled in the pre-run check.")
            return False
        if dlg.choice == "repair":
            applied = apply_repairs(self.project, self.primitives, result)
            if applied:
                self._sync_form_from_project()
                self._log("Pre-run repair applied: " + "; ".join(applied))
            else:
                self._log("Pre-run repair: no safe change could be applied.")
            remaining = check_run(
                self.project,
                self.primitives,
                getattr(self, "_last_mesh_timing", None),
            )
            for issue in remaining.issues:
                self._log(
                    f"Pre-run check remaining [{issue.severity}] "
                    f"{issue.title}: {issue.detail}"
                )
        if dlg.remember_warn:
            self._set_run_check_mode("warn")
            self._log(
                "Pre-run checks will only log warnings for this project from "
                "now on (Simulation Parameters -> Pre-run checks)."
            )
        return True

    def _set_run_check_mode(self, mode: str) -> None:
        """Store the pre-run mode and mirror it into the hidden/deferred panel."""
        from PySide6.QtCore import QSignalBlocker

        from app.simulation.run_checks import normalize_run_check_mode

        mode = normalize_run_check_mode(mode)
        self.project.sim.run_check_mode = mode
        combo = getattr(self.sim_params, "cmb_run_check", None)
        if combo is not None:
            index = combo.findData(mode)
            if index >= 0:
                with QSignalBlocker(combo):
                    combo.setCurrentIndex(index)
        self.sim_params.refresh_computed(self.project)

    def _on_show_sim_status(self) -> None:
        """Simulation menu: status / quality report of the last run."""
        from app.ui.report_dialog import show_report

        text = getattr(self, "_last_sim_report_text", "")
        if not text:
            text = (
                "No simulation finished in this session yet.\n\n"
                "Run Simulation (Ctrl+R): the status block (errors, warnings, "
                "convergence, engine timing, passivity) is written to the log "
                "when the run ends and is available here afterwards."
            )
        self._sim_status_dialog = show_report(
            self,
            "Simulation Status",
            text,
            hint="Quality check of the last run: solver errors/warnings, "
            "convergence, mesh-vs-engine timestep and the passivity of the "
            "measured S-parameters.",
            save_name="simulation_status.txt",
            ai_cb=(
                self._on_ai_explain_last_run
                if getattr(self, "_ai_addon_available", False)
                else None
            ),
        )

    def _on_abort(self) -> None:
        self._abort_requested = True
        self.runner.abort()
        self._log("Abort requested")

    # ------------------------------------------------------------- AI assistant
    def _require_ai_addon(self) -> bool:
        if getattr(self, "_ai_addon_available", False):
            return True
        detail = str(getattr(self, "_ai_addon_error", "") or "").strip()
        text = (
            "The optional AI add-on is not installed.\n\n"
            "Use AI -> Install AI add-on... and choose the "
            "VisualopenEMS_AI_v*.zip from the release page. The base "
            "application works without it."
        )
        if detail:
            text += f"\n\nStatus: {detail}"
        QMessageBox.information(self, "AI add-on", text)
        return False

    def _on_ai_install_addon(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self,
            "Install AI add-on",
            "",
            "AI add-on (*.zip);;All files (*)",
        )
        if not path:
            return
        ok, message = install_ai_addon_zip(path)
        if ok:
            QMessageBox.information(
                self,
                "AI add-on",
                "The AI add-on was installed:\n"
                f"{message}\n\nRestart VisualopenEMS to load it.",
            )
            self._log(f"AI add-on installed: {message}")
        else:
            QMessageBox.warning(self, "AI add-on", message)

    def _on_ai_addon_help(self) -> None:
        show_tab_help(self, "AI Add-on")

    def _show_ai_panel(self) -> None:
        panel = getattr(self, "_ai_panel", None)
        dock = getattr(self, "_ai_dock", None)
        if panel is None or dock is None:
            return
        dock.show()
        dock.raise_()
        try:
            self.resizeDocks([dock], [420], Qt.Orientation.Horizontal)
        except Exception:  # noqa: BLE001 - layout hint only
            pass
        panel.raise_()
        panel.setFocus()

    def _on_ai_help(self) -> None:
        show_tab_help(self, "AI Assistant")

    def _on_ai_sources(self) -> None:
        self._show_ai_panel()
        panel = getattr(self, "_ai_panel", None)
        if panel is not None:
            panel.show_sources()

    def _on_ai_clear(self) -> None:
        self._ai_session_id = ""
        self._ai_last_prompt = ""
        panel = getattr(self, "_ai_panel", None)
        if panel is not None:
            panel.set_status(
                "New AI session. The deterministic diagnosis remains available; "
                "the next question starts a fresh conversation."
            )

    def _on_ai_settings(self) -> None:
        if not self._require_ai_addon():
            return
        from app.ai.knowledge import invalidate_knowledge_cache
        from app.ui.ai_settings_dialog import AiSettingsDialog

        dlg = AiSettingsDialog(self.settings, self)
        if dlg.exec():
            invalidate_knowledge_cache()
            self._ai_knowledge = None
            panel = getattr(self, "_ai_panel", None)
            if panel is not None:
                panel.clear_knowledge()
            self._refresh_ai_status()
            self._refresh_ai_context()
            self._log(
                "AI settings saved: provider="
                f"{self.settings.ai_provider}, model="
                f"{self.settings.ai_model or 'default'}, local knowledge="
                f"{'on' if self.settings.ai_knowledge_enabled else 'off'}"
            )

    def _confirm_replace_project(self, title: str, text: str) -> bool:
        if not self._has_unsaved_project_changes():
            return True
        reply = QMessageBox.question(
            self,
            title,
            text + "\n\nDiscard the unsaved changes in the current project?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    def _on_ai_create_from_source(self) -> None:
        """Create a complete project from a prompt and/or datasheet/image."""
        if not self._require_ai_addon():
            return
        from app.ai.templates import GeneratedProject
        from app.models.project import Project
        from app.ui.project_patch_dialog import ProjectPatchDialog

        if not self._confirm_replace_project(
            "Create project from prompt / datasheet",
            "The generated project will replace the current editor content. "
            "It is not saved automatically; use File -> Save As afterwards.",
        ):
            return
        blank = Project.new_default("AI generated project")
        dlg = ProjectPatchDialog(
            blank, [], self.settings, self, create_mode=True
        )
        if not dlg.exec():
            return
        if (
            dlg.patch is None
            or dlg.result_project is None
            or dlg.result_primitives is None
        ):
            return
        notes = list(dlg.patch.assumptions or [])
        if dlg.patch.summary:
            notes.insert(0, dlg.patch.summary)
        generated = GeneratedProject(
            template_id="ai_source",
            title=dlg.patch.title or "AI generated project",
            project=dlg.result_project,
            primitives=list(dlg.result_primitives),
            parameters={},
            notes=notes,
            source="prompt / datasheet",
        )
        self._install_generated_project(generated, dlg.preflight_report)
        self._log("AI project generated from prompt/datasheet")

    def _on_ai_generate_project(self) -> None:
        if not self._require_ai_addon():
            return
        from app.ui.project_generator import ProjectGeneratorDialog

        if not self._confirm_replace_project(
            "Generate project",
            "The generated project will replace the current editor content. "
            "It is not saved automatically; use File -> Save As afterwards.",
        ):
            return
        dlg = ProjectGeneratorDialog(self.settings, self)
        if not dlg.exec():
            return
        if dlg.result is None:
            return
        self._install_generated_project(dlg.result, dlg.preflight_report)

    def _install_generated_project(self, generated, report=None) -> None:
        self.project = generated.project
        self.primitives = list(generated.primitives)
        self.project.primitives = list(generated.primitives)
        self.project.results = {}
        self.project.sparam_reference = None
        self._current_file_path = None
        self._project_store_obj = None
        self._staged_run_dir = None
        self._staged_run_status = ""
        self._staged_run_kind = "single"
        self._last_sweep_json = None
        self._sweep_points = []
        self._sweep_spec = None
        self._sweep_work = None
        self._mesh_sig = None
        self._viewer_geometry_sig = None
        self._mesh_deleted = False
        self._allow_auto_results = False
        self._allow_auto_nf2ff = False
        self._reset_ai_project_state()
        self._discard_result_state("generated project")
        self._clear_result_viewers("generated project mesh", include_mesh=True)
        try:
            self._sync_form_from_project()
            if hasattr(self.sim_params, "set_patch_group_visible"):
                self.sim_params.set_patch_group_visible(False)
            self._refresh_tree()
            self._refresh_ports()
            self._refresh_materials()
            self._update_viewer_domain(self.project)
        except Exception as exc:  # noqa: BLE001 - UI refresh must not lose the project
            self._log(f"Generated project UI refresh failed: {exc}")
        self._update_window_title()
        # A generated project is not a saved file.  Keep the unsaved marker so
        # closing or generating again asks before losing it.
        self._saved_project_sig = "__generated_unsaved__"
        self._update_run_actions()
        text = generated.summary()
        if report is not None:
            text += "\n\n" + report.text()
        self.geom_info.setPlainText(text)
        self._log(
            f"Generated project '{generated.title}' from "
            + (generated.source or f"template '{generated.template_id}'")
        )
        for line in text.splitlines()[:30]:
            self._log(line)
        self._refresh_ai_context()

    def _on_ai_edit_project(self) -> None:
        if not self._require_ai_addon():
            return
        from app.ui.project_patch_dialog import ProjectPatchDialog

        try:
            self._sync_project_from_form()
        except Exception:  # noqa: BLE001 - best effort; dialog still works
            pass
        dlg = ProjectPatchDialog(self.project, self.primitives, self.settings, self)
        if not dlg.exec():
            return
        if (
            dlg.patch is None
            or dlg.result_project is None
            or dlg.result_primitives is None
        ):
            return
        self._install_project_patch(
            dlg.patch,
            dlg.result_project,
            dlg.result_primitives,
        )

    def _install_project_patch(self, patch, project, primitives) -> None:
        import copy as _copy

        diff_text = patch.diff_text(self.project, self.primitives)
        self._ai_undo = (
            _copy.deepcopy(self.project),
            _copy.deepcopy(self.primitives),
        )
        self.project = project
        self.primitives = list(primitives)
        self.project.primitives = list(primitives)
        self.project.results = {}
        self.project.sparam_reference = None
        self._staged_run_dir = None
        self._staged_run_status = ""
        self._staged_run_kind = "single"
        self._last_sweep_json = None
        self._sweep_points = []
        self._sweep_spec = None
        self._sweep_work = None
        self._mesh_sig = None
        self._viewer_geometry_sig = None
        self._mesh_deleted = False
        self._discard_result_state("AI project edit")
        self._clear_result_viewers("AI project edit mesh", include_mesh=True)
        try:
            self._sync_form_from_project()
            self._refresh_tree()
            self._refresh_ports()
            self._refresh_materials()
            self._update_viewer_domain(self.project)
        except Exception as exc:  # noqa: BLE001
            self._log(f"AI project edit UI refresh failed: {exc}")
        self._update_window_title()
        self._update_run_actions()
        if getattr(self, "act_ai_undo", None) is not None:
            self.act_ai_undo.setEnabled(True)
        panel = getattr(self, "_ai_panel", None)
        if panel is not None:
            panel.clear_diagnosis()
            panel.set_undo_enabled(True)
            panel.set_status(
                "Project patch applied. Review the diff, rebuild the mesh and "
                "rerun. Undo restores the previous project state."
            )
        text = diff_text
        self.geom_info.setPlainText(text)
        self._log(f"AI project patch applied: {patch.title}")
        self._refresh_ai_context()

    def _ai_diagnosis(self):
        from app.ai.diagnosis import diagnose_run

        note = str(getattr(self, "_last_run_message", "") or "")
        return diagnose_run(self.project, self._last_run_report, note=note)

    def _ai_knowledge_for(self, question: str, diagnosis):
        """Retrieve local excerpts and show their status in the panel."""
        from app.ai.knowledge import build_knowledge_bundle

        panel = getattr(self, "_ai_panel", None)
        query_parts = [str(question or "")]
        if diagnosis is not None:
            query_parts.append(str(getattr(diagnosis, "headline", "") or ""))
            for issue in list(getattr(diagnosis, "issues", []) or [])[:6]:
                query_parts.append(str(getattr(issue, "title", "") or ""))
                query_parts.append(str(getattr(issue, "detail", "") or ""))
                query_parts.extend(
                    str(item) for item in list(getattr(issue, "evidence", []) or [])[:3]
                )
        try:
            bundle = build_knowledge_bundle(
                "\n".join(part for part in query_parts if part),
                self.settings,
            )
        except Exception as exc:  # noqa: BLE001 - retrieval must not break a request
            bundle = None
            self._log(f"Local knowledge retrieval failed: {exc}")
        self._ai_knowledge = bundle
        if panel is not None:
            panel.set_knowledge(bundle)
        return bundle

    def _ai_context(self, diagnosis, question: str = ""):
        from app.ai.context import build_run_context

        work = getattr(self, "_last_run_work", None)
        script = Path(work) / "project_run.py" if work else None
        knowledge = (
            self._ai_knowledge_for(question, diagnosis)
            if question
            else getattr(self, "_ai_knowledge", None)
        )
        return build_run_context(
            self.project,
            self.primitives,
            self._last_run_report,
            diagnosis,
            log_path=getattr(self, "_last_run_log_path", None),
            script_path=script,
            knowledge=knowledge,
            include_script=bool(
                getattr(self.settings, "ai_include_script", True)
            ),
            max_log_lines=max(
                40, int(getattr(self.settings, "ai_max_log_lines", 160) or 160)
            ),
        )

    def _ai_prompt(self, question: str, diagnosis=None) -> str:
        from app.ai.context import build_prompt

        if diagnosis is None:
            diagnosis = self._ai_diagnosis()
        context = self._ai_context(diagnosis, question=question)
        return build_prompt(
            question,
            context,
            language=str(
                getattr(self.settings, "ai_answer_language", "auto") or "auto"
            ),
        )

    def _on_ai_preview(self) -> None:
        panel = getattr(self, "_ai_panel", None)
        if panel is None:
            return
        prompt = str(getattr(self, "_ai_last_prompt", "") or "")
        if not prompt:
            prompt = self._ai_prompt(
                "Explain the current project and the last run. "
                "What should I check next?"
            )
            self._ai_last_prompt = prompt
        panel.show_prompt_preview(prompt)

    def _on_ai_explain_last_run(self) -> None:
        if not self._require_ai_addon():
            return
        self._show_ai_panel()
        panel = getattr(self, "_ai_panel", None)
        if panel is None:
            return
        diagnosis = self._ai_diagnosis()
        panel.set_diagnosis(diagnosis)
        self._refresh_ai_context()

        if self._ai_worker is not None:
            panel.set_status(
                "An AI request is already running. Wait for it or press Stop."
            )
            return

        backend = self._ai_backend()
        if backend is None:
            panel.set_status(
                "Offline mode: the deterministic diagnosis and safe fixes are "
                "shown. Choose OpenCode in AI settings to ask a language model."
            )
            return
        if not backend.is_available():
            panel.set_status(
                "OpenCode was not found. Set the command in AI settings, or use "
                "offline mode. The deterministic diagnosis is still valid."
            )
            return
        if self._last_run_report is None and not str(
            getattr(self, "_last_run_message", "") or ""
        ).strip():
            panel.set_status(
                "No run or mesh failure is available yet. Run a simulation or "
                "ask a question in the chat."
            )
            return

        question = (
            "Explain the most likely cause of this run result. Rank the causes, "
            "cite the evidence from the log or report, and give minimal next "
            "checks. Do not invent values."
            if self._last_run_report is None
            or self._last_run_report.verdict != "ok"
            else (
                "Summarise this successful run, confirm what it does and does not "
                "prove, and list only evidence-based next checks. Do not invent "
                "values."
            )
        )
        self._start_ai_request(question, diagnosis)

    def _on_ai_send_requested(self, text: str) -> None:
        question = str(text or "").strip()
        if not question:
            return
        if self._ai_worker is not None:
            QMessageBox.information(
                self, "AI assistant", "An AI request is already running."
            )
            return
        backend = self._ai_backend()
        panel = getattr(self, "_ai_panel", None)
        if backend is None:
            if panel is not None:
                panel.append_user(question)
                panel.append_system(
                    "Offline mode is active. Open AI settings to use OpenCode, "
                    "or click Explain last run for the deterministic diagnosis."
                )
            return
        if not backend.is_available():
            if panel is not None:
                panel.append_user(question)
                panel.append_system(
                    "OpenCode was not found. Set the command in AI settings."
                )
            return
        diagnosis = self._ai_diagnosis()
        if panel is not None and self._last_run_report is not None:
            # Keep the diagnosis in sync with the context sent to the AI.
            panel.set_diagnosis(diagnosis)
        self._start_ai_request(question, diagnosis)

    def _ai_backend(self):
        provider = str(getattr(self.settings, "ai_provider", "offline") or "offline")
        if provider == "offline":
            return None
        from app.ai.backend import OpenCodeBackend

        return OpenCodeBackend(
            str(getattr(self.settings, "ai_opencode_cmd", "opencode") or "opencode")
        )

    def _start_ai_request(self, question: str, diagnosis=None) -> None:
        from app.ai.worker import AiWorker

        panel = getattr(self, "_ai_panel", None)
        backend = self._ai_backend()
        if panel is None or backend is None:
            return
        self._show_ai_panel()
        prompt = self._ai_prompt(question, diagnosis)
        self._ai_last_prompt = prompt
        panel.append_user(question)
        panel.begin_assistant()
        panel.set_busy(True)
        panel.set_status("Waiting for OpenCode…")

        worker = AiWorker(
            backend,
            prompt,
            title=f"VisualopenEMS - {self.project.name or 'project'}",
            session_id=str(getattr(self, "_ai_session_id", "") or ""),
            model=str(getattr(self.settings, "ai_model", "") or ""),
            timeout_s=int(getattr(self.settings, "ai_timeout_s", 180) or 180),
            parent=self,
        )
        worker.chunk.connect(panel.append_chunk)
        worker.done.connect(self._on_ai_worker_done)
        worker.failed.connect(self._on_ai_worker_failed)
        self._ai_worker = worker
        worker.start()

    def _on_ai_stop(self) -> None:
        worker = getattr(self, "_ai_worker", None)
        panel = getattr(self, "_ai_panel", None)
        if worker is not None:
            worker.cancel()
            if panel is not None:
                panel.set_status("Cancelling the AI request…")
        elif panel is not None:
            panel.set_status("No AI request is running.")

    def _on_ai_worker_done(self, reply) -> None:
        panel = getattr(self, "_ai_panel", None)
        worker = getattr(self, "_ai_worker", None)
        try:
            if panel is not None:
                panel.end_assistant(error=str(getattr(reply, "error", "") or ""))
                panel.set_busy(False)
                session = str(getattr(reply, "session_id", "") or "")
                if session:
                    self._ai_session_id = session
                text = str(getattr(reply, "text", "") or "")
                meta = dict(getattr(reply, "meta", {}) or {})
                if text:
                    extra = ""
                    tokens = meta.get("tokens")
                    if isinstance(tokens, dict):
                        input_tokens = tokens.get("input")
                        output_tokens = tokens.get("output")
                        if input_tokens or output_tokens:
                            extra = f" · tokens {input_tokens or 0}/{output_tokens or 0}"
                    cost = meta.get("cost")
                    if cost:
                        extra += f" · cost {cost}"
                    panel.set_status(
                        f"Answer received ({len(text)} chars{extra}). Review the "
                        "diagnosis and fixes; nothing was applied automatically."
                    )
                    self._log(
                        f"AI: answer received ({len(text)} chars). "
                        "No project change applied."
                    )
                elif not getattr(reply, "error", ""):
                    panel.set_status("OpenCode returned no text.")
                self._refresh_ai_context()
        finally:
            self._ai_worker = None
            if worker is not None:
                worker.deleteLater()

    def _on_ai_worker_failed(self, message: str) -> None:
        panel = getattr(self, "_ai_panel", None)
        worker = getattr(self, "_ai_worker", None)
        try:
            if panel is not None:
                panel.end_assistant(error=str(message or "AI request failed."))
                panel.set_busy(False)
                panel.set_status("AI request failed. Deterministic diagnosis is still available.")
            self._log(f"AI request failed: {message}")
        finally:
            self._ai_worker = None
            if worker is not None:
                worker.deleteLater()

    def _on_ai_apply_fix(self, fix) -> None:
        import copy as _copy

        from app.ai.fixes import apply_fix, validate_project

        if fix is None or not getattr(fix, "changes", None):
            QMessageBox.information(self, "AI assistant", "No fix selected.")
            return
        candidate, errors = apply_fix(self.project, fix, inplace=False)
        if not errors:
            errors = validate_project(
                candidate, extra_validator=self._ai_validate_project
            )
        if errors:
            QMessageBox.warning(
                self,
                "AI fix not applied",
                "The proposed change did not pass validation:\n\n"
                + "\n".join(f"- {item}" for item in errors[:12]),
            )
            self._log("AI fix rejected by validation: " + "; ".join(errors[:6]))
            return

        self._ai_undo = (
            _copy.deepcopy(self.project),
            _copy.deepcopy(self.primitives),
        )
        if not self._project_apply_ai_fix(fix):
            self._ai_undo = None
            return
        if getattr(self, "act_ai_undo", None) is not None:
            self.act_ai_undo.setEnabled(True)
        panel = getattr(self, "_ai_panel", None)
        if panel is not None:
            panel.set_undo_enabled(True)
            panel.set_status(
                f"Applied: {fix.title}. Review the project, then rebuild the mesh "
                "or rerun. Use Undo AI change to revert."
            )
        self._log(
            f"AI fix applied: {fix.title} "
            f"({', '.join(c.path for c in fix.changes)})"
        )
        self._refresh_ai_context()

    def _project_apply_ai_fix(self, fix) -> bool:
        from app.ai.fixes import apply_fix

        _project, errors = apply_fix(self.project, fix, inplace=True)
        if errors:
            QMessageBox.warning(
                self,
                "AI fix not applied",
                "\n".join(errors[:12]),
            )
            return False
        try:
            self._sync_form_from_project()
        except Exception as e:  # noqa: BLE001 - UI sync must not break the change
            self._log(f"AI fix: form sync failed: {e}")
        try:
            self._refresh_ports()
        except Exception as e:  # noqa: BLE001
            self._log(f"AI fix: port refresh failed: {e}")
        try:
            self._update_viewer_domain(self.project)
        except Exception as e:  # noqa: BLE001
            self._log(f"AI fix: viewer domain update failed: {e}")
        self._update_window_title()
        return True

    def _on_ai_undo(self) -> None:
        if not self._require_ai_addon():
            return
        saved = getattr(self, "_ai_undo", None)
        if saved is None:
            QMessageBox.information(
                self, "AI assistant", "There is no AI change to undo."
            )
            return
        self.project, self.primitives = saved
        self._ai_undo = None
        if getattr(self, "act_ai_undo", None) is not None:
            self.act_ai_undo.setEnabled(False)
        panel = getattr(self, "_ai_panel", None)
        if panel is not None:
            panel.set_undo_enabled(False)
            panel.set_status("AI change reverted. The project is back to its previous state.")
        try:
            self._sync_form_from_project()
            self._refresh_ports()
            self._update_viewer_domain(self.project)
            self._update_window_title()
        except Exception as e:  # noqa: BLE001
            self._log(f"AI undo: UI refresh failed: {e}")
        self.geom_info.setPlainText(
            "AI change undone: the project and primitives were restored to the "
            "snapshot from before the last applied AI patch."
        )
        self._log("AI change undone; project snapshot restored.")
        self._refresh_ai_context()

    def _ai_validate_project(self, project) -> list[str]:
        try:
            _candidates, errors, _definitions = self._variable_candidates(
                project.variables, {}
            )
            return list(errors)
        except Exception as exc:  # noqa: BLE001 - validation must be safe
            return [f"validation failed: {exc}"]

    def _ai_problem_box(self, title: str, text: str) -> None:
        """A failure box with an explicit 'Explain with AI' action."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(title)
        box.setText(text)
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        ai_button = None
        if self._ai_addon_available:
            ai_button = box.addButton(
                "Explain with AI", QMessageBox.ButtonRole.ActionRole
            )
        box.exec()
        if ai_button is not None and box.clickedButton() is ai_button:
            self._on_ai_explain_last_run()

    def _on_field_autoplay_toggled(self, on: bool) -> None:
        """Remember the Field Viewer Auto-play choice across sessions."""
        self.settings.field_viewer_autoplay = bool(on)
        try:
            self.settings.save()
        except Exception:  # noqa: BLE001 — never block playback on a write error
            pass

    def _on_field_axes_changed(self, options: dict) -> None:
        """Persist the Field Viewer axes options and mirror them to the pop-out."""
        self.settings.field_viewer_axes = dict(options or {})
        try:
            self.settings.save()
        except Exception:  # noqa: BLE001 - never block the viewer on a write error
            pass
        win = getattr(getattr(self, "vtk_viewer", None), "_popout_win", None)
        if win is not None and getattr(win, "viewer", None) is not None:
            try:
                win.viewer.set_axes_options(options)
            except Exception:  # noqa: BLE001
                pass

    def _on_field_view_changed(self, key: str) -> None:
        """Persist the Field Viewer standard view and mirror it to the pop-out."""
        key = str(key or "keep")
        self.settings.field_viewer_view = key
        try:
            self.settings.save()
        except Exception:  # noqa: BLE001 - never block the viewer on a write error
            pass
        win = getattr(getattr(self, "vtk_viewer", None), "_popout_win", None)
        if win is not None and getattr(win, "viewer", None) is not None:
            try:
                win.viewer.set_view_default(key)
            except Exception:  # noqa: BLE001
                pass

    def _on_field_vectors_changed(self, options: dict) -> None:
        """Persist the Field Viewer vector glyphs and mirror them to the pop-out."""
        self.settings.field_viewer_vectors = dict(options or {})
        try:
            self.settings.save()
        except Exception:  # noqa: BLE001 - never block the viewer on a write error
            pass
        win = getattr(getattr(self, "vtk_viewer", None), "_popout_win", None)
        if win is not None and getattr(win, "viewer", None) is not None:
            try:
                win.viewer.set_vector_options(options)
            except Exception:  # noqa: BLE001
                pass

    def _on_field_streamlines_changed(self, options: dict) -> None:
        """Persist the Field Viewer streamline appearance and mirror the pop-out."""
        self.settings.field_viewer_streamlines = dict(options or {})
        try:
            self.settings.save()
        except Exception:  # noqa: BLE001 - never block the viewer on a write error
            pass
        win = getattr(getattr(self, "vtk_viewer", None), "_popout_win", None)
        if win is not None and getattr(win, "viewer", None) is not None:
            try:
                win.viewer.set_streamline_options(options)
            except Exception:  # noqa: BLE001
                pass

    def _on_display_geometry_changed(self, value: str) -> None:
        """Remember the Display popup's size/position for the next open."""
        self.settings.field_viewer_display_geometry = str(value or "")
        try:
            self.settings.save()
        except Exception:  # noqa: BLE001 - never block the viewer on a write error
            pass

    def _on_field_color_scale_changed(self, options: dict) -> None:
        """Persist the Field Viewer colour scale and mirror it to the pop-out."""
        self.settings.field_viewer_color_scale = dict(options or {})
        try:
            self.settings.save()
        except Exception:  # noqa: BLE001 - never block the viewer on a write error
            pass
        win = getattr(getattr(self, "vtk_viewer", None), "_popout_win", None)
        if win is not None and getattr(win, "viewer", None) is not None:
            try:
                win.viewer.set_color_scale_options(options)
            except Exception:  # noqa: BLE001
                pass

    def _viewer_color_targets(self) -> dict[str, list]:
        """Main viewers plus their pop-outs (all receive the same palette)."""
        field_targets = [self.vtk_viewer]
        win = getattr(self.vtk_viewer, "_popout_win", None)
        if win is not None and getattr(win, "viewer", None) is not None:
            field_targets.append(win.viewer)
        design_targets = [self.design_viewer]
        pop = getattr(self.design_viewer, "_popout_win", None)
        if pop is not None and getattr(pop, "viewer", None) is not None:
            design_targets.append(pop.viewer)
        antenna_targets = [self.antenna_viewer]
        win3 = getattr(self.antenna_viewer, "_vtk3d_win", None)
        if win3 is not None and getattr(win3, "viewer", None) is not None:
            antenna_targets.append(win3.viewer)
        return {
            "field": field_targets,
            "design": design_targets,
            "antenna": antenna_targets,
        }

    def _apply_viewer_color_schemes(
        self, values: dict, *, persist: bool = False
    ) -> None:
        """Push the palette to every open VTK viewer (and pop-out)."""
        supplied = dict(values or {})
        targets = self._viewer_color_targets()
        for name, viewers in targets.items():
            if name not in supplied:
                continue
            palette = dict(supplied.get(name) or {})
            for viewer in viewers:
                try:
                    viewer.set_colors(palette)
                except Exception as exc:  # noqa: BLE001 - never block on a colour
                    print(f"apply {name} viewer colours failed: {exc}")
        mesh = dict(supplied.get("mesh") or {})
        if mesh:
            mesh_colors = dict(mesh.get("colors") or {})
            self.mesh_viewer.blockSignals(True)
            try:
                self.mesh_viewer.set_colors(mesh_colors)
                self.mesh_viewer.set_critical_threshold(
                    float(mesh.get("critical_threshold", 1.0))
                )
            except Exception as exc:  # noqa: BLE001
                print("apply Mesh Viewer colours failed:", exc)
            finally:
                self.mesh_viewer.blockSignals(False)
            try:
                self._sync_critical_menu()
            except Exception:  # noqa: BLE001 - menu sync is optional
                pass
            design_color = str(mesh.get("design_mesh_color") or "#ffffff")
            try:
                design_opacity = max(
                    0.0,
                    min(
                        1.0,
                        float(mesh.get("design_mesh_opacity", 25.0)) / 100.0,
                    ),
                )
            except (TypeError, ValueError):
                design_opacity = 0.25
            for viewer in targets.get("design", []):
                try:
                    viewer.set_mesh_color(design_color)
                    viewer.set_mesh_opacity(design_opacity)
                except Exception as exc:  # noqa: BLE001
                    print("apply 3D Design mesh plane failed:", exc)
        if not persist:
            return
        if "field" in supplied:
            self.settings.field_viewer_colors = dict(supplied.get("field") or {})
        if "design" in supplied:
            self.settings.design_viewer_colors = dict(supplied.get("design") or {})
        if "antenna" in supplied:
            self.settings.antenna_vtk_colors = dict(supplied.get("antenna") or {})
        if mesh:
            self.settings.mesh_viewer_colors = dict(mesh.get("colors") or {})
            self.settings.mesh_critical_min_penalty = float(
                mesh.get("critical_threshold", 1.0)
            )
            self.settings.design_mesh_color = str(
                mesh.get("design_mesh_color") or "#ffffff"
            )
            try:
                self.settings.design_mesh_opacity = max(
                    0.0,
                    min(
                        1.0,
                        float(mesh.get("design_mesh_opacity", 25.0)) / 100.0,
                    ),
                )
            except (TypeError, ValueError):
                self.settings.design_mesh_opacity = 0.25
        self.settings.save()

    def _on_viewer_colors(self, group: str = "field") -> None:
        """Settings menu: edit one viewer palette with live preview."""
        from app.ui.viewer_colors_dialog import ViewerColorsDialog

        snapshot = {
            "field": self.vtk_viewer.colors(),
            "design": self.design_viewer.colors(),
            "antenna": self.antenna_viewer.colors(),
            "mesh": {
                "colors": self.mesh_viewer.colors(),
                "critical_threshold": self.mesh_viewer.critical_threshold(),
                "design_mesh_color": self.design_viewer.mesh_color(),
                "design_mesh_opacity": self.design_viewer.mesh_opacity() * 100.0,
            },
        }
        dlg = ViewerColorsDialog(
            self,
            group=group,
            field_colors=snapshot["field"],
            design_colors=snapshot["design"],
            antenna_colors=snapshot["antenna"],
            mesh_colors=snapshot["mesh"]["colors"],
            critical_threshold=snapshot["mesh"]["critical_threshold"],
            design_mesh_color=snapshot["mesh"]["design_mesh_color"],
            design_mesh_opacity=snapshot["mesh"]["design_mesh_opacity"],
            on_preview=lambda values: self._apply_viewer_color_schemes(values),
            on_restore=lambda: self._apply_viewer_color_schemes(snapshot),
        )
        accepted = dlg.exec()
        if not accepted:
            # The dialog restores on reject; repeat for safety (preview may have
            # been applied more than once).
            self._apply_viewer_color_schemes(snapshot)
            return
        values = dlg.values()
        self._apply_viewer_color_schemes(values, persist=True)
        self._log(
            "Viewer colours saved (Field Viewer, 3D Design and Antenna 3D)."
        )

    def _on_viewer_settings(self) -> None:
        """Settings menu: all Field Viewer display defaults.

        Kept out of the main Settings dialog, which otherwise grows with every
        viewer option. The numeric colour range itself stays in the viewer
        toolbar (Auto / min / max / Log scale).
        """
        from app.colormaps import (
            COLORMAPS,
            COLOR_SCALE_MAX_STEPS,
            COLOR_SCALE_MIN_STEPS,
            DEFAULT_COLOR_SCALE,
            colormap_colors,
        )
        from app.ui.vtk_viewer import DEFAULT_VIEWER_LAYOUT, VIEWER_LAYOUTS, VIEW_PRESETS

        dlg = _ConfirmDiscardDialog(self)
        dlg.setWindowTitle("Field Viewer settings")
        dlg.resize(620, 560)
        geo = self._dialog_geometry("viewer_settings_tabs")
        if geo is not None:
            dlg.restoreGeometry(geo)
        root = QVBoxLayout(dlg)
        tabs = QTabWidget()
        root.addWidget(tabs, 1)
        tab_field_colors = QWidget()
        field_colors_layout = QVBoxLayout(tab_field_colors)
        from app.ui.viewer_colors_dialog import ViewerColorsDialog

        self._field_colors_panel = ViewerColorsDialog(
            self,
            group="field",
            field_colors=self.vtk_viewer.colors(),
            embed=True,
        )
        field_colors_layout.addWidget(self._field_colors_panel.page_widget)
        tab_viewer = QWidget()
        viewer_layout = QVBoxLayout(tab_viewer)
        tab_bar = QWidget()
        bar_layout = QVBoxLayout(tab_bar)
        tab_mouse = QWidget()
        mouse_layout = QVBoxLayout(tab_mouse)
        tabs.addTab(tab_field_colors, "Colours")
        tabs.addTab(tab_viewer, "Viewer")
        tabs.addTab(tab_bar, "Colour Scale")
        tabs.addTab(tab_mouse, "Mouse")
        tabs.setCurrentIndex(0)

        # --- layout mode (B = docked panel, C = minimal + Display popup) -----
        grp_layout = QGroupBox("Layout")
        lform = QFormLayout(grp_layout)
        cmb_layout = QComboBox()
        for label, key in VIEWER_LAYOUTS:
            cmb_layout.addItem(label, key)
        idx_layout = cmb_layout.findData(
            str(getattr(self.settings, "field_viewer_layout", DEFAULT_VIEWER_LAYOUT))
        )
        cmb_layout.setCurrentIndex(idx_layout if idx_layout >= 0 else 0)
        cmb_layout.setToolTip(
            "Display panel (B): the Data / Slice / Colour / Vectors panel is\n"
            "docked left of the 3D view.\n"
            "Minimal (C): the panel is hidden; a Display… button in the top bar\n"
            "opens it in a popup, leaving the full width to the viewer."
        )
        lform.addRow("Field Viewer", cmb_layout)
        viewer_layout.addWidget(grp_layout)

        # --- Field Viewer defaults (were in the main Settings dialog) --------
        grp_fv = QGroupBox("Field Viewer")
        fvform = QFormLayout(grp_fv)
        cmb_view = QComboBox()
        for key, label in VIEW_PRESETS:
            cmb_view.addItem(label, key)
        idx_view = cmb_view.findData(
            str(getattr(self.settings, "field_viewer_view", "keep"))
        )
        cmb_view.setCurrentIndex(idx_view if idx_view >= 0 else 0)
        cmb_view.setToolTip(
            "Standard view of the Field Viewer's 3D pane.\n"
            "Applied to every newly loaded field; the viewer's 'View' box\n"
            "changes the same setting."
        )
        fvform.addRow("Default view", cmb_view)
        chk_vectors = QCheckBox("Show field vectors (glyph arrows) after loading")
        chk_vectors.setChecked(
            bool(
                (getattr(self.settings, "field_viewer_vectors", None) or {}).get(
                    "enabled", False
                )
            )
        )
        chk_vectors.setToolTip(
            "Default state of the Field Viewer 'Vectors' checkbox.\n"
            "The arrows show the field direction (ParaView Glyph) — slice\n"
            "them onto the cut plane to watch the field move during playback.\n"
            "Changing it in the viewer is remembered as well."
        )
        fvform.addRow("", chk_vectors)
        viewer_layout.addWidget(grp_fv)

        # --- playback defaults (moved out of the playback bar) ----------------
        grp_pb = QGroupBox("Playback")
        pbform = QFormLayout(grp_pb)
        spn_fps = QSpinBox()
        spn_fps.setRange(1, 60)
        spn_fps.setValue(int(getattr(self.settings, "field_viewer_fps", 4) or 4))
        spn_fps.setSuffix(" fps")
        spn_fps.setToolTip("Default playback speed of the time series.")
        pbform.addRow("Speed", spn_fps)
        chk_loop = QCheckBox("Loop")
        chk_loop.setChecked(bool(getattr(self.settings, "field_viewer_loop", True)))
        chk_loop.setToolTip("Restart at the first step after the last one.")
        pbform.addRow("", chk_loop)
        chk_autoplay = QCheckBox("Auto-play time series after loading / exporting")
        chk_autoplay.setChecked(
            bool(getattr(self.settings, "field_viewer_autoplay", False))
        )
        chk_autoplay.setToolTip(
            "Start the animation automatically after loading / exporting a series."
        )
        pbform.addRow("", chk_autoplay)
        viewer_layout.addWidget(grp_pb)

        grp_cs = QGroupBox("Field Viewer — colour scale")
        csform = QFormLayout(grp_cs)
        cs_opts = dict(DEFAULT_COLOR_SCALE)
        cs_opts.update(self.vtk_viewer.color_scale_options() or {})
        cmb_cmap = QComboBox()
        for label, key in COLORMAPS:
            cmb_cmap.addItem(label, key)
        idx_cmap = cmb_cmap.findData(str(cs_opts.get("cmap", "jet")))
        cmb_cmap.setCurrentIndex(idx_cmap if idx_cmap >= 0 else 0)
        cmb_cmap.setToolTip(
            "Colour table of the field plot and its colour bar.\n"
            "Applied when the dialog is saved and used for every newly loaded\n"
            "field; the range itself is still set by Auto / min / max / Log\n"
            "scale in the viewer."
        )
        chk_reverse = QCheckBox("Reverse the colours")
        chk_reverse.setChecked(bool(cs_opts.get("reverse", False)))
        chk_reverse.setToolTip(
            "Low values get the top colour, high values the bottom one."
        )
        spn_steps = QSpinBox()
        spn_steps.setRange(COLOR_SCALE_MIN_STEPS, COLOR_SCALE_MAX_STEPS)
        try:
            steps_value = int(cs_opts.get("steps", DEFAULT_COLOR_SCALE["steps"]))
        except (TypeError, ValueError):
            steps_value = int(DEFAULT_COLOR_SCALE["steps"])
        spn_steps.setValue(
            max(COLOR_SCALE_MIN_STEPS, min(COLOR_SCALE_MAX_STEPS, steps_value))
        )
        spn_steps.setToolTip(
            "Number of colour table entries.\n"
            f"{COLOR_SCALE_MAX_STEPS} = smooth gradient; values down to "
            f"{COLOR_SCALE_MIN_STEPS} show the data as discrete colour bands."
        )
        lbl_preview = QLabel()
        lbl_preview.setMinimumSize(240, 18)
        lbl_preview.setToolTip("Preview of the selected colour scale.")

        def _update_cmap_preview(*_args) -> None:
            name = str(cmb_cmap.currentData() or DEFAULT_COLOR_SCALE["cmap"])
            steps = int(spn_steps.value())
            colors = colormap_colors(name, steps, bool(chk_reverse.isChecked()))
            if not colors:
                return
            img = QImage(len(colors), 1, QImage.Format.Format_RGB32)
            for i, (r, g, b) in enumerate(colors):
                img.setPixelColor(i, 0, QColor.fromRgbF(r, g, b))
            # few steps = visible bands; keep them crisp instead of blurring
            mode = (
                Qt.TransformationMode.SmoothTransformation
                if steps >= 64
                else Qt.TransformationMode.FastTransformation
            )
            lbl_preview.setPixmap(
                QPixmap.fromImage(img).scaled(
                    240, 18, Qt.AspectRatioMode.IgnoreAspectRatio, mode
                )
            )

        cmb_cmap.currentIndexChanged.connect(_update_cmap_preview)
        chk_reverse.toggled.connect(_update_cmap_preview)
        spn_steps.valueChanged.connect(_update_cmap_preview)
        _update_cmap_preview()
        csform.addRow("Colour map", cmb_cmap)
        csform.addRow("", chk_reverse)
        csform.addRow("Colour steps", spn_steps)
        csform.addRow("Preview", lbl_preview)
        bar_layout.addWidget(grp_cs)

        # --- colour-bar geometry / font --------------------------------------
        from app.ui.vtk_viewer import COLOR_BAR_FONTS, DEFAULT_COLOR_BAR

        grp_bar = QGroupBox("Colour bar")
        bform = QFormLayout(grp_bar)
        bar_opts = dict(DEFAULT_COLOR_BAR)
        bar_opts.update(self.vtk_viewer.color_bar_options() or {})
        spn_bar_x = QDoubleSpinBox()
        spn_bar_x.setRange(0.0, 1.0)
        spn_bar_x.setDecimals(3)
        spn_bar_x.setSingleStep(0.01)
        spn_bar_x.setValue(float(bar_opts.get("x", 0.84)))
        spn_bar_x.setToolTip("Lower-left corner of the bar (normalized viewport X).")
        spn_bar_y = QDoubleSpinBox()
        spn_bar_y.setRange(0.0, 1.0)
        spn_bar_y.setDecimals(3)
        spn_bar_y.setSingleStep(0.01)
        spn_bar_y.setValue(float(bar_opts.get("y", 0.06)))
        spn_bar_y.setToolTip("Lower-left corner of the bar (normalized viewport Y).")
        spn_bar_w = QDoubleSpinBox()
        spn_bar_w.setRange(0.02, 1.0)
        spn_bar_w.setDecimals(3)
        spn_bar_w.setSingleStep(0.01)
        spn_bar_w.setValue(float(bar_opts.get("width", 0.15)))
        spn_bar_w.setToolTip(
            "Width of the bar plus its labels (normalized viewport)."
        )
        spn_bar_h = QDoubleSpinBox()
        spn_bar_h.setRange(0.02, 1.0)
        spn_bar_h.setDecimals(3)
        spn_bar_h.setSingleStep(0.01)
        spn_bar_h.setValue(float(bar_opts.get("height", 0.88)))
        spn_bar_h.setToolTip(
            "Height of the bar plus its labels (normalized viewport)."
        )
        cmb_bar_font = QComboBox()
        cmb_bar_font.addItems(COLOR_BAR_FONTS)
        cmb_bar_font.setCurrentText(str(bar_opts.get("font", "Arial")))
        cmb_bar_font.setToolTip("Font family of the bar labels and title.")
        spn_bar_font = QSpinBox()
        spn_bar_font.setRange(6, 72)
        spn_bar_font.setValue(int(bar_opts.get("font_size", 10)))
        spn_bar_font.setSuffix(" pt")
        spn_bar_font.setToolTip("Font size of the bar labels (the title size is above).")
        bform.addRow("X position", spn_bar_x)
        bform.addRow("Y position", spn_bar_y)
        bform.addRow("Width", spn_bar_w)
        bform.addRow("Height", spn_bar_h)
        bform.addRow("Font", cmb_bar_font)
        bform.addRow("Label size", spn_bar_font)
        bar_layout.addWidget(grp_bar)

        # --- colour-bar title (was the "Title left" checkbox in the toolbar) --
        from app.ui.vtk_viewer import DEFAULT_BAR_TITLE

        grp_title = QGroupBox("Colour bar title")
        tform = QFormLayout(grp_title)
        title_opts = dict(DEFAULT_BAR_TITLE)
        title_opts.update(self.vtk_viewer.bar_title_options() or {})
        chk_title_left = QCheckBox("Title left of the colour bar")
        chk_title_left.setChecked(bool(title_opts.get("left", False)))
        chk_title_left.setToolTip(
            "Draw the colour-bar title rotated beside the bar instead of above\n"
            "it. X / Y are normalized viewport coordinates: 0 = left/bottom,\n"
            "1 = right/top (the bar sits at x 0.84…0.99, y 0.06…0.94)."
        )
        spn_title_x = QDoubleSpinBox()
        spn_title_x.setRange(0.0, 1.0)
        spn_title_x.setDecimals(3)
        spn_title_x.setSingleStep(0.01)
        spn_title_x.setValue(float(title_opts.get("x", 0.826)))
        spn_title_x.setToolTip("Horizontal position of the left-hand title (0…1).")
        spn_title_y = QDoubleSpinBox()
        spn_title_y.setRange(0.0, 1.0)
        spn_title_y.setDecimals(3)
        spn_title_y.setSingleStep(0.01)
        spn_title_y.setValue(float(title_opts.get("y", 0.5)))
        spn_title_y.setToolTip("Vertical position of the left-hand title (0…1).")
        spn_title_size = QSpinBox()
        spn_title_size.setRange(6, 72)
        spn_title_size.setValue(int(title_opts.get("size", 12)))
        spn_title_size.setSuffix(" pt")
        spn_title_size.setToolTip(
            "Title font size in points (applies above and beside the bar)."
        )
        spn_title_rot = QDoubleSpinBox()
        spn_title_rot.setRange(0.0, 360.0)
        spn_title_rot.setDecimals(0)
        spn_title_rot.setSingleStep(15.0)
        spn_title_rot.setValue(float(title_opts.get("rotation", 90.0)))
        spn_title_rot.setSuffix(" °")
        spn_title_rot.setToolTip(
            "Text angle of the left-hand title (90 = vertical, 0 = horizontal)."
        )

        def _sync_title_controls(*_args) -> None:
            on = bool(chk_title_left.isChecked())
            for widget in (spn_title_x, spn_title_y, spn_title_rot):
                widget.setEnabled(on)

        chk_title_left.toggled.connect(_sync_title_controls)
        _sync_title_controls()
        tform.addRow("", chk_title_left)
        tform.addRow("X position", spn_title_x)
        tform.addRow("Y position", spn_title_y)
        tform.addRow("Text size", spn_title_size)
        tform.addRow("Rotation", spn_title_rot)
        bar_layout.addWidget(grp_title)

        # --- 3D mouse navigation (Field Viewer + 3D Design) ----------------
        mouse_opts = self.vtk_viewer.mouse_options()
        grp_mouse = QGroupBox("3D mouse navigation")
        moform = QFormLayout(grp_mouse)
        cmb_mouse_style = QComboBox()
        cmb_mouse_style.addItem("Trackball (default)", "trackball")
        cmb_mouse_style.addItem("Joystick", "joystick")
        idx_mouse = cmb_mouse_style.findData(str(mouse_opts.get("style", "trackball")))
        cmb_mouse_style.setCurrentIndex(idx_mouse if idx_mouse >= 0 else 0)
        cmb_mouse_style.setToolTip(
            "Camera navigation style for the Field Viewer and 3D Design view.\n"
            "Trackball is the VTK/FreeCAD-style rotation; Joystick keeps the\n"
            "horizon level while dragging."
        )
        spn_motion = QDoubleSpinBox()
        spn_motion.setRange(1.0, 20.0)
        spn_motion.setDecimals(1)
        spn_motion.setSingleStep(0.5)
        spn_motion.setValue(float(mouse_opts.get("motion_factor", 5.0)))
        spn_motion.setToolTip(
            "Trackball rotation/pan sensitivity. Lower = slower and more\n"
            "precise; VTK's default is 10, this app uses 5. (The Joystick\n"
            "style has its own fixed dynamics.)"
        )
        spn_wheel = QDoubleSpinBox()
        spn_wheel.setRange(0.1, 3.0)
        spn_wheel.setDecimals(2)
        spn_wheel.setSingleStep(0.1)
        spn_wheel.setValue(float(mouse_opts.get("wheel_factor", 1.0)))
        spn_wheel.setToolTip("Mouse-wheel zoom step. 1.0 = VTK default.")
        chk_invert_wheel = QCheckBox("Invert wheel zoom direction")
        chk_invert_wheel.setChecked(bool(mouse_opts.get("invert_wheel", False)))
        chk_swap_buttons = QCheckBox("Left drag pans, middle drag rotates")
        chk_swap_buttons.setChecked(bool(mouse_opts.get("swap_buttons", False)))
        chk_right_pan = QCheckBox("Right drag pans (instead of zoom)")
        chk_right_pan.setChecked(bool(mouse_opts.get("right_button_pan", True)))
        chk_right_pan.setToolTip(
            "Right-drag moves the view. A plain right-click (no drag) still\n"
            "opens the context menu; the mouse wheel always zooms."
        )
        moform.addRow("Navigation style", cmb_mouse_style)
        moform.addRow("Rotation sensitivity", spn_motion)
        moform.addRow("Wheel zoom factor", spn_wheel)
        moform.addRow("", chk_invert_wheel)
        moform.addRow("", chk_swap_buttons)
        moform.addRow("", chk_right_pan)
        mouse_layout.addWidget(grp_mouse)
        mouse_hint = QLabel(
            "Default: left drag rotates, middle drag or Shift+left pans,\n"
            "right drag pans, wheel zooms. A right-click without dragging\n"
            "opens the context menu. Applies to Field Viewer and 3D Design."
        )
        mouse_hint.setWordWrap(True)
        mouse_layout.addWidget(mouse_hint)
        mouse_layout.addStretch(1)

        viewer_layout.addStretch(1)
        bar_layout.addStretch(1)

        hint = QLabel(
            "Defaults for the Field Viewer: auto-play, standard view, vector\n"
            "arrows and the colour scale. Saved for all projects; the numeric\n"
            "colour limits stay in the viewer (Auto / min / max / Log scale)."
        )
        hint.setWordWrap(True)
        root.addWidget(hint)

        # current state: restored when the dialog is cancelled after a preview
        snapshot = {
            "autoplay": bool(self.vtk_viewer.chk_autoplay.isChecked()),
            "fps": int(self.vtk_viewer.spn_fps.value()),
            "loop": bool(self.vtk_viewer.chk_loop.isChecked()),
            "view": self.vtk_viewer.view_preset(),
            "vectors": self.vtk_viewer.vector_options(),
            "color_scale": self.vtk_viewer.color_scale_options(),
            "title": self.vtk_viewer.bar_title_options(),
            "color_bar": self.vtk_viewer.color_bar_options(),
            "layout": self.vtk_viewer.layout_mode(),
            "mouse": self.vtk_viewer.mouse_options(),
            "field_colors": self.vtk_viewer.colors(),
        }

        def _collect_options() -> dict:
            vec = dict(self.vtk_viewer.vector_options())
            vec["enabled"] = bool(chk_vectors.isChecked())
            return {
                "autoplay": bool(chk_autoplay.isChecked()),
                "fps": int(spn_fps.value()),
                "loop": bool(chk_loop.isChecked()),
                "view": str(cmb_view.currentData() or "keep"),
                "vectors": vec,
                "color_scale": {
                    "cmap": str(
                        cmb_cmap.currentData() or DEFAULT_COLOR_SCALE["cmap"]
                    ),
                    "reverse": bool(chk_reverse.isChecked()),
                    "steps": int(spn_steps.value()),
                },
                "title": {
                    "left": bool(chk_title_left.isChecked()),
                    "x": float(spn_title_x.value()),
                    "y": float(spn_title_y.value()),
                    "size": int(spn_title_size.value()),
                    "rotation": float(spn_title_rot.value()),
                },
                "color_bar": {
                    "x": float(spn_bar_x.value()),
                    "y": float(spn_bar_y.value()),
                    "width": float(spn_bar_w.value()),
                    "height": float(spn_bar_h.value()),
                    "font": str(cmb_bar_font.currentText() or "Arial"),
                    "font_size": int(spn_bar_font.value()),
                },
                "layout": str(cmb_layout.currentData() or DEFAULT_VIEWER_LAYOUT),
                "mouse": {
                    "style": str(cmb_mouse_style.currentData() or "trackball"),
                    "motion_factor": float(spn_motion.value()),
                    "wheel_factor": float(spn_wheel.value()),
                    "invert_wheel": bool(chk_invert_wheel.isChecked()),
                    "swap_buttons": bool(chk_swap_buttons.isChecked()),
                    "right_button_pan": bool(chk_right_pan.isChecked()),
                },
                "field_colors": self._field_colors_panel.values()["field"],
            }

        def _confirm_discard() -> bool:
            """Ask before closing the dialog with unsaved viewer settings."""
            try:
                dirty = _collect_options() != snapshot
            except Exception:  # noqa: BLE001 - never block closing on a bad read
                dirty = False
            if not dirty:
                return True
            reply = QMessageBox.question(
                dlg,
                "Unsaved viewer settings",
                "Viewer settings have been changed but not saved.\n\n"
                "Discard these changes?",
                QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            return reply == QMessageBox.StandardButton.Discard

        dlg.confirm_reject = _confirm_discard

        def _apply_options(opts: dict, *, persist: bool) -> None:
            """Push options to the viewer (and pop-out), optionally save them."""
            targets = [self.vtk_viewer]
            win = getattr(self.vtk_viewer, "_popout_win", None)
            if win is not None and getattr(win, "viewer", None) is not None:
                targets.append(win.viewer)
            for target in targets:
                # set_autoplay_default() toggles the checkbox; block its
                # auto-save signal so Preview never writes app_settings.json
                target.chk_autoplay.blockSignals(True)
                try:
                    target.set_autoplay_default(bool(opts["autoplay"]))
                finally:
                    target.chk_autoplay.blockSignals(False)
                target.set_view_default(str(opts["view"]))
                target.spn_fps.setValue(int(opts["fps"]))
                target.chk_loop.setChecked(bool(opts["loop"]))
                target.set_vector_options(dict(opts["vectors"]))
                target.set_color_scale_options(dict(opts["color_scale"]))
                target.set_bar_title_options(dict(opts["title"]))
                target.set_color_bar_options(dict(opts["color_bar"]))
                target.set_layout_mode(str(opts["layout"]))
                target.set_mouse_options(dict(opts["mouse"]))
            self._apply_viewer_color_schemes(
                {"field": dict(opts["field_colors"])}
            )
            design_viewer = getattr(self, "design_viewer", None)
            design_targets = [design_viewer]
            pop = getattr(design_viewer, "_popout_win", None)
            if pop is not None and getattr(pop, "viewer", None) is not None:
                design_targets.append(pop.viewer)
            for target in design_targets:
                if target is not None:
                    target.set_mouse_options(dict(opts["mouse"]))
            if not persist:
                return
            self.settings.field_viewer_autoplay = bool(opts["autoplay"])
            self.settings.field_viewer_fps = int(opts["fps"])
            self.settings.field_viewer_loop = bool(opts["loop"])
            self.settings.field_viewer_view = str(opts["view"])
            self.settings.field_viewer_vectors = dict(opts["vectors"])
            self.settings.field_viewer_color_scale = dict(opts["color_scale"])
            self.settings.field_viewer_title = dict(opts["title"])
            self.settings.field_viewer_color_bar = dict(opts["color_bar"])
            self.settings.field_viewer_layout = str(opts["layout"])
            self.settings.field_viewer_mouse = dict(opts["mouse"])
            self.settings.field_viewer_colors = dict(opts["field_colors"])
            self.settings.save()

        bb = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        btn_preview = bb.addButton(
            "Preview", QDialogButtonBox.ButtonRole.ApplyRole
        )
        btn_preview.setToolTip(
            "Apply the current settings to the viewer without saving.\n"
            "Cancel restores the previous state; Save keeps the preview."
        )
        btn_preview.clicked.connect(
            lambda: _apply_options(_collect_options(), persist=False)
        )
        root.addWidget(bb)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        accepted = dlg.exec()
        self.settings.viewer_settings_tab = int(tabs.currentIndex())
        try:
            self.settings.save()
        except Exception:  # noqa: BLE001 — never block a dialog close
            pass
        self._remember_dialog_geometry("viewer_settings_tabs", dlg)
        if not accepted:
            _apply_options(snapshot, persist=False)
            return

        options = _collect_options()
        _apply_options(options, persist=True)
        color_scale = options["color_scale"]
        vectors = options["vectors"]
        title_options = options["title"]
        bar_options = options["color_bar"]
        self._log(
            "Viewer settings saved (auto-play="
            f"{'on' if options['autoplay'] else 'off'}, "
            f"view={options['view']}, "
            f"vectors={'on' if vectors['enabled'] else 'off'}, "
            "colour scale: "
            f"{color_scale['cmap']}"
            f"{', reversed' if color_scale['reverse'] else ''}"
            f", {color_scale['steps']} step(s); title="
            f"{'left' if title_options['left'] else 'top'}"
            f", {title_options['size']} pt; bar={bar_options['font']}"
            f" {bar_options['font_size']} pt; layout={options['layout']})"
        )

    def _log_engine_hint(self) -> None:
        """One new-project hint when 0.37 is installed but 0.36 is active."""
        if getattr(self, "_engine_hint_shown", False):
            return
        try:
            from app.simulation.engine import engine_state

            state = engine_state(
                self.settings.openems_root, self.settings.simulation_python
            )
            if not state.can_switch or state.install_037 is None:
                return
            self._engine_hint_shown = True
            self._log(
                "Engine hint: openEMS 0.37 is available at "
                f"{state.install_037.root} (1.7–2.1× faster in the "
                "patch/Wilkinson/Hairpin benchmarks); current engine is "
                "openEMS 0.0.36. Use Settings → Simulation engine… to switch "
                "both paths together. 0.0.36 remains the fallback."
            )
        except Exception as e:  # noqa: BLE001 - hint must never block a project
            print("engine hint failed:", e)

    def _on_engine_settings(self) -> None:
        """Small engine dialog: active engine, 0.37 detection and one-click use."""
        from app.simulation.engine import engine_state, find_openems_037

        dlg = QDialog(self)
        dlg.setWindowTitle("Simulation engine")
        dlg.resize(660, 430)
        lay = QVBoxLayout(dlg)

        title = QLabel("<b>OpenEMS simulation engine</b>")
        lay.addWidget(title)

        active = QLabel()
        active.setWordWrap(True)
        active.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(active)

        rec = QLabel()
        rec.setWordWrap(True)
        rec.setStyleSheet("color: #1b5e20;")
        lay.addWidget(rec)

        detected = QLabel()
        detected.setWordWrap(True)
        detected.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(detected)

        note = QLabel(
            "Both paths must belong to the same installation. Switching affects "
            "the next Run Simulation; project files, geometry and results are "
            "unchanged. openEMS 0.0.36 remains the fallback."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #555;")
        lay.addWidget(note)

        def refresh() -> None:
            st = engine_state(
                self.settings.openems_root, self.settings.simulation_python
            )
            active.setText(
                f"<b>Active:</b> {st.active_label}<br>"
                f"Python: {self.settings.simulation_python or '(empty)'}<br>"
                f"openEMS root: {self.settings.openems_root or '(empty)'}"
            )
            rec.setText(st.recommendation())
            if st.install_037 is not None:
                detected.setText(
                    f"<b>Detected 0.37:</b> {st.install_037.root}<br>"
                    f"Python: {st.install_037.python}"
                )
            else:
                detected.setText(
                    "No openEMS 0.37 installation detected. Set both paths "
                    "manually under Settings → Settings… → Paths."
                )
            btn_use.setEnabled(st.can_switch)
            btn_use.setToolTip(
                "openEMS 0.37 is already active."
                if st.active_kind == "0.37"
                else (
                    "Set Simulation Python and openEMS root to the detected "
                    "0.37 installation."
                    if st.install_037 is not None
                    else "No 0.37 installation was detected."
                )
            )

        def use_037() -> None:
            install = find_openems_037(self.settings.openems_root)
            if install is None:
                QMessageBox.information(
                    self,
                    "Simulation engine",
                    "No openEMS 0.37 installation was detected.\n\n"
                    "Set Simulation Python and openEMS root manually under "
                    "Settings → Settings… → Paths.",
                )
                return
            self.settings.simulation_python = str(install.python)
            self.settings.openems_root = str(install.root)
            self.settings.save()
            self.runner = SimulationRunner(self.settings, app_root=APP_ROOT)
            self._engine_hint_shown = True
            self._log(
                "Simulation engine switched to openEMS 0.37: "
                f"{install.root} / {install.python}"
            )
            refresh()

        row = QHBoxLayout()
        btn_use = QPushButton("Use detected openEMS 0.37")
        btn_use.clicked.connect(use_037)
        row.addWidget(btn_use)
        btn_check = QPushButton("Check environment…")
        btn_check.setToolTip(
            "Import openEMS/CSXCAD with the current settings and report "
            "Python, openEMS and CSXCAD versions and module paths."
        )
        btn_check.clicked.connect(
            lambda: self._check_simulation_environment(
                self.settings.simulation_python, self.settings.openems_root
            )
        )
        row.addWidget(btn_check)
        row.addStretch(1)
        lay.addLayout(row)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)

        refresh()
        dlg.exec()

    def _check_simulation_environment(
        self, python_path: str, openems_root: str
    ) -> None:
        """Probe the selected external Python and report its openEMS stack.

        This is the quick diagnostic for the 0.0.36/0.37 switch: it shows the
        interpreter version, the openEMS/CSXCAD versions and the module paths,
        and catches missing DLLs before a long simulation run.
        """
        import os
        import subprocess

        from app.platform_tools import native_library_env

        python = Path(str(python_path or "").strip())
        if not python.is_file():
            QMessageBox.warning(
                self,
                "Simulation environment",
                "Simulation Python not found:\n"
                f"{python_path or '(empty)'}\n\n"
                "Set Tools → Settings… → Paths → Simulation Python. On Linux "
                "use <repo>/.venv/bin/python; for openEMS 0.37 on Windows use "
                "…\\venv313\\Scripts\\python.exe. See docs/LINUX.md or "
                "docs/OPENEMS_037.md (Help → Documentation download).",
            )
            return

        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        root_text = str(openems_root or "").strip()
        root = Path(root_text) if root_text else None
        if root is not None and root.is_dir():
            env["PATH"] = str(root) + os.pathsep + env.get("PATH", "")
        env = native_library_env(root, env)

        probe = (
            "import json, sys\n"
            "def _ver(mod, name):\n"
            "    v = getattr(mod, '__version__', '')\n"
            "    if v:\n"
            "        return str(v)\n"
            "    try:\n"
            "        from importlib.metadata import version\n"
            "        return version(name)\n"
            "    except Exception:\n"
            "        return ''\n"
            "try:\n"
            "    import openEMS, CSXCAD\n"
            "    print(json.dumps({'ok': True, 'python': sys.version.split()[0],"
            " 'openems': _ver(openEMS, 'openEMS'),"
            " 'csxcad': _ver(CSXCAD, 'CSXCAD'),"
            " 'openems_file': getattr(openEMS, '__file__', ''),"
            " 'csxcad_file': getattr(CSXCAD, '__file__', '')}))\n"
            "except Exception as e:\n"
            "    print(json.dumps({'ok': False, 'python': sys.version.split()[0],"
            " 'error': repr(e)}))\n"
        )

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        error: Exception | None = None
        try:
            from app.winproc import hidden_console_kwargs

            kwargs = dict(
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                env=env,
            )
            try:
                proc = subprocess.run(
                    [str(python), "-c", probe],
                    **kwargs,
                    **hidden_console_kwargs(),
                )
            except OSError:
                proc = subprocess.run([str(python), "-c", probe], **kwargs)
            output = (proc.stdout or "").strip().splitlines()
            info = {}
            for line in reversed(output):
                try:
                    info = json.loads(line)
                    break
                except ValueError:
                    continue
            if not info:
                raise RuntimeError(
                    f"no probe result (exit {proc.returncode})\n"
                    f"{(proc.stderr or proc.stdout or '').strip()[:1200]}"
                )
        except Exception as e:  # noqa: BLE001 - diagnostic only
            error = e
        finally:
            QApplication.restoreOverrideCursor()

        if error is not None:
            QMessageBox.warning(
                self,
                "Simulation environment",
                f"Check failed for:\n{python}\n\n{error}\n\n"
                "Check openEMS root, the venv's sitecustomize.py/DLL path and "
                "that 0.37 wheels match Python 3.13. See docs/OPENEMS_037.md (Help → Documentation download).",
            )
            return

        if not info.get("ok"):
            QMessageBox.warning(
                self,
                "Simulation environment",
                f"Python: {info.get('python', '?')}\n"
                f"Path: {python}\n\n"
                f"openEMS/CSXCAD import failed:\n{info.get('error', '?')}\n\n"
                "Check the openEMS root/DLL path and the venv. See "
                "docs/OPENEMS_037.md (Help → Documentation download).",
            )
            return

        msg = (
            f"Python: {info.get('python', '?')}\n"
            f"openEMS: {info.get('openems') or '?'}\n"
            f"CSXCAD: {info.get('csxcad') or '?'}\n\n"
            f"openEMS file: {info.get('openems_file') or '?'}\n"
            f"CSXCAD file: {info.get('csxcad_file') or '?'}"
        )
        ver = str(info.get("openems") or "")
        root_name = root.name.lower()
        mismatch = False
        if "0.37" in root_name and not ver.startswith("0.37"):
            mismatch = True
        elif "0.37" not in root_name and ver.startswith("0.37"):
            mismatch = True
        if mismatch:
            msg += (
                "\n\nWARNING: openEMS root and the imported openEMS version do "
                "not look like the same environment. Both paths in Settings → "
                "Paths must belong to the same installation."
            )
        from app.simulation.engine import engine_state

        state = engine_state(openems_root, python_path, near_root=openems_root)
        if ver.startswith("0.37"):
            msg += "\n\nActive engine: openEMS 0.37 (recommended)."
        elif state.install_037 is not None:
            msg += (
                "\n\nRecommended upgrade: openEMS 0.37 is available at "
                f"{state.install_037.root} (1.7–2.1× faster in the "
                "patch/Wilkinson/Hairpin benchmarks). Switch Simulation Python "
                "and openEMS root together; 0.0.36 remains the fallback."
            )
        else:
            msg += (
                "\n\nopenEMS 0.37 was not detected; openEMS 0.0.36 remains "
                "supported."
            )
        QMessageBox.information(self, "Simulation environment", msg)

    def _on_settings(self) -> None:
        # Settings dialog: paths + port defaults
        from PySide6.QtWidgets import (
            QCheckBox,
            QComboBox,
            QDialog,
            QDialogButtonBox,
            QDoubleSpinBox,
            QFormLayout as QFL,
            QGroupBox,
            QScrollArea,
            QVBoxLayout,
            QWidget,
        )

        dlg = QDialog(self)
        dlg.setWindowTitle("General Settings")
        dlg.resize(540, 720)
        geo = self._dialog_geometry("settings_main")
        if geo is not None:
            dlg.restoreGeometry(geo)
        root = QVBoxLayout(dlg)
        # The dialog grew over time; keep the buttons reachable on small
        # screens by scrolling the options instead of the whole window.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        form = QFL()
        e_fc = QLineEdit(self.settings.freecad_cmd)
        e_fgui = QLineEdit(getattr(self.settings, "freecad_gui", ""))
        e_py = QLineEdit(self.settings.simulation_python)
        e_oe = QLineEdit(self.settings.openems_root)
        e_wd = QLineEdit(self.settings.work_dir)
        form.addRow("FreeCADCmd", e_fc)
        form.addRow("FreeCAD GUI", e_fgui)
        form.addRow("Simulation Python", e_py)
        form.addRow("openEMS root", e_oe)
        form.addRow("Work dir", e_wd)
        from app.paths import default_scratch_dir

        e_sd = QLineEdit(getattr(self.settings, "scratch_dir", ""))
        e_sd.setPlaceholderText(str(default_scratch_dir()))
        e_sd.setToolTip(
            "Folder for throwaway output: mesh preview PNG, AppCSXCAD view XML, "
            "default location for saved logs.\nEmpty = the default shown, outside the work dir."
        )
        form.addRow("Scratch dir", e_sd)
        btn_check_env = QPushButton("Check simulation environment…")
        btn_check_env.setToolTip(
            "Import openEMS and CSXCAD with the selected Simulation Python and "
            "report Python/openEMS/CSXCAD versions and module paths.\n"
            "Use this after switching between openEMS 0.0.36 and 0.37; see "
            "docs/OPENEMS_037.md (Help → Documentation download)."
        )
        btn_check_env.clicked.connect(
            lambda: self._check_simulation_environment(
                e_py.text(), e_oe.text()
            )
        )
        form.addRow("", btn_check_env)
        btn_engine = QPushButton("Simulation engine…")
        btn_engine.setToolTip(
            "Show the active openEMS/CSXCAD engine, detect a faster 0.37 "
            "installation and switch both paths together."
        )

        def _open_engine_dialog() -> None:
            self._on_engine_settings()
            # The engine dialog saves immediately; reflect that in the path
            # fields so a later Save cannot overwrite the new 0.37 paths.
            e_py.setText(self.settings.simulation_python)
            e_oe.setText(self.settings.openems_root)

        btn_engine.clicked.connect(_open_engine_dialog)
        form.addRow("", btn_engine)
        body.addLayout(form)

        # --- Port defaults (FreeCAD import + Add Port seed) ---
        grp = QGroupBox("Port defaults")
        pform = QFL(grp)
        cmb_ptype = QComboBox()
        cmb_ptype.addItems(
            ["lumped", "msl", "rect_waveguide", "circ_waveguide", "waveguide"]
        )
        cmb_ptype.setCurrentText(
            str(getattr(self.settings, "default_port_type", "lumped") or "lumped")
        )
        cmb_ptype.setToolTip(
            "Type used when FreeCAD/export does not specify openems_port_type."
        )
        spn_pr = QDoubleSpinBox()
        spn_pr.setRange(0.1, 1e4)
        spn_pr.setDecimals(2)
        spn_pr.setValue(float(getattr(self.settings, "default_port_resistance", 50.0)))
        spn_pr.setSuffix(" Ω")
        spn_pr.setToolTip("Resistance for imported/new ports without explicit R.")
        chk_excite = QCheckBox("Excite new/imported ports by default")
        chk_excite.setChecked(bool(getattr(self.settings, "default_port_excite", True)))
        cmb_mesh = QComboBox()
        cmb_mesh.addItems(["xyz", "xy", "xz", "yz", "x", "y", "z", ""])
        cmb_mesh.setCurrentText(
            str(getattr(self.settings, "default_port_mesh_dirs", "xyz") or "xyz")
        )
        cmb_mesh.setToolTip("Mesh dirs when the CAD mark has none (empty = auto).")
        cmb_dir = QComboBox()
        cmb_dir.addItems(["", "x", "y", "z"])  # "" = auto from start/stop
        cmb_dir.setCurrentText(
            str(getattr(self.settings, "default_port_direction", "") or "")
        )
        cmb_dir.setToolTip(
            "Direction: empty = infer from start/stop vector (recommended)."
        )
        pform.addRow("Default type", cmb_ptype)
        pform.addRow("Default resistance", spn_pr)
        pform.addRow("", chk_excite)
        pform.addRow("Default mesh dirs", cmb_mesh)
        pform.addRow("Default direction", cmb_dir)
        body.addWidget(grp)

        hint = QLabel(
            "Port defaults fill values FreeCAD omitted (PORT_* points have no R/type).\n"
            "Explicit openems_port_* properties always win. "
            "Edit single ports later in Ports / Dumps (double-click)."
        )
        hint.setWordWrap(True)
        body.addWidget(hint)

        # --- Antenna pattern viewer: 3D quality vs. rotation speed ---
        grp_ant = QGroupBox("Antenna 3D viewer")
        aform = QFL(grp_ant)
        cmb_3dq = QComboBox()
        cmb_3dq.addItem("Fast (fewer polygons)", "fast")
        cmb_3dq.addItem("Balanced (default)", "balanced")
        cmb_3dq.addItem("High (fine grid, slower rotation)", "high")
        cur_q = str(
            getattr(self.settings, "antenna_3d_quality", "balanced") or "balanced"
        )
        idx_q = cmb_3dq.findData(cur_q)
        cmb_3dq.setCurrentIndex(idx_q if idx_q >= 0 else 1)
        cmb_3dq.setToolTip(
            "Resolution / anti-aliasing of the 3D antenna pattern.\n"
            "Fast rotates smoothest; High looks finest but needs more CPU."
        )
        aform.addRow("Quality / speed", cmb_3dq)
        body.addWidget(grp_ant)

        # --- Geometry variables: optional name completion ---
        grp_vars = QGroupBox("Geometry variables")
        vform = QFL(grp_vars)
        chk_var_complete = QCheckBox(
            "Offer variable-name completion while typing geometry values"
        )
        chk_var_complete.setChecked(
            bool(getattr(self.settings, "variable_autocomplete", True))
        )
        chk_var_complete.setToolTip(
            "Show matching variable names in Start/Stop, Radius, Points and the\n"
            "other geometry fields. Turn off if the popup disturbs typing."
        )
        vform.addRow(chk_var_complete)
        body.addWidget(grp_vars)

        # --- MCP / AI control (security-relevant, off by default) ---
        grp_mcp = QGroupBox("MCP (AI control)")
        mform = QFL(grp_mcp)
        chk_mcp = QCheckBox("Enable MCP server and GUI control")
        chk_mcp.setChecked(bool(getattr(self.settings, "mcp_enabled", False)))
        chk_mcp.setToolTip(
            "Off by default. When enabled, a local MCP client can read/write "
            "projects inside its allowed folders and start solver runs with "
            "confirm=true. The setting also gates `python -m app.mcp`."
        )
        chk_mcp_bridge = QCheckBox(
            "Allow MCP clients to control this running window (live bridge)"
        )
        chk_mcp_bridge.setChecked(
            bool(getattr(self.settings, "mcp_live_bridge", True))
        )
        chk_mcp_bridge.setEnabled(chk_mcp.isChecked())
        chk_mcp_bridge.setToolTip(
            "The bridge listens on 127.0.0.1 only and uses a random per-session "
            "token. A red 'MCP ACTIVE' badge appears in the status bar while it "
            "is listening. No effect when MCP is disabled."
        )
        chk_mcp.toggled.connect(chk_mcp_bridge.setEnabled)
        if self._mcp_bridge_active():
            mcp_state = f"ACTIVE on 127.0.0.1:{self._mcp_bridge_port()}"
            mcp_color = "#b71c1c"
        elif not bool(getattr(self.settings, "mcp_enabled", False)):
            mcp_state = "off"
            mcp_color = "#455a64"
        elif not bool(getattr(self.settings, "mcp_live_bridge", True)):
            mcp_state = "MCP enabled, live bridge disabled"
            mcp_color = "#8a5a00"
        else:
            mcp_state = "MCP enabled, live bridge not running (Save starts it)"
            mcp_color = "#8a5a00"
        lbl_mcp_state = QLabel(mcp_state)
        lbl_mcp_state.setStyleSheet(f"color: {mcp_color}; font-weight: bold;")
        mcp_note = QLabel(
            "Off by default. Enabling MCP allows a local AI client to modify "
            "projects and, with the live bridge, to operate this window. "
            "Solver runs still require confirm=true. A red status-bar badge "
            "and the window title show when the bridge is active. Changes "
            "apply when you press Save."
        )
        mcp_note.setWordWrap(True)
        mcp_note.setStyleSheet("color: #5d4037;")
        mform.addRow(chk_mcp)
        mform.addRow(chk_mcp_bridge)
        mform.addRow("Live bridge", lbl_mcp_state)
        mform.addRow(mcp_note)
        body.addWidget(grp_mcp)

        ai_note = QLabel(
            "AI assistant: OpenCode CLI vs offline mode, model and context "
            "limits are configured under AI → AI settings…."
        )
        ai_note.setWordWrap(True)
        ai_note.setStyleSheet("color: #5d4037;")
        body.addWidget(ai_note)

        bb = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        root.addWidget(bb)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        accepted = dlg.exec()
        self._remember_dialog_geometry("settings_main", dlg)
        if not accepted:
            return

        self.settings.freecad_cmd = e_fc.text()
        self.settings.freecad_gui = e_fgui.text()
        self.settings.simulation_python = e_py.text()
        self.settings.openems_root = e_oe.text()
        self.settings.work_dir = e_wd.text()
        self.settings.scratch_dir = e_sd.text().strip()
        try:
            self.mesh_viewer.scratch_dir = self.settings.scratch_path()
        except Exception as e:  # noqa: BLE001
            self._log(f"Scratch dir: {e}")
        self.settings.default_port_type = cmb_ptype.currentText() or "lumped"
        self.settings.default_port_resistance = float(spn_pr.value())
        self.settings.default_port_excite = bool(chk_excite.isChecked())
        self.settings.default_port_mesh_dirs = cmb_mesh.currentText()
        self.settings.default_port_direction = cmb_dir.currentText()
        self.settings.antenna_3d_quality = str(cmb_3dq.currentData() or "balanced")
        self.settings.variable_autocomplete = bool(chk_var_complete.isChecked())
        self.settings.mcp_enabled = bool(chk_mcp.isChecked())
        self.settings.mcp_live_bridge = bool(chk_mcp_bridge.isChecked())
        try:
            from app.ui.variable_field import set_variable_autocomplete_enabled

            set_variable_autocomplete_enabled(self.settings.variable_autocomplete)
        except Exception:  # noqa: BLE001 - optional UI sugar
            pass
        self.settings.save()
        try:
            self.sparam_viewer.scan_root = self.settings.work_path()
            self.antenna_viewer.set_work_dir(self.settings.work_path())
            self.antenna_viewer.set_quality(self.settings.antenna_3d_quality)
        except Exception:  # noqa: BLE001 — viewers may not exist in early tests
            pass
        self.runner = SimulationRunner(self.settings, app_root=APP_ROOT)
        pd = self.settings.port_defaults()
        self._log(
            f"Settings saved (port defaults: type={pd['type']} "
            f"R={pd['resistance']} excite={pd['excite_port']} "
            f"mesh={pd['mesh_dirs']} dir={pd['direction'] or 'auto'}; "
            f"antenna 3D: {self.settings.antenna_3d_quality}; "
            f"variable autocomplete: {'on' if self.settings.variable_autocomplete else 'off'})"
        )
        self._apply_mcp_settings()

    # ------------------------------------------------------------ MCP control
    def _mcp_bridge_active(self) -> bool:
        """True while an MCP client can control this window."""
        server = getattr(self, "_mcp_bridge", None)
        try:
            return bool(server is not None and server.is_listening())
        except Exception:  # noqa: BLE001 - status must never crash the GUI
            return False

    def _mcp_bridge_port(self) -> int:
        server = getattr(self, "_mcp_bridge", None)
        try:
            return int(server.port()) if server is not None else 0
        except Exception:  # noqa: BLE001
            return 0

    def _update_mcp_indicator(self) -> None:
        """Show the security-relevant MCP state in the status bar and title."""
        active = self._mcp_bridge_active()
        enabled = bool(getattr(self.settings, "mcp_enabled", False))
        port = self._mcp_bridge_port()
        label = getattr(self, "lbl_mcp", None)
        if label is not None:
            label.setVisible(active or enabled)
            if active:
                label.setText(f"MCP ACTIVE  127.0.0.1:{port}")
                label.setStyleSheet(
                    "QLabel { background: #b71c1c; color: white; font-weight: "
                    "bold; padding: 2px 8px; border-radius: 3px; }"
                )
                label.setToolTip(
                    "MCP control is active: a local MCP client can read/write "
                    "projects and start simulations (confirm=true required).\n"
                    "Disable it in Settings -> MCP (AI control)."
                )
            elif enabled:
                label.setText("MCP ENABLED (no GUI bridge)")
                label.setStyleSheet(
                    "QLabel { background: #e65100; color: white; font-weight: "
                    "bold; padding: 2px 8px; border-radius: 3px; }"
                )
                label.setToolTip(
                    "MCP is enabled. The headless server may run, but no MCP "
                    "client can control this window (live bridge off).\n"
                    "Change it in Settings -> MCP (AI control)."
                )
            else:
                label.setText("")
                label.setToolTip("")
        action = getattr(self, "act_mcp_status", None)
        if action is not None:
            if active:
                action.setText(f"MCP: ACTIVE (127.0.0.1:{port})")
                action.setToolTip(
                    "MCP control is active. Open Settings -> MCP (AI control) "
                    "to disable it."
                )
            elif enabled:
                action.setText("MCP: enabled (no live bridge)")
                action.setToolTip(
                    "MCP is enabled without GUI control. Open Settings -> MCP "
                    "(AI control) to change it."
                )
            else:
                action.setText("MCP: off")
                action.setToolTip(
                    "MCP is off by default. Open Settings -> MCP (AI control) "
                    "to enable or disable the server and the live bridge."
                )
        self._update_window_title()

    def _start_mcp_bridge(self) -> bool:
        """Start the loopback bridge only when Settings -> MCP allows it."""
        if not bool(getattr(self.settings, "mcp_enabled", False)):
            self._stop_mcp_bridge()
            return False
        if not bool(getattr(self.settings, "mcp_live_bridge", True)):
            self._stop_mcp_bridge()
            return False
        try:
            headless = QApplication.platformName().lower() in (
                "offscreen",
                "minimal",
            )
        except Exception:  # noqa: BLE001
            headless = False
        if headless:
            # Tests and headless launches must not publish a live endpoint.
            return False
        from app.ui.gui_bridge import GuiBridgeServer

        if self._mcp_bridge is None:
            self._mcp_bridge = GuiBridgeServer(self, parent=self)
        server = self._mcp_bridge
        if not server.is_listening() and not server.start():
            self._log(f"MCP live bridge unavailable: {server.error}")
            self._update_mcp_indicator()
            return False
        self._log(
            "MCP live bridge ACTIVE on 127.0.0.1:%d - disable it in "
            "Settings -> MCP (AI control)." % server.port()
        )
        self._update_mcp_indicator()
        return True

    def _stop_mcp_bridge(self) -> None:
        """Stop the loopback listener and remove its discovery file."""
        server = getattr(self, "_mcp_bridge", None)
        if server is not None:
            try:
                server.stop()
            except Exception as exc:  # noqa: BLE001 - shutdown must not raise
                print("MCP bridge stop failed:", exc)
        self._update_mcp_indicator()

    def _apply_mcp_settings(self) -> None:
        """Apply Settings -> MCP immediately (no restart required)."""
        wanted = bool(getattr(self.settings, "mcp_enabled", False))
        bridge_wanted = wanted and bool(
            getattr(self.settings, "mcp_live_bridge", True)
        )
        if bridge_wanted:
            if not self._start_mcp_bridge() and not self._mcp_bridge_active():
                server = getattr(self, "_mcp_bridge", None)
                error = str(getattr(server, "error", "") or "")
                if error:
                    QMessageBox.warning(
                        self,
                        "MCP live bridge",
                        "MCP is enabled, but the live bridge could not start:\n\n"
                        f"{error}\n\nThe headless MCP server is gated by the "
                        "same setting. Disable MCP if you do not need it.",
                    )
        else:
            self._stop_mcp_bridge()
        self._log(
            "MCP: %s (live bridge %s)"
            % (
                "enabled" if wanted else "disabled",
                "ACTIVE" if self._mcp_bridge_active() else "off",
            )
        )


from app.paths import app_root as _app_root

APP_ROOT = _app_root()
