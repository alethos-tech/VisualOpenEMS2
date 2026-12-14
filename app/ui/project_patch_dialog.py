"""Phase-2 AI editor: structured project patch with diff and preflight."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.ai.backend import OpenCodeBackend
from app.ai.documents import DatasheetSource, read_datasheet
from app.ai.generation import (
    parse_patch_suggestion,
    parse_template_suggestion,
    project_creation_prompt,
    project_patch_prompt,
)
from app.ai.preflight import PreflightReport, preflight
from app.ai.project_patch import ProjectPatch, apply_project_patch
from app.ai.worker import AiWorker
from app.models.project import Project
from app.settings import AppSettings
from app.ui.ai_panel import show_prompt_dialog
from app.ui.tab_help import show_tab_help


class ProjectPatchDialog(QDialog):
    """Ask OpenCode for a structured edit, then show diff and preflight."""

    def __init__(
        self,
        project: Project,
        primitives: list[dict],
        settings: AppSettings,
        parent: QWidget | None = None,
        *,
        create_mode: bool = False,
    ) -> None:
        super().__init__(parent)
        self.project = project
        self.primitives = list(primitives or [])
        self.settings = settings
        self.create_mode = bool(create_mode)
        self.patch: ProjectPatch | None = None
        self.result_project: Project | None = None
        self.result_primitives: list[dict] | None = None
        self.preflight_report: PreflightReport | None = None
        self._worker: AiWorker | None = None
        self._source: DatasheetSource | None = None
        self._label = "Create project" if self.create_mode else "Edit project"

        self.setWindowTitle(
            "Create project from prompt / datasheet"
            if self.create_mode
            else "Edit project with AI"
        )
        self.resize(
            760 if self.create_mode else 720,
            640 if self.create_mode else 600,
        )
        outer = QVBoxLayout(self)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        body = QWidget()
        root = QVBoxLayout(body)
        root.setContentsMargins(0, 0, 4, 0)
        outer.addWidget(self.scroll, 1)
        intro = QLabel(
            (
                "Describe the simulation in words and/or choose a datasheet or "
                "image. OpenCode returns a complete structured project patch "
                "(materials, primitives, ports, mesh and boundary settings). "
                "The patch is applied to an empty project copy, preflighted and "
                "shown for review. Nothing replaces the current project until "
                "you press Create project."
            )
            if self.create_mode
            else (
                "Describe a change. OpenCode returns a structured project patch "
                "(variables, ports, materials, mesh/solver fields or primitives). "
                "The patch is applied to a copy, preflighted and shown as a diff. "
                "Nothing changes until you press Apply."
            )
        )
        intro.setWordWrap(True)
        root.addWidget(intro)

        self.edt_instruction = QPlainTextEdit()
        self.edt_instruction.setPlaceholderText(
            (
                "Describe the simulation, e.g. '2.45 GHz probe-fed patch on FR4, "
                "1.6 mm, 50 ohm, S11 below -10 dB around 2.4-2.5 GHz'."
            )
            if self.create_mode
            else (
                "e.g. 'Move the design frequency to 2.45 GHz, raise max_timesteps "
                "to 300000 and mark port in1 as excited.'"
            )
        )
        self.edt_instruction.setFixedHeight(74 if not self.create_mode else 92)
        self.edt_instruction.textChanged.connect(self._invalidate_proposal)
        root.addWidget(self.edt_instruction)

        self.grp_source: QGroupBox | None = None
        self.edt_source_path: QLineEdit | None = None
        self.txt_source: QPlainTextEdit | None = None
        self.lbl_source_note: QLabel | None = None
        if self.create_mode:
            self.grp_source = QGroupBox("Datasheet or image (optional)")
            gv = QVBoxLayout(self.grp_source)
            src_row = QHBoxLayout()
            self.edt_source_path = QLineEdit()
            self.edt_source_path.setReadOnly(True)
            self.edt_source_path.setPlaceholderText(
                "No file selected — a text-only prompt is enough."
            )
            src_row.addWidget(self.edt_source_path, 1)
            self.btn_source_browse = QPushButton("Choose file…")
            self.btn_source_browse.setToolTip(
                "Attach a PDF datasheet or a PNG/JPG/BMP/TIFF/WebP image. "
                "PDF text is extracted locally; images need a vision-capable "
                "model."
            )
            self.btn_source_browse.clicked.connect(self._on_browse_source)
            src_row.addWidget(self.btn_source_browse)
            self.btn_source_clear = QPushButton("Clear")
            self.btn_source_clear.setToolTip("Remove the attached datasheet/image")
            self.btn_source_clear.clicked.connect(self._on_clear_source)
            src_row.addWidget(self.btn_source_clear)
            gv.addLayout(src_row)
            self.lbl_source_note = QLabel(
                "PDF text is read locally. Images are attached to the AI request "
                "and require a vision-capable model."
            )
            self.lbl_source_note.setWordWrap(True)
            self.lbl_source_note.setStyleSheet("color: #607d8b;")
            gv.addWidget(self.lbl_source_note)
            self.txt_source = QPlainTextEdit()
            self.txt_source.setReadOnly(True)
            self.txt_source.setMaximumHeight(110)
            self.txt_source.setPlaceholderText(
                "Extracted datasheet text (or the image note) appears here."
            )
            gv.addWidget(self.txt_source)
            root.addWidget(self.grp_source)

        row = QHBoxLayout()
        self.btn_ask = QPushButton(
            "Generate project proposal" if self.create_mode else "Ask AI for proposal"
        )
        self.btn_ask.clicked.connect(self._on_ask)
        row.addWidget(self.btn_ask)
        self.btn_preview = QPushButton("What AI sees")
        self.btn_preview.setToolTip(
            "Preview the exact project-creation prompt before sending it"
            if self.create_mode
            else "Preview the exact project-patch prompt before sending it"
        )
        self.btn_preview.clicked.connect(self._on_preview)
        row.addWidget(self.btn_preview)
        self.btn_apply = QPushButton(
            "Create project" if self.create_mode else "Apply"
        )
        self.btn_apply.setEnabled(False)
        self.btn_apply.clicked.connect(self._apply)
        row.addWidget(self.btn_apply)
        row.addStretch(1)

        secondary_row = QHBoxLayout()
        self.btn_help = QPushButton("Help")
        self.btn_help.clicked.connect(lambda: show_tab_help(self, "AI Project Generation"))
        secondary_row.addWidget(self.btn_help)
        self.btn_ai_settings = QPushButton("AI settings")
        self.btn_ai_settings.clicked.connect(self._on_ai_settings)
        secondary_row.addWidget(self.btn_ai_settings)
        secondary_row.addStretch(1)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.clicked.connect(self.reject)
        secondary_row.addWidget(self.btn_cancel)

        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet("color: #5d4037;")

        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setMinimumHeight(200)
        self.preview.setPlaceholderText(
            "The proposed diff, assumptions and preflight result appear here."
        )
        root.addWidget(self.preview, 1)

        # Keep status and actions visible; the input and result area scroll.
        outer.addWidget(self.lbl_status)
        outer.addLayout(row)
        outer.addLayout(secondary_row)
        self.scroll.setWidget(body)

    def _backend(self) -> OpenCodeBackend | None:
        if str(getattr(self.settings, "ai_provider", "opencode") or "offline") == "offline":
            return None
        return OpenCodeBackend(
            str(getattr(self.settings, "ai_opencode_cmd", "opencode") or "opencode")
        )

    def _prompt(self, instruction: str) -> str:
        if self.create_mode:
            return project_creation_prompt(
                self.project,
                instruction,
                source_text=self._source.text if self._source else "",
                attached_name=self._source.name if self._source else "",
            )
        return project_patch_prompt(self.project, self.primitives, instruction)

    def _source_files(self) -> list[Path]:
        return [self._source.path] if self._source is not None else []

    def _on_browse_source(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self,
            "Choose datasheet or image",
            "",
            "Datasheets and images (*.pdf *.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp);;"
            "PDF (*.pdf);;Images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp);;"
            "All files (*)",
        )
        if not path:
            return
        try:
            source = read_datasheet(path)
        except Exception as exc:  # noqa: BLE001 - show the reason in the dialog
            QMessageBox.warning(self, self._label, str(exc))
            return
        self._source = source
        if self.edt_source_path is not None:
            self.edt_source_path.setText(str(source.path))
        if self.txt_source is not None:
            self.txt_source.setPlainText(source.text or source.note)
        if self.lbl_source_note is not None:
            self.lbl_source_note.setText(source.note)
        self._invalidate_proposal()
        self.lbl_status.setText(
            "Datasheet/image ready. Press Generate project proposal."
        )

    def _on_clear_source(self) -> None:
        self._source = None
        if self.edt_source_path is not None:
            self.edt_source_path.clear()
        if self.txt_source is not None:
            self.txt_source.clear()
        if self.lbl_source_note is not None:
            self.lbl_source_note.setText(
                "PDF text is read locally. Images are attached to the AI request "
                "and require a vision-capable model."
            )
        self._invalidate_proposal()
        self.lbl_status.setText("Datasheet/image cleared.")

    def _invalidate_proposal(self, *_args) -> None:
        self.patch = None
        self.result_project = None
        self.result_primitives = None
        self.preflight_report = None
        self.btn_apply.setEnabled(False)
        if self.preview.toPlainText().strip():
            self.preview.clear()
            self.lbl_status.setText(
                "Input changed; ask AI for a new proposal before applying."
            )

    def _on_preview(self) -> None:
        instruction = self.edt_instruction.toPlainText().strip()
        if self.create_mode and not instruction and self._source is None:
            QMessageBox.information(
                self,
                self._label,
                "Describe the simulation or choose a datasheet/image first.",
            )
            return
        if not self.create_mode and not instruction:
            QMessageBox.information(
                self, self._label, "Describe the desired change first."
            )
            return
        show_prompt_dialog(
            self,
            (
                "What the AI sees - project creation"
                if self.create_mode
                else "What the AI sees - project edit"
            ),
            self._prompt(instruction),
        )

    def _on_ai_settings(self) -> None:
        from app.ui.ai_settings_dialog import AiSettingsDialog

        dlg = AiSettingsDialog(self.settings, self)
        if dlg.exec():
            self.lbl_status.setText("AI settings saved.")

    def _on_ask(self) -> None:
        instruction = self.edt_instruction.toPlainText().strip()
        if self.create_mode and not instruction and self._source is None:
            QMessageBox.information(
                self,
                self._label,
                "Describe the simulation or choose a datasheet/image first.",
            )
            return
        if not self.create_mode and not instruction:
            QMessageBox.information(
                self, self._label, "Describe the desired change first."
            )
            return
        backend = self._backend()
        if backend is None:
            QMessageBox.information(
                self,
                self._label,
                "Offline mode is active. AI project generation needs OpenCode; "
                "the deterministic error assistant remains available.",
            )
            return
        if not backend.is_available():
            QMessageBox.warning(
                self,
                self._label,
                "OpenCode was not found. Set the executable in AI settings.",
            )
            return
        if self._worker is not None:
            QMessageBox.information(
                self, self._label, "An AI request is already running."
            )
            return
        self.patch = None
        self.result_project = None
        self.result_primitives = None
        self.preflight_report = None
        self.preview.clear()
        self.btn_ask.setEnabled(False)
        self.btn_apply.setEnabled(False)
        self._set_request_busy(True)
        self.lbl_status.setText(
            "Asking OpenCode for a complete project proposal…"
            if self.create_mode
            else "Asking OpenCode for a structured project patch…"
        )
        prompt = self._prompt(instruction)
        worker = AiWorker(
            backend,
            prompt,
            title=(
                "VisualopenEMS project creation"
                if self.create_mode
                else "VisualopenEMS project edit"
            ),
            model=str(getattr(self.settings, "ai_model", "") or ""),
            timeout_s=max(
                300, int(getattr(self.settings, "ai_timeout_s", 180) or 180)
            ),
            files=self._source_files(),
            parent=self,
        )
        worker.done.connect(self._on_done)
        worker.failed.connect(self._on_failed)
        self._worker = worker
        worker.start()

    def _set_request_busy(self, busy: bool) -> None:
        self.btn_ask.setEnabled(not busy)
        self.edt_instruction.setReadOnly(bool(busy))
        for name in ("btn_source_browse", "btn_source_clear"):
            button = getattr(self, name, None)
            if button is not None:
                button.setEnabled(not busy)

    @staticmethod
    def _request_error_details(error: str) -> str:
        """Turn an OpenCode failure into a readable message with next steps."""
        text = str(error or "").strip() or "OpenCode returned no error detail."
        lines = [f"AI request failed:\n{text}"]
        lowered = text.lower()
        if any(
            token in lowered
            for token in ("usage limit", "quota", "rate limit", "free usage")
        ):
            lines.append(
                "\nThe selected OpenCode model has no free quota left. Open "
                "AI settings and choose a model with quota (for example "
                "opencode-go/deepseek-v4.1-flash), or connect/subscribe a "
                "provider. The request was not applied."
            )
        elif any(
            token in lowered
            for token in ("login", "auth", "sign in", "unauthorized", "api key")
        ):
            lines.append(
                "\nOpenCode is not signed in for this provider. Run "
                "'opencode auth login' or choose another provider in AI "
                "settings. The request was not applied."
            )
        elif any(
            token in lowered
            for token in ("not found", "could not start", "command")
        ):
            lines.append(
                "\nCheck the OpenCode command in AI settings "
                "(AI -> AI settings...). The request was not applied."
            )
        return "\n".join(lines)

    def _on_done(self, reply) -> None:
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.deleteLater()
        self._set_request_busy(False)
        if getattr(reply, "error", ""):
            self.btn_apply.setEnabled(False)
            self.lbl_status.setText("AI request failed; see the details below.")
            self.preview.setPlainText(self._request_error_details(reply.error))
            return
        patch, errors = parse_patch_suggestion(getattr(reply, "text", ""))
        if patch is None and self.create_mode:
            # The model may answer a prompt/datasheet request with one of the
            # validated templates instead of a free-form patch. Accept that
            # safer fallback rather than showing only a parse error.
            suggestion, _template_errors = parse_template_suggestion(
                getattr(reply, "text", "")
            )
            if suggestion is not None:
                try:
                    generated = suggestion.build()
                    report = preflight(generated.project, generated.primitives)
                except Exception as exc:  # noqa: BLE001
                    self.preview.setPlainText(
                        f"Template fallback could not be built:\n{exc}"
                    )
                    self.lbl_status.setText("AI template fallback failed.")
                    return
                self.patch = ProjectPatch(
                    title=suggestion.title,
                    summary="AI selected the validated template "
                    f"'{suggestion.template.title}'.",
                    operations=[],
                    assumptions=list(suggestion.assumptions),
                    risk="low",
                )
                self.result_project = generated.project
                self.result_primitives = list(generated.primitives)
                self.preflight_report = report
                self.preview.setPlainText(
                    "The AI returned a template suggestion instead of a "
                    "free-form patch; using the validated template path.\n\n"
                    + generated.summary()
                    + "\n\n"
                    + report.text()
                )
                if report.ok:
                    self.btn_apply.setEnabled(True)
                    self.lbl_status.setText(
                        "Template fallback is structurally valid. Review it and "
                        "press Create project."
                    )
                else:
                    self.btn_apply.setEnabled(False)
                    self.lbl_status.setText(
                        f"Template fallback has {len(report.errors)} preflight "
                        "error(s); Create project is disabled."
                    )
                return
            self.preview.setPlainText(
                "The AI answer could not be parsed as a project patch.\n\n"
                + "\n".join(errors)
                + "\n\nRaw answer:\n"
                + str(getattr(reply, "text", ""))
            )
            self.lbl_status.setText("AI answer is not a valid structured patch.")
            return
        if patch is None:
            self.preview.setPlainText(
                "The AI answer could not be parsed as a project patch.\n\n"
                + "\n".join(errors)
                + "\n\nRaw answer:\n"
                + str(getattr(reply, "text", ""))
            )
            self.lbl_status.setText("AI answer is not a valid structured patch.")
            return
        try:
            result_project, result_primitives, apply_errors = apply_project_patch(
                self.project,
                self.primitives,
                patch,
                allow_full_set=self.create_mode,
            )
        except Exception as exc:  # noqa: BLE001 - never crash on a bad proposal
            self.patch = None
            self.preview.setPlainText(f"The proposal could not be applied:\n{exc}")
            self.lbl_status.setText("Proposal could not be applied; see the error above.")
            return
        if apply_errors:
            self.patch = None
            self.preview.setPlainText(
                "The proposal was rejected before preflight:\n\n"
                + "\n".join(f"- {item}" for item in apply_errors)
                + "\n\n"
                + patch.diff_text(self.project, self.primitives)
            )
            self.lbl_status.setText("Proposal rejected; see the reasons above.")
            return
        try:
            report = preflight(result_project, result_primitives)
        except Exception as exc:  # noqa: BLE001
            self.patch = None
            self.preview.setPlainText(f"Preflight failed:\n{exc}")
            self.lbl_status.setText("Preflight failed; the proposal is not applicable.")
            return
        self.patch = patch
        self.result_project = result_project
        self.result_primitives = result_primitives
        self.preflight_report = report
        self.preview.setPlainText(
            patch.diff_text(self.project, self.primitives)
            + "\n\n"
            + report.text()
        )
        if report.ok:
            self.btn_apply.setEnabled(True)
            self.lbl_status.setText(
                (
                    "Project proposal is structurally valid. Review the diff "
                    "and press Create project; the new project is not saved "
                    "automatically."
                )
                if self.create_mode
                else (
                    "Proposal is structurally valid. Review the diff and press "
                    "Apply; the project will still need a mesh rebuild and a rerun."
                )
            )
        else:
            self.btn_apply.setEnabled(False)
            self.lbl_status.setText(
                f"Preflight found {len(report.errors)} error(s); "
                + ("Create project is disabled." if self.create_mode else "Apply is disabled.")
            )

    def _on_failed(self, message: str) -> None:
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.deleteLater()
        self._set_request_busy(False)
        self.lbl_status.setText("AI request failed; see the details below.")
        self.preview.setPlainText(self._request_error_details(message))

    def _apply(self) -> None:
        if (
            self.patch is None
            or self.result_project is None
            or self.result_primitives is None
            or self.preflight_report is None
            or not self.preflight_report.ok
        ):
            QMessageBox.warning(
                self, self._label, "There is no valid preflighted proposal to apply."
            )
            return
        self.accept()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._worker is not None:
            try:
                self._worker.cancel()
                self._worker.wait(2000)
            except Exception:  # noqa: BLE001
                pass
            self._worker = None
        super().closeEvent(event)
