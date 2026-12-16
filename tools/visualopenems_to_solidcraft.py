"""Export a VisualopenEMS project as a parametric Solidcraft package.

Writes ``solidcraft_openems.json`` (geometry.mode = "primitive") and
``solidcraft_build.json`` (solid.box / solid.cylinder / solid.sphere commands).
Only box, cylinder and sphere primitives are exported; polygon/rotpoly/wire/
STL bodies are reported and skipped. Use File -> Export STEP for a full
geometry-only round-trip.

    python tools/visualopenems_to_solidcraft.py --project work/demo/demo.fcsim.json \
        --out work/demo/solidcraft_export
    solidcraft-cli run work/demo/solidcraft_export/solidcraft_build.json \
        --save work/demo/solidcraft_export/demo.sc
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.freecad_io.solidcraft_export import export_primitive_package  # noqa: E402
from app.models.project import Project  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="VisualopenEMS .fcsim.json")
    parser.add_argument("--out", required=True, help="Output folder")
    args = parser.parse_args(argv)
    project_path = Path(args.project)
    if not project_path.is_file():
        raise SystemExit(f"Project not found: {project_path}")
    project = Project.load(project_path)
    try:
        manifest, script, warnings, exported = export_primitive_package(
            project, args.out
        )
    except Exception as exc:  # noqa: BLE001 - CLI should print, not traceback
        raise SystemExit(f"Export failed: {exc}") from exc
    print(f"BUILT {manifest}")
    print(f"BUILT {script}")
    print(f"  bodies: {len(exported)}")
    print(f"  ports:  {len(project.ports)}")
    for warning in warnings:
        print(f"  WARNING: {warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
