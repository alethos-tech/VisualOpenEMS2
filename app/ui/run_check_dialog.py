"""Dialog shown before a run when the pre-run check finds problems."""

from __future__ import annotations

import html

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from app.simulation.run_checks import RunCheckResult


class RunCheckDialog(QDialog):
    """Ask whether to continue, repair the settings, or abort the run.

    ``choice`` is ``"continue"``, ``"repair"`` or ``"abort"`` after ``exec()``
    returned Accepted.  ``remember_warn`` requests that the project switch to
    the ``warn`` mode so the next run only logs the problems.

    ``repair_plan`` holds the exact, already-computed changes that
    :func:`app.simulation.run_checks.apply_repairs` would make.  Nothing in
    the project changes unless the user picks "Apply fixes and continue".
    """

    def __init__(
        self,
        result: RunCheckResult,
        parent: QWidget | None = None,
        repair_plan: list[str] | None = None,
    ) -> None:
        super().__init__(parent)
        self.result = result
        self.repair_plan = list(repair_plan or [])
        self.choice = "abort"
        self.remember_warn = False
        self.setWindowTitle("Simulation pre-check")
        self.setModal(True)
        self.setMinimumWidth(640)

        outer = QVBoxLayout(self)
        heading = QLabel(
            "The following settings can prevent a usable simulation result, "
            "especially the antenna pattern:"
        )
        heading.setWordWrap(True)
        outer.addWidget(heading)

        browser = QTextBrowser()
        browser.setOpenExternalLinks(False)
        browser.setMinimumHeight(240)
        browser.setHtml(self._html())
        outer.addWidget(browser, 1)

        if self.repair_plan:
            fix_text = QLabel(
                "<b>Nothing is changed unless you choose "
                "&quot;Apply fixes and continue&quot;.</b><br>"
                "That choice makes exactly these changes:"
                "<ul style='margin-top:2px; margin-bottom:0px'>"
                + "".join(
                    f"<li>{html.escape(item)}</li>" for item in self.repair_plan
                )
                + "</ul>"
            )
            fix_text.setWordWrap(True)
            fix_text.setStyleSheet("color: #1b5e20;")
            outer.addWidget(fix_text)
        elif result.can_repair:
            fix_text = QLabel(
                "No safe automatic change is available for these settings. "
                "Continue anyway or abort; nothing has been changed."
            )
            fix_text.setWordWrap(True)
            fix_text.setStyleSheet("color: #8a5a00;")
            outer.addWidget(fix_text)

        self.chk_remember = QCheckBox(
            "Warn in the log next time instead of asking (stored in this project)"
        )
        self.chk_remember.setToolTip(
            "Sets Simulation Parameters -> Pre-run checks to 'Warn in log and "
            "continue'. You can change it back at any time."
        )
        outer.addWidget(self.chk_remember)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        btn_continue = QPushButton("Continue anyway")
        btn_continue.setAutoDefault(False)
        # The default action must not modify settings: Enter simply runs the
        # simulation with the settings the user already chose.
        btn_continue.setDefault(True)
        btn_continue.clicked.connect(lambda: self._choose("continue"))
        buttons.addWidget(btn_continue)
        if self.repair_plan:
            btn_repair = QPushButton("Apply fixes and continue")
            btn_repair.setAutoDefault(False)
            btn_repair.setDefault(False)
            btn_repair.clicked.connect(lambda: self._choose("repair"))
            buttons.addWidget(btn_repair)
        btn_abort = QPushButton("Abort")
        btn_abort.setAutoDefault(False)
        btn_abort.setDefault(False)
        btn_abort.clicked.connect(lambda: self._choose("abort"))
        buttons.addWidget(btn_abort)
        outer.addLayout(buttons)

    def reject(self) -> None:
        # Escape and the window close button are an abort, never a silent run.
        self.choice = "abort"
        super().reject()

    def _choose(self, choice: str) -> None:
        self.choice = choice
        self.remember_warn = bool(self.chk_remember.isChecked())
        self.accept()

    def _html(self) -> str:
        parts: list[str] = []
        for issue in self.result.issues:
            color = "#b71c1c" if issue.severity == "error" else "#8a5a00"
            parts.append(
                "<p style='margin-bottom:8px'>"
                f"<span style='color:{color}; font-weight:bold'>"
                f"{html.escape(issue.severity.upper())}</span> "
                f"<b>{html.escape(issue.title)}</b><br>"
                f"{html.escape(issue.detail)}"
                "</p>"
            )
        timestep_codes = {"max_timesteps_low", "excitation_window_short"}
        if timestep_codes & self.result.codes:
            parts.append(
                "<p style='margin-top:12px'><b>Guide value:</b> "
                f"{html.escape(self.result.recommended_reason or 'three excitation periods')} "
                f"&rarr; max_timesteps={self.result.recommended_timesteps:,}. "
                "A longer run takes more time, but a stopped run cannot produce "
                "a reliable far-field pattern.</p>"
            )
        if "nf2ff_clearance_low" in self.result.codes:
            parts.append(
                "<p style='margin-top:12px'><b>Note:</b> the NF2FF distance can "
                "only be improved by a larger air margin or Antenna simulation "
                "mode followed by Build Mesh; this dialog will not silently "
                "change or rebuild the mesh.</p>"
            )
        return "".join(parts)
