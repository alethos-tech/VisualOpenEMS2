"""Settings -> Viewer settings: one palette dialog per viewer."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.viewer_colors import (
    ANTENNA_COLOR_FIELDS,
    ANTENNA_EFFECT_FIELDS,
    DEFAULT_ANTENNA_VTK_COLORS,
    DEFAULT_DESIGN_COLORS,
    DEFAULT_FIELD_COLORS,
    DESIGN_COLOR_FIELDS,
    DESIGN_EFFECT_FIELDS,
    FIELD_COLOR_FIELDS,
    FIELD_EFFECT_FIELDS,
    normalize_colors,
    normalize_palette,
)
from app.ui.mesh_viewer import CRITICAL_PENALTY_STEPS, DEFAULT_MESH_COLORS

_GROUPS = ("field", "design", "antenna", "mesh")
_TITLES = {
    "field": "Field Viewer",
    "design": "3D Design",
    "antenna": "Antenna 3D",
    "mesh": "Mesh-Viewer",
}


class ViewerColorsDialog(QDialog):
    """Edit one viewer palette; the Settings menu has one entry per group.

    ``values()`` returns only the selected group, e.g. ``{"field": {...}}`` or
    the nested ``{"mesh": {...}}``.  ``on_preview`` / ``on_restore`` let the
    main window apply a live preview without writing ``app_settings.json``;
    cancelling restores the snapshot.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        group: str = "field",
        field_colors: dict | None = None,
        design_colors: dict | None = None,
        antenna_colors: dict | None = None,
        mesh_colors: dict | None = None,
        critical_threshold: float = 1.0,
        design_mesh_color: str = "#ffffff",
        design_mesh_opacity: float = 25.0,
        embed: bool = False,
        on_preview: Callable[[dict], None] | None = None,
        on_restore: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.embed = bool(embed)
        self.group = str(group or "field").lower()
        if self.group not in _GROUPS:
            self.group = "field"
        title = _TITLES[self.group]
        self.setWindowTitle(f"{title} colours")
        self.setModal(True)
        self.resize(620, 680)
        self._on_preview = on_preview
        self._on_restore = on_restore
        self._previewed = False
        self._defaults = {
            "field": dict(DEFAULT_FIELD_COLORS),
            "design": dict(DEFAULT_DESIGN_COLORS),
            "antenna": dict(DEFAULT_ANTENNA_VTK_COLORS),
            "mesh": dict(DEFAULT_MESH_COLORS),
        }
        self._values = {
            "field": normalize_palette(field_colors, DEFAULT_FIELD_COLORS),
            "design": normalize_palette(design_colors, DEFAULT_DESIGN_COLORS),
            "antenna": normalize_palette(
                antenna_colors, DEFAULT_ANTENNA_VTK_COLORS
            ),
            "mesh": normalize_colors(mesh_colors, DEFAULT_MESH_COLORS),
        }
        self._buttons: dict[str, dict[str, QPushButton]] = {
            name: {} for name in _GROUPS
        }
        self._spins: dict[str, dict[str, QDoubleSpinBox]] = {
            name: {} for name in _GROUPS
        }
        self._critical_threshold = float(critical_threshold or 1.0)
        self._design_mesh_color = QColor(str(design_mesh_color or "#ffffff"))
        if not self._design_mesh_color.isValid():
            self._design_mesh_color = QColor("#ffffff")
        self._design_mesh_opacity = max(
            0.0, min(100.0, float(design_mesh_opacity or 25.0))
        )

        root = QVBoxLayout(self)
        if not self.embed:
            note = QLabel(self._description())
            note.setWordWrap(True)
            note.setStyleSheet("color: #5d4037;")
            root.addWidget(note)

        if self.group == "mesh":
            page = self._build_mesh_page()
        else:
            page = self._build_page()
        self.page_widget = page
        root.addWidget(page, 1)
        if self.embed:
            return

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        if self._on_preview is not None:
            btn_preview = buttons.addButton(
                "Preview", QDialogButtonBox.ButtonRole.ApplyRole
            )
            btn_preview.setToolTip(
                "Apply the current palette to the open viewers without saving.\n"
                "Cancel restores the colours from when the dialog was opened."
            )
            btn_preview.clicked.connect(self._preview)
        root.addWidget(buttons)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

    def _description(self) -> str:
        if self.group == "mesh":
            return (
                "Mesh Viewer overlay colours, critical-cell threshold, and the "
                "3D Design mesh-plane colour/opacity."
            )
        return (
            f"These colours, opacity and transparency values apply to the "
            f"{_TITLES[self.group]}"
            + (" view." if self.group == "design" else " (including its pop-out).")
        )

    # ------------------------------------------------------------- construction
    def _build_page(self) -> QWidget:
        group = self.group
        title = _TITLES[group]
        if group == "field":
            fields = FIELD_COLOR_FIELDS
            effects = FIELD_EFFECT_FIELDS
            description = "Background, geometry ghosts, axes, colour-bar text and opacity."
        elif group == "design":
            fields = DESIGN_COLOR_FIELDS
            effects = DESIGN_EFFECT_FIELDS
            description = "Background, axes, overlays, selection and opacity."
        else:
            fields = ANTENNA_COLOR_FIELDS
            effects = ANTENNA_EFFECT_FIELDS
            description = "Gradient background, surface/grid accents, opacity and transparency."

        page = QWidget()
        layout = QVBoxLayout(page)
        heading = QLabel(description)
        heading.setWordWrap(True)
        layout.addWidget(heading)

        colour_box = QGroupBox("Colours")
        colour_form = QFormLayout(colour_box)
        for key, label, tip in fields:
            button = QPushButton()
            button.setToolTip(tip)
            button.clicked.connect(
                lambda _checked=False, k=key, lab=label: self._choose(
                    group, k, lab
                )
            )
            self._buttons[group][key] = button
            colour_form.addRow(label, button)
        layout.addWidget(colour_box)

        effect_box = QGroupBox("Opacity / transparency")
        effect_form = QFormLayout(effect_box)
        for key, label, tip in effects:
            spin = QDoubleSpinBox()
            spin.setRange(0.0, 100.0)
            spin.setDecimals(0)
            spin.setSingleStep(5.0)
            spin.setSuffix(" %")
            spin.setValue(float(self._values[group].get(key, 0.0)))
            spin.setToolTip(tip)
            spin.valueChanged.connect(
                lambda value, g=group, k=key: self._values[g].__setitem__(
                    k, float(value)
                )
            )
            self._spins[group][key] = spin
            effect_form.addRow(label, spin)
        layout.addWidget(effect_box)

        reset = QPushButton(f"Reset {title} to defaults")
        reset.setToolTip("Restore the built-in colours and opacity values.")
        reset.clicked.connect(lambda _checked=False: self._reset(group))
        layout.addWidget(reset)
        layout.addStretch(1)
        self._paint(group)
        return page

    def _build_mesh_page(self) -> QWidget:
        """Mesh Viewer overlays and the 3D Design mesh-plane defaults."""
        page = QWidget()
        layout = QVBoxLayout(page)
        heading = QLabel(
            "2D Mesh Viewer overlay colours and critical-cell threshold, plus "
            "the 3D Design section-plane grid colour/opacity."
        )
        heading.setWordWrap(True)
        layout.addWidget(heading)

        colour_box = QGroupBox("Mesh Viewer overlays")
        form = QFormLayout(colour_box)
        labels = (
            ("grid", "Mesh grid", "Colour of the mesh grid lines."),
            ("domain", "Domain frame", "Colour of the dashed FDTD domain outline."),
            ("nf2ff", "NF2FF frame", "Colour of the NF2FF integration box."),
            ("port", "Ports (active)", "Colour of active ports."),
            ("port_inactive", "Ports (inactive)", "Colour of switched-off ports."),
            (
                "critical",
                "Critical cells",
                "Base colour of critical cells; the fill grows at 10x/100x penalty.",
            ),
        )
        for key, label, tip in labels:
            button = QPushButton()
            button.setToolTip(tip)
            button.clicked.connect(
                lambda _checked=False, k=key, lab=label: self._choose(
                    "mesh", k, lab
                )
            )
            self._buttons["mesh"][key] = button
            form.addRow(label, button)

        self._mesh_threshold = QComboBox()
        for value in CRITICAL_PENALTY_STEPS:
            text = "1x (all)" if value == 1.0 else f"{value:g}x"
            self._mesh_threshold.addItem(text, value)
        idx = self._mesh_threshold.findData(self._critical_threshold)
        self._mesh_threshold.setCurrentIndex(idx if idx >= 0 else 0)
        self._mesh_threshold.setToolTip(
            "Hide critical cells below this runtime penalty.\n"
            "Fine steps from 1x to 10x, then coarser to 100x."
        )
        form.addRow("Critical threshold", self._mesh_threshold)
        layout.addWidget(colour_box)

        design_box = QGroupBox("3D Design mesh plane")
        design_form = QFormLayout(design_box)
        self._design_mesh_button = QPushButton()
        self._design_mesh_button.setToolTip(
            "Colour of the mesh grid on the 3D Design section plane."
        )
        self._design_mesh_button.clicked.connect(self._choose_design_mesh_color)
        design_form.addRow("Mesh grid colour", self._design_mesh_button)
        self._design_mesh_spin = QDoubleSpinBox()
        self._design_mesh_spin.setRange(0.0, 100.0)
        self._design_mesh_spin.setDecimals(0)
        self._design_mesh_spin.setSingleStep(5.0)
        self._design_mesh_spin.setSuffix(" %")
        self._design_mesh_spin.setValue(self._design_mesh_opacity)
        self._design_mesh_spin.setToolTip(
            "Opacity of the mesh grid on the 3D Design section plane."
        )
        self._design_mesh_spin.valueChanged.connect(
            lambda value: setattr(self, "_design_mesh_opacity", float(value))
        )
        design_form.addRow("Mesh grid opacity", self._design_mesh_spin)
        layout.addWidget(design_box)

        reset = QPushButton("Reset Mesh-Viewer to defaults")
        reset.setToolTip("Restore mesh overlay, threshold and mesh-plane defaults.")
        reset.clicked.connect(lambda _checked=False: self._reset("mesh"))
        layout.addWidget(reset)
        layout.addStretch(1)
        self._paint("mesh")
        self._paint_design_mesh_color()
        return page

    def _paint_design_mesh_color(self) -> None:
        color = self._design_mesh_color
        self._design_mesh_button.setText(color.name())
        self._design_mesh_button.setStyleSheet(
            f"background-color:{color.name()}; "
            f"color:{'white' if color.lightness() < 128 else 'black'};"
        )

    def _choose_design_mesh_color(self) -> None:
        chosen = QColorDialog.getColor(
            self._design_mesh_color, self, "3D Design mesh plane colour"
        )
        if chosen.isValid():
            self._design_mesh_color = chosen
            self._paint_design_mesh_color()

    # ------------------------------------------------------------------ editing
    def _paint(self, group: str | None = None) -> None:
        groups = (group,) if group else (self.group,)
        for name in groups:
            for key, button in self._buttons[name].items():
                color = QColor(self._values[name][key])
                button.setText(color.name())
                button.setStyleSheet(
                    f"background-color:{color.name()}; "
                    f"color:{'white' if color.lightness() < 128 else 'black'};"
                )

    def _choose(self, group: str, key: str, label: str) -> None:
        current = QColor(self._values[group][key])
        chosen = QColorDialog.getColor(current, self, f"{label} colour")
        if chosen.isValid():
            self._values[group][key] = chosen.name()
            self._paint(group)

    def _reset(self, group: str) -> None:
        self._values[group] = dict(self._defaults[group])
        for key, spin in self._spins[group].items():
            spin.blockSignals(True)
            spin.setValue(float(self._values[group].get(key, 0.0)))
            spin.blockSignals(False)
        if group == "mesh":
            self._critical_threshold = 1.0
            idx = self._mesh_threshold.findData(1.0)
            self._mesh_threshold.setCurrentIndex(idx if idx >= 0 else 0)
            self._design_mesh_color = QColor("#ffffff")
            self._design_mesh_spin.blockSignals(True)
            self._design_mesh_spin.setValue(25.0)
            self._design_mesh_spin.blockSignals(False)
            self._design_mesh_opacity = 25.0
            self._paint_design_mesh_color()
        self._paint(group)

    def values(self) -> dict:
        if self.group == "mesh":
            return {
                "mesh": {
                    "colors": dict(self._values["mesh"]),
                    "critical_threshold": float(
                        self._mesh_threshold.currentData() or 1.0
                    ),
                    "design_mesh_color": self._design_mesh_color.name(),
                    "design_mesh_opacity": float(self._design_mesh_spin.value()),
                }
            }
        return {self.group: dict(self._values[self.group])}

    # ----------------------------------------------------------------- lifecycle
    def _preview(self) -> None:
        if self._on_preview is None:
            return
        self._on_preview(self.values())
        self._previewed = True

    def reject(self) -> None:  # noqa: N802 - Qt override
        if self._previewed and self._on_restore is not None:
            self._on_restore()
            self._previewed = False
        super().reject()
