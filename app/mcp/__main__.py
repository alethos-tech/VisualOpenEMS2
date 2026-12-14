"""Command line entry point for ``python -m app.mcp``."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from app.gui_bridge import GuiBridgeClient
from app.mcp import __version__
from app.mcp.jobs import JobManager, default_job_state_dir
from app.mcp.service import McpService
from app.mcp.session import SessionError, SessionManager
from app.mcp.stdio_guard import redirect_stdout_to_stderr


def mcp_enabled_in_settings() -> bool:
    """Read the GUI's MCP master switch; fail closed when unreadable."""
    try:
        from app.settings import AppSettings

        return bool(getattr(AppSettings.load(), "mcp_enabled", False))
    except Exception:  # noqa: BLE001 - never start MCP on an unknown state
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.mcp",
        description=(
            "Headless Model Context Protocol server for VisualopenEMS "
            "(prototype)."
        ),
    )
    parser.add_argument(
        "--allow-root",
        action="append",
        default=[],
        metavar="DIR",
        help=(
            "Folder the server may read and write. Repeat for several roots. "
            "Defaults to the current working directory."
        ),
    )
    parser.add_argument(
        "--project",
        default=None,
        metavar="FILE",
        help="Optional .fcsim.json project to open as the active project.",
    )
    parser.add_argument(
        "--job-dir",
        default=None,
        metavar="DIR",
        help=(
            "Folder for persistent job records. Default: "
            "%%LOCALAPPDATA%%\\VisualOpenEMS\\mcp-jobs (or "
            "~/.local/state/visualopenems/mcp-jobs)."
        ),
    )
    parser.add_argument(
        "--no-job-persistence",
        action="store_true",
        help="Keep jobs in memory only; job IDs are lost on restart.",
    )
    parser.add_argument(
        "--no-gui-bridge",
        action="store_true",
        help="Do not look for a running VisualopenEMS GUI live bridge.",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "http", "sse"],
        default="stdio",
        help=(
            "MCP transport. stdio is the default; http uses streamable HTTP "
            "at /mcp, sse uses /sse. HTTP/SSE have no built-in authentication."
        ),
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind address for http/sse (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Port for http/sse (default: 8000).",
    )
    parser.add_argument(
        "--log-level",
        default="WARNING",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="Log level for stderr (default: WARNING).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help=(
            "Start even when MCP is disabled in VisualopenEMS Settings -> MCP "
            "(AI control). Intended for development and the shipped tutorials; "
            "normal use must enable MCP in the GUI first."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"visualopenems-mcp {__version__}",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        stream=sys.stderr,
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if not args.force and not mcp_enabled_in_settings():
        print(
            "visualopenems-mcp: MCP is disabled. Enable it in VisualopenEMS "
            "-> Settings -> MCP (AI control), or pass --force for a one-off "
            "development session.",
            file=sys.stderr,
        )
        return 3

    roots = [Path(item) for item in args.allow_root] or [Path.cwd()]
    manager = SessionManager(roots)
    if args.project:
        try:
            path, _project = manager.load(args.project)
        except SessionError as exc:
            print(f"visualopenems-mcp: {exc}", file=sys.stderr)
            return 2
        print(f"visualopenems-mcp: active project {path}", file=sys.stderr)

    try:
        from app.mcp.server import build_server
    except ModuleNotFoundError as exc:
        if exc.name and (exc.name == "mcp" or exc.name.startswith("mcp.")):
            print(
                "visualopenems-mcp: the MCP SDK is not installed in this "
                "interpreter. Use .venv-mcp (see requirements-mcp.txt).",
                file=sys.stderr,
            )
            return 2
        raise

    job_state_dir = None
    if not args.no_job_persistence:
        job_state_dir = (
            Path(args.job_dir).expanduser()
            if args.job_dir
            else default_job_state_dir()
        )
    bridge = None if args.no_gui_bridge else GuiBridgeClient()
    service = McpService(
        manager,
        jobs=JobManager(state_dir=job_state_dir),
        bridge=bridge,
    )
    server = build_server(service, host=args.host, port=args.port)
    redirect_stdout_to_stderr()
    if args.transport != "stdio":
        logging.warning(
            "MCP %s transport has no authentication; keep --host on "
            "127.0.0.1 or use a trusted tunnel.",
            args.transport,
        )
    transport = {
        "stdio": "stdio",
        "http": "streamable-http",
        "sse": "sse",
    }[args.transport]
    try:
        server.run(transport=transport)
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
