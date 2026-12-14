"""Keep library ``print`` output away from the MCP stdout transport."""

from __future__ import annotations

import sys
from typing import Any


class _StdoutProxy:
    """Text writes go to stderr; ``.buffer`` stays the real stdout stream.

    The MCP stdio transport writes JSON-RPC through ``sys.stdout.buffer``.
    Libraries in this project use ``print()`` for diagnostics, which would
    otherwise corrupt the protocol.  The proxy redirects text writes while
    delegating attribute access (notably ``buffer``) to the real stdout.
    """

    def __init__(self, real: Any, error: Any) -> None:
        self._real = real
        self._error = error

    def write(self, text: str) -> int:
        return self._error.write(text)

    def flush(self) -> None:
        self._error.flush()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


def redirect_stdout_to_stderr() -> None:
    """Install the proxy once, before the MCP server starts."""
    if isinstance(sys.stdout, _StdoutProxy):
        return
    sys.stdout = _StdoutProxy(sys.stdout, sys.stderr)
