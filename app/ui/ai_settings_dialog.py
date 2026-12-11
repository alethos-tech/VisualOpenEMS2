"""Settings for the AI error assistant (provider, model, context limits)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.ai.backend import (
    DEFAULT_CLAUDE_MODEL,
    anthropic_sdk_installed,
    describe_error,
    resolve_model,
)
from app.ai.credentials import (
    credential_source,
    default_key_file,
    forget_api_key,
    key_file_path,
    read_key_file,
    save_api_key,
)
from app.settings import AppSettings
from app.ui.tab_help import show_tab_help


class AiSettingsDialog(QDialog):
    def __init__(self, settings: AppSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("AI assistant settings")
        self.resize(640, 720)

        root = QVBoxLayout(self)
        intro = QLabel(
            "The assistant analyzes the current project, the last run report and "
            "matching excerpts from local openEMS/CSXCAD sources and VisualopenEMS "
            "documentation. It only sends data when you click <b>Explain last run</b> "
            "or <b>Send</b>; nothing is transmitted in the background."
        )
        intro.setWordWrap(True)
        root.addWidget(intro)

        form = QFormLayout()
        self.cmb_provider = QComboBox()
        self.cmb_provider.addItem("Offline only (deterministic diagnosis)", "offline")
        self.cmb_provider.addItem("Claude (Anthropic API)", "claude")
        index = self.cmb_provider.findData(str(settings.ai_provider or "offline"))
        self.cmb_provider.setCurrentIndex(index if index >= 0 else 0)
        self.cmb_provider.setToolTip(
            "Offline mode still shows all deterministic findings and safe fixes, "
            "but does not ask a language model and sends nothing.\n"
            "Claude sends the prompt shown in 'What the AI sees…' to the "
            "Anthropic API. Claude gets no tools: it cannot read files or run "
            "commands on this computer.\nPaste an API key below (Save key) or "
            "sign in with 'ant auth login'; the key is kept in a separate key "
            "file, never in these settings or in a project."
        )
        form.addRow("Provider", self.cmb_provider)

        # Key file: holds the API key outside the application and project
        # folders. Only its path goes into app_settings.json.
        self.ed_key_file = QLineEdit(str(getattr(settings, "ai_api_key_file", "") or ""))
        self.ed_key_file.setPlaceholderText(f"empty = {default_key_file()}")
        self.ed_key_file.setToolTip(
            "File (or folder) that holds the Claude API key. Keep it outside "
            "the VisualopenEMS and project folders so that exporting or sharing "
            "them never carries the key. Only this path is saved in the settings."
        )
        self.ed_key_file.textChanged.connect(lambda _text: self._refresh_credentials())
        file_row = QHBoxLayout()
        file_row.addWidget(self.ed_key_file, 1)
        self.btn_browse_key = QPushButton("Browse…")
        self.btn_browse_key.setToolTip("Choose where the key file is kept")
        self.btn_browse_key.clicked.connect(self._browse_key_file)
        file_row.addWidget(self.btn_browse_key)
        form.addRow("Key file", file_row)

        # API key: written to the key file and passed to the SDK directly;
        # never into app_settings.json, a project, or the environment.
        self.ed_api_key = QLineEdit()
        self.ed_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_api_key.setPlaceholderText("sk-ant-…  (paste, then Save key)")
        self.ed_api_key.setToolTip(
            "Anthropic API key from platform.claude.com → API keys.\n"
            "Save key writes it to the key file above; it is read for each "
            "request and never placed in the settings, a project or the "
            "environment."
        )
        key_row = QHBoxLayout()
        key_row.addWidget(self.ed_api_key, 1)
        self.btn_save_key = QPushButton("Save key")
        self.btn_save_key.clicked.connect(self._save_key)
        key_row.addWidget(self.btn_save_key)
        self.btn_forget_key = QPushButton("Remove")
        self.btn_forget_key.setToolTip(
            "Delete the key file (and any ANTHROPIC_API_KEY left by an "
            "earlier version)"
        )
        self.btn_forget_key.clicked.connect(self._forget_key)
        key_row.addWidget(self.btn_forget_key)
        form.addRow("Claude API key", key_row)
        self.lbl_credentials = QLabel()
        self.lbl_credentials.setWordWrap(True)
        form.addRow("Credentials", self.lbl_credentials)
        self._refresh_credentials()

        self.ed_model = QLineEdit(str(settings.ai_model or ""))
        self.ed_model.setPlaceholderText(
            f"empty = {DEFAULT_CLAUDE_MODEL}, e.g. claude-sonnet-5-5"
        )
        self.ed_model.setToolTip(
            f"Optional Claude model ID. Leave empty to use {DEFAULT_CLAUDE_MODEL}."
        )
        form.addRow("Model (optional)", self.ed_model)

        self.spn_timeout = QSpinBox()
        self.spn_timeout.setRange(30, 1800)
        self.spn_timeout.setSuffix(" s")
        self.spn_timeout.setValue(max(30, int(settings.ai_timeout_s or 180)))
        self.spn_timeout.setToolTip(
            "The request is stopped when no answer arrives within this time."
        )
        form.addRow("Timeout", self.spn_timeout)

        self.cmb_language = QComboBox()
        self.cmb_language.addItem("Same as the question", "auto")
        self.cmb_language.addItem("Deutsch", "de")
        self.cmb_language.addItem("English", "en")
        index = self.cmb_language.findData(
            str(settings.ai_answer_language or "auto")
        )
        self.cmb_language.setCurrentIndex(index if index >= 0 else 0)
        form.addRow("Answer language", self.cmb_language)

        self.spn_log = QSpinBox()
        self.spn_log.setRange(40, 500)
        self.spn_log.setValue(max(40, int(settings.ai_max_log_lines or 160)))
        self.spn_log.setToolTip(
            "Maximum filtered simulation-log lines sent as context. "
            "Lower values reduce token usage and privacy exposure."
        )
        form.addRow("Log lines in context", self.spn_log)

        self.chk_script = QCheckBox("Include an excerpt of the generated run script")
        self.chk_script.setChecked(bool(settings.ai_include_script))
        self.chk_script.setToolTip(
            "The script shows solver/port settings and is often useful for error "
            "analysis. Disable it to send less code."
        )
        form.addRow(self.chk_script)

        self.chk_knowledge = QCheckBox(
            "Use local openEMS/CSXCAD knowledge (read-only)"
        )
        self.chk_knowledge.setChecked(bool(settings.ai_knowledge_enabled))
        self.chk_knowledge.setToolTip(
            "Index version-matched local openEMS/CSXCAD sources, VisualopenEMS "
            "docs/examples and easyMesh code. Retrieval runs entirely on this "
            "computer; only the matching excerpts are added to the prompt."
        )
        form.addRow(self.chk_knowledge)

        self.spn_knowledge = QSpinBox()
        self.spn_knowledge.setRange(1200, 24000)
        self.spn_knowledge.setSingleStep(1000)
        self.spn_knowledge.setSuffix(" chars")
        self.spn_knowledge.setValue(
            max(1200, min(24000, int(settings.ai_knowledge_max_chars or 8000)))
        )
        self.spn_knowledge.setToolTip(
            "Maximum characters of cited local excerpts per prompt. Smaller "
            "values save tokens; larger values allow more source context."
        )
        form.addRow("Knowledge budget", self.spn_knowledge)

        self.ed_knowledge_paths = QLineEdit(str(settings.ai_knowledge_paths or ""))
        self.ed_knowledge_paths.setPlaceholderText(
            "optional: D:\\openems-notes; C:\\my-docs (semicolon or newline)"
        )
        self.ed_knowledge_paths.setToolTip(
            "Extra folders or files to index in addition to the built-in "
            "openEMS, CSXCAD, VisualopenEMS and easyMesh locations. Separate "
            "multiple paths with ';' or one per line. Nothing is uploaded."
        )
        path_row = QHBoxLayout()
        path_row.addWidget(self.ed_knowledge_paths, 1)
        self.btn_add_folder = QPushButton("Add folder…")
        self.btn_add_folder.setToolTip("Choose an extra documentation folder")
        self.btn_add_folder.clicked.connect(self._add_knowledge_folder)
        path_row.addWidget(self.btn_add_folder)
        self.btn_clear_paths = QPushButton("Clear")
        self.btn_clear_paths.setToolTip("Remove all extra knowledge folders")
        self.btn_clear_paths.clicked.connect(self.ed_knowledge_paths.clear)
        path_row.addWidget(self.btn_clear_paths)
        form.addRow("Extra knowledge folders", path_row)
        root.addLayout(form)

        note = QLabel(
            "Privacy: the prompt contains the project summary, the last run "
            "report, filtered log lines, optionally the script, and the matching "
            "local knowledge excerpts. Retrieval happens locally; only the "
            "selected excerpts are sent with your prompt. Obvious API tokens and "
            "paths under your user profile are redacted. Use <b>What the AI sees…</b> "
            "in the panel to inspect the exact prompt, and <b>Sources…</b> to "
            "review the retrieved files and line ranges."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #5d4037;")
        root.addWidget(note)

        row = QHBoxLayout()
        self.btn_test = QPushButton("Test Claude")
        self.btn_test.setToolTip(
            "Check the Anthropic SDK, the sign-in and access to the model. "
            "No project data is sent."
        )
        self.btn_test.clicked.connect(self._test)
        row.addWidget(self.btn_test)
        self.btn_test_knowledge = QPushButton("Check sources")
        self.btn_test_knowledge.setToolTip(
            "Build the local index with the current dialog values and show a "
            "sample retrieval; nothing is sent anywhere"
        )
        self.btn_test_knowledge.clicked.connect(self._test_knowledge)
        row.addWidget(self.btn_test_knowledge)
        self.btn_help = QPushButton("Help")
        self.btn_help.clicked.connect(lambda: show_tab_help(self, "AI Assistant"))
        row.addWidget(self.btn_help)
        row.addStretch(1)
        root.addLayout(row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _key_file_setting(self) -> str:
        return self.ed_key_file.text().strip()

    def _browse_key_file(self) -> None:
        current = key_file_path(self._key_file_setting())
        path, _filter = QFileDialog.getSaveFileName(
            self,
            "Claude API key file",
            str(current),
            "Text files (*.txt);;All files (*)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if path:
            self.ed_key_file.setText(path)

    def _refresh_credentials(self) -> None:
        source = credential_source(key_file=self._key_file_setting())
        if source:
            self.lbl_credentials.setText(f"✔ Claude will use: {source}")
            self.lbl_credentials.setStyleSheet("color: #2e7d32;")
        else:
            self.lbl_credentials.setText(
                "✖ No credentials found: paste an API key above and click "
                "Save key, or run 'ant auth login'."
            )
            self.lbl_credentials.setStyleSheet("color: #c62828;")

    def _save_key(self) -> None:
        try:
            message = save_api_key(
                self.ed_api_key.text(), key_file=self._key_file_setting()
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Claude API key", str(exc))
            return
        except OSError as exc:
            QMessageBox.warning(
                self, "Claude API key", f"Could not write the key file:\n{exc}"
            )
            return
        self.ed_api_key.clear()
        # Choosing a key means the user wants Claude, not offline mode.
        index = self.cmb_provider.findData("claude")
        if index >= 0:
            self.cmb_provider.setCurrentIndex(index)
        self._refresh_credentials()
        QMessageBox.information(
            self, "Claude API key",
            message + "\n\nProvider set to Claude. Click Test Claude to check, "
            "then Save.",
        )

    def _forget_key(self) -> None:
        try:
            message = forget_api_key(key_file=self._key_file_setting())
        except OSError as exc:
            message = f"Removed for this session (registry: {exc})."
        self._refresh_credentials()
        QMessageBox.information(self, "Claude API key", message)

    def _add_knowledge_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Add knowledge folder", str(Path.home())
        )
        if not folder:
            return
        current = self.ed_knowledge_paths.text().strip()
        if folder in current:
            return
        separator = "; " if current else ""
        self.ed_knowledge_paths.setText(current + separator + folder)

    def _test_knowledge(self) -> None:
        if not self.chk_knowledge.isChecked():
            QMessageBox.information(
                self,
                "Local knowledge",
                "Local knowledge is disabled. Enable the option to index the "
                "built-in OpenEMS/CSXCAD sources and your extra folders.",
            )
            return
        from dataclasses import replace

        from app.ai.knowledge import build_knowledge_bundle

        probe = replace(
            self.settings,
            ai_knowledge_enabled=True,
            ai_knowledge_paths=self.ed_knowledge_paths.text().strip(),
            ai_knowledge_max_chars=int(self.spn_knowledge.value()),
        )
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        bundle = None
        error: Exception | None = None
        try:
            bundle = build_knowledge_bundle(
                "openEMS AddLumpedPort mesh PML end criteria S-parameter",
                probe,
                limit=5,
                force=True,
            )
        except Exception as exc:  # noqa: BLE001 - settings helper must not crash
            error = exc
        finally:
            QApplication.restoreOverrideCursor()
        if bundle is None:
            QMessageBox.warning(
                self,
                "Local knowledge",
                f"Could not build the index:\n{error}",
            )
            return
        lines = [bundle.summary, ""]
        if bundle.hits:
            lines.append("Sample excerpts:")
            for hit in bundle.hits:
                lines.append(
                    f"[{hit.id}] {hit.root}: {hit.title}\n"
                    f"    {hit.path}:{hit.line_start}-{hit.line_end}"
                )
        else:
            lines.append("Indexed roots:")
            lines.extend(f"  {path}" for path in bundle.roots[:20])
            if not bundle.roots:
                lines.append("  (none found)")
            if bundle.indexed_files:
                lines.append(
                    "\nThe index exists, but the probe question had no match. "
                    "Ask a more specific question in the AI panel."
                )
        QMessageBox.information(self, "Local knowledge", "\n".join(lines))

    def _test(self) -> None:
        provider = str(self.cmb_provider.currentData() or "offline")
        if provider == "offline":
            QMessageBox.information(
                self,
                "AI assistant",
                "Offline mode is always available: it shows the deterministic "
                "diagnosis and safe fixes without sending data.",
            )
            return
        if not anthropic_sdk_installed():
            QMessageBox.warning(
                self,
                "AI assistant",
                "The Anthropic Python SDK is not installed.\n\n"
                "Run 'pip install anthropic' in the VisualopenEMS Python "
                "environment.",
            )
            return
        model = resolve_model(self.ed_model.text())
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            import anthropic

            # Only reads the model's metadata: no prompt or project data.
            key = read_key_file(self._key_file_setting())
            client = (
                anthropic.Anthropic(api_key=key, timeout=20.0, max_retries=0)
                if key
                else anthropic.Anthropic(timeout=20.0, max_retries=0)
            )
            info = client.models.retrieve(model)
        except Exception as exc:  # noqa: BLE001 - show a readable reason
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "AI assistant", describe_error(exc))
            return
        QApplication.restoreOverrideCursor()
        QMessageBox.information(
            self,
            "AI assistant",
            "Claude is reachable and the sign-in works.\n"
            f"Model: {getattr(info, 'display_name', '') or model} ({model})",
        )

    def _save(self) -> None:
        self.settings.ai_provider = str(
            self.cmb_provider.currentData() or "offline"
        )
        self.settings.ai_model = self.ed_model.text().strip()
        self.settings.ai_api_key_file = self._key_file_setting()
        self.settings.ai_timeout_s = int(self.spn_timeout.value())
        self.settings.ai_answer_language = str(
            self.cmb_language.currentData() or "auto"
        )
        self.settings.ai_max_log_lines = int(self.spn_log.value())
        self.settings.ai_include_script = bool(self.chk_script.isChecked())
        self.settings.ai_knowledge_enabled = bool(self.chk_knowledge.isChecked())
        self.settings.ai_knowledge_paths = self.ed_knowledge_paths.text().strip()
        self.settings.ai_knowledge_max_chars = int(self.spn_knowledge.value())
        try:
            self.settings.save()
        except Exception as exc:  # noqa: BLE001 - settings save is best-effort
            QMessageBox.warning(self, "AI assistant", f"Could not save settings:\n{exc}")
            return
        self.accept()
