"""ODB++ layout import dialog (loadable add-on UI)."""

from __future__ import annotations

import copy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.models.project import OdbppSpec, Project
from app.odbpp.importer import OdbppInspection
from app.ui.input_alignment import double_spin_box


def _spin(
    lo: float,
    hi: float,
    decimals: int,
    step: float,
    suffix: str = " mm",
) -> QDoubleSpinBox:
    box = double_spin_box()
    box.setRange(lo, hi)
    box.setDecimals(decimals)
    box.setSingleStep(step)
    box.setSuffix(suffix)
    box.setKeyboardTracking(False)
    return box


class OdbppImportDialog(QDialog):
    """Modal editor for :class:`OdbppSpec` before importing a product model."""

    def __init__(
        self,
        parent: QWidget | None = None,
        project: Project | None = None,
        inspection: OdbppInspection | None = None,
        spec: OdbppSpec | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("ODB++ Import")
        self.resize(760, 760)
        self._inspection = inspection or OdbppInspection()
        base = spec
        if base is None and project is not None:
            base = getattr(project, "odbpp", None)
        self._spec = copy.deepcopy(base or OdbppSpec())

        outer = QVBoxLayout(self)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        intro = QLabel(
            "Nativer ODB++-Import (Add-on): Matrix, Step-Profil, Kupfer-Features, "
            "Drill-Tools und Netlisten werden aus dem Produktmodell gelesen. "
            "Die Optionen hier steuern die Umsetzung in openEMS-Primitive und "
            "Fallbacks, wenn das Produktmodell keine Stapeldicke angibt."
        )
        intro.setWordWrap(True)
        body.addWidget(intro)

        g_board = QGroupBox("Erkanntes Produktmodell")
        fb = QVBoxLayout(g_board)
        self.lbl_summary = QLabel("")
        self.lbl_summary.setWordWrap(True)
        fb.addWidget(self.lbl_summary)
        self.tbl_stack = QTableWidget(0, 5)
        self.tbl_stack.setHorizontalHeaderLabels(
            ["Layer", "Typ", "Polarität", "Dicke", "Features"]
        )
        self.tbl_stack.verticalHeader().setVisible(False)
        self.tbl_stack.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.tbl_stack.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        self.tbl_stack.setMinimumHeight(170)
        fb.addWidget(self.tbl_stack)
        body.addWidget(g_board)

        g_region = QGroupBox("Ausschnitt / Kupferlagen")
        fr = QVBoxLayout(g_region)
        self.lbl_cutout_info = QLabel("")
        self.lbl_cutout_info.setWordWrap(True)
        fr.addWidget(self.lbl_cutout_info)
        self.chk_cutout = QCheckBox(
            "Nur rechteckigen Ausschnitt importieren "
            "(ODB++-Originalkoordinaten mm, Y-up)"
        )
        self.chk_cutout.setToolTip(
            "Die Koordinaten beziehen sich auf das unveränderte ODB++-"
            "Produktmodell (nicht auf das zentrierte Board). Features "
            "außerhalb des Fensters werden verworfen; der Ausschnitt wird "
            "anschließend am Ursprung zentriert."
        )
        fr.addWidget(self.chk_cutout)
        cut_form = QFormLayout()
        self.spin_xmin = _spin(-10000.0, 10000.0, 4, 1.0)
        self.spin_ymin = _spin(-10000.0, 10000.0, 4, 1.0)
        self.spin_xmax = _spin(-10000.0, 10000.0, 4, 1.0)
        self.spin_ymax = _spin(-10000.0, 10000.0, 4, 1.0)
        cut_form.addRow("X min", self.spin_xmin)
        cut_form.addRow("Y min", self.spin_ymin)
        cut_form.addRow("X max", self.spin_xmax)
        cut_form.addRow("Y max", self.spin_ymax)
        fr.addLayout(cut_form)
        fr.addWidget(
            QLabel(
                "Kupferlagen (alle ausgewählten werden an ihrer ursprünglichen "
                "z-Position innerhalb der Board-Dicke platziert):"
            )
        )
        self.list_layers = QListWidget()
        self.list_layers.setMinimumHeight(72)
        self.list_layers.setToolTip(
            "Abwählen, um nur einzelne Kupferlagen (z. B. Top + GND) zu "
            "importieren; das Substrat bleibt über die ganze Board-Dicke."
        )
        fr.addWidget(self.list_layers)
        body.addWidget(g_region)

        g_stack = QGroupBox("Stackup / Umsetzung")
        fs = QFormLayout(g_stack)
        self.spin_board = _spin(0.05, 20.0, 3, 0.1)
        self.spin_copper = _spin(0.001, 2.0, 3, 0.005)
        self.cmb_copper_mode = QComboBox()
        self.cmb_copper_mode.addItem("Folie (AddPolygon, empfohlen)", "sheet")
        self.cmb_copper_mode.addItem("Prisma (AddLinPoly)", "prism")
        self.cmb_copper_mode.addItem(
            "Mesh (ein STL/Polyhedron pro Kupferlayer)", "mesh"
        )
        self.cmb_copper_mode.setToolTip(
            "Mesh ist für große Zonen mit vielen Aussparungen deutlich "
            "schneller als tausende AddPolygon-Primitive; erzeugt eine "
            "STL-Datei pro Kupferlayer."
        )
        self.chk_substrate = QCheckBox("Substrat/Dielektrikum erzeugen")
        self.edit_substrate = QLineEdit()
        self.spin_eps = _spin(1.0, 30.0, 2, 0.1, "")
        self.spin_tand = _spin(0.0, 1.0, 4, 0.001, "")
        self.chk_flip = QCheckBox(
            "Y spiegeln (ODB++ nutzt Standard-Y-up; nur für gespiegelte Datensätze)"
        )
        fs.addRow("Board-Dicke (Fallback)", self.spin_board)
        fs.addRow("Kupferdicke", self.spin_copper)
        fs.addRow("Kupfer-Modus", self.cmb_copper_mode)
        fs.addRow("", self.chk_substrate)
        fs.addRow("Substratname", self.edit_substrate)
        fs.addRow("εr", self.spin_eps)
        fs.addRow("tanδ", self.spin_tand)
        fs.addRow("", self.chk_flip)
        body.addWidget(g_stack)

        g_content = QGroupBox("Bohrungen / Ports")
        fc = QFormLayout(g_content)
        self.chk_vias = QCheckBox("Vias (Tool-Typ VIA)")
        self.chk_plated = QCheckBox("Plated-Bohrungen (Tool-Typ PLATED)")
        self.chk_npth = QCheckBox("NPTH als Vacuum-Zylinder")
        self.chk_suggest_ports = QCheckBox("Nach dem Import Ports vorschlagen")
        fc.addRow("", self.chk_vias)
        fc.addRow("", self.chk_plated)
        fc.addRow("", self.chk_npth)
        fc.addRow("", self.chk_suggest_ports)
        body.addWidget(g_content)

        g_prec = QGroupBox("Vias / Genauigkeit")
        fp = QFormLayout(g_prec)
        self.spin_plating = _spin(0.0, 0.2, 3, 0.005)
        self.spin_arc = _spin(0.001, 0.5, 3, 0.005)
        self.spin_simplify = _spin(0.0, 0.5, 3, 0.005)
        self.spin_min_area = _spin(0.0, 10.0, 4, 0.005, " mm²")
        self.chk_clip = QCheckBox("Auf Board-Umriss zuschneiden")
        fp.addRow("Plating (radial)", self.spin_plating)
        fp.addRow("Arc-Toleranz", self.spin_arc)
        fp.addRow("Vereinfachung", self.spin_simplify)
        fp.addRow("Min. Fläche", self.spin_min_area)
        fp.addRow("", self.chk_clip)
        body.addWidget(g_prec)

        note = QLabel(
            "Hinweis: SMD-Masken, Silk und Dokumentationslayer werden nicht als "
            "EM-Geometrie importiert. Negative Lagen (POWER_GROUND) werden aus "
            "Umriss minus Feature-Bild gebildet."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color:#666;")
        body.addWidget(note)
        body.addStretch(1)

        bb = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        btn_defaults = QPushButton("Standardwerte")
        btn_defaults.clicked.connect(self._restore_defaults)
        bb.addButton(btn_defaults, QDialogButtonBox.ButtonRole.ResetRole)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        outer.addWidget(bb)

        self._load_spec()
        self._populate()
        self.chk_cutout.toggled.connect(self._update_enabled)
        self._update_enabled()

    def _load_spec(self) -> None:
        spec = self._spec
        bounds = getattr(spec, "cutout_bounds_mm", None)
        has_bounds = isinstance(bounds, (list, tuple)) and len(bounds) == 4
        self.chk_cutout.setChecked(bool(has_bounds))
        if has_bounds:
            try:
                self.spin_xmin.setValue(float(bounds[0]))
                self.spin_ymin.setValue(float(bounds[1]))
                self.spin_xmax.setValue(float(bounds[2]))
                self.spin_ymax.setValue(float(bounds[3]))
            except (TypeError, ValueError):
                pass
        self.spin_board.setValue(float(spec.board_thickness_mm))
        self.spin_copper.setValue(float(spec.copper_thickness_mm))
        mode = str(spec.copper_mode or "").lower()
        if mode not in ("sheet", "prism", "mesh"):
            mode = "sheet" if spec.copper_as_sheet else "prism"
        self.cmb_copper_mode.setCurrentIndex(
            max(0, self.cmb_copper_mode.findData(mode))
        )
        self.chk_substrate.setChecked(bool(spec.create_substrate))
        self.edit_substrate.setText(
            str(spec.substrate_material or "odbpp_substrate")
        )
        self.spin_eps.setValue(float(spec.substrate_epsilon))
        self.spin_tand.setValue(float(spec.substrate_tand))
        self.chk_vias.setChecked(bool(spec.include_vias))
        self.chk_plated.setChecked(bool(spec.include_plated_holes))
        self.chk_npth.setChecked(bool(spec.include_npth))
        self.chk_suggest_ports.setChecked(bool(spec.suggest_ports))
        self.chk_flip.setChecked(bool(spec.flip_y))
        self.spin_plating.setValue(float(spec.via_plating_radius_mm))
        self.spin_arc.setValue(float(spec.arc_error_mm))
        self.spin_simplify.setValue(float(spec.simplify_mm))
        self.spin_min_area.setValue(float(spec.min_area_mm2))
        self.chk_clip.setChecked(bool(spec.clip_to_outline))

    def _populate(self) -> None:
        ins = self._inspection
        text = (
            f"{ins.product_name or ins.board_name or 'ODB++'}: "
            f"{len(ins.copper_layers)} Kupferlayer, {ins.via_count} Vias, "
            f"{ins.pad_count} Pads, {ins.track_count} Tracks, "
            f"{ins.surface_count} Surfaces"
        )
        if ins.step_name:
            text += f", Step '{ins.step_name}'"
        if ins.board_thickness_mm:
            text += f", Board-Dicke {ins.board_thickness_mm:.3f} mm"
        if ins.units:
            text += f" (Datei-Einheit {ins.units})"
        self.lbl_summary.setText(text)

        stackup = list(getattr(ins, "stackup", None) or [])
        self.tbl_stack.setRowCount(len(stackup))
        for row, layer in enumerate(stackup):
            self.tbl_stack.setItem(row, 0, QTableWidgetItem(layer.name))
            typ = layer.layer_type or layer.kind
            self.tbl_stack.setItem(row, 1, QTableWidgetItem(typ))
            self.tbl_stack.setItem(row, 2, QTableWidgetItem(layer.polarity))
            self.tbl_stack.setItem(
                row,
                3,
                QTableWidgetItem(
                    f"{layer.thickness_mm:g} mm" if layer.thickness_mm else "–"
                ),
            )
            self.tbl_stack.setItem(
                row,
                4,
                QTableWidgetItem(
                    str(layer.feature_count) if layer.feature_count else "–"
                ),
            )
        if not stackup:
            self.tbl_stack.setRowCount(1)
            self.tbl_stack.setSpan(0, 0, 1, 5)
            self.tbl_stack.setItem(
                0, 0, QTableWidgetItem("Keine Matrix-Layer erkannt")
            )

        # Cutout bounds: use the stored spec values or the full board outline
        # (original ODB++ coordinates) as convenient initial values.
        bounds = getattr(self._spec, "cutout_bounds_mm", None)
        if not (isinstance(bounds, (list, tuple)) and len(bounds) == 4):
            outline = getattr(ins, "outline_bounds_mm", None)
            if outline and len(outline) == 4:
                self.spin_xmin.setValue(float(outline[0]))
                self.spin_ymin.setValue(float(outline[1]))
                self.spin_xmax.setValue(float(outline[2]))
                self.spin_ymax.setValue(float(outline[3]))
        if getattr(ins, "outline_bounds_mm", None):
            b = ins.outline_bounds_mm
            self.lbl_cutout_info.setText(
                "Board-Umriss im ODB++-Original: "
                f"X {b[0]:.3f} … {b[2]:.3f} mm, "
                f"Y {b[1]:.3f} … {b[3]:.3f} mm. "
                "Ein Ausschnitt wird nach dem Import am Ursprung zentriert."
            )
        else:
            self.lbl_cutout_info.setText(
                "Kein Board-Umriss erkannt – Ausschnitts-/Layer-Grenzen "
                "werden direkt in ODB++-Originalkoordinaten angegeben."
            )

        layers = list(getattr(ins, "copper_layers", None) or [])
        selected = list(getattr(self._spec, "selected_copper_layers", None) or [])
        self.list_layers.clear()
        for name in layers:
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setData(Qt.ItemDataRole.UserRole, name)
            checked = (not selected) or name in selected
            item.setCheckState(
                Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            )
            self.list_layers.addItem(item)
        if not layers:
            placeholder = QListWidgetItem("Keine Kupferlagen erkannt")
            placeholder.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list_layers.addItem(placeholder)

    def _update_enabled(self, *_args) -> None:
        enabled = bool(self.chk_cutout.isChecked())
        for box in (
            self.spin_xmin, self.spin_ymin, self.spin_xmax, self.spin_ymax
        ):
            box.setEnabled(enabled)

    def _restore_defaults(self) -> None:
        self._spec = OdbppSpec()
        self._load_spec()
        self._populate()
        self._update_enabled()

    def _accept(self) -> None:
        spec = self._spec
        if self.chk_cutout.isChecked():
            bounds = [
                float(self.spin_xmin.value()),
                float(self.spin_ymin.value()),
                float(self.spin_xmax.value()),
                float(self.spin_ymax.value()),
            ]
            if not (bounds[0] < bounds[2] and bounds[1] < bounds[3]):
                QMessageBox.warning(
                    self,
                    "ODB++-Import",
                    "Ungültiger Ausschnitt: X min < X max und "
                    "Y min < Y max erforderlich.",
                )
                return
            spec.cutout_bounds_mm = bounds
        else:
            spec.cutout_bounds_mm = None
        layer_items = [
            self.list_layers.item(i)
            for i in range(self.list_layers.count())
            if self.list_layers.item(i).data(Qt.ItemDataRole.UserRole) is not None
        ]
        if layer_items:
            selected = [
                str(item.data(Qt.ItemDataRole.UserRole))
                for item in layer_items
                if item.checkState() == Qt.CheckState.Checked
            ]
            if not selected:
                QMessageBox.warning(
                    self,
                    "ODB++-Import",
                    "Bitte mindestens eine Kupferlage auswählen.",
                )
                return
            all_names = [
                str(item.data(Qt.ItemDataRole.UserRole)) for item in layer_items
            ]
            spec.selected_copper_layers = (
                [] if selected == all_names else selected
            )
        else:
            spec.selected_copper_layers = []
        spec.board_thickness_mm = float(self.spin_board.value())
        spec.copper_thickness_mm = float(self.spin_copper.value())
        mode = str(self.cmb_copper_mode.currentData() or "sheet")
        spec.copper_mode = mode
        spec.copper_as_sheet = mode == "sheet"
        spec.create_substrate = bool(self.chk_substrate.isChecked())
        spec.substrate_material = (
            self.edit_substrate.text().strip() or "odbpp_substrate"
        )
        spec.substrate_epsilon = float(self.spin_eps.value())
        spec.substrate_tand = float(self.spin_tand.value())
        spec.include_vias = bool(self.chk_vias.isChecked())
        spec.include_plated_holes = bool(self.chk_plated.isChecked())
        spec.include_npth = bool(self.chk_npth.isChecked())
        spec.suggest_ports = bool(self.chk_suggest_ports.isChecked())
        spec.flip_y = bool(self.chk_flip.isChecked())
        spec.via_plating_radius_mm = float(self.spin_plating.value())
        spec.arc_error_mm = float(self.spin_arc.value())
        spec.simplify_mm = float(self.spin_simplify.value())
        spec.min_area_mm2 = float(self.spin_min_area.value())
        spec.clip_to_outline = bool(self.chk_clip.isChecked())
        self.accept()

    def result_spec(self) -> OdbppSpec:
        return self._spec


__all__ = ["OdbppImportDialog"]
