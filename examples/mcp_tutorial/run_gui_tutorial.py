"""Watchable MCP tutorial: drive the running GUI and watch every step.

Start VisualopenEMS first (or let this script start dist/VisualOpenEMS.exe),
then run:

    .venv-mcp\\Scripts\\python.exe examples\\mcp_tutorial\\run_gui_tutorial.py --reset

The script uses MCP for project creation/patching/results and the local live
bridge for the GUI actions: open, Build Mesh, Run Simulation, Commit staged
results and show Mesh/S-parameter tabs. The GUI must stay open while it runs.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[2]
TUTORIAL = Path(__file__).resolve().parent
PROJECT = TUTORIAL / "patch_2g45_gui"
PROJECT_FILE = PROJECT / "patch_2g45_gui.fcsim.json"
SERVER = ROOT / ".venv-mcp" / "Scripts" / "python.exe"
GUI_EXE = ROOT / "dist" / "VisualOpenEMS.exe"

sys.path.insert(0, str(ROOT))
from app.gui_bridge import BridgeError, GuiBridgeClient  # noqa: E402


def _payload(result) -> dict:
    if result.structuredContent is not None:
        return result.structuredContent
    return json.loads(result.content[0].text)


async def _call(session: ClientSession, name: str, args: dict) -> dict:
    result = _payload(await session.call_tool(name, args))
    if not result.get("ok"):
        raise RuntimeError(f"{name} failed: {json.dumps(result.get('error'), indent=2)}")
    return result


def _wait_for_bridge(client: GuiBridgeClient, timeout_s: float = 90.0) -> dict:
    deadline = time.monotonic() + max(1.0, timeout_s)
    last_error = ""
    while time.monotonic() < deadline:
        try:
            return client.status()
        except BridgeError as exc:
            last_error = str(exc)
        time.sleep(0.5)
    raise RuntimeError(
        "The VisualopenEMS GUI bridge did not appear. Start VisualopenEMS, "
        "open Settings -> MCP (AI control) and enable 'MCP server and GUI "
        "control' plus the live bridge (off by default). The red MCP ACTIVE "
        f"badge must be visible ({last_error})."
    )


def _start_gui(args: argparse.Namespace) -> subprocess.Popen | None:
    candidates = []
    if args.gui_exe:
        candidates.append(Path(args.gui_exe).expanduser())
    candidates.extend([ROOT / "VisualopenEMS.exe", GUI_EXE])
    exe = next((path for path in candidates if path.is_file()), None)
    if exe is None:
        print("GUI is not running and no executable was found.")
        print("Start VisualopenEMS normally, then run this script again.")
        return None
    print(f"Starting GUI: {exe}")
    return subprocess.Popen([str(exe)], cwd=str(exe.parent))


def _pause(args: argparse.Namespace, text: str) -> None:
    if args.pause > 0:
        time.sleep(args.pause)
    print(text, flush=True)


def _wait_until_idle(
    client: GuiBridgeClient,
    *,
    key: str,
    timeout_s: float,
    args: argparse.Namespace,
) -> dict:
    deadline = time.monotonic() + timeout_s
    last_print = 0.0
    while time.monotonic() < deadline:
        status = client.status()
        if status.get("busy") == "modal_dialog":
            raise RuntimeError(
                "The GUI has an open modal dialog; close it and retry."
            )
        if not bool(status.get(key)):
            return status
        now = time.monotonic()
        if now - last_print >= 10.0:
            print(f"  ... {key} still active", flush=True)
            last_print = now
        time.sleep(2.0)
    raise TimeoutError(f"GUI did not finish {key} within {timeout_s:.0f} s")


async def main(args: argparse.Namespace) -> int:
    client = GuiBridgeClient(timeout=15.0)
    gui_proc = None
    try:
        try:
            status = client.status()
        except BridgeError:
            gui_proc = _start_gui(args)
            if gui_proc is None:
                return 2
            status = _wait_for_bridge(client)
        print(
            "GUI connected:",
            status.get("active_project") or "(no project)",
            "| dirty:", status.get("dirty"),
        )
        if status.get("dirty"):
            print("The GUI has unsaved changes. Save or discard them first.")
            return 2

        if PROJECT.exists():
            if not args.reset:
                print(f"Project already exists: {PROJECT}")
                print("Pass --reset to recreate it.")
                return 2
            shutil.rmtree(PROJECT)

        params = StdioServerParameters(
            command=str(SERVER),
            args=[
                "-m", "app.mcp",
                "--allow-root", str(TUTORIAL),
                "--no-job-persistence",
                "--force",
            ],
            cwd=str(ROOT),
            env={**os.environ, "PYTHONPATH": str(ROOT)},
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()

                created = await _call(
                    session,
                    "voems_project_create",
                    {
                        "project_dir": str(PROJECT),
                        "name": "patch_2g45_gui",
                        "template": "patch",
                        "parameters": {
                            "f0": 2.45,
                            "bandwidth": 0.6,
                            "eps_r": 4.4,
                            "thickness": 1.6,
                            "patch_width": 38.0,
                            "patch_length": 29.0,
                            "feed_pos": -7.0,
                        },
                        "live": True,
                    },
                )
                print("Project created and opened in the GUI:")
                print(" ", created["data"]["project_path"])
                if client.status().get("dirty"):
                    saved = client.save_project()
                    if not saved.get("saved"):
                        raise RuntimeError(f"GUI could not save the new project: {saved}")
                    print("Initial GUI project saved.")
                _pause(args, "Watch the project in the 3D/Geometry view.")

                patched = await _call(
                    session,
                    "voems_project_patch",
                    {
                        "operations": [
                            {
                                "op": "set_sim",
                                "fields": {
                                    "end_criteria": 0.01,
                                    "max_timesteps": args.steps,
                                    # The 300-step demo is deliberately short.
                                    # Warn in the log instead of opening the
                                    # interactive pre-run dialog, which would
                                    # block the bridge-driven run.
                                    "run_check_mode": "warn",
                                },
                            }
                        ],
                        "dry_run": False,
                        "title": "GUI tutorial quick run",
                    },
                )
                print("Patch saved; GUI reloaded. Revision:", patched["revision"])
                _pause(args, "Watch the updated simulation settings.")

                built = client.build_mesh()
                if not built.get("started"):
                    raise RuntimeError(f"GUI mesh build refused: {built}")
                print("GUI Build Mesh started.")
                _wait_until_idle(
                    client, key="mesh_building", timeout_s=300, args=args
                )
                client.show_mesh()
                _pause(args, "Mesh finished; the Mesh Viewer is in front.")

                started = client.run_simulation()
                if not started.get("started"):
                    raise RuntimeError(f"GUI run refused: {started}")
                print("GUI Run Simulation started. Watch the log and progress.")
                _wait_until_idle(
                    client, key="simulation_running", timeout_s=1800, args=args
                )
                _pause(args, "Solver finished; committing the staged run.")

                committed = client.commit_run()
                if not committed.get("committed"):
                    raise RuntimeError(f"Commit refused: {committed}")
                run_id = str(committed["run_id"])
                print("Committed run:", run_id)
                client.show_results()
                _pause(args, "S-parameter viewer is in front.")

                summary = await _call(
                    session,
                    "voems_results_summary",
                    {
                        "path": str(PROJECT_FILE),
                        "run_id": run_id,
                        "include_nf2ff": True,
                    },
                )
                data = summary["data"]
                print("Summary:", data["verdict"], "-", data["headline"])
                if data.get("match"):
                    print(
                        "S11 min:",
                        round(data["match"]["s11_min_db"], 2),
                        "dB at",
                        data["match"]["s11_min_f_hz"] / 1e9,
                        "GHz",
                    )
                diagnosis = await _call(
                    session,
                    "voems_diagnose_run",
                    {"path": str(PROJECT_FILE), "run_id": run_id},
                )
                print("Diagnosis:", diagnosis["data"]["verdict"])
                for issue in diagnosis["data"]["issues"]:
                    print("  -", issue["code"], ":", issue["title"])
                export = await _call(
                    session,
                    "voems_results_export",
                    {
                        "path": str(PROJECT_FILE),
                        "run_id": run_id,
                        "format": "csv",
                    },
                )
                print("CSV export:", export["data"]["files"][0])
        print("GUI tutorial complete. The GUI stays open for inspection.")
        return 0
    finally:
        if gui_proc is not None and gui_proc.poll() is not None:
            print("GUI exited during the tutorial.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--reset", action="store_true", help="recreate patch_2g45_gui"
    )
    parser.add_argument(
        "--steps", type=int, default=300, help="solver timesteps (default 300)"
    )
    parser.add_argument(
        "--pause",
        type=float,
        default=1.0,
        help="seconds to pause between visible steps (default 1.0)",
    )
    parser.add_argument(
        "--gui-exe",
        default="",
        help="VisualopenEMS executable to start if the GUI is not running",
    )
    raise SystemExit(asyncio.run(main(parser.parse_args())))
