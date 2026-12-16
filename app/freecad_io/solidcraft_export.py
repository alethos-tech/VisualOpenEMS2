"""Export VisualopenEMS primitives as a parametric Solidcraft handoff.

The export is deliberately limited to primitives that Solidcraft can build
from numeric parameters: boxes, cylinders and spheres.  It writes

* ``solidcraft_openems.json`` - the same handoff manifest the importer reads,
  with ``geometry.mode = "primitive"`` and the CSX parameters in mm;
* ``solidcraft_build.json`` - a Solidcraft command script that rebuilds the
  bodies with ``solid.box`` / ``solid.cylinder`` / ``solid.sphere``.

Polygon, rotpoly, wire and STL primitives are not silently approximated; they
are listed as warnings and left out of the primitive manifest.  Use the STEP
export for a geometry-only round-trip of those.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.models.project import MaterialDef, Project, mm_per_unit

DEFAULT_IMPORT_ID_PREFIX = "visualopenems"


def _scale(project: Project) -> float:
    return mm_per_unit(str(project.mesh.drawing_unit or "mm"))


def _scaled(values, scale: float) -> list[float]:
    return [float(value) * scale for value in values]


def _param_name(body_index: int, suffix: str) -> str:
    return f"p{body_index}_{suffix}"


def primitive_from_project(prim: dict[str, Any], scale: float) -> dict[str, Any] | None:
    """Return a manifest primitive for a supported CSX primitive, else None."""
    kind = str(prim.get("kind") or "").lower()
    if kind == "box":
        return {
            "kind": "box",
            "start": _scaled(prim.get("start") or [0, 0, 0], scale),
            "stop": _scaled(prim.get("stop") or [0, 0, 0], scale),
        }
    if kind == "cylinder":
        return {
            "kind": "cylinder",
            "start": _scaled(prim.get("start") or [0, 0, 0], scale),
            "stop": _scaled(prim.get("stop") or [0, 0, 0], scale),
            "radius": float(prim.get("radius", 0.0) or 0.0) * scale,
        }
    if kind == "sphere":
        return {
            "kind": "sphere",
            "center": _scaled(prim.get("center") or [0, 0, 0], scale),
            "radius": float(prim.get("radius", 0.0) or 0.0) * scale,
        }
    if kind == "polygon":
        axis = str(prim.get("axis") or "z").lower()
        if axis not in {"x", "y", "z"}:
            return None
        points = prim.get("points") or []
        if len(points) < 3:
            return None
        return {
            "kind": "polygon",
            "axis": axis,
            "coord": float(prim.get("coord", 0.0) or 0.0) * scale,
            "points": [
                [float(point[0]) * scale, float(point[1]) * scale]
                for point in points
            ],
            "length": float(prim.get("length", 0.0) or 0.0) * scale,
        }
    return None


def _port_dict(port, scale: float) -> dict[str, Any]:
    def vec(values):
        return _scaled(values or [0, 0, 0], scale)

    out: dict[str, Any] = {
        "name": port.name,
        "type": port.type,
        "start": vec(port.start),
        "stop": vec(port.stop),
        "active": bool(getattr(port, "active", True)),
        "excite": bool(getattr(port, "excite_port", False)),
        "excite_phase_deg": float(getattr(port, "excite_phase_deg", 0.0) or 0.0),
        "reverse": bool(getattr(port, "reverse", False)),
        "resistance": float(getattr(port, "resistance", 50.0) or 50.0),
        "sparam_ref_mode": str(getattr(port, "sparam_ref_mode", "auto") or "auto"),
        "sparam_ref_z0": float(getattr(port, "sparam_ref_z0", 50.0) or 50.0),
    }
    for key in (
        "direction",
        "prop_direction",
        "exc_direction",
        "metal",
        "wg_mode",
        "coax_pec_material",
        "coax_dielectric_material",
    ):
        value = getattr(port, key, "")
        if value:
            out[key] = value
    for key in (
        "wg_a",
        "wg_b",
        "wg_radius",
        "coax_r_i",
        "coax_r_o",
        "coax_r_os",
        "strip_height",
        "cpw_gap",
    ):
        value = getattr(port, key, None)
        if value:
            out[key] = float(value) * scale
    if getattr(port, "wg_pol_ang", None):
        out["wg_pol_ang"] = float(port.wg_pol_ang)
    return out


def build_manifest(
    project: Project,
    primitives: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], list[str], list[dict[str, Any]]]:
    """Return ``(manifest, warnings, exported_bodies)``."""
    scale = _scale(project)
    warnings: list[str] = []
    bodies: list[dict[str, Any]] = []
    exported: list[dict[str, Any]] = []
    used_materials: set[str] = set()
    source_primitives = (
        list(primitives) if primitives is not None else list(project.primitives or [])
    )
    for prim in source_primitives:
        name = str(prim.get("name") or "").strip()
        if not name:
            continue
        primitive = primitive_from_project(prim, scale)
        if primitive is None:
            warnings.append(
                f"Primitive {name!r} ({prim.get('kind')}) is not a "
                "box/cylinder/sphere and was left out of the parametric export."
            )
            continue
        if primitive["kind"] == "cylinder" and (
            float(primitive.get("radius", 0.0) or 0.0) <= 0.0
            or primitive.get("start") == primitive.get("stop")
        ):
            warnings.append(
                f"Primitive {name!r} has no usable cylinder radius/length; skipped."
            )
            continue
        if primitive["kind"] == "sphere" and float(
            primitive.get("radius", 0.0) or 0.0
        ) <= 0.0:
            warnings.append(f"Primitive {name!r} has no usable sphere radius; skipped.")
            continue
        material = str(prim.get("material") or "copper")
        used_materials.add(material)
        body = {
            "name": name,
            "material": material,
            "representation": str(
                prim.get("solidcraft_representation")
                or prim.get("representation")
                or "solid"
            ),
            "primitive": primitive,
            "priority": int(prim.get("priority", 10) or 10),
        }
        bodies.append(body)
        exported.append(prim)
    if not bodies:
        raise ValueError(
            "No box/cylinder/sphere/polygon primitives to export. Use File -> "
            "Export STEP for meshes."
        )

    material_defs = []
    for name in sorted(used_materials):
        definition = next(
            (
                item
                for item in project.materials
                if item.name.casefold() == name.casefold()
            ),
            None,
        )
        if definition is None:
            definition = MaterialDef(name=name, kind="pec")
        kind = str(definition.kind or "pec")
        if kind not in {"pec", "dielectric", "conducting_sheet", "ignore"}:
            warnings.append(
                f"Material {definition.name!r} kind {kind!r} is not supported "
                "by the Solidcraft manifest; exported as PEC."
            )
            kind = "pec"
        entry: dict[str, Any] = {
            "name": definition.name,
            "kind": kind,
        }
        if definition.kind == "dielectric":
            entry.update(
                {
                    "epsilon": float(definition.epsilon),
                    "permeability": float(definition.permeability),
                    "kappa": float(definition.kappa),
                    "tand": float(definition.tand),
                }
            )
        elif definition.kind == "conducting_sheet":
            entry["kappa"] = float(definition.kappa)
        entry["color"] = list(definition.color)
        material_defs.append(entry)

    allowed_port_types = {
        "lumped",
        "msl",
        "rect_waveguide",
        "circ_waveguide",
        "coaxial",
        "stripline",
        "cpw",
        "curve",
    }
    manifest_ports: list[dict[str, Any]] = []
    for port in project.ports:
        if str(port.type) not in allowed_port_types:
            warnings.append(
                f"Port {port.name!r} type {port.type!r} is not supported by "
                "the Solidcraft manifest and was left out."
            )
            continue
        manifest_ports.append(_port_dict(port, scale))

    parameter_defs: dict[str, float] = {
        str(name): float(value)
        for name, value in project.variable_values().items()
    }
    for body_index, body in enumerate(bodies):
        primitive = body.get("primitive") or {}
        kind = str(primitive.get("kind") or "").lower()
        if kind == "box":
            start = [float(v) for v in primitive.get("start") or [0, 0, 0]]
            stop = [float(v) for v in primitive.get("stop") or [0, 0, 0]]
            parameter_defs[_param_name(body_index, "L")] = abs(stop[0] - start[0])
            parameter_defs[_param_name(body_index, "W")] = abs(stop[1] - start[1])
            parameter_defs[_param_name(body_index, "H")] = abs(stop[2] - start[2])
        elif kind == "cylinder":
            start = [float(v) for v in primitive.get("start") or [0, 0, 0]]
            stop = [float(v) for v in primitive.get("stop") or [0, 0, 0]]
            parameter_defs[_param_name(body_index, "R")] = float(
                primitive.get("radius", 0.0) or 0.0
            )
            parameter_defs[_param_name(body_index, "H")] = (
                sum((stop[i] - start[i]) ** 2 for i in range(3)) ** 0.5
            )
        elif kind == "sphere":
            parameter_defs[_param_name(body_index, "R")] = float(
                primitive.get("radius", 0.0) or 0.0
            )
        elif kind == "polygon":
            parameter_defs[_param_name(body_index, "T")] = float(
                primitive.get("length", 0.0) or 0.0
            )

    import_id = (
        f"{DEFAULT_IMPORT_ID_PREFIX}-{project.project_id[:8]}-"
        f"{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    )
    manifest = {
        "format": "solidcraft-openems-v1",
        "schema_version": 1,
        "source": {
            "design": project.name,
            "revision": "",
            "snapshot_schema": 0,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "import_id": import_id,
        },
        "units": {"geometry": "mm", "frequency": "Hz"},
        "parameters": parameter_defs,
        "materials": material_defs,
        "geometry": {"mode": "primitive"},
        "bodies": bodies,
        "ports": manifest_ports,
        "frequency": {
            "start_hz": float(project.mesh.start_frequency),
            "stop_hz": float(project.mesh.stop_frequency),
        },
        "boundaries": {
            "xmin": project.boundary.xmin,
            "xmax": project.boundary.xmax,
            "ymin": project.boundary.ymin,
            "ymax": project.boundary.ymax,
            "zmin": project.boundary.zmin,
            "zmax": project.boundary.zmax,
            "pml_size": int(project.boundary.pml_size),
            "air_margin_mm": list(project.boundary.air_margin),
        },
        "mesh": {
            "preset": project.mesh.preset,
            "cells_per_wavelength": project.mesh.cells_per_wavelength,
        },
        "options": {
            "import_mode": "merge",
            "replace_ports": False,
            "unmapped_material": "error",
            "infer_materials": False,
            "allow_missing_bodies": False,
            "require_excitation": True,
            "max_triangles_per_body": 2_000_000,
            "sheet_thickness_mm": 0.1,
            "use_primitives": True,
            "copy_geometry_into_project": True,
        },
        "warnings": warnings,
    }
    if project.mesh.min_cellsize:
        manifest["mesh"]["min_cellsize_mm"] = float(project.mesh.min_cellsize)
    if project.mesh.max_cellsize:
        manifest["mesh"]["max_cellsize_mm"] = float(project.mesh.max_cellsize)
    target = getattr(project.mesh, "target_frequency", None)
    if target:
        manifest["frequency"]["target_hz"] = float(target)
    return manifest, warnings, exported


def build_script(manifest: dict[str, Any]) -> dict[str, Any]:
    """Build a Solidcraft command script from a primitive manifest."""
    commands: list[dict[str, Any]] = []
    for name, value in (manifest.get("parameters") or {}).items():
        commands.append(
            {
                "command": "parameters.add",
                "params": {
                    "name": str(name),
                    "expression": f"{float(value):.12g} mm",
                },
            }
        )
    for body_index, body in enumerate(manifest.get("bodies") or []):
        primitive = body.get("primitive")
        if not isinstance(primitive, dict):
            continue
        kind = str(primitive.get("kind") or "").lower()
        name = str(body.get("name") or "")
        if kind == "box":
            start = [float(v) for v in primitive.get("start") or [0, 0, 0]]
            stop = [float(v) for v in primitive.get("stop") or [0, 0, 0]]
            corner = [min(start[i], stop[i]) for i in range(3)]
            commands.append(
                {
                    "command": "solid.box",
                    "params": {
                        "length": _param_name(body_index, "L"),
                        "width": _param_name(body_index, "W"),
                        "height": _param_name(body_index, "H"),
                        "corner": corner,
                        "body_name": name,
                    },
                }
            )
        elif kind == "cylinder":
            start = [float(v) for v in primitive.get("start") or [0, 0, 0]]
            stop = [float(v) for v in primitive.get("stop") or [0, 0, 0]]
            axis = [stop[i] - start[i] for i in range(3)]
            length = sum(v * v for v in axis) ** 0.5
            if length <= 0.0:
                continue
            unit = [v / length for v in axis]
            commands.append(
                {
                    "command": "solid.cylinder",
                    "params": {
                        "radius": _param_name(body_index, "R"),
                        "height": _param_name(body_index, "H"),
                        "base": start,
                        "axis": unit,
                        "body_name": name,
                    },
                }
            )
        elif kind == "sphere":
            commands.append(
                {
                    "command": "solid.sphere",
                    "params": {
                        "radius": _param_name(body_index, "R"),
                        "center": [float(v) for v in primitive.get("center") or [0, 0, 0]],
                        "body_name": name,
                    },
                }
            )
        elif kind == "polygon":
            length = float(primitive.get("length", 0.0) or 0.0)
            if length <= 0.0:
                continue  # zero-thickness sheet: no Surface command yet
            axis = str(primitive.get("axis") or "z").lower()
            coord = float(primitive.get("coord", 0.0) or 0.0)
            if axis == "x":
                origin = [coord, 0.0, 0.0]
                x_dir, y_dir = [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]
            elif axis == "y":
                origin = [0.0, coord, 0.0]
                x_dir, y_dir = [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]
            else:
                origin = [0.0, 0.0, coord]
                x_dir, y_dir = [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]
            sketch_name = f"Poly_{body_index}_{name}".replace(" ", "_")
            commands.extend(
                [
                    {
                        "command": "sketch.create",
                        "params": {
                            "plane": {
                                "origin": origin,
                                "x_dir": x_dir,
                                "y_dir": y_dir,
                            },
                            "name": sketch_name,
                        },
                    },
                    {
                        "command": "sketch.line",
                        "params": {
                            "points": [
                                [float(point[0]), float(point[1])]
                                for point in primitive.get("points") or []
                            ],
                            "closed": True,
                        },
                    },
                    {"command": "sketch.finish", "params": {}},
                    {
                        "command": "solid.extrude",
                        "params": {
                            "distance": _param_name(body_index, "T"),
                            "body_name": name,
                            "name": f"Extrude_{body_index}_{name}".replace(" ", "_"),
                        },
                    },
                ]
            )
    return {"commands": commands}


def export_primitive_package(
    project: Project,
    out_dir: Path | str,
    primitives: list[dict[str, Any]] | None = None,
) -> tuple[Path, Path, list[str], list[dict[str, Any]]]:
    """Write manifest + Solidcraft build script into ``out_dir``."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    manifest, warnings, exported = build_manifest(project, primitives)
    for body in manifest.get("bodies") or []:
        primitive = body.get("primitive")
        if (
            isinstance(primitive, dict)
            and str(primitive.get("kind") or "").lower() == "polygon"
            and float(primitive.get("length", 0.0) or 0.0) <= 0.0
        ):
            warnings.append(
                f"Polygon {body.get('name')!r} is a zero-thickness sheet; it is "
                "in the manifest but not in solidcraft_build.json."
            )
    manifest_path = out / "solidcraft_openems.json"
    script_path = out / "solidcraft_build.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    script_path.write_text(
        json.dumps(build_script(manifest), indent=2), encoding="utf-8"
    )
    return manifest_path, script_path, warnings, exported
