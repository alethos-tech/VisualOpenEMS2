"""Export a Solidcraft design as a VisualopenEMS handoff package.

Examples
--------

Snapshot (recommended; one JSON with bodies, materials and parameters)::

    python tools/solidcraft_export.py --design part.sc --out handoff \
        --mode snapshot --param width=30 --materials-json em_materials.json \
        --ports-json ports.json

STEP (fallback; tessellated by FreeCADCmd in VisualopenEMS)::

    python tools/solidcraft_export.py --design part.sc --out handoff --mode step

STL (one file per body; body names from ``--bodies`` or Solidcraft)::

    python tools/solidcraft_export.py --design part.sc --out handoff --mode stl \
        --bodies Body1,Body2 --materials-json em_materials.json --ports-json ports.json

The manifest is written as ``solidcraft_openems.json``.  EM materials are
deliberately supplied by the caller: Solidcraft's physical materials do not
carry epsilon/tan-delta.  Ports may come from ``--ports-json`` or from the
design itself (``com.visualopenems.ports`` metadata or ``PORT_*`` marker
bodies); design ports are resolved from the current snapshot faces.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.freecad_io.solidcraft_faces import snapshot_faces  # noqa: E402
from app.freecad_io.solidcraft_ports_meta import (  # noqa: E402
    is_port_marker_name,
    merge_ports,
    metadata_has_ports,
    ports_from_marker_bodies,
    ports_from_metadata,
)
DEFAULT_CLI = Path(r"C:\Program Files\SolidCraft\solidcraft-cli.exe")
DEFAULT_MATERIAL = {"name": "PEC", "kind": "pec"}


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"{' '.join(cmd[:3])} failed:\n{detail[-2000:]}")
    return proc


def _load_json(path: str | None) -> Any:
    if not path:
        return None
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _parse_params(items: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise SystemExit(f"--param expects NAME=VALUE, got {item!r}")
        name, value = item.split("=", 1)
        if not name.strip():
            raise SystemExit(f"--param has an empty name: {item!r}")
        out[name.strip()] = value.strip()
    return out


def _version(cli: Path) -> str:
    try:
        proc = _run([str(cli), "--version"])
        text = (proc.stdout or "").strip().splitlines()
        return text[0].replace("solidcraft-cli", "").strip() if text else ""
    except Exception:  # noqa: BLE001
        return ""


def _design_metadata(cli: Path, design: Path) -> tuple[dict[str, Any] | None, str]:
    try:
        proc = _run(
            [
                str(cli),
                "exec",
                "--in",
                str(design),
                "document.metadata",
                "{}",
            ]
        )
        data = json.loads(proc.stdout)
    except Exception as exc:  # noqa: BLE001 - older CLI or empty design
        return None, str(exc)
    metadata = data.get("metadata") if isinstance(data, dict) else None
    if not isinstance(metadata, dict):
        return {}, ""
    return dict(metadata), ""


def _inspect_body_names(cli: Path, design: Path) -> list[str]:
    try:
        proc = _run(
            [
                str(cli),
                "exec",
                "--in",
                str(design),
                "document.inspect",
                json.dumps({"bodies": "names", "measure": False, "timeline": False}),
            ]
        )
        data = json.loads(proc.stdout)
    except Exception:  # noqa: BLE001
        return []
    bodies = data.get("bodies") if isinstance(data, dict) else None
    names: list[str] = []
    for item in bodies or []:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, dict) and item.get("name"):
            names.append(str(item["name"]))
    return names


def _snapshot_body_metadata(snapshot_path: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(snapshot_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    out: list[dict[str, Any]] = []
    for body in data.get("bodies") or []:
        if isinstance(body, dict) and body.get("name"):
            out.append(
                {
                    "name": str(body["name"]),
                    "solidcraft_material": body.get("material"),
                    "representation": "auto",
                }
            )
    return out


def _body_entries(
    cli: Path,
    design: Path,
    *,
    mode: str,
    snapshot_path: Path | None,
    bodies_arg: str | None,
    bodies_json: str | None,
) -> list[dict[str, Any]]:
    raw = _load_json(bodies_json)
    if raw is not None:
        if not isinstance(raw, list):
            raise SystemExit("--bodies-json must contain a list.")
        return [dict(item) if isinstance(item, dict) else {"name": str(item)} for item in raw]
    if mode == "snapshot" and snapshot_path is not None:
        entries = _snapshot_body_metadata(snapshot_path)
        if entries:
            return entries
    names = [item.strip() for item in (bodies_arg or "").split(",") if item.strip()]
    if not names:
        names = _inspect_body_names(cli, design)
    if not names:
        raise SystemExit(
            "No body names found. Pass --bodies Name1,Name2 or --bodies-json."
        )
    return [{"name": name, "representation": "auto"} for name in names]


def _write_manifest(
    *,
    out_dir: Path,
    design: Path,
    mode: str,
    bodies: list[dict[str, Any]],
    materials: list[dict[str, Any]],
    ports: list[dict[str, Any]],
    params: dict[str, str],
    version: str,
    import_id: str,
    snapshot_path: Path | None = None,
    step_path: Path | None = None,
) -> Path:
    geometry: dict[str, Any] = {"mode": mode}
    if snapshot_path is not None:
        geometry["snapshot"] = snapshot_path.relative_to(out_dir).as_posix()
    if step_path is not None:
        geometry["step"] = step_path.relative_to(out_dir).as_posix()
    manifest = {
        "format": "solidcraft-openems-v1",
        "schema_version": 1,
        "source": {
            "design": str(design),
            "revision": "",
            "solidcraft_version": version,
            "snapshot_schema": 1 if mode == "snapshot" else 0,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "import_id": import_id,
        },
        "units": {"geometry": "mm", "frequency": "Hz"},
        "parameters": params,
        "materials": materials,
        "geometry": geometry,
        "bodies": bodies,
        "ports": ports,
        "options": {
            "import_mode": "merge",
            "replace_ports": False,
            "unmapped_material": "error",
            "infer_materials": False,
            "allow_missing_bodies": False,
            "require_excitation": True,
            "max_triangles_per_body": 2_000_000,
            "sheet_thickness_mm": 0.1,
            "copy_geometry_into_project": True,
        },
    }
    path = out_dir / "solidcraft_openems.json"
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--design", required=True, help="Solidcraft .sc/.solidcraft design")
    parser.add_argument("--out", required=True, help="Handoff package folder")
    parser.add_argument(
        "--mode",
        choices=("snapshot", "step", "stl"),
        default="snapshot",
        help="Geometry export mode (default: snapshot)",
    )
    parser.add_argument("--solidcraft-cli", default=str(DEFAULT_CLI))
    parser.add_argument("--param", action="append", help="Parameter override NAME=VALUE")
    parser.add_argument("--bodies", help="Comma-separated body names (STL/STEP)")
    parser.add_argument("--bodies-json", help="JSON list of body entries")
    parser.add_argument("--materials-json", help="JSON list of EM material definitions")
    parser.add_argument("--ports-json", help="JSON list of VisualopenEMS port definitions")
    parser.add_argument(
        "--no-design-ports",
        action="store_true",
        help="Ignore com.visualopenems.ports metadata and PORT_* marker bodies",
    )
    parser.add_argument("--quality", default="fine", choices=("standard", "fine", "finest"))
    parser.add_argument(
        "--tolerance",
        type=float,
        default=0.0005,
        help="Relative snapshot tolerance (default 5e-4)",
    )
    parser.add_argument("--import-id", default="", help="Stable id for re-import")
    args = parser.parse_args(argv)

    cli = Path(args.solidcraft_cli)
    design = Path(args.design)
    out_dir = Path(args.out)
    if not cli.is_file():
        raise SystemExit(f"solidcraft-cli not found: {cli}")
    if not design.is_file():
        raise SystemExit(f"Solidcraft design not found: {design}")
    out_dir.mkdir(parents=True, exist_ok=True)
    params = _parse_params(args.param)
    param_args: list[str] = []
    for name, value in params.items():
        param_args.extend(["--param", f"{name}={value}"])

    snapshot_path: Path | None = None
    step_path: Path | None = None
    if args.mode == "snapshot":
        snapshot_path = out_dir / "model.json"
        _run(
            [
                str(cli),
                "export-snapshot",
                str(design),
                "--out",
                str(snapshot_path),
                "--relative-tolerance",
                str(args.tolerance),
                *param_args,
            ]
        )
    elif args.mode == "step":
        step_path = out_dir / "model.step"
        _run(
            [
                str(cli),
                "run",
                str(design),
                "--out",
                str(step_path),
                "--quality",
                args.quality,
                *param_args,
            ]
        )

    bodies = _body_entries(
        cli,
        design,
        mode=args.mode,
        snapshot_path=snapshot_path,
        bodies_arg=args.bodies,
        bodies_json=args.bodies_json,
    )

    snapshot_data: dict[str, Any] | None = None
    faces: list[dict[str, Any]] = []
    if snapshot_path is not None and snapshot_path.is_file():
        try:
            loaded = json.loads(snapshot_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                snapshot_data = loaded
                faces = snapshot_faces(loaded)
        except Exception as exc:  # noqa: BLE001 - report, keep exporting
            print(f"WARNING: cannot read snapshot faces: {exc}", file=sys.stderr)

    design_ports: list[dict[str, Any]] = []
    port_warnings: list[str] = []
    excluded_bodies: set[str] = set()
    metadata: dict[str, Any] | None = None
    if not args.no_design_ports:
        metadata, metadata_error = _design_metadata(cli, design)
        if metadata_error:
            port_warnings.append(
                f"Solidcraft design metadata not read: {metadata_error}"
            )
        if snapshot_data is not None:
            marker_ports, excluded_bodies, marker_warnings = (
                ports_from_marker_bodies(snapshot_data, faces)
            )
            if metadata_has_ports(metadata):
                metadata_ports, metadata_warnings = ports_from_metadata(
                    metadata or {}, faces
                )
                # Metadata is explicit and wins over a same-named marker.
                design_ports.extend(metadata_ports)
                port_warnings.extend(metadata_warnings)
            design_ports.extend(marker_ports)
            port_warnings.extend(marker_warnings)
            design_ports, merge_warnings = merge_ports(design_ports)
            port_warnings.extend(merge_warnings)
        else:
            marker_names = {
                str(body.get("name") or "")
                for body in bodies
                if is_port_marker_name(str(body.get("name") or ""))
            }
            excluded_bodies = {name.casefold() for name in marker_names if name}
            if marker_names:
                port_warnings.append(
                    "PORT_* marker bodies need --mode snapshot for port geometry; "
                    "they were excluded but no ports were derived"
                )
            if metadata_has_ports(metadata):
                port_warnings.append(
                    "Solidcraft design ports need --mode snapshot; ignored"
                )

    if excluded_bodies:
        bodies = [
            body
            for body in bodies
            if str(body.get("name") or "").casefold() not in excluded_bodies
        ]
    if not bodies:
        raise SystemExit(
            "No EM bodies left after excluding PORT_* marker bodies."
        )

    if args.mode == "stl":
        stl_dir = out_dir / "stl"
        stl_dir.mkdir(exist_ok=True)
        for body in bodies:
            name = str(body.get("name") or "").strip()
            if not name:
                continue
            target = stl_dir / f"{name}.stl"
            _run(
                [
                    str(cli),
                    "exec",
                    "--in",
                    str(design),
                    "file.export_stl",
                    json.dumps(
                        {"path": str(target), "bodies": [name], "quality": args.quality}
                    ),
                ]
            )
            body["mesh"] = target.relative_to(out_dir).as_posix()
    materials = _load_json(args.materials_json)
    if materials is None:
        sources = sorted(
            {
                str(body.get("solidcraft_material")).strip()
                for body in bodies
                if body.get("solidcraft_material")
            }
        )
        materials = [{"name": "PEC", "kind": "pec"}]
        if sources:
            materials[0]["source"] = sources
    if not isinstance(materials, list):
        raise SystemExit("--materials-json must contain a list.")
    if len(materials) == 1:
        default_name = str(materials[0].get("name") or "").strip()
        if default_name:
            for body in bodies:
                if not body.get("material") and not body.get("solidcraft_material"):
                    body["material"] = default_name
    if args.ports_json:
        ports = _load_json(args.ports_json)
        if ports is None:
            ports = []
        if not isinstance(ports, list):
            raise SystemExit("--ports-json must contain a list.")
        if design_ports:
            port_warnings.append(
                "--ports-json overrides the ports stored in the Solidcraft design"
            )
    else:
        ports = design_ports
    for warning in port_warnings:
        print(f"WARNING: {warning}", file=sys.stderr)

    import_id = args.import_id or f"{design.stem}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    manifest = _write_manifest(
        out_dir=out_dir,
        design=design,
        mode=args.mode,
        bodies=bodies,
        materials=materials,
        ports=ports,
        params=params,
        version=_version(cli),
        import_id=import_id,
        snapshot_path=snapshot_path,
        step_path=step_path,
    )
    print(f"BUILT {manifest}")
    print(f"  geometry: {args.mode}")
    print(f"  bodies:   {len(bodies)}")
    print(f"  ports:    {len(ports)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
