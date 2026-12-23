"""Read and write VisualopenEMS ports inside a Solidcraft design.

Ports are stored in the design's metadata under ``com.visualopenems.ports``.
The exporter (``tools/solidcraft_export.py``) turns them into a normal handoff
manifest; VisualopenEMS does not need a new file format.

Examples::

    python tools/solidcraft_ports.py --design part.sc list-faces --body Plate
    python tools/solidcraft_ports.py --design part.sc add \
        --name p1 --type lumped --face "Plate|F1:+z" --face "Plate|F1:-z" \
        --excite --apply
    python tools/solidcraft_ports.py --design part.sc list
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.freecad_io.solidcraft_ports_meta import (  # noqa: E402
    PORTS_METADATA_FORMAT,
    PORTS_METADATA_KEY,
)

DEFAULT_CLI = Path(r"C:\Program Files\SolidCraft\solidcraft-cli.exe")
TYPES = ("lumped", "msl", "rect_waveguide", "circ_waveguide")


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
        raise RuntimeError(
            f"{' '.join(cmd[:4])} failed:\n{detail[-2000:]}"
        )
    return proc


def _metadata(cli: Path, design: Path) -> dict[str, Any]:
    proc = _run(
        [str(cli), "exec", "--in", str(design), "document.metadata", "{}"]
    )
    data = json.loads(proc.stdout)
    metadata = data.get("metadata") if isinstance(data, dict) else None
    return dict(metadata) if isinstance(metadata, dict) else {}


def _body_names(cli: Path, design: Path) -> list[str]:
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
    bodies = data.get("bodies") if isinstance(data, dict) else None
    names: list[str] = []
    for item in bodies or []:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, dict) and item.get("name"):
            names.append(str(item["name"]))
    return names


def _faces(cli: Path, design: Path, body: str) -> list[dict[str, Any]]:
    proc = _run(
        [
            str(cli),
            "exec",
            "--in",
            str(design),
            "model.faces",
            json.dumps({"body": body}),
        ]
    )
    data = json.loads(proc.stdout)
    raw = data.get("faces") if isinstance(data, dict) else None
    faces = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        faces.append({"body": body, **item})
    return faces


def _parse_face_refs(
    cli: Path, design: Path, items: list[str], body: str
) -> list[dict[str, str]]:
    refs: list[dict[str, str]] = []
    known = None
    for item in items:
        text = str(item or "").strip()
        if not text:
            continue
        if "|" in text:
            body_name, face_name = [part.strip() for part in text.split("|", 1)]
        else:
            body_name, face_name = body.strip(), text
            if not body_name:
                if known is None:
                    known = {
                        (str(face.get("name") or ""), str(face.get("body") or ""))
                        for body_name in _body_names(cli, design)
                        for face in _faces(cli, design, body_name)
                    }
                matches = [body_name for face_name0, body_name in known if face_name0 == face_name]
                if len(matches) != 1:
                    raise SystemExit(
                        f"--face {face_name!r} is ambiguous or unknown; "
                        "write BODY|FACE"
                    )
                body_name = matches[0]
        if not body_name:
            raise SystemExit("face reference needs a body; write BODY|FACE")
        refs.append({"body": body_name, "name": face_name})
    return refs


def _port_payload(args: argparse.Namespace, refs: list[dict[str, str]]) -> dict[str, Any]:
    port: dict[str, Any] = {
        "name": args.name,
        "type": args.type,
        "faces": refs,
        "resistance": float(args.resistance),
        "excite": bool(args.excite),
        "reverse": bool(args.reverse),
    }
    for key in (
        "prop_direction",
        "exc_direction",
        "wg_mode",
        "metal",
        "lumped_width",
        "sparam_ref_mode",
        "notes",
    ):
        value = getattr(args, key, None)
        if value not in (None, ""):
            port[key] = value
    for key in ("wg_a", "wg_b", "wg_radius", "sparam_ref_z0"):
        value = getattr(args, key, None)
        if value is not None:
            port[key] = float(value)
    return port


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--design", required=True)
    parser.add_argument("--solidcraft-cli", default=str(DEFAULT_CLI))
    parser.add_argument("--json", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    faces = sub.add_parser("list-faces", help="List named faces of a body")
    faces.add_argument("--body", required=True)

    list_parser = sub.add_parser("list", help="List ports in the design metadata")
    list_parser.add_argument("--raw", action="store_true", help="Print the whole metadata block")

    add = sub.add_parser("add", help="Add or replace a port")
    add.add_argument("--name", required=True)
    add.add_argument("--type", choices=TYPES, default="lumped")
    add.add_argument("--body", default="", help="Default body for bare face names")
    add.add_argument(
        "--face",
        action="append",
        default=[],
        help="BODY|FACE (repeat; two faces make a lumped port between centroids)",
    )
    add.add_argument("--resistance", type=float, default=50.0)
    add.add_argument("--excite", action="store_true")
    add.add_argument("--reverse", action="store_true")
    add.add_argument("--prop-direction", choices=("x", "y", "z"))
    add.add_argument("--exc-direction", choices=("x", "y", "z"))
    add.add_argument("--wg-a", type=float)
    add.add_argument("--wg-b", type=float)
    add.add_argument("--wg-radius", type=float)
    add.add_argument("--wg-mode")
    add.add_argument("--sparam-ref-mode", choices=("auto", "port", "fixed"))
    add.add_argument("--sparam-ref-z0", type=float)
    add.add_argument("--metal")
    add.add_argument("--lumped-width")
    add.add_argument("--notes")
    add.add_argument("--apply", action="store_true", help="Write the design")

    remove = sub.add_parser("remove", help="Remove a port")
    remove.add_argument("--name", required=True)
    remove.add_argument("--apply", action="store_true")

    clear = sub.add_parser("clear", help="Remove all design ports")
    clear.add_argument("--apply", action="store_true")

    args = parser.parse_args(argv)
    cli = Path(args.solidcraft_cli)
    design = Path(args.design)
    if not cli.is_file():
        raise SystemExit(f"solidcraft-cli not found: {cli}")
    if not design.is_file():
        raise SystemExit(f"Solidcraft design not found: {design}")

    if args.command == "list-faces":
        items = _faces(cli, design, args.body)
        if args.json:
            print(json.dumps(items, indent=2))
        else:
            print(f"Body: {args.body}")
            for face in items:
                surface = face.get("surface_type") or face.get("type") or "?"
                normal = face.get("plane_normal") or face.get("normal")
                print(
                    f"  {face.get('name') or face.get('index')}  {surface}  "
                    f"area={float(face.get('area', 0.0) or 0.0):.4g} mm²"
                    + (f"  normal={normal}" if normal else "")
                )
        return 0

    metadata = _metadata(cli, design)
    block = metadata.get(PORTS_METADATA_KEY)
    if not isinstance(block, dict):
        block = {}
    ports = block.get("ports")
    ports = [dict(item) for item in ports if isinstance(item, dict)] if isinstance(ports, list) else []

    if args.command == "list":
        if args.raw:
            print(json.dumps(metadata.get(PORTS_METADATA_KEY, {}), indent=2))
        elif args.json:
            print(json.dumps(ports, indent=2))
        else:
            for port in ports:
                refs = port.get("faces")
                faces_text = ", ".join(
                    f"{item.get('body')}|{item.get('name')}"
                    for item in (refs if isinstance(refs, list) else [])
                    if isinstance(item, dict)
                )
                if not faces_text:
                    faces_text = str(port.get("source_face") or "")
                print(
                    f"{port.get('name')}: {port.get('type', 'lumped')} "
                    f"R={port.get('resistance', 50)} "
                    f"excite={bool(port.get('excite', False))} "
                    f"faces=[{faces_text}]"
                )
        return 0

    if args.command == "add":
        refs = _parse_face_refs(cli, design, args.face, args.body)
        if not refs:
            raise SystemExit("add needs at least one --face BODY|FACE")
        port = _port_payload(args, refs)
        ports = [item for item in ports if str(item.get("name") or "").casefold() != port["name"].casefold()]
        ports.append(port)
    elif args.command == "remove":
        ports = [
            item
            for item in ports
            if str(item.get("name") or "").casefold() != args.name.casefold()
        ]
    else:
        ports = []

    new_block = {
        "format": PORTS_METADATA_FORMAT,
        "units": "mm",
        "ports": ports,
    }
    if args.command == "list":
        return 0
    if not args.apply:
        print(json.dumps({PORTS_METADATA_KEY: new_block}, indent=2))
        print("Dry run only. Repeat with --apply to write the design.")
        return 0
    payload = json.dumps(
        {"key": PORTS_METADATA_KEY, "value": new_block}, ensure_ascii=False
    )
    _run(
        [
            str(cli),
            "exec",
            "--in",
            str(design),
            "document.metadata.set",
            payload,
            "--save",
            str(design),
        ]
    )
    print(f"Wrote {len(ports)} port(s) to {PORTS_METADATA_KEY} in {design}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
