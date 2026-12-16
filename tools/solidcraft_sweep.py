"""Plan and run a Solidcraft parameter sweep through VisualopenEMS.

Safe default: without ``--run`` the command only validates the package and
prints the point list.  A real solver sweep needs ``--run`` and, unless
``--yes`` is given, an interactive confirmation.

Example::

    python tools/solidcraft_sweep.py --package handoff --out work/sweep \
        --project work/demo/demo.fcsim.json \
        --param L=10,12,14 --param W=5:9:2

    python tools/solidcraft_sweep.py ... --run
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.freecad_io.solidcraft_sweep import (  # noqa: E402
    default_solidcraft_cli,
    expand_parameter_grid,
    load_points_file,
    parse_parameter_values,
    plan_solidcraft_sweep,
    prepare_solidcraft_point,
    run_solidcraft_sweep,
    save_sweep_plan,
)
from app.models.project import Project  # noqa: E402
from app.settings import AppSettings  # noqa: E402


def _points_from_params(items: list[str] | None):
    if not items:
        return None
    columns: dict[str, list[float]] = {}
    for item in items:
        if "=" not in item:
            raise SystemExit(f"--param expects NAME=VALUE[,VALUE...], got {item!r}")
        name, values = item.split("=", 1)
        name = name.strip()
        if not name:
            raise SystemExit(f"--param has an empty name: {item!r}")
        if name in columns:
            raise SystemExit(f"--param {name!r} is specified twice")
        columns[name] = parse_parameter_values(values)
    grid = expand_parameter_grid(columns)
    return [
        (values, ", ".join(f"{key}={value:g}" for key, value in values.items()))
        for values in grid
    ]


def _print_points(plan) -> None:
    print(f"Design:  {plan.design}")
    print(f"Package: {plan.manifest_path}")
    print(f"Points:  {len(plan.points)}")
    names = list(plan.spec.parameters)
    header = "  ".join(f"{name:>12}" for name in names)
    print(f"#    {header}  status")
    for point in plan.points:
        values = "  ".join(
            f"{point.values.get(name, 0.0):>12.4g}" for name in names
        )
        print(f"{point.index + 1:<4} {values}  {point.status}")
    if plan.resumed:
        print(f"Resume:  {len(plan.resumed)} point(s) already complete")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, help="Snapshot handoff package")
    parser.add_argument("--out", required=True, help="Sweep work folder")
    parser.add_argument("--design", help="Solidcraft .sc design (default: source.design)")
    parser.add_argument("--project", help="Base VisualopenEMS .fcsim.json")
    parser.add_argument("--points", help="JSON/CSV point list")
    parser.add_argument(
        "--param",
        action="append",
        help="Grid dimension NAME=V1,V2 or NAME=START:STOP:STEP",
    )
    parser.add_argument("--solidcraft-cli", default=default_solidcraft_cli())
    parser.add_argument("--simulation-python", default="")
    parser.add_argument("--tolerance", type=float, default=0.0005)
    parser.add_argument("--collect-nf2ff", action="store_true")
    parser.add_argument("--collect-fields", action="store_true")
    parser.add_argument("--keep-going", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--setup-only", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--label", default="")
    args = parser.parse_args(argv)

    if args.points and args.param:
        parser.error("use either --points or --param, not both")
    if args.run and args.setup_only:
        parser.error("--run and --setup-only are mutually exclusive")
    if not args.points and not args.param:
        parser.error("pass --points or at least one --param")

    try:
        points = (
            load_points_file(args.points)
            if args.points
            else _points_from_params(args.param)
        )
        if not points:
            raise ValueError("the point list is empty")
        base_project = (
            Project.load(args.project)
            if args.project
            else Project.new_default("solidcraft-sweep")
        )
        plan = plan_solidcraft_sweep(
            args.package,
            args.out,
            points,
            design=args.design,
            cli=args.solidcraft_cli,
            tolerance=float(args.tolerance),
            collect_nf2ff=bool(args.collect_nf2ff),
            collect_fields=bool(args.collect_fields),
            stop_on_error=not bool(args.keep_going),
            resume=bool(args.resume),
        )
    except Exception as exc:  # noqa: BLE001 - command line report
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    plan_path = save_sweep_plan(plan, Path(args.out) / "sweep_plan.json")
    _print_points(plan)
    print(f"Plan:    {plan_path}")

    if not args.run and not args.setup_only:
        print("No solver started. Repeat with --run (and --yes for automation) "
              "or --setup-only.")
        return 0

    import_options = None
    if getattr(base_project, "solidcraft", None) is not None and base_project.solidcraft.source:
        import_options = base_project.solidcraft.import_options()

    if args.setup_only:
        failed = 0
        for point in plan.points:
            if point.status == "complete":
                continue
            try:
                script = prepare_solidcraft_point(
                    plan,
                    point,
                    base_project=base_project,
                    import_options=import_options,
                )
            except Exception as exc:  # noqa: BLE001 - report all points
                point.status = "failed"
                point.error = str(exc)
                failed += 1
                print(f"  [{point.index + 1}] {point.label}: FAILED: {exc}")
                continue
            point.status = "prepared"
            point.project_path = Path(point.work_dir) / "point_project.json"
            print(f"  [{point.index + 1}] {point.label}: prepared {script.name}")
        save_sweep_plan(plan, plan_path)
        print(f"Setup: {len(plan.points) - failed}/{len(plan.points)} point(s) ready")
        return 1 if failed else 0

    try:
        settings = AppSettings.load()
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: cannot load settings: {exc}", file=sys.stderr)
        return 2
    if args.simulation_python:
        settings.simulation_python = args.simulation_python
    python = Path(str(settings.simulation_python or "").strip())
    if not python.is_file():
        print(
            "ERROR: simulation Python not found: "
            f"{settings.simulation_python or '(empty)'}",
            file=sys.stderr,
        )
        return 2

    pending = sum(1 for point in plan.points if point.status != "complete")
    if pending == 0:
        print("All points are already complete; collecting results.")
    elif not args.yes:
        if not sys.stdin.isatty():
            print(
                f"ERROR: {pending} solver run(s) need confirmation; "
                "pass --yes in non-interactive use.",
                file=sys.stderr,
            )
            return 2
        answer = input(f"Run {pending} openEMS simulation(s)? [y/N] ").strip().lower()
        if answer not in {"y", "yes", "j", "ja"}:
            print("Cancelled.")
            return 2

    try:
        result = run_solidcraft_sweep(
            plan,
            base_project,
            settings,
            import_options=import_options,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: sweep failed: {exc}", file=sys.stderr)
        return 1

    print(f"Status:  {result['status']}")
    print(f"Results: {result['path']}")
    for key in ("csv", "plot", "summary_json", "report"):
        value = result.get(key)
        if value:
            print(f"  {key}: {value}")
    return 0 if result["status"] == "complete" else (2 if result["status"] == "partial" else 1)


if __name__ == "__main__":
    raise SystemExit(main())
