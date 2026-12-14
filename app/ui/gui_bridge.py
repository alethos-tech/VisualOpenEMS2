"""Qt-side live bridge server for the running VisualopenEMS window.

The server listens on loopback only.  It deliberately does not modify project
data: ``reload`` and ``open`` call the same code paths as the File menu, and
only when the window has no unsaved changes, staged results or active worker.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject
from PySide6.QtNetwork import QHostAddress, QTcpServer, QTcpSocket
from PySide6.QtWidgets import QApplication

from app import __version__
from app.gui_bridge import (
    MAX_MESSAGE_BYTES,
    SCHEMA,
    bridge_info,
    remove_discovery,
    same_path,
    write_discovery,
)

_BRIDGE_TOKEN_BYTES = 32


def _project_signature(
    project: dict[str, Any], primitives: list[Any]
) -> str:
    blob = json.dumps(
        {"project": project, "primitives": primitives},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


class GuiBridgeServer(QObject):
    """Loopback JSON-line server owned by the GUI process."""

    def __init__(
        self,
        window: Any,
        *,
        discovery_file: Path | str | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.window = window
        self.discovery_file = (
            Path(discovery_file) if discovery_file is not None else None
        )
        self.token = secrets.token_hex(_BRIDGE_TOKEN_BYTES)
        self.error = ""
        self._server = QTcpServer(self)
        self._server.newConnection.connect(self._on_new_connection)
        self._buffers: dict[QTcpSocket, bytearray] = {}

    # ------------------------------------------------------------- lifecycle
    def is_listening(self) -> bool:
        """True while the loopback listener is active."""
        return bool(self._server.isListening())

    def port(self) -> int:
        """Bound loopback port, or 0 while the bridge is not listening."""
        return int(self._server.serverPort()) if self.is_listening() else 0

    def start(self) -> bool:
        if self._server.isListening():
            return True
        if not self._server.listen(QHostAddress("127.0.0.1"), 0):
            self.error = self._server.errorString() or "listen failed"
            return False
        try:
            write_discovery(
                bridge_info(
                    port=int(self._server.serverPort()),
                    token=self.token,
                    pid=os.getpid(),
                    version=__version__,
                ),
                self.discovery_file,
            )
        except OSError as exc:
            self.error = f"discovery file: {exc}"
            self._server.close()
            return False
        self._log(
            f"GUI bridge listening on 127.0.0.1:{self._server.serverPort()}"
        )
        return True

    def stop(self) -> None:
        for sock in list(self._buffers):
            try:
                sock.disconnectFromHost()
            except Exception:  # noqa: BLE001 - shutdown must not raise
                pass
        self._buffers.clear()
        self._server.close()
        remove_discovery(self.token, self.discovery_file)

    # -------------------------------------------------------------- transport
    def _on_new_connection(self) -> None:
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            if sock is None:
                continue
            self._buffers[sock] = bytearray()
            sock.readyRead.connect(lambda s=sock: self._on_ready_read(s))
            sock.disconnected.connect(
                lambda s=sock: self._on_disconnected(s)
            )

    def _on_disconnected(self, sock: QTcpSocket) -> None:
        self._buffers.pop(sock, None)
        sock.deleteLater()

    def _on_ready_read(self, sock: QTcpSocket) -> None:
        buffer = self._buffers.get(sock)
        if buffer is None:
            return
        buffer.extend(bytes(sock.readAll().data()))
        if b"\n" not in buffer:
            if len(buffer) > MAX_MESSAGE_BYTES:
                self._respond(
                    sock,
                    {
                        "ok": False,
                        "code": "E_BRIDGE",
                        "error": "bridge request is too large",
                    },
                )
            return
        line, _rest = bytes(buffer).split(b"\n", 1)
        self._buffers.pop(sock, None)
        if len(line) > MAX_MESSAGE_BYTES:
            self._respond(
                sock,
                {
                    "ok": False,
                    "code": "E_BRIDGE",
                    "error": "bridge request is too large",
                },
            )
            return
        self._handle_line(sock, line)

    def _handle_line(self, sock: QTcpSocket, line: bytes) -> None:
        try:
            request = json.loads(line.decode("utf-8", errors="replace"))
        except ValueError:
            self._respond(
                sock,
                {
                    "ok": False,
                    "code": "E_BRIDGE",
                    "error": "invalid JSON request",
                },
            )
            return
        if not isinstance(request, dict):
            self._respond(
                sock,
                {"ok": False, "code": "E_BRIDGE", "error": "invalid request"},
            )
            return
        token = str(request.get("token") or "")
        if not hmac.compare_digest(token, self.token):
            self._respond(
                sock,
                {
                    "ok": False,
                    "code": "E_BRIDGE_UNAUTHORIZED",
                    "error": "invalid bridge token",
                },
            )
            return
        command = str(request.get("command") or "").strip().lower()
        args = request.get("args")
        if not isinstance(args, dict):
            args = {}
        try:
            data = self._dispatch(command, args)
        except Exception as exc:  # noqa: BLE001 - report to the MCP caller
            self._respond(
                sock,
                {
                    "ok": False,
                    "code": "E_BRIDGE",
                    "error": f"{type(exc).__name__}: {exc}",
                },
            )
            return
        self._respond(sock, {"ok": True, "data": data})

    def _respond(self, sock: QTcpSocket, payload: dict[str, Any]) -> None:
        try:
            sock.write(
                json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
            )
            sock.flush()
        finally:
            sock.disconnectFromHost()

    # -------------------------------------------------------------- commands
    def _dispatch(self, command: str, args: dict[str, Any]) -> dict[str, Any]:
        if command == "ping":
            return self._status()
        if command == "snapshot":
            return self._snapshot()
        if command == "apply":
            return self._apply(args)
        if command == "save":
            return self._save()
        if command == "build_mesh":
            return self._build_mesh()
        if command == "run":
            return self._run()
        if command == "commit":
            return self._commit()
        if command == "show_mesh":
            return self._show_mesh()
        if command == "show_results":
            return self._show_results()
        if command == "reload":
            return self._reload(str(args.get("path") or ""))
        if command == "open":
            return self._open(str(args.get("path") or ""))
        raise ValueError(f"unknown bridge command: {command}")

    def _status(self) -> dict[str, Any]:
        window = self.window
        path = getattr(window, "_current_file_path", None)
        project = getattr(window, "project", None)
        dirty = False
        try:
            dirty = bool(window._has_unsaved_project_changes())
        except Exception:  # noqa: BLE001 - status must stay available
            dirty = None
        return {
            "active_project": str(path) if path else "",
            "project_id": str(getattr(project, "project_id", "") or ""),
            "title": str(window.windowTitle() if hasattr(window, "windowTitle") else ""),
            "dirty": dirty,
            "staged_results": bool(getattr(window, "_staged_run_dir", None)),
            "staged_status": str(getattr(window, "_staged_run_status", "") or ""),
            "mesh_building": bool(getattr(window, "_mesh_building", False)),
            "simulation_running": bool(
                getattr(getattr(window, "runner", None), "is_running", lambda: False)()
            ),
            "busy": self._busy_reason(),
            "pid": os.getpid(),
            "version": __version__,
        }

    def _snapshot(self) -> dict[str, Any]:
        """Return the GUI's in-memory project without saving it."""
        window = self.window
        try:
            window._sync_project_from_form()
            window.project.primitives = list(window.primitives)
        except Exception as exc:  # noqa: BLE001 - report the failure to MCP
            return {
                "available": False,
                "reason": "state_unavailable",
                "error": f"{type(exc).__name__}: {exc}",
            }
        try:
            project = json.loads(
                json.dumps(window.project.to_dict(), default=str)
            )
            primitives = json.loads(
                json.dumps(list(window.primitives), default=str)
            )
        except Exception as exc:  # noqa: BLE001
            return {
                "available": False,
                "reason": "serialization_failed",
                "error": f"{type(exc).__name__}: {exc}",
            }
        path = getattr(window, "_current_file_path", None)
        return {
            "available": True,
            "project": project,
            "primitives": primitives,
            "path": str(path) if path else "",
            "project_id": str(getattr(window.project, "project_id", "") or ""),
            "title": str(
                window.windowTitle() if hasattr(window, "windowTitle") else ""
            ),
            "dirty": bool(window._has_unsaved_project_changes()),
            "busy": self._busy_reason(),
            "signature": _project_signature(project, primitives),
        }

    def _apply(self, args: dict[str, Any]) -> dict[str, Any]:
        """Replace the GUI's in-memory project with an MCP-patched version."""
        project = args.get("project")
        primitives = args.get("primitives")
        expected = str(args.get("signature") or "")
        if not isinstance(project, dict) or not isinstance(primitives, list):
            return {"applied": False, "reason": "invalid_payload"}
        busy = self._busy_reason()
        if busy:
            return {"applied": False, "reason": "busy", "busy": busy}
        if bool(getattr(self.window, "_staged_run_dir", None)):
            return {"applied": False, "reason": "staged_results"}
        current = self._snapshot()
        if not current.get("available"):
            return {
                "applied": False,
                "reason": str(current.get("reason") or "state_unavailable"),
            }
        if expected and str(current.get("signature") or "") != expected:
            return {
                "applied": False,
                "reason": "changed",
                "signature": str(current.get("signature") or ""),
            }
        replace = getattr(self.window, "_replace_project_from_bridge", None)
        if not callable(replace):
            return {"applied": False, "reason": "unsupported_window"}
        try:
            replace(project, primitives)
        except Exception as exc:  # noqa: BLE001 - report to MCP
            return {
                "applied": False,
                "reason": "error",
                "error": f"{type(exc).__name__}: {exc}",
            }
        after = self._snapshot()
        self._log("MCP updated the unsaved project in memory")
        return {
            "applied": True,
            "dirty": True,
            "path": str(after.get("path") or ""),
            "signature": str(after.get("signature") or ""),
        }

    def _save(self) -> dict[str, Any]:
        busy = self._busy_reason()
        if busy:
            return {"saved": False, "reason": "busy", "busy": busy}
        if getattr(self.window, "_current_file_path", None) is None:
            return {"saved": False, "reason": "no_project_file"}
        save = getattr(self.window, "_on_save", None)
        if not callable(save):
            return {"saved": False, "reason": "unsupported_window"}
        try:
            save()
        except Exception as exc:  # noqa: BLE001
            return {
                "saved": False,
                "reason": "error",
                "error": f"{type(exc).__name__}: {exc}",
            }
        return {
            "saved": True,
            "path": str(self.window._current_file_path),
            "dirty": bool(self.window._has_unsaved_project_changes()),
        }

    def _build_mesh(self) -> dict[str, Any]:
        busy = self._busy_reason()
        if busy:
            return {"started": False, "reason": "busy", "busy": busy}
        build = getattr(self.window, "_on_build_mesh", None)
        if not callable(build):
            return {"started": False, "reason": "unsupported_window"}
        try:
            build()
        except Exception as exc:  # noqa: BLE001
            return {
                "started": False,
                "reason": "error",
                "error": f"{type(exc).__name__}: {exc}",
            }
        return {"started": True}

    def _run(self) -> dict[str, Any]:
        busy = self._busy_reason()
        if busy:
            return {"started": False, "reason": "busy", "busy": busy}
        if bool(getattr(self.window, "_staged_run_dir", None)):
            return {"started": False, "reason": "staged_results"}
        if getattr(self.window, "_current_file_path", None) is None:
            return {"started": False, "reason": "no_project_file"}
        run = getattr(self.window, "_on_run", None)
        if not callable(run):
            return {"started": False, "reason": "unsupported_window"}
        try:
            run()
        except Exception as exc:  # noqa: BLE001
            return {
                "started": False,
                "reason": "error",
                "error": f"{type(exc).__name__}: {exc}",
            }
        return {"started": True}

    def _commit(self) -> dict[str, Any]:
        busy = self._busy_reason()
        if busy:
            return {"committed": False, "reason": "busy", "busy": busy}
        if not bool(getattr(self.window, "_staged_run_dir", None)):
            return {"committed": False, "reason": "no_staged_results"}
        commit = getattr(self.window, "_commit_staged_run", None)
        if not callable(commit):
            return {"committed": False, "reason": "unsupported_window"}
        try:
            run_dir = commit()
        except Exception as exc:  # noqa: BLE001
            return {
                "committed": False,
                "reason": "error",
                "error": f"{type(exc).__name__}: {exc}",
            }
        if run_dir is None:
            return {"committed": False, "reason": "commit_failed"}
        path = Path(run_dir)
        return {
            "committed": True,
            "run_id": path.name,
            "run_dir": str(path),
        }

    def _show_mesh(self) -> dict[str, Any]:
        show = getattr(self.window, "_show_mesh_viewer", None)
        if not callable(show):
            return {"shown": False, "reason": "unsupported_window"}
        try:
            show()
        except Exception as exc:  # noqa: BLE001
            return {
                "shown": False,
                "reason": "error",
                "error": f"{type(exc).__name__}: {exc}",
            }
        return {"shown": True}

    def _show_results(self) -> dict[str, Any]:
        show = getattr(self.window, "_on_show_sparams", None)
        if not callable(show):
            return {"shown": False, "reason": "unsupported_window"}
        try:
            show()
            index = int(getattr(self.window, "sparam_tab_index", -1))
            if index >= 0:
                self.window.tabs.setCurrentIndex(index)
        except Exception as exc:  # noqa: BLE001
            return {
                "shown": False,
                "reason": "error",
                "error": f"{type(exc).__name__}: {exc}",
            }
        return {"shown": True}

    def _busy_reason(self) -> str:
        try:
            if QApplication.activeModalWidget() is not None:
                return "modal_dialog"
        except Exception:  # noqa: BLE001
            pass
        runner = getattr(self.window, "runner", None)
        try:
            if runner is not None and runner.is_running():
                return "simulation"
        except Exception:  # noqa: BLE001
            pass
        if bool(getattr(self.window, "_mesh_building", False)):
            return "mesh_build"
        return ""

    def _guard(self, action: str) -> dict[str, Any] | None:
        busy = self._busy_reason()
        if busy:
            return {
                action: False,
                "reason": "busy",
                "busy": busy,
            }
        try:
            if self.window._has_unsaved_project_changes():
                return {action: False, "reason": "unsaved_changes"}
        except Exception:  # noqa: BLE001 - treat unknown state as unsafe
            return {action: False, "reason": "state_unavailable"}
        if bool(getattr(self.window, "_staged_run_dir", None)):
            return {action: False, "reason": "staged_results"}
        return None

    def _reload(self, path: str) -> dict[str, Any]:
        if not path:
            return {"reloaded": False, "reason": "missing_path"}
        active = getattr(self.window, "_current_file_path", None)
        if not same_path(active, path):
            return {
                "reloaded": False,
                "reason": "not_active",
                "active_project": str(active) if active else "",
            }
        blocked = self._guard("reloaded")
        if blocked is not None:
            return blocked
        try:
            self.window._open_project_path(path)
        except Exception as exc:  # noqa: BLE001 - report to MCP
            return {
                "reloaded": False,
                "reason": "error",
                "error": f"{type(exc).__name__}: {exc}",
            }
        self._log(f"MCP reloaded the project from disk: {path}")
        return {"reloaded": True, "active_project": str(Path(path))}

    def _open(self, path: str) -> dict[str, Any]:
        if not path:
            return {"opened": False, "reason": "missing_path"}
        target = Path(path)
        if not target.is_file():
            return {"opened": False, "reason": "not_found"}
        active = getattr(self.window, "_current_file_path", None)
        if same_path(active, target):
            result = self._reload(path)
            return {
                "opened": bool(result.get("reloaded")),
                **{k: v for k, v in result.items() if k != "reloaded"},
            }
        blocked = self._guard("opened")
        if blocked is not None:
            return blocked
        try:
            self.window._open_project_path(path)
        except Exception as exc:  # noqa: BLE001 - report to MCP
            return {
                "opened": False,
                "reason": "error",
                "error": f"{type(exc).__name__}: {exc}",
            }
        self._log(f"MCP opened the project in the GUI: {path}")
        return {"opened": True, "active_project": str(target)}

    # ---------------------------------------------------------------- helpers
    def _log(self, message: str) -> None:
        try:
            self.window._log(message)
        except Exception:  # noqa: BLE001 - logging must never block the bridge
            pass
