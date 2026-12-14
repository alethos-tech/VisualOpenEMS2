"""Smoke: create a project from a prompt and from a datasheet (offscreen)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.ai.backend import AiBackend, AiReply, MockBackend  # noqa: E402
from app.ai.documents import read_datasheet  # noqa: E402
from app.ai.worker import AiWorker  # noqa: E402
from app.models.project import Project  # noqa: E402


def _payload() -> dict:
    return {
        "title": "Prompt-created patch",
        "summary": "2.45 GHz patch on the default substrate.",
        "assumptions": ["FR4-like substrate", "50 ohm feed"],
        "operations": [
            {
                "op": "add_primitive",
                "fields": {
                    "kind": "box",
                    "name": "ground",
                    "material": "copper",
                    "start": [-20.0, -15.0, -1.6],
                    "stop": [20.0, 15.0, 0.0],
                },
            },
            {
                "op": "add_primitive",
                "fields": {
                    "kind": "box",
                    "name": "patch",
                    "material": "copper",
                    "start": [-8.0, -6.0, 1.524],
                    "stop": [8.0, 6.0, 1.559],
                },
            },
            {
                "op": "add_port",
                "fields": {
                    "name": "feed",
                    "type": "lumped",
                    "start": [0.0, -15.0, -1.6],
                    "stop": [0.0, -13.0, -1.6],
                    "direction": "y",
                    "excite_port": True,
                },
            },
            {
                "op": "set_mesh",
                "fields": {
                    "start_frequency": 2.4e9,
                    "stop_frequency": 2.5e9,
                    "target_frequency": 2.45e9,
                },
            },
        ],
    }


def main() -> int:
    from app.settings import AppSettings
    from app.ui.project_patch_dialog import ProjectPatchDialog

    app = QApplication.instance() or QApplication(sys.argv)
    settings = AppSettings()
    settings.ai_provider = "offline"
    blank = Project.new_default("blank")

    dlg = ProjectPatchDialog(blank, [], settings, None, create_mode=True)
    dlg.show()
    app.processEvents()
    if dlg.width() > 760:
        print("FAIL: create dialog did not start compact")
        return 24
    if not dlg.scroll.widgetResizable():
        print("FAIL: create dialog scroll area is not resizable")
        return 25
    if (
        dlg.scroll.verticalScrollBarPolicy()
        != Qt.ScrollBarPolicy.ScrollBarAsNeeded
    ):
        print("FAIL: create dialog has no as-needed scrollbar")
        return 26
    if dlg.scroll.widget().isAncestorOf(dlg.btn_apply):
        print("FAIL: Create project button is inside the scroll area")
        return 27
    dlg.resize(760, 420)
    app.processEvents()
    if not dlg.scroll.verticalScrollBar().isVisible():
        print("FAIL: short create dialog has no vertical scrollbar")
        return 28
    dlg.resize(760, 640)
    app.processEvents()
    dlg._backend = lambda: MockBackend(json.dumps(_payload()))
    dlg.edt_instruction.setPlainText("2.45 GHz patch antenna on FR4")
    dlg._on_ask()
    deadline = time.time() + 8.0
    while time.time() < deadline and dlg._worker is not None:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()
    assert dlg._worker is None
    assert dlg.result_project is not None
    assert dlg.result_primitives and len(dlg.result_primitives) == 2
    assert dlg.preflight_report is not None and dlg.preflight_report.ok
    assert dlg.btn_apply.isEnabled() and dlg.btn_apply.text() == "Create project"
    print("  prompt -> structured project patch: OK")

    # Backend errors (quota, login, missing command) must be visible in the
    # preview, not only in the small status label.
    error_dialog = ProjectPatchDialog(blank, [], settings, None, create_mode=True)
    error_dialog._on_done(
        AiReply(
            error=(
                "Free usage limit reached. Connect a provider or subscribe to "
                "OpenCode Go to keep going, or switch models."
            )
        )
    )
    error_text = error_dialog.preview.toPlainText()
    assert "AI request failed" in error_text
    assert "Free usage limit reached" in error_text
    assert "model with quota" in error_text
    error_dialog.close()
    print("  quota error is shown with a next step: OK")

    # A model may answer with a validated template instead; accept it as a
    # safer fallback in create mode.
    fallback = ProjectPatchDialog(blank, [], settings, None, create_mode=True)
    fallback._backend = lambda: MockBackend(
        json.dumps(
            {
                "template": "patch",
                "title": "Template fallback",
                "parameters": {"f0": 2.45, "eps_r": 4.4, "thickness": 1.6},
                "assumptions": ["template fallback"],
            }
        )
    )
    fallback.edt_instruction.setPlainText("2.45 GHz patch")
    fallback._on_ask()
    deadline = time.time() + 8.0
    while time.time() < deadline and fallback._worker is not None:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()
    assert fallback.result_project is not None
    assert fallback.preflight_report is not None and fallback.preflight_report.ok
    assert fallback.btn_apply.isEnabled()
    fallback.close()
    print("  template fallback in create mode: OK")

    # Datasheet text is extracted locally and included in the prompt.
    fitz = __import__("fitz")
    pdf = Path(tempfile.mkdtemp(prefix="ai_datasheet_")) / "sheet.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "WR62 15.7988 mm x 7.8994 mm")
    doc.save(str(pdf))
    doc.close()
    source = read_datasheet(pdf)
    dlg._source = source
    prompt = dlg._prompt("Build a WR62 guide from this datasheet")
    assert "15.7988" in prompt and "sheet.pdf" in prompt
    print("  datasheet PDF text -> prompt: OK")

    # The worker passes the file to the backend (OpenCode --file).
    class Recorder(AiBackend):
        def __init__(self):
            self.kwargs = None

        def is_available(self):
            return True

        def run(self, prompt, **kwargs):
            self.kwargs = kwargs
            return AiReply(text="ok")

    rec = Recorder()
    worker = AiWorker(rec, "prompt", files=[pdf])
    worker.run()
    assert rec.kwargs is not None and rec.kwargs["files"] == [pdf]
    print("  attached file reaches the backend: OK")

    dlg.close()
    app.processEvents()
    print("AI PROJECT CREATION SMOKE PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
