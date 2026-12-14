"""Smoke: base window without the optional AI add-on stays AI-free."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

from app.addons import AddonStatus  # noqa: E402
from app.settings import AppSettings  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402


def _menu(win: MainWindow, title: str) -> QMenu | None:
    for action in win.menuBar().actions():
        menu = action.menu()
        if menu is not None and menu.title().replace("&", "") == title:
            return menu
    return None


def _action_texts(menu: QMenu | None) -> list[str]:
    if menu is None:
        return []
    return [action.text() for action in menu.actions()]


def main() -> int:
    app = QApplication.instance() or QApplication([])
    settings = AppSettings()
    settings.work_dir = tempfile.mkdtemp(prefix="ai_addon_gate_")
    status = AddonStatus(False, None, "AI add-on not installed")
    with patch("app.ui.main_window.find_ai_addon", return_value=status):
        win = MainWindow(settings)
        win.show()
        app.processEvents()

        if win._ai_addon_available:
            print("FAIL: AI add-on marked available without a plugin")
            return 1
        if win._ai_dock is not None or win._ai_panel is not None:
            print("FAIL: AI dock/panel built without the add-on")
            return 2
        ai_actions = _action_texts(_menu(win, "AI"))
        if not any("Install AI add-on" in text for text in ai_actions):
            print("FAIL: install action missing:", ai_actions)
            return 3
        if any(text == "AI Assistant" for text in ai_actions):
            print("FAIL: AI Assistant action present without add-on")
            return 4
        help_actions = _action_texts(_menu(win, "Help"))
        if not any("AI add-on (optional)" in text for text in help_actions):
            print("FAIL: AI add-on help missing:", help_actions)
            return 5
        if any("AI assistant (error analysis)" in text for text in help_actions):
            print("FAIL: AI help entry present without add-on")
            return 6
        win.close()
        app.processEvents()

    print("AI ADD-ON GATE SMOKE PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
