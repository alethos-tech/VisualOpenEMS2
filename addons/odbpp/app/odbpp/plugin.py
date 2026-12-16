"""GUI glue for the optional ODB++ add-on.

The base application keeps only a small generic add-on hook; all ODB++ menu
actions, dialogs and import handlers live in this plugin module and are
attached to the main window at startup when ``plugins/odbpp`` is present.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QMessageBox,
    QProgressDialog,
    QWidget,
)


_ARCHIVE_FILTER = (
    "ODB++-Archiv (*.zip *.tar *.tgz *.tar.gz);;Alle Dateien (*)"
)


class _OdbppImportThread(QThread):
    """Run the heavy ODB++ import off the GUI thread."""

    progress = Signal(str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, path: str, options, mesh_dir, parent=None) -> None:
        super().__init__(parent)
        self._path = str(path)
        self._options = options
        self._mesh_dir = str(mesh_dir)

    def run(self) -> None:  # noqa: D102 - QThread entry point
        from app.odbpp.importer import import_odbpp

        try:
            result = import_odbpp(
                self._path,
                self._options,
                mesh_dir=self._mesh_dir,
                progress=self.progress.emit,
            )
        except Exception as exc:  # noqa: BLE001 - report to GUI thread
            self.failed.emit(str(exc))
            return
        self.done.emit(result)


class _OdbppSuggestThread(QThread):
    """Run ODB++ port suggestion scanning off the GUI thread."""

    done = Signal(object)
    failed = Signal(str)

    def __init__(self, path: str, options, parent=None) -> None:
        super().__init__(parent)
        self._path = str(path)
        self._options = options

    def run(self) -> None:  # noqa: D102 - QThread entry point
        from app.odbpp.ports import suggest_odbpp_ports

        try:
            candidates = suggest_odbpp_ports(self._path, self._options)
        except Exception as exc:  # noqa: BLE001 - report to GUI thread
            self.failed.emit(str(exc))
            return
        self.done.emit(candidates)


def _find_action(menu, prefix: str):
    wanted = prefix.lower()
    for action in menu.actions():
        text = action.text().replace("&", "").strip().lower()
        if text.startswith(wanted):
            return action
    return None


class OdbppController:
    """Handlers bound to one main window instance."""

    def __init__(self, main_window) -> None:
        self.mw = main_window
        self._import_thread = None
        self._import_progress = None
        self._suggest_thread = None
        self._suggest_progress = None

    # -- source chooser -------------------------------------------------
    def choose_source(self, title: str, prompt: str, informative: str = "") -> str:
        mw = self.mw
        box = QMessageBox(mw)
        box.setWindowTitle(title)
        box.setText(prompt)
        if informative:
            box.setInformativeText(informative)
        archive_btn = box.addButton(
            "Archiv (ZIP/tar)…", QMessageBox.ButtonRole.AcceptRole
        )
        folder_btn = box.addButton("Ordner…", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        clicked = box.clickedButton()
        start = str(mw.settings.work_path())
        if clicked is archive_btn:
            path, _ = QFileDialog.getOpenFileName(
                mw, title + " (Archiv)", start, _ARCHIVE_FILTER
            )
            return path
        if clicked is folder_btn:
            return QFileDialog.getExistingDirectory(
                mw, title + " (Ordner)", start
            )
        return ""

    # -- import ---------------------------------------------------------
    def on_import(self) -> None:
        path = self.choose_source(
            "ODB++ importieren",
            "ODB++-Produktmodell auswählen:",
            "Ein ODB++-Produktmodell ist ein Ordner (oder ZIP/tar-Archiv) "
            "mit matrix/matrix, steps/ und symbols/.",
        )
        if path:
            self.import_path(path)

    def import_path(self, path: str) -> None:
        from app.models.project import OdbppSpec
        from app.odbpp.dialog import OdbppImportDialog
        from app.odbpp.importer import inspect_odbpp

        mw = self.mw
        spec = getattr(mw.project, "odbpp", None) or OdbppSpec()
        mw._log(f"ODB++: untersuche {path} …")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        QApplication.processEvents()
        try:
            inspection = inspect_odbpp(path, spec.import_options())
        finally:
            QApplication.restoreOverrideCursor()
        if not inspection.ok:
            message = "\n".join(inspection.warnings) or "Unbekannter Fehler"
            QMessageBox.warning(mw, "ODB++-Import", message)
            mw._log(f"ODB++ import failed: {path}")
            for warning in inspection.warnings:
                mw._log(f"WARNING: {warning}")
            return

        dialog = OdbppImportDialog(mw, mw.project, inspection, spec)
        if not dialog.exec():
            return
        spec = dialog.result_spec()
        self._start_import(path, spec)

    def _start_import(self, path: str, spec) -> None:
        """Run the importer in a worker thread with a modal busy dialog."""
        mw = self.mw
        if (
            self._import_thread is not None
            and self._import_thread.isRunning()
        ):
            QMessageBox.information(
                mw, "ODB++-Import", "Ein ODB++-Import läuft bereits."
            )
            return
        mesh_dir = mw.settings.work_path() / "imported" / Path(path).stem
        progress = QProgressDialog(
            "ODB++-Produktmodell wird gelesen und in Primitive umgesetzt …",
            "",
            0,
            0,
            mw,
        )
        progress.setWindowTitle("ODB++-Import")
        progress.setCancelButton(None)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.setValue(0)
        progress.show()
        QApplication.processEvents()
        mw._log(
            f"ODB++-Import läuft im Hintergrund: {path} "
            "(bei großen Kupferflächen kann die Mesh-Erzeugung etwas dauern)"
        )
        thread = _OdbppImportThread(
            path, spec.import_options(), mesh_dir, mw
        )
        thread.progress.connect(mw._log)
        thread.done.connect(
            lambda result, t=thread, p=progress, s=spec: self._finish_import(
                result, path, s, p, t
            )
        )
        thread.failed.connect(
            lambda message, t=thread, p=progress: self._fail_import(
                message, path, p, t
            )
        )
        self._import_thread = thread
        self._import_progress = progress
        thread.start()

    def _close_progress(self, progress, thread) -> None:
        try:
            progress.close()
            progress.deleteLater()
        except Exception:  # noqa: BLE001
            pass
        if thread is not None:
            try:
                if thread.isRunning():
                    thread.wait(1000)
            except Exception:  # noqa: BLE001
                pass
        self._import_thread = None
        self._import_progress = None

    def _finish_import(self, result, path: str, spec, progress, thread) -> None:
        self._close_progress(progress, thread)
        mw = self.mw
        if not result.ok:
            message = "\n".join(result.warnings) or "Unbekannter Fehler"
            QMessageBox.warning(mw, "ODB++-Import", message)
            mw._log(f"ODB++ import failed: {path}")
            for warning in result.warnings:
                mw._log(f"WARNING: {warning}")
            return
        self._apply_result(result, path, spec)

    def _fail_import(self, message: str, path: str, progress, thread) -> None:
        self._close_progress(progress, thread)
        mw = self.mw
        QMessageBox.critical(
            mw, "ODB++-Import", f"Import fehlgeschlagen:\n{message}"
        )
        mw._log(f"ODB++ import failed: {message}")

    def _apply_result(self, result, path: str, spec) -> None:
        from app.models.project import OdbppSpec
        from app.odbpp.importer import apply_odbpp_to_project

        mw = self.mw
        if spec is None:
            spec = getattr(mw.project, "odbpp", None) or OdbppSpec()
        summary = apply_odbpp_to_project(mw.project, result, path, spec)
        mw.primitives = [dict(p) for p in (mw.project.primitives or [])]
        mw._sync_assignment_materials_to_primitives()
        mw._reset_status_bar()
        mw._refresh_materials()
        mw._refresh_ports()

        lines = [
            f"ODB++: {Path(path).name}",
            f"Step: {result.step_name or '-'} ({result.units}), "
            f"Board-Dicke {result.board_thickness_mm:.3f} mm",
            f"Kupferlayer: {len(result.layers)}",
            f"Vias: {result.via_count}, Plated-Bohrungen: "
            f"{result.pad_barrel_count}, NPTH: {result.npth_count}, "
            f"Slots: {result.slot_count}",
            f"Pads: {result.pad_count}, Tracks: {result.track_count}, "
            f"Surfaces: {result.surface_count}",
            f"Primitive: {len(result.primitives)} "
            f"(neu {summary['added']}, ersetzt {summary['replaced']})",
        ]
        for layer in result.layers:
            polarity = str(layer.get("polarity") or "")
            mode = str(layer.get("mode") or "")
            mode_text = f", {mode}" if mode else ""
            lines.append(
                f"  {layer['name']} [{layer.get('type', '')} {polarity}"
                f"{mode_text}]: z={layer['z_mm']:.3f} mm, "
                f"Fläche={layer['area_mm2']:.2f} mm², "
                f"{layer['primitive_count']} Primitive"
            )
        if result.warnings:
            lines.append("")
            lines.extend(f"WARNUNG: {warning}" for warning in result.warnings)
        mw.geom_info.setPlainText("\n".join(lines))
        mw._log(
            f"ODB++ importiert: {path} "
            f"({len(result.layers)} Kupferlayer, {result.via_count} Vias, "
            f"{summary['added']} Primitive)"
        )
        for warning in result.warnings:
            mw._log(f"WARNING: {warning}")
        if spec.suggest_ports:
            self.suggest_ports(path, notify_empty=False)

    # -- port suggestions ----------------------------------------------
    def on_suggest_ports(self) -> None:
        mw = self.mw
        source = str(
            getattr(getattr(mw.project, "odbpp", None), "source", "") or ""
        )
        if not source or not Path(source).exists():
            source = self.choose_source(
                "ODB++ für Port-Vorschläge",
                "ODB++-Produktmodell auswählen:",
            )
        if source:
            self.suggest_ports(source)

    def suggest_ports(self, path: str, *, notify_empty: bool = True) -> None:
        from app.models.project import OdbppSpec

        mw = self.mw
        source = Path(path)
        if not source.exists():
            mw._log(f"ODB++ port suggestions: source not found: {source}")
            return
        if (
            self._suggest_thread is not None
            and self._suggest_thread.isRunning()
        ):
            mw._log("ODB++ port suggestions already running - ignored")
            return
        spec = getattr(mw.project, "odbpp", None) or OdbppSpec()
        progress = QProgressDialog(
            "ODB++: Port-Vorschläge werden aus Netliste/Pads/Tracks ermittelt …",
            "",
            0,
            0,
            mw,
        )
        progress.setWindowTitle("ODB++ Ports")
        progress.setCancelButton(None)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.setValue(0)
        progress.show()
        QApplication.processEvents()
        thread = _OdbppSuggestThread(source, spec.import_options(), mw)
        thread.done.connect(
            lambda candidates, t=thread, p=progress, n=notify_empty: (
                self._finish_suggestions(candidates, path, n, p, t)
            )
        )
        thread.failed.connect(
            lambda message, t=thread, p=progress: (
                self._fail_suggestions(message, p, t)
            )
        )
        self._suggest_thread = thread
        self._suggest_progress = progress
        thread.start()

    def _close_suggest_progress(self, progress, thread) -> None:
        try:
            progress.close()
            progress.deleteLater()
        except Exception:  # noqa: BLE001
            pass
        if thread is not None:
            try:
                if thread.isRunning():
                    thread.wait(1000)
            except Exception:  # noqa: BLE001
                pass
        self._suggest_thread = None
        self._suggest_progress = None

    def _fail_suggestions(self, message: str, progress, thread) -> None:
        self._close_suggest_progress(progress, thread)
        mw = self.mw
        QMessageBox.warning(
            mw,
            "ODB++ Ports",
            f"Port-Vorschläge fehlgeschlagen:\n{message}",
        )
        mw._log(f"ODB++ port suggestions failed: {message}")

    def _finish_suggestions(
        self, candidates, path: str, notify_empty: bool, progress, thread
    ) -> None:
        from app.odbpp.ports import apply_port_candidates
        from app.ui.kicad_ports_dialog import KiCadPortsDialog

        self._close_suggest_progress(progress, thread)
        mw = self.mw
        if not candidates:
            if notify_empty:
                QMessageBox.information(
                    mw,
                    "ODB++ Ports",
                    "Keine passenden Port-Kandidaten gefunden.\n\n"
                    "Tipp: ODB++-Netzliste (refnet/cadnet) und Attribute "
                    ".net_name/.comp_name/.pin_name am Pad oder "
                    ".openems_port am Feature setzen.",
                )
            mw._log("ODB++ port suggestions: none found")
            return

        dialog = KiCadPortsDialog(
            mw,
            candidates,
            title="ODB++ Port-Vorschläge",
            intro=(
                "Aus ODB++-Netzlisten, Pads und Tracks abgeleitete Ports. "
                "Abwählen, umbenennen oder Typ ändern; Ports werden erst nach "
                "OK in das Projekt übernommen."
            ),
        )
        if not dialog.exec():
            mw._log("ODB++ port suggestions cancelled")
            return
        selected = dialog.result_candidates()
        added = apply_port_candidates(mw.project, selected)
        mw._refresh_ports()
        mw._log(
            f"ODB++ port suggestions: {len(candidates)} found, {added} added "
            f"({len(selected) - added} skipped/duplicate)"
        )
        if added:
            mw._log(
                "  Ports: "
                + ", ".join(p.name for p in mw.project.ports[-added:])
            )

    # -- help -----------------------------------------------------------
    def on_help(self) -> None:
        from app.addons import find_odbpp_addon
        from app.ui.tab_help import show_tab_help

        mw = self.mw
        status = find_odbpp_addon()
        if status.info is not None:
            mw._log(
                f"ODB++ add-on v{status.info.version}: installed at "
                f"{status.info.path}"
            )
        else:
            mw._log(f"ODB++ add-on: {status.error or 'not installed'}")
        show_tab_help(mw, "ODB++ Import")


def install_menu_actions(main_window: QWidget, file_menu, import_menu, help_menu):
    """Attach ODB++ import/port/help actions to the main window menus."""
    controller = OdbppController(main_window)
    main_window._odbpp_controller = controller

    def add_action(menu, text: str, slot, tip: str):
        action = QAction(text, main_window)
        if tip:
            action.setToolTip(tip)
            action.setStatusTip(tip)
        action.triggered.connect(lambda _checked=False, s=slot: s())
        menu.addAction(action)
        return action

    file_action = add_action(
        file_menu,
        "ODB++…",
        controller.on_import,
        "ODB++-Produktmodell (Ordner/ZIP/tar) mit Matrix, Step-Profil, "
        "Kupfer-Features, Drill-Tools und Netlisten importieren",
    )
    anchor = _find_action(file_menu, "CST Studio Package")
    if anchor is None:
        anchor = _find_action(file_menu, "FreeCAD")
    if anchor is not None:
        file_menu.removeAction(file_action)
        file_menu.insertAction(anchor, file_action)

    geom_import = add_action(
        import_menu,
        "ODB++…",
        controller.on_import,
        "ODB++-Produktmodell (Ordner/ZIP/tar) als Kupferpolygone, Substrat, "
        "Vias und Bohrungen importieren",
    )
    anchor = _find_action(import_menu, "CST Studio Package")
    if anchor is not None:
        import_menu.removeAction(geom_import)
        import_menu.insertAction(anchor, geom_import)

    add_action(
        import_menu,
        "Ports from ODB++…",
        controller.on_suggest_ports,
        "Port-Kandidaten aus ODB++-Netzliste, Pads und Tracks vorschlagen "
        "und bestätigen",
    )
    help_action = add_action(
        help_menu,
        "ODB++ add-on…",
        controller.on_help,
        "Was das optionale ODB++-Add-on kann, wie man es installiert und "
        "wieder entfernt",
    )
    anchor = _find_action(help_menu, "About")
    if anchor is not None:
        help_menu.removeAction(help_action)
        help_menu.insertAction(anchor, help_action)
    return controller


__all__ = ["OdbppController", "install_menu_actions"]
