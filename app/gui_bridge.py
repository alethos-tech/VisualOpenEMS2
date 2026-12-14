"""Local live bridge between the desktop GUI and the MCP server.

The GUI listens on ``127.0.0.1`` with an ephemeral port and publishes the port
plus a random token in a per-user discovery file.  The MCP process only needs
the standard library; Qt stays in the GUI process.

Protocol: one UTF-8 JSON object per line.  Every request carries the token and
one of the commands ``ping``, ``reload`` or ``open``.  The token is never
returned to MCP clients.
"""

from __future__ import annotations

import json
import os
import socket
from datetime import datetime
from pathlib import Path
from typing import Any

SCHEMA = 1
MAX_MESSAGE_BYTES = 4_194_304
DISCOVERY_ENV = "VISUALOPENEMS_GUI_BRIDGE_FILE"


class BridgeError(RuntimeError):
    """A bridge request failed; ``code`` is a stable MCP-style error code."""

    def __init__(self, message: str, *, code: str = "E_BRIDGE") -> None:
        super().__init__(message)
        self.code = str(code or "E_BRIDGE")


def discovery_path() -> Path:
    """Per-user discovery file for the running GUI bridge."""
    override = os.environ.get(DISCOVERY_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local) / "VisualOpenEMS" / "gui-bridge.json"
    return Path.home() / ".local" / "state" / "visualopenems" / "gui-bridge.json"


def read_discovery(path: Path | str | None = None) -> dict[str, Any] | None:
    """Read and minimally validate the discovery file."""
    target = Path(path) if path is not None else discovery_path()
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if int(payload.get("schema") or 0) != SCHEMA:
        return None
    try:
        port = int(payload.get("port") or 0)
    except (TypeError, ValueError):
        return None
    token = str(payload.get("token") or "")
    if not (1 <= port <= 65535) or not token:
        return None
    payload["port"] = port
    payload["token"] = token
    return payload


def write_discovery(
    info: dict[str, Any], path: Path | str | None = None
) -> Path:
    """Atomically publish a bridge endpoint; the file is user-private."""
    target = Path(path) if path is not None else discovery_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {"schema": SCHEMA, **dict(info)}
    tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    tmp.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    try:
        if os.name != "nt":
            os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, target)
    try:
        if os.name != "nt":
            os.chmod(target, 0o600)
    except OSError:
        pass
    return target


def remove_discovery(
    token: str, path: Path | str | None = None
) -> None:
    """Remove the discovery file only if it still belongs to ``token``."""
    target = Path(path) if path is not None else discovery_path()
    current = read_discovery(target)
    if current is None or str(current.get("token") or "") != str(token):
        return
    try:
        target.unlink()
    except OSError:
        pass


def same_path(left: Path | str | None, right: Path | str | None) -> bool:
    """Case-insensitive path comparison after resolving both sides."""
    if left is None or right is None:
        return False
    try:
        a = Path(left).expanduser().resolve(strict=False)
        b = Path(right).expanduser().resolve(strict=False)
    except (OSError, ValueError):
        return False
    return os.path.normcase(str(a)) == os.path.normcase(str(b))


class GuiBridgeClient:
    """Synchronous client used by the headless MCP server."""

    def __init__(
        self,
        discovery_file: Path | str | None = None,
        timeout: float = 0.8,
    ) -> None:
        self.discovery_file = (
            Path(discovery_file) if discovery_file is not None else None
        )
        self.timeout = max(0.1, min(10.0, float(timeout)))

    def discovery(self) -> dict[str, Any] | None:
        return read_discovery(self.discovery_file)

    def _request(self, command: str, **args: Any) -> dict[str, Any]:
        info = self.discovery()
        if info is None:
            raise BridgeError(
                "The VisualopenEMS GUI bridge is not running.",
                code="E_BRIDGE_UNAVAILABLE",
            )
        payload = {
            "schema": SCHEMA,
            "token": info["token"],
            "command": str(command),
            "args": args,
        }
        try:
            with socket.create_connection(
                ("127.0.0.1", int(info["port"])), timeout=self.timeout
            ) as sock:
                sock.settimeout(self.timeout)
                sock.sendall(
                    json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    + b"\n"
                )
                data = bytearray()
                while b"\n" not in data and len(data) < MAX_MESSAGE_BYTES:
                    chunk = sock.recv(65536)
                    if not chunk:
                        break
                    data.extend(chunk)
        except OSError as exc:
            raise BridgeError(
                f"GUI bridge request failed: {exc}",
                code="E_BRIDGE_UNAVAILABLE",
            ) from exc

        line = bytes(data).split(b"\n", 1)[0].strip()
        if not line:
            raise BridgeError(
                "GUI bridge returned no response.", code="E_BRIDGE"
            )
        try:
            response = json.loads(line.decode("utf-8", errors="replace"))
        except ValueError as exc:
            raise BridgeError(
                "GUI bridge returned invalid JSON.", code="E_BRIDGE"
            ) from exc
        if not isinstance(response, dict):
            raise BridgeError(
                "GUI bridge returned an invalid response.", code="E_BRIDGE"
            )
        if not response.get("ok"):
            raise BridgeError(
                str(response.get("error") or "GUI bridge request failed."),
                code=str(response.get("code") or "E_BRIDGE"),
            )
        result = response.get("data")
        return result if isinstance(result, dict) else {"value": result}

    def status(self) -> dict[str, Any]:
        data = self._request("ping")
        data["connected"] = True
        return data

    def snapshot(self) -> dict[str, Any]:
        """Read the GUI's in-memory project without saving it."""
        return self._request("snapshot")

    def reload_project(self, path: Path | str) -> dict[str, Any]:
        return self._request("reload", path=str(path))

    def open_project(self, path: Path | str) -> dict[str, Any]:
        return self._request("open", path=str(path))

    def apply_project(
        self,
        project: dict[str, Any],
        primitives: list[Any],
        signature: str,
    ) -> dict[str, Any]:
        return self._request(
            "apply",
            project=project,
            primitives=primitives,
            signature=str(signature),
        )

    def save_project(self) -> dict[str, Any]:
        return self._request("save")

    def build_mesh(self) -> dict[str, Any]:
        return self._request("build_mesh")

    def run_simulation(self) -> dict[str, Any]:
        return self._request("run")

    def commit_run(self) -> dict[str, Any]:
        return self._request("commit")

    def show_mesh(self) -> dict[str, Any]:
        return self._request("show_mesh")

    def show_results(self) -> dict[str, Any]:
        return self._request("show_results")


def bridge_info(
    *,
    port: int,
    token: str,
    pid: int | None = None,
    version: str = "",
) -> dict[str, Any]:
    """Discovery payload written by the GUI."""
    return {
        "app": "VisualopenEMS",
        "port": int(port),
        "token": str(token),
        "pid": int(pid if pid is not None else os.getpid()),
        "version": str(version),
        "started_at": datetime.now().isoformat(timespec="seconds"),
    }
