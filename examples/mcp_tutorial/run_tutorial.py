"""Reproduce the MCP tutorial project over the real stdio MCP server.

Without ``--run`` the script stops after the mesh/setup build (fast). With
``--run`` it starts a short 300-timestep solver run and prints the result
summary, diagnosis and CSV export. The 300-step run is a demonstration, not a
fully converged antenna design.

Examples:

    .venv-mcp\\Scripts\\python.exe examples\\mcp_tutorial\\run_tutorial.py --reset
    .venv-mcp\\Scripts\\python.exe examples\\mcp_tutorial\\run_tutorial.py --reset --run
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[2]
TUTORIAL = Path(__file__).resolve().parent
PROJECT = TUTORIAL / "patch_2g45"
PROJECT_FILE = PROJECT / "patch_2g45.fcsim.json"
SERVER = ROOT / ".venv-mcp" / "Scripts" / "python.exe"


def _payload(result) -> dict:
    if result.structuredContent is not None:
        return result.structuredContent
    return json.loads(result.content[0].text)


async def _call(session: ClientSession, name: str, args: dict) -> dict:
    result = _payload(await session.call_tool(name, args))
    if not result.get("ok"):
        raise RuntimeError(f"{name} failed: {json.dumps(result.get('error'), indent=2)}")
    return result


async def main(args: argparse.Namespace) -> int:
    if PROJECT.exists():
        if not args.reset:
            print(f"Project already exists: {PROJECT}")
            print("Pass --reset to recreate it.")
            return 2
        shutil.rmtree(PROJECT)

    params = StdioServerParameters(
        command=str(SERVER),
        args=[
            "-m",
            "app.mcp",
            "--allow-root",
            str(TUTORIAL),
            "--no-job-persistence",
            "--no-gui-bridge",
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
                    "name": "patch_2g45",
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
                },
            )
            print("Project:", created["data"]["project_path"])
            print("Project ID:", created["project_id"])
            print("Revision:", created["revision"])
            print("Preflight:", created["data"]["preflight"]["ok"])

            operations = [
                {"op": "set_sim", "fields": {"end_criteria": 0.01}}
            ]
            preview = await _call(
                session,
                "voems_project_patch",
                {
                    "operations": operations,
                    "dry_run": True,
                    "title": "Faster tutorial stop criterion",
                },
            )
            print("Patch preview:")
            for line in preview["data"]["diff"]:
                print(" ", line)

            applied = await _call(
                session,
                "voems_project_patch",
                {
                    "operations": operations,
                    "dry_run": False,
                    "base_revision": preview["revision"],
                    "title": "Faster tutorial stop criterion",
                },
            )
            print("Patch applied. Revision:", applied["revision"])

            mesh = await _call(
                session,
                "voems_mesh_validate",
                {"level": "build", "include_suggestions": True},
            )
            timing = mesh["data"]["mesh"].get("timing") or {}
            print(
                "Mesh:",
                timing.get("cells_total"),
                "cells;",
                len(mesh["data"].get("suggestions", [])),
                "critical-cell suggestion(s)",
            )

            if not args.run:
                setup = await _call(
                    session,
                    "voems_simulation_run",
                    {
                        "confirm": True,
                        "mode": "setup_only",
                        "commit": True,
                        "label": "tutorial setup",
                    },
                )
                print("Setup build:", setup["data"]["run_dir"])
                print("CSX:", setup["data"]["csx_xml"])
                print("Cells:", setup["data"]["cells_total"])
                print("Use --run for a short 300-step solver run.")
                return 0

            started = await _call(
                session,
                "voems_simulation_run",
                {
                    "confirm": True,
                    "path": str(PROJECT_FILE),
                    "max_timesteps": args.steps,
                    "label": "MCP tutorial quick run",
                },
            )
            job_id = started["data"]["job_id"]
            print("Solver job:", job_id)

            status = None
            for _ in range(12):
                status = await _call(
                    session,
                    "voems_job_status",
                    {"job_id": job_id, "wait_s": 60, "include_log": False},
                )
                state = status["data"]["state"]
                print("  state:", state)
                if state in ("done", "failed", "cancelled"):
                    break
            if status is None or status["data"]["state"] != "done":
                print("Solver did not finish successfully:", status)
                return 1

            summary = await _call(
                session,
                "voems_results_summary",
                {"job_id": job_id, "include_nf2ff": True},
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
            print("Trust:", data["trust"], "| converged:", data["converged"])

            diagnosis = await _call(
                session,
                "voems_diagnose_run",
                {"job_id": job_id, "include_fixes": True},
            )
            print("Diagnosis:", diagnosis["data"]["verdict"])
            for issue in diagnosis["data"]["issues"]:
                print("  -", issue["code"], ":", issue["title"])

            export = await _call(
                session,
                "voems_results_export",
                {"job_id": job_id, "format": "csv"},
            )
            print("CSV export:", export["data"]["files"][0])
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--reset",
        action="store_true",
        help="delete and recreate examples/mcp_tutorial/patch_2g45",
    )
    parser.add_argument(
        "--run",
        action="store_true",
        help="run the 300-step solver demo instead of only the setup build",
    )
    parser.add_argument(
        "--steps",
        type=int,
        default=300,
        help="solver timesteps for --run (default: 300)",
    )
    raise SystemExit(asyncio.run(main(parser.parse_args())))
