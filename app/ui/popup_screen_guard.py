"""Keep popups on the screen they are shown on (mixed-DPI desktops).

On a desktop with screens of different scale (e.g. a 100 % monitor beside a
250 % laptop panel) a combo-box list or a menu can open with the scale of the
*other* screen: its items are drawn 2.5 times too large and clipped by a popup
window of the normal size, and the list looks broken. Qt keeps a popup's native
window after the first show; when the main window has since moved to the other
screen (dragged, docked, the laptop lid closed and opened), the old screen can
stick to it.

The guard is an application-wide event filter. Each time a popup window is
shown it compares the screen Qt assigned to the window with the screen that
holds the popup's centre and, if they differ, moves the window to that screen
and re-applies its geometry, so it is laid out with the right scale.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget


def _is_popup(widget: QWidget) -> bool:
    flags = widget.windowFlags()
    return widget.isWindow() and (flags & Qt.WindowType.Popup) == Qt.WindowType.Popup


class PopupScreenGuard(QObject):
    """Event filter that re-homes popup windows onto the screen they open on."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.fixes = 0

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt API
        if event.type() == QEvent.Type.Show and isinstance(obj, QWidget) and _is_popup(obj):
            try:
                self._rehome(obj)
            except RuntimeError:  # the widget is being destroyed
                pass
        return False

    def _rehome(self, popup: QWidget) -> None:
        handle = popup.windowHandle()
        if handle is None:
            return
        target = QGuiApplication.screenAt(popup.geometry().center())
        if target is None or handle.screen() is target:
            return
        handle.setScreen(target)
        popup.setGeometry(popup.geometry())
        self.fixes += 1


def install_popup_screen_guard(app) -> PopupScreenGuard | None:
    """Install the guard when the screens differ in scale; return it or ``None``."""
    screens = app.screens()
    if len({round(float(s.devicePixelRatio()), 3) for s in screens}) < 2:
        return None
    guard = PopupScreenGuard(app)
    app.installEventFilter(guard)
    return guard
