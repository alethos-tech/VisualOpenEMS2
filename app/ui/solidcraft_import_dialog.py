"""Preview and options for a Solidcraft handoff package."""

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
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.freecad_io.solidcraft_faces import (
    build_face_pair_port,
    build_face_port,
    default_port_name,
    recommended_port_types,
)
from app.freecad_io.solidcraft_import import (
    SolidcraftImportOptions,
    SolidcraftInspection,
)
from app.models.project import Project, SolidcraftSpec


def _fmt_vec(values) -> str:
    return ", ".join(f"{float(v):g}" for v in (values or []))


class SolidcraftImportDialog(QDialog):
    """Show what the package contains and let the user choose merge behaviour."""

    def __init__(
        self,
        parent: QWidget | None = None,
        project: Project | None = None,
        inspection: SolidcraftInspection | None = None,
        spec: SolidcraftSpec | None = None,
        *,
        source: str = "",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Solidcraft Import")
        self.resize(900, 760)
        self._inspection = inspection or SolidcraftInspection()
        self._project = project
        self._source = source or self._inspection.source_path
        base = copy.deepcopy(spec or getattr(project, "solidcraft", None) or SolidcraftSpec())
        self._spec = base
        try:
            self._options = (
                base.import_options() if base.options else SolidcraftImportOptions()
            )
        except Exception:  # noqa: BLE001 - an old/hand-edited spec must not crash
            self._options = SolidcraftImportOptions()
        self._face_ports: list[dict] = [
            dict(item) for item in (self._options.extra_ports or [])
        ]

        outer = QVBoxLayout(self)

        intro = QLabel(
            "Importiert ein Solidcraft-Handoff-Paket (Manifest + STL pro Body, "
            "Exchange-Snapshot oder STEP). Die EM-Semantik kommt aus dem "
            "Manifest: Materialrollen, Ports, Frequenz, Ränder und Mesh."
        )
        intro.setWordWrap(True)
        outer.addWidget(intro)

        info = QGroupBox("Erkanntes Paket")
        info_layout = QVBoxLayout(info)
        self.lbl_summary = QLabel("")
        self.lbl_summary.setWordWrap(True)
        self.lbl_summary.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        info_layout.addWidget(self.lbl_summary)
        outer.addWidget(info)

        self._fill_summary()

        options = QGroupBox("Import")
        form = QFormLayout(options)
        self.cmb_mode = QComboBox()
        self.cmb_mode.addItem("Merge (Bodies aktualisieren, Benutzer-Ports behalten)", "merge")
        self.cmb_mode.addItem(
            "Replace geometry (nur Bodies dieses Imports ersetzen)", "replace_geometry"
        )
        self.cmb_mode.addItem("Replace all (alle Bodies/Ports ersetzen)", "replace_all")
        index = self.cmb_mode.findData(self._options.import_mode)
        self.cmb_mode.setCurrentIndex(index if index >= 0 else 0)
        form.addRow("Importmodus", self.cmb_mode)

        self.chk_replace_ports = QCheckBox("Ports dieses Imports ersetzen")
        self.chk_replace_ports.setChecked(bool(self._options.replace_ports))
        form.addRow("", self.chk_replace_ports)

        self.cmb_unmapped = QComboBox()
        self.cmb_unmapped.setEditable(True)
        self.cmb_unmapped.addItems(["error", "ignore"])
        if project is not None:
            for material in project.materials:
                if material.name not in ("error", "ignore"):
                    self.cmb_unmapped.addItem(material.name)
        self.cmb_unmapped.setCurrentText(str(self._options.unmapped_material or "error"))
        form.addRow("Body ohne Material", self.cmb_unmapped)

        self.chk_infer = QCheckBox("Metallnamen automatisch als PEC erkennen")
        self.chk_infer.setChecked(bool(self._options.infer_materials))
        form.addRow("", self.chk_infer)

        self.chk_missing = QCheckBox("Fehlende Bodies nur warnen")
        self.chk_missing.setChecked(bool(self._options.allow_missing_bodies))
        form.addRow("", self.chk_missing)

        self.chk_excitation = QCheckBox("Genau ein Port mit excite=true verlangen")
        self.chk_excitation.setChecked(bool(self._options.require_excitation))
        form.addRow("", self.chk_excitation)

        self.chk_primitives = QCheckBox(
            "Exakte Box/Zylinder/Kugel-Primitive statt Mesh verwenden"
        )
        self.chk_primitives.setChecked(bool(self._options.use_primitives))
        form.addRow("", self.chk_primitives)

        self.chk_copy = QCheckBox("Geometrie ins Projekt kopieren (MCP)")
        self.chk_copy.setChecked(bool(self._options.copy_geometry_into_project))
        form.addRow("", self.chk_copy)

        self.spn_limit = QSpinBox()
        self.spn_limit.setRange(1000, 20_000_000)
        self.spn_limit.setValue(int(self._options.max_triangles_per_body))
        form.addRow("Max. Dreiecke/Body", self.spn_limit)

        self.spn_sheet = QDoubleSpinBox()
        self.spn_sheet.setRange(0.001, 10.0)
        self.spn_sheet.setDecimals(3)
        self.spn_sheet.setSuffix(" mm")
        self.spn_sheet.setValue(float(self._options.sheet_thickness_mm))
        form.addRow("Sheet-Schwelle", self.spn_sheet)

        outer.addWidget(options)

        self._material_combos: dict[str, QComboBox] = {}
        source_materials = self._source_materials()
        if source_materials:
            mapping_group = QGroupBox(
                "Solidcraft-Material → VisualopenEMS-Material"
            )
            mapping_form = QFormLayout(mapping_group)
            target_materials = self._target_materials()
            for source in source_materials:
                combo = QComboBox()
                combo.addItem("(Manifest-Mapping verwenden)", "")
                for name in target_materials:
                    combo.addItem(name, name)
                target = self._default_material_target(source)
                index = combo.findData(target) if target else -1
                combo.setCurrentIndex(index if index >= 0 else 0)
                mapping_form.addRow(source, combo)
                self._material_combos[source] = combo
            outer.addWidget(mapping_group)

        self.tabs = QTabWidget()
        self.tbl_bodies = self._table(
            ["Body", "Material", "Darstellung", "Geometrie"]
        )
        self.tbl_materials = self._table(
            ["Material", "Rolle", "εr", "μr", "κ (S/m)", "tanδ", "Quelle"]
        )
        self.tbl_ports = self._table(
            ["Port", "Typ", "Start", "Stop", "Anregung", "R (Ω)"]
        )
        self.tbl_faces: QTableWidget | None = None
        self.tbl_face_ports: QTableWidget | None = None
        ports_tab = QWidget()
        ports_layout = QVBoxLayout(ports_tab)
        if self._inspection.faces:
            face_label = QLabel(
                "Snapshot-Flächen: eine Fläche wählen (Lumped = Linie über die "
                "Fläche, MSL/Hohlleiter aus der Fläche) oder zwei Flächen für "
                "einen Lumped-Port zwischen ihren Mittelpunkten. Start/Stop "
                "bleiben im Port-Dialog editierbar."
            )
            face_label.setWordWrap(True)
            ports_layout.addWidget(face_label)
            self.tbl_faces = self._table(
                [
                    "Body",
                    "Fläche",
                    "Typ",
                    "Fläche mm²",
                    "Mittelpunkt",
                    "Normale / Achse",
                    "Vorschlag",
                ]
            )
            self.tbl_faces.setMaximumHeight(190)
            self.tbl_faces.setSelectionMode(
                QAbstractItemView.SelectionMode.ExtendedSelection
            )
            self.tbl_faces.itemSelectionChanged.connect(self._on_face_selected)
            ports_layout.addWidget(self.tbl_faces)

            controls = QHBoxLayout()
            controls.addWidget(QLabel("Typ"))
            self.cmb_face_type = QComboBox()
            for key, text in (
                ("lumped", "Lumped"),
                ("msl", "MSL"),
                ("rect_waveguide", "Rechteck-Hohlleiter"),
                ("circ_waveguide", "Rund-Hohlleiter"),
            ):
                self.cmb_face_type.addItem(text, key)
            controls.addWidget(self.cmb_face_type)
            controls.addWidget(QLabel("Name"))
            self.edt_face_name = QLineEdit()
            self.edt_face_name.setMinimumWidth(180)
            controls.addWidget(self.edt_face_name)
            controls.addWidget(QLabel("R"))
            self.spn_face_resistance = QDoubleSpinBox()
            self.spn_face_resistance.setRange(0.001, 100000.0)
            self.spn_face_resistance.setDecimals(3)
            self.spn_face_resistance.setValue(50.0)
            self.spn_face_resistance.setSuffix(" Ω")
            controls.addWidget(self.spn_face_resistance)
            self.chk_face_excite = QCheckBox("excite")
            controls.addWidget(self.chk_face_excite)
            self.btn_add_face_port = QPushButton("Port aus Fläche erzeugen")
            self.btn_add_face_port.clicked.connect(self._add_face_port)
            controls.addWidget(self.btn_add_face_port)
            controls.addStretch(1)
            ports_layout.addLayout(controls)
            self.lbl_face_hint = QLabel("")
            self.lbl_face_hint.setWordWrap(True)
            self.lbl_face_hint.setStyleSheet("color:#666;")
            ports_layout.addWidget(self.lbl_face_hint)

            ports_layout.addWidget(QLabel("Erzeugte Flächen-Ports"))
            self.tbl_face_ports = self._table(
                ["Port", "Typ", "Start", "Stop", "Fläche", "excite"]
            )
            self.tbl_face_ports.setMaximumHeight(130)
            ports_layout.addWidget(self.tbl_face_ports)
            self.btn_remove_face_port = QPushButton(
                "Ausgewählten Flächen-Port entfernen"
            )
            self.btn_remove_face_port.clicked.connect(self._remove_face_port)
            ports_layout.addWidget(self.btn_remove_face_port)
        else:
            hint = QLabel(
                "Face-basierte Ports brauchen ein Snapshot-Paket "
                "(geometry.mode = \"snapshot\")."
            )
            hint.setWordWrap(True)
            ports_layout.addWidget(hint)
        ports_layout.addWidget(QLabel("Ports im Manifest"))
        ports_layout.addWidget(self.tbl_ports, 1)

        self.txt_warnings = QPlainTextEdit()
        self.txt_warnings.setReadOnly(True)
        self.txt_warnings.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.tabs.addTab(self.tbl_bodies, "Bodies")
        self.tabs.addTab(self.tbl_materials, "Materialien")
        self.tabs.addTab(ports_tab, "Ports")
        self.tabs.addTab(self.txt_warnings, "Warnungen")
        outer.addWidget(self.tabs, 1)

        self._fill_tables()

        note = QLabel(
            "Ports werden über Start/Stop platziert. Flächen-Ports werden als "
            "extra_ports mit dem Projekt gespeichert und beim Re-Import über "
            "source_face neu erzeugt. Dielektrika ohne εr/tanδ werden nie "
            "geraten."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color:#666;")
        outer.addWidget(note)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Importieren")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(
            bool(self._inspection.ok)
        )
        outer.addWidget(buttons)

    def _source_materials(self) -> list[str]:
        names: dict[str, str] = {}
        for material in self._inspection.materials:
            source = material.get("source")
            values = [source] if isinstance(source, str) else source or []
            for value in values:
                text = str(value or "").strip()
                if text:
                    names.setdefault(text.casefold(), text)
        for body in self._inspection.bodies:
            text = str(body.get("solidcraft_material") or "").strip()
            if text:
                names.setdefault(text.casefold(), text)
        return [names[key] for key in sorted(names)]

    def _target_materials(self) -> list[str]:
        names: dict[str, str] = {}
        if self._project is not None:
            for material in self._project.materials:
                text = str(material.name or "").strip()
                if text:
                    names.setdefault(text.casefold(), text)
        # The importer creates every manifest material, so its names are valid
        # targets even before the first import of this package.
        for material in self._inspection.materials:
            text = str(material.get("name") or "").strip()
            if text:
                names.setdefault(text.casefold(), text)
        return [names[key] for key in sorted(names)]

    def _default_material_target(self, source: str) -> str:
        explicit = {
            str(key).casefold(): str(value)
            for key, value in (self._spec.material_map or {}).items()
        }.get(source.casefold())
        if explicit:
            return explicit
        # The manifest's own source mapping is the next best default.
        for material in self._inspection.materials:
            values = material.get("source")
            values = [values] if isinstance(values, str) else values or []
            if any(str(value).casefold() == source.casefold() for value in values):
                target = str(material.get("name") or "")
                if target:
                    return target
        if self._project is not None:
            for material in self._project.materials:
                if material.name.casefold() == source.casefold():
                    return material.name
        return ""

    def _table(self, headers: list[str]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        table.horizontalHeader().setStretchLastSection(True)
        return table

    def _fill_summary(self) -> None:
        inspection = self._inspection
        mode = str(inspection.geometry.get("mode") or "?")
        lines = [
            f"Quelle: {self._source or inspection.source_path or '?'}",
            f"Format: {inspection.format} · Schema {inspection.schema_version}",
            f"Geometrie: {mode} · {inspection.body_count} Bodies · "
            f"{inspection.port_count} Ports · {len(inspection.faces)} Flächen",
        ]
        design = str(inspection.source.get("design") or "")
        revision = str(inspection.source.get("revision") or "")
        if design:
            lines.append(f"Design: {design}" + (f" · Revision {revision}" if revision else ""))
        if inspection.errors:
            lines.append(f"FEHLER: {len(inspection.errors)}")
        if inspection.warnings:
            lines.append(f"Warnungen: {len(inspection.warnings)}")
        self.lbl_summary.setText("\n".join(lines))

    def _fill_tables(self) -> None:
        inspection = self._inspection
        self.tbl_bodies.setRowCount(len(inspection.bodies))
        for row, body in enumerate(inspection.bodies):
            primitive = body.get("primitive")
            geometry = (
                f"primitive:{primitive.get('kind')}"
                if isinstance(primitive, dict)
                else (
                    body.get("mesh")
                    or body.get("snapshot_body")
                    or body.get("step_product")
                    or ""
                )
            )
            values = [
                str(body.get("name") or ""),
                str(body.get("material") or body.get("solidcraft_material") or ""),
                str(body.get("representation") or "auto"),
                str(geometry),
            ]
            for col, value in enumerate(values):
                self.tbl_bodies.setItem(row, col, QTableWidgetItem(value))

        self.tbl_materials.setRowCount(len(inspection.materials))
        for row, material in enumerate(inspection.materials):
            source = material.get("source")
            if isinstance(source, list):
                source = ", ".join(str(item) for item in source)
            values = [
                str(material.get("name") or ""),
                str(material.get("kind") or ""),
                f"{float(material.get('epsilon', 1.0) or 1.0):g}",
                f"{float(material.get('permeability', 1.0) or 1.0):g}",
                f"{float(material.get('kappa', 0.0) or 0.0):g}",
                f"{float(material.get('tand', 0.0) or 0.0):g}",
                str(source or ""),
            ]
            for col, value in enumerate(values):
                self.tbl_materials.setItem(row, col, QTableWidgetItem(value))

        self.tbl_ports.setRowCount(len(inspection.ports))
        for row, port in enumerate(inspection.ports):
            values = [
                str(port.get("name") or ""),
                str(port.get("type") or ""),
                _fmt_vec(port.get("start")),
                _fmt_vec(port.get("stop")),
                "ja" if port.get("excite") else "nein",
                f"{float(port.get('resistance', 50.0) or 50.0):g}",
            ]
            for col, value in enumerate(values):
                self.tbl_ports.setItem(row, col, QTableWidgetItem(value))

        lines = list(inspection.errors) + list(inspection.warnings)
        self.txt_warnings.setPlainText("\n".join(lines))
        self._fill_faces()
        self._fill_face_ports()

    def _fill_faces(self) -> None:
        if self.tbl_faces is None:
            return
        faces = self._inspection.faces
        self.tbl_faces.setRowCount(len(faces))
        for row, face in enumerate(faces):
            normal = face.get("normal")
            axis = face.get("axis")
            if normal is not None:
                direction = _fmt_vec(normal)
            elif axis is not None:
                direction = f"Achse {_fmt_vec(axis)}"
            else:
                direction = ""
            suggested = recommended_port_types(face)
            values = [
                str(face.get("body") or ""),
                str(face.get("name") or f"Face {face.get('index', row)}"),
                str(face.get("surface_type") or ""),
                f"{float(face.get('area', 0.0) or 0.0):.4g}",
                _fmt_vec(face.get("center")),
                direction,
                ", ".join(suggested) if suggested else "—",
            ]
            for col, value in enumerate(values):
                self.tbl_faces.setItem(row, col, QTableWidgetItem(value))
        if faces:
            self.tbl_faces.selectRow(0)

    def _fill_face_ports(self) -> None:
        if self.tbl_face_ports is None:
            return
        self.tbl_face_ports.setRowCount(len(self._face_ports))
        for row, port in enumerate(self._face_ports):
            values = [
                str(port.get("name") or ""),
                str(port.get("type") or ""),
                _fmt_vec(port.get("start")),
                _fmt_vec(port.get("stop")),
                str(port.get("source_face") or port.get("source_body") or ""),
                "ja" if port.get("excite") else "nein",
            ]
            for col, value in enumerate(values):
                self.tbl_face_ports.setItem(
                    row, col, QTableWidgetItem(value)
                )

    def _selected_face_rows(self) -> list[int]:
        if self.tbl_faces is None:
            return []
        rows = sorted(
            {index.row() for index in self.tbl_faces.selectedIndexes()}
        )
        return [
            row for row in rows if 0 <= row < len(self._inspection.faces)
        ]

    def _on_face_selected(self) -> None:
        if self.tbl_faces is None:
            return
        rows = self._selected_face_rows()
        if not rows:
            self.cmb_face_type.clear()
            self.btn_add_face_port.setEnabled(False)
            self.lbl_face_hint.setText("Keine Fläche ausgewählt.")
            return
        labels = {
            "lumped": "Lumped",
            "msl": "MSL",
            "rect_waveguide": "Rechteck-Hohlleiter",
            "circ_waveguide": "Rund-Hohlleiter",
        }
        if len(rows) == 2:
            suggested = ["lumped"]
            face = self._inspection.faces[rows[0]]
            second = self._inspection.faces[rows[1]]
            parts = [
                f"Zwei Flächen: {face.get('name')} ↔ {second.get('name')}",
                "Lumped-Port zwischen den Mittelpunkten",
            ]
            self.edt_face_name.setText(
                f"{default_port_name(face)}_gap"
            )
        elif len(rows) == 1:
            face = self._inspection.faces[rows[0]]
            suggested = recommended_port_types(face)
            self.edt_face_name.setText(default_port_name(face))
            normal = face.get("normal")
            axis = face.get("axis")
            parts = [
                f"{face.get('body') or 'Body'} · {face.get('name') or 'Face'}",
                f"Fläche {float(face.get('area', 0.0) or 0.0):.4g} mm²",
            ]
            if normal is not None:
                parts.append(f"Normale {_fmt_vec(normal)}")
                parts.append(
                    f"Ausdehnung {float(face.get('extent_u', 0.0) or 0.0):.4g} × "
                    f"{float(face.get('extent_v', 0.0) or 0.0):.4g} mm"
                )
            elif axis is not None:
                parts.append(f"Achse {_fmt_vec(axis)}")
                if face.get("radius") is not None:
                    parts.append(f"Radius {float(face.get('radius')):.4g} mm")
        else:
            suggested = []
            parts = ["Bitte eine oder zwei Flächen auswählen."]

        self.cmb_face_type.clear()
        for key in suggested:
            self.cmb_face_type.addItem(labels.get(key, key), key)
        self.btn_add_face_port.setEnabled(bool(suggested))
        if suggested:
            parts.append("Empfohlen: " + ", ".join(suggested))
        elif len(rows) == 1:
            parts.append("Für diese Fläche ist kein automatischer Port abgeleitet.")
        self.lbl_face_hint.setText(" · ".join(parts))

    def _add_face_port(self) -> None:
        if self.tbl_faces is None or self.tbl_face_ports is None:
            return
        rows = self._selected_face_rows()
        if not rows or len(rows) > 2:
            QMessageBox.information(
                self,
                "Flächen-Port",
                "Bitte eine Fläche (bzw. zwei für einen Lumped-Port) auswählen.",
            )
            return
        port_type = str(self.cmb_face_type.currentData() or "")
        if not port_type:
            return
        try:
            if port_type == "lumped" and len(rows) == 2:
                port = build_face_pair_port(
                    self._inspection.faces[rows[0]],
                    self._inspection.faces[rows[1]],
                    self.edt_face_name.text(),
                    resistance=float(self.spn_face_resistance.value()),
                    excite=self.chk_face_excite.isChecked(),
                )
            elif len(rows) == 1:
                port = build_face_port(
                    self._inspection.faces[rows[0]],
                    port_type,
                    self.edt_face_name.text(),
                    resistance=float(self.spn_face_resistance.value()),
                    excite=self.chk_face_excite.isChecked(),
                )
            else:
                QMessageBox.information(
                    self,
                    "Flächen-Port",
                    "Dieser Porttyp braucht genau eine Fläche.",
                )
                return
        except ValueError as exc:
            QMessageBox.warning(self, "Flächen-Port", str(exc))
            return
        used = {
            str(item.get("name") or "").casefold()
            for item in list(self._inspection.ports) + self._face_ports
        }
        base = str(port.get("name") or "P_Port")
        candidate = base
        suffix = 2
        while candidate.casefold() in used:
            candidate = f"{base}_{suffix}"
            suffix += 1
        port["name"] = candidate
        self._face_ports.append(port)
        self._fill_face_ports()
        self.tbl_face_ports.selectRow(len(self._face_ports) - 1)

    def _remove_face_port(self) -> None:
        if self.tbl_face_ports is None:
            return
        row = self.tbl_face_ports.currentRow()
        if 0 <= row < len(self._face_ports):
            del self._face_ports[row]
            self._fill_face_ports()
            if self._face_ports:
                self.tbl_face_ports.selectRow(
                    min(row, len(self._face_ports) - 1)
                )

    def result_options(self) -> SolidcraftImportOptions:
        options = SolidcraftImportOptions(
            import_mode=str(self.cmb_mode.currentData() or "merge"),
            replace_ports=self.chk_replace_ports.isChecked(),
            unmapped_material=self.cmb_unmapped.currentText().strip() or "error",
            infer_materials=self.chk_infer.isChecked(),
            allow_missing_bodies=self.chk_missing.isChecked(),
            require_excitation=self.chk_excitation.isChecked(),
            max_triangles_per_body=int(self.spn_limit.value()),
            sheet_thickness_mm=float(self.spn_sheet.value()),
            use_primitives=self.chk_primitives.isChecked(),
            material_map={
                source: str(combo.currentData() or "")
                for source, combo in self._material_combos.items()
                if str(combo.currentData() or "").strip()
            },
            extra_ports=[copy.deepcopy(item) for item in self._face_ports],
            copy_geometry_into_project=self.chk_copy.isChecked(),
            target_unit="mm",
        )
        return options

    def result_spec(self) -> SolidcraftSpec:
        spec = copy.deepcopy(self._spec)
        options = self.result_options()
        spec.material_map = dict(options.material_map)
        spec.options = {
            "import_mode": options.import_mode,
            "replace_ports": options.replace_ports,
            "unmapped_material": options.unmapped_material,
            "infer_materials": options.infer_materials,
            "allow_missing_bodies": options.allow_missing_bodies,
            "require_excitation": options.require_excitation,
            "max_triangles_per_body": options.max_triangles_per_body,
            "sheet_thickness_mm": options.sheet_thickness_mm,
            "use_primitives": options.use_primitives,
            "material_map": dict(options.material_map),
            "extra_ports": [
                copy.deepcopy(item) for item in (options.extra_ports or [])
            ],
            "copy_geometry_into_project": options.copy_geometry_into_project,
        }
        return spec
