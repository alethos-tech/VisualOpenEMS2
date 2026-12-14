"""Tests for the local GUI bridge protocol (no Qt required)."""

from __future__ import annotations

import json
import socket
import threading
from pathlib import Path

import pytest

from app.gui_bridge import (
    BridgeError,
    GuiBridgeClient,
    bridge_info,
    read_discovery,
    remove_discovery,
    same_path,
    write_discovery,
)


class FakeBridgeServer(threading.Thread):
    def __init__(self, token: str) -> None:
        super().__init__(daemon=True)
        self.token = token
        self.requests: list[dict] = []
        self._stop_event = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(4)
        self._sock.settimeout(0.1)
        self.port = int(self._sock.getsockname()[1])

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                conn, _addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(1.0)
                data = bytearray()
                while b"\n" not in data:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data.extend(chunk)
                line = bytes(data).split(b"\n", 1)[0].strip()
                if not line:
                    continue
                request = json.loads(line.decode("utf-8"))
                self.requests.append(request)
                if request.get("token") != self.token:
                    response = {
                        "ok": False,
                        "code": "E_BRIDGE_UNAUTHORIZED",
                        "error": "invalid bridge token",
                    }
                else:
                    command = request.get("command")
                    if command == "ping":
                        response = {
                            "ok": True,
                            "data": {
                                "active_project": "/tmp/demo.fcsim.json",
                                "dirty": False,
                                "busy": "",
                                "staged_results": False,
                            },
                        }
                    elif command == "snapshot":
                        response = {
                            "ok": True,
                            "data": {
                                "available": True,
                                "dirty": True,
                                "path": "/tmp/demo.fcsim.json",
                                "signature": "sig",
                            },
                        }
                    elif command == "reload":
                        response = {"ok": True, "data": {"reloaded": True}}
                    elif command == "open":
                        response = {"ok": True, "data": {"opened": True}}
                    else:
                        response = {
                            "ok": False,
                            "code": "E_BRIDGE",
                            "error": "unknown command",
                        }
                conn.sendall(
                    json.dumps(response, ensure_ascii=False).encode("utf-8")
                    + b"\n"
                )

    def close(self) -> None:
        self._stop_event.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self.join(2.0)


def test_discovery_roundtrip_and_remove(tmp_path: Path) -> None:
    path = tmp_path / "bridge.json"
    write_discovery(
        bridge_info(port=1234, token="secret", pid=1, version="test"), path
    )
    info = read_discovery(path)
    assert info is not None
    assert info["port"] == 1234
    assert info["token"] == "secret"
    remove_discovery("wrong", path)
    assert path.is_file()
    remove_discovery("secret", path)
    assert not path.exists()


def test_client_status_and_commands(tmp_path: Path) -> None:
    server = FakeBridgeServer("secret")
    server.start()
    path = tmp_path / "bridge.json"
    write_discovery(bridge_info(port=server.port, token="secret"), path)
    try:
        client = GuiBridgeClient(path, timeout=1.0)
        status = client.status()
        assert status["connected"] is True
        assert status["active_project"].endswith("demo.fcsim.json")
        assert client.snapshot()["signature"] == "sig"
        assert client.reload_project("/tmp/demo.fcsim.json")["reloaded"] is True
        assert client.open_project("/tmp/demo.fcsim.json")["opened"] is True
        assert [item["command"] for item in server.requests] == [
            "ping",
            "snapshot",
            "reload",
            "open",
        ]
    finally:
        server.close()
        remove_discovery("secret", path)


def test_client_rejects_wrong_token(tmp_path: Path) -> None:
    server = FakeBridgeServer("secret")
    server.start()
    path = tmp_path / "bridge.json"
    write_discovery(bridge_info(port=server.port, token="wrong"), path)
    try:
        client = GuiBridgeClient(path, timeout=1.0)
        with pytest.raises(BridgeError) as exc:
            client.status()
        assert exc.value.code == "E_BRIDGE_UNAUTHORIZED"
    finally:
        server.close()
        remove_discovery("wrong", path)


def test_client_reports_missing_bridge(tmp_path: Path) -> None:
    client = GuiBridgeClient(tmp_path / "missing.json")
    with pytest.raises(BridgeError) as exc:
        client.status()
    assert exc.value.code == "E_BRIDGE_UNAVAILABLE"


def test_same_path_is_case_insensitive(tmp_path: Path) -> None:
    first = tmp_path / "Demo.fcsim.json"
    assert same_path(first, str(first).upper())
    assert not same_path(first, tmp_path / "other.fcsim.json")
