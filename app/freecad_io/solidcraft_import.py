"""Import a Solidcraft handoff package into a VisualopenEMS project.

The package is a manifest (``solidcraft_openems.json``) plus one of:

* ``geometry.mode = "stl"``      one STL per body,
* ``geometry.mode = "snapshot"`` one Solidcraft exchange snapshot (schema 1),
* ``geometry.mode = "step"``     one STEP file, tessellated by FreeCADCmd.

The manifest is deliberately independent of Solidcraft's native ``.sc``
format.  It carries the EM intent that CAD cannot: material roles, ports,
frequency, boundaries and mesh hints.  See
``docs/SOLIDCRAFT_INTEGRATION_PLAN_DE.md`` and the JSON schema next to it.
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from app.csxcad_builder.triangle_mesh import write_binary_stl
from app.freecad_io.freecad_mesh import (
    CadMeshObject,
    load_stl_or_obj_triangles,
    tessellate_cad_to_meshes,
)
from app.freecad_io.solidcraft_faces import snapshot_faces
from app.models.port_specs import validate_port
from app.models.project import (
    GeomAssignment,
    GeometryFile,
    MaterialDef,
    PortDef,
    Project,
)

SOLIDCRAFT_FORMAT = "solidcraft-openems-v1"
SOLIDCRAFT_SCHEMA_VERSION = 1
SOLIDCRAFT_MANIFEST_NAMES = (
    "solidcraft_openems.json",
    "solidcraft_manifest.json",
    "manifest.json",
)
BOUNDARY_SIDES = ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax")
BOUNDARY_KINDS = {"PEC", "PMC", "MUR", "PML"}
MATERIAL_KINDS = {"pec", "dielectric", "conducting_sheet", "ignore"}
PORT_TYPES = {
    "lumped",
    "msl",
    "rect_waveguide",
    "circ_waveguide",
    "coaxial",
    "stripline",
    "cpw",
    "curve",
}
MESH_PRESETS = {"low", "medium", "high", "very_high", "extreme", "custom"}

_METAL_TOKENS = (
    "aluminum",
    "aluminium",
    "copper",
    "gold",
    "silver",
    "brass",
    "bronze",
    "steel",
    "iron",
    "nickel",
    "tin",
    "pec",
)

_DEFAULT_COLORS = {
    "pec": (0.85, 0.55, 0.2, 1.0),
    "dielectric": (0.2, 0.45, 0.8, 0.75),
    "conducting_sheet": (0.9, 0.7, 0.2, 1.0),
    "ignore": (0.5, 0.5, 0.5, 0.5),
}


@dataclass
class SolidcraftImportOptions:
    """Import behaviour; mirrored by the project's :class:`SolidcraftSpec`."""

    import_mode: str = "merge"  # merge|replace_geometry|replace_all
    replace_ports: bool = False
    unmapped_material: str = "error"  # error|ignore|<material name>
    infer_materials: bool = False
    allow_missing_bodies: bool = False
    require_excitation: bool = True
    max_triangles_per_body: int = 2_000_000
    sheet_thickness_mm: float = 0.1
    use_primitives: bool = True
    #: Solidcraft material name -> target VisualopenEMS material name
    material_map: dict[str, str] = field(default_factory=dict)
    #: Ports created from snapshot faces in the import dialog.  They are merged
    #: with the manifest ports and kept with the project for re-imports.
    extra_ports: list[dict[str, Any]] = field(default_factory=list)
    copy_geometry_into_project: bool = True
    target_unit: str = "mm"
    linear_deflection: float = 0.15


@dataclass
class SolidcraftInspection:
    """Normalized manifest, before a project is changed."""

    source_path: str = ""
    root: str = ""
    manifest_path: str = ""
    format: str = SOLIDCRAFT_FORMAT
    schema_version: int = SOLIDCRAFT_SCHEMA_VERSION
    source: dict[str, Any] = field(default_factory=dict)
    geometry: dict[str, Any] = field(default_factory=dict)
    bodies: list[dict[str, Any]] = field(default_factory=list)
    materials: list[dict[str, Any]] = field(default_factory=list)
    ports: list[dict[str, Any]] = field(default_factory=list)
    features: list[dict[str, Any]] = field(default_factory=list)
    #: Named snapshot faces with area, centroid, bounds and surface type.
    faces: list[dict[str, Any]] = field(default_factory=list)
    frequency: dict[str, Any] | None = None
    boundaries: dict[str, Any] | None = None
    mesh: dict[str, Any] | None = None
    sim: dict[str, Any] | None = None
    options: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    ok: bool = False

    @property
    def body_count(self) -> int:
        return len(self.bodies)

    @property
    def port_count(self) -> int:
        return len(self.ports)

    @property
    def is_zip(self) -> bool:
        return Path(self.source_path).suffix.lower() == ".zip"

    @property
    def import_id(self) -> str:
        raw = str(self.source.get("import_id") or "").strip()
        if raw:
            return raw
        design = str(self.source.get("design") or "").strip()
        if design:
            return Path(design).stem or "solidcraft"
        return Path(self.manifest_path).stem or "solidcraft"


@dataclass
class SolidcraftImportResult:
    """Geometry/material/port data built on a deep copy of the project."""

    project: Project
    primitives: list[dict[str, Any]] = field(default_factory=list)
    materials: list[dict[str, Any]] = field(default_factory=list)
    ports: list[PortDef] = field(default_factory=list)
    object_names: list[str] = field(default_factory=list)
    mesh_paths: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    ok: bool = False
    source_key: str = ""
    import_id: str = ""
    summary: dict[str, int] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Small parsing / path helpers
# --------------------------------------------------------------------------- #


def _as_float(
    value: Any,
    default: float,
    *,
    field_name: str,
    errors: list[str],
) -> float:
    if value is None or value == "":
        return float(default)
    try:
        number = float(value)
    except (TypeError, ValueError):
        errors.append(f"{field_name}: expected a number, got {value!r}")
        return float(default)
    if not math.isfinite(number):
        errors.append(f"{field_name}: must be finite")
        return float(default)
    return number


def _as_int(
    value: Any,
    default: int,
    *,
    field_name: str,
    errors: list[str],
) -> int:
    number = _as_float(value, float(default), field_name=field_name, errors=errors)
    try:
        return int(round(number))
    except (TypeError, ValueError):
        errors.append(f"{field_name}: expected an integer")
        return int(default)


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None or value == "":
        return bool(default)
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _as_vec3(
    value: Any,
    *,
    field_name: str,
    errors: list[str],
) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        errors.append(f"{field_name}: expected [x, y, z]")
        return [0.0, 0.0, 0.0]
    return [
        _as_float(part, 0.0, field_name=f"{field_name}[{i}]", errors=errors)
        for i, part in enumerate(value)
    ]


def _source_key(path: str | Path) -> str:
    text = str(path or "")
    if not text:
        return ""
    try:
        text = str(Path(text).resolve())
    except OSError:
        text = str(Path(text).absolute())
    return os.path.normcase(text) if os.name == "nt" else text


def _safe_file_stem(name: str, taken: set[str]) -> str:
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name or "body")).strip("._")
    if not stem:
        stem = "body"
    if stem not in taken:
        taken.add(stem)
        return stem
    counter = 2
    while f"{stem}_{counter}" in taken:
        counter += 1
    out = f"{stem}_{counter}"
    taken.add(out)
    return out


def _unique_name(name: str, taken: set[str]) -> str:
    if name not in taken:
        taken.add(name)
        return name
    counter = 2
    while f"{name}_{counter}" in taken:
        counter += 1
    out = f"{name}_{counter}"
    taken.add(out)
    return out


def _resolve_package_path(
    root: Path,
    raw: Any,
    *,
    label: str,
    errors: list[str],
) -> Path | None:
    text = str(raw or "").strip()
    if not text:
        errors.append(f"{label}: missing path")
        return None
    candidate = Path(text)
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        resolved = candidate.resolve()
        root_resolved = root.resolve()
    except OSError as exc:
        errors.append(f"{label}: cannot resolve {text!r}: {exc}")
        return None
    try:
        inside = resolved.is_relative_to(root_resolved)
    except AttributeError:  # Python < 3.9 fallback; project uses 3.11
        inside = str(resolved).startswith(str(root_resolved) + os.sep)
    if not inside:
        errors.append(f"{label}: path escapes the package: {text!r}")
        return None
    if not resolved.exists():
        errors.append(f"{label}: file not found: {resolved}")
        return None
    return resolved


def _find_manifest(root: Path) -> Path | None:
    for name in SOLIDCRAFT_MANIFEST_NAMES:
        candidate = root / name
        if candidate.is_file():
            return candidate
    return None


def _extract_zip(zip_path: Path, work_dir: Path | None, warnings: list[str]) -> Path:
    base = Path(work_dir) if work_dir is not None else Path(
        tempfile.mkdtemp(prefix="solidcraft_import_")
    )
    base.mkdir(parents=True, exist_ok=True)
    target = base / f"{zip_path.stem}_solidcraft"
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path) as archive:
            for info in archive.infolist():
                member = info.filename.replace("\\", "/")
                first = member.split("/", 1)[0]
                if (
                    member.startswith("/")
                    or ".." in Path(member).parts
                    or ":" in first
                ):
                    warnings.append(f"Skipped unsafe ZIP member: {info.filename}")
                    continue
                archive.extract(info, target)
            entries = [p for p in target.iterdir() if not p.name.startswith(".")]
            if len(entries) == 1 and entries[0].is_dir():
                return entries[0]
    except (OSError, zipfile.BadZipFile) as exc:
        warnings.append(f"Could not extract Solidcraft ZIP package: {exc}")
    return target


# --------------------------------------------------------------------------- #
# Transform
# --------------------------------------------------------------------------- #


def _rotation_degrees(transform: dict[str, Any]) -> float:
    try:
        return float(transform.get("rotate_z_deg", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _axis_after_rotation(axis: str, angle_deg: float) -> str:
    """Map an axis letter through a Z rotation of 0/90/180/270 degrees."""
    angle = angle_deg % 360.0
    if abs(angle) < 1e-9 or abs(angle - 360.0) < 1e-9:
        return axis
    if abs(angle - 180.0) < 1e-9:
        return axis
    if abs(angle - 90.0) < 1e-9 or abs(angle - 270.0) < 1e-9:
        if axis == "x":
            return "y"
        if axis == "y":
            return "x"
        return "z"
    raise ValueError(
        "transform.rotate_z_deg must be a multiple of 90 in schema 1 "
        f"(got {angle_deg:g})"
    )


def _transform_point(point: list[float], transform: dict[str, Any]) -> list[float]:
    x, y, z = (float(point[0]), float(point[1]), float(point[2]))
    scale = float(transform.get("scale", 1.0) or 1.0)
    x, y, z = x * scale, y * scale, z * scale
    angle = math.radians(_rotation_degrees(transform))
    if abs(angle) > 1e-15:
        ca, sa = math.cos(angle), math.sin(angle)
        x, y = x * ca - y * sa, x * sa + y * ca
    if _as_bool(transform.get("flip_y", False)):
        y = -y
    tx, ty, tz = transform.get("translate_mm", [0.0, 0.0, 0.0]) or [0.0, 0.0, 0.0]
    return [x + float(tx), y + float(ty), z + float(tz)]


def _transform_triangles(
    triangles: np.ndarray, transform: dict[str, Any]
) -> np.ndarray:
    tris = np.asarray(triangles, dtype=float)
    if tris.ndim != 3 or tris.shape[1:] != (3, 3):
        raise ValueError(f"triangle array must be (N,3,3), got {tris.shape}")
    scale = float(transform.get("scale", 1.0) or 1.0)
    if abs(scale - 1.0) > 1e-15:
        tris = tris * scale
    angle = math.radians(_rotation_degrees(transform))
    if abs(angle) > 1e-15:
        ca, sa = math.cos(angle), math.sin(angle)
        x = tris[:, :, 0].copy()
        y = tris[:, :, 1].copy()
        tris[:, :, 0] = x * ca - y * sa
        tris[:, :, 1] = x * sa + y * ca
    if _as_bool(transform.get("flip_y", False)):
        tris = tris.copy()
        tris[:, :, 1] *= -1.0
        # A reflection flips the winding; keep the outside outside.
        tris = tris[:, [0, 2, 1], :]
    tx, ty, tz = transform.get("translate_mm", [0.0, 0.0, 0.0]) or [0.0, 0.0, 0.0]
    if any(abs(float(v)) > 1e-15 for v in (tx, ty, tz)):
        tris = tris + np.array([float(tx), float(ty), float(tz)], dtype=float)
    return tris


# --------------------------------------------------------------------------- #
# Inspection
# --------------------------------------------------------------------------- #


def inspect_solidcraft_package(
    path: Path | str,
    work_dir: Path | str | None = None,
) -> SolidcraftInspection:
    """Read and validate a Solidcraft handoff package without changing a project."""
    raw = Path(path)
    errors: list[str] = []
    warnings: list[str] = []
    root = raw
    manifest: Path | None = None

    if raw.is_file() and raw.suffix.lower() == ".zip":
        root = _extract_zip(
            raw, Path(work_dir) if work_dir is not None else None, warnings
        )
        manifest = _find_manifest(root)
    elif raw.is_file() and raw.suffix.lower() == ".json":
        manifest = raw
        root = raw.parent
    elif raw.is_dir():
        manifest = _find_manifest(raw)
    else:
        errors.append(f"Not a Solidcraft package folder, manifest or ZIP: {raw}")

    if manifest is None:
        if not errors:
            errors.append(
                "No Solidcraft manifest found. Expected "
                + " or ".join(SOLIDCRAFT_MANIFEST_NAMES)
            )
        return SolidcraftInspection(
            source_path=str(raw),
            root=str(root),
            errors=errors,
            warnings=warnings,
            ok=False,
        )

    try:
        data = json.loads(manifest.read_text(encoding="utf-8-sig"))
    except Exception as exc:  # noqa: BLE001 - report, do not crash the GUI
        errors.append(f"Cannot read manifest {manifest}: {exc}")
        return SolidcraftInspection(
            source_path=str(raw),
            root=str(root),
            manifest_path=str(manifest),
            errors=errors,
            warnings=warnings,
            ok=False,
        )

    if not isinstance(data, dict):
        errors.append("Manifest root must be a JSON object.")
        data = {}

    inspection = SolidcraftInspection(
        source_path=str(raw),
        root=str(root),
        manifest_path=str(manifest),
        source=dict(data.get("source") or {})
        if isinstance(data.get("source"), dict)
        else {},
        geometry=dict(data.get("geometry") or {})
        if isinstance(data.get("geometry"), dict)
        else {},
        options=dict(data.get("options") or {})
        if isinstance(data.get("options"), dict)
        else {},
        warnings=warnings,
        errors=errors,
    )

    if isinstance(data.get("transform"), dict):
        inspection.geometry["transform"] = dict(data["transform"])
    if str(data.get("format") or "") != SOLIDCRAFT_FORMAT:
        errors.append(
            f"Unsupported manifest format {data.get('format')!r}; "
            f"expected {SOLIDCRAFT_FORMAT!r}."
        )
    try:
        schema_version = int(data.get("schema_version", 0))
    except (TypeError, ValueError):
        schema_version = 0
    inspection.schema_version = schema_version
    if schema_version != SOLIDCRAFT_SCHEMA_VERSION:
        errors.append(
            f"Unsupported schema_version {schema_version!r}; "
            f"this VisualopenEMS reads version {SOLIDCRAFT_SCHEMA_VERSION}."
        )

    units = data.get("units") if isinstance(data.get("units"), dict) else {}
    if str(units.get("geometry") or "").lower() != "mm":
        errors.append("units.geometry must be 'mm' in schema 1.")
    if str(units.get("frequency") or "").lower() != "hz":
        errors.append("units.frequency must be 'Hz' in schema 1.")

    mode = str(inspection.geometry.get("mode") or "").lower()
    if mode not in {"primitive", "stl", "snapshot", "step"}:
        errors.append("geometry.mode must be primitive, stl, snapshot or step.")
    elif mode == "primitive":
        for index, body in enumerate(data.get("bodies") or []):
            if not isinstance(body, dict) or not isinstance(
                body.get("primitive"), dict
            ):
                errors.append(
                    f"bodies[{index}].primitive is required for "
                    "geometry.mode='primitive'."
                )
    elif mode == "stl":
        if not isinstance(data.get("bodies"), list) or not data.get("bodies"):
            errors.append("bodies must be a non-empty list for geometry.mode='stl'.")
        else:
            for index, body in enumerate(data.get("bodies") or []):
                if not isinstance(body, dict):
                    errors.append(f"bodies[{index}] must be an object.")
                    continue
                if isinstance(body.get("primitive"), dict):
                    continue
                _resolve_package_path(
                    root,
                    body.get("mesh"),
                    label=f"bodies[{index}].mesh",
                    errors=errors,
                )
    else:
        path_key = "snapshot" if mode == "snapshot" else "step"
        resolved = _resolve_package_path(
            root,
            inspection.geometry.get(path_key),
            label=f"geometry.{path_key}",
            errors=errors,
        )
        if resolved is not None:
            inspection.geometry[path_key] = str(resolved)
            if mode == "snapshot":
                try:
                    snapshot_data = json.loads(
                        resolved.read_text(encoding="utf-8-sig")
                    )
                    if isinstance(snapshot_data.get("features"), list):
                        inspection.features = [
                            dict(item)
                            for item in snapshot_data["features"]
                            if isinstance(item, dict)
                        ]
                    inspection.faces = snapshot_faces(snapshot_data)
                    inspection.source.setdefault(
                        "snapshot_schema",
                        snapshot_data.get("schema", 1),
                    )
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"Cannot read snapshot features: {exc}")

    bodies = data.get("bodies")
    if not isinstance(bodies, list):
        errors.append("bodies must be a list.")
        bodies = []
    seen_bodies: set[str] = set()
    for index, body in enumerate(bodies):
        if not isinstance(body, dict):
            continue
        name = str(body.get("name") or "").strip()
        if not name:
            errors.append(f"bodies[{index}].name is empty.")
            continue
        key = name.casefold()
        if key in seen_bodies:
            errors.append(f"Duplicate body name: {name!r}.")
        seen_bodies.add(key)
        representation = str(body.get("representation") or "auto").lower()
        if representation not in {"auto", "solid", "sheet"}:
            errors.append(
                f"bodies[{index}].representation must be auto, solid or sheet."
            )
        inspection.bodies.append(dict(body))

    materials = data.get("materials")
    if materials is None:
        materials = []
    if not isinstance(materials, list):
        errors.append("materials must be a list.")
        materials = []
    seen_materials: set[str] = set()
    for index, material in enumerate(materials):
        if not isinstance(material, dict):
            errors.append(f"materials[{index}] must be an object.")
            continue
        name = str(material.get("name") or "").strip()
        if not name:
            errors.append(f"materials[{index}].name is empty.")
            continue
        if name.casefold() in seen_materials:
            errors.append(f"Duplicate material name: {name!r}.")
        seen_materials.add(name.casefold())
        kind = str(material.get("kind") or "").lower()
        if kind not in MATERIAL_KINDS:
            errors.append(
                f"materials[{index}].kind must be one of {sorted(MATERIAL_KINDS)}."
            )
        source = material.get("source")
        if isinstance(source, list):
            for item in source:
                if not str(item or "").strip():
                    errors.append(f"materials[{index}].source contains an empty name.")
        elif source is not None and not isinstance(source, str):
            errors.append(f"materials[{index}].source must be a string or list.")
        if kind == "dielectric" and material.get("epsilon") is None:
            errors.append(
                f"materials[{index}] ({name}): dielectric needs epsilon."
            )
        inspection.materials.append(dict(material))

    ports = data.get("ports")
    if ports is None:
        ports = []
    if not isinstance(ports, list):
        errors.append("ports must be a list.")
        ports = []
    seen_ports: set[str] = set()
    for index, port in enumerate(ports):
        if not isinstance(port, dict):
            errors.append(f"ports[{index}] must be an object.")
            continue
        name = str(port.get("name") or "").strip()
        if not name:
            errors.append(f"ports[{index}].name is empty.")
            continue
        if name.casefold() in seen_ports:
            errors.append(f"Duplicate port name: {name!r}.")
        seen_ports.add(name.casefold())
        port_type = str(port.get("type") or "").lower()
        if port_type not in PORT_TYPES:
            errors.append(
                f"ports[{index}].type {port_type!r} is not supported in schema 1."
            )
        _as_vec3(
            port.get("start"),
            field_name=f"ports[{index}].start",
            errors=errors,
        )
        _as_vec3(
            port.get("stop"),
            field_name=f"ports[{index}].stop",
            errors=errors,
        )
        inspection.ports.append(dict(port))

    features = data.get("features")
    if isinstance(features, list):
        inspection.features = [
            dict(item) for item in features if isinstance(item, dict)
        ]

    frequency = data.get("frequency")
    if frequency is not None:
        if not isinstance(frequency, dict):
            errors.append("frequency must be an object.")
        else:
            start = _as_float(
                frequency.get("start_hz"),
                0.0,
                field_name="frequency.start_hz",
                errors=errors,
            )
            stop = _as_float(
                frequency.get("stop_hz"),
                0.0,
                field_name="frequency.stop_hz",
                errors=errors,
            )
            if start <= 0.0 or stop <= start:
                errors.append(
                    "frequency: start_hz must be > 0 and stop_hz > start_hz."
                )
            inspection.frequency = dict(frequency)

    boundaries = data.get("boundaries")
    if boundaries is not None:
        if not isinstance(boundaries, dict):
            errors.append("boundaries must be an object.")
        else:
            for side in BOUNDARY_SIDES:
                kind = boundaries.get(side)
                if kind is not None and str(kind).upper() not in BOUNDARY_KINDS:
                    errors.append(
                        f"boundaries.{side} must be one of {sorted(BOUNDARY_KINDS)}."
                    )
            pml = boundaries.get("pml_size")
            if pml is not None:
                pml_value = _as_int(
                    pml,
                    8,
                    field_name="boundaries.pml_size",
                    errors=errors,
                )
                if pml_value < 0 or pml_value > 64:
                    errors.append("boundaries.pml_size must be 0..64.")
            margin = boundaries.get("air_margin_mm")
            if margin is not None:
                if not isinstance(margin, list) or len(margin) != 6:
                    errors.append("boundaries.air_margin_mm must have 6 entries.")
                else:
                    for i, value in enumerate(margin):
                        if str(value).lower() == "auto":
                            continue
                        _as_float(
                            value,
                            0.0,
                            field_name=f"boundaries.air_margin_mm[{i}]",
                            errors=errors,
                        )
            inspection.boundaries = dict(boundaries)

    mesh = data.get("mesh")
    if mesh is not None:
        if not isinstance(mesh, dict):
            errors.append("mesh must be an object.")
        else:
            preset = mesh.get("preset")
            if preset is not None and str(preset).lower() not in MESH_PRESETS:
                errors.append(f"mesh.preset {preset!r} is not supported.")
            for key in (
                "min_cellsize_mm",
                "max_cellsize_mm",
                "cells_per_wavelength",
                "target_frequency_hz",
            ):
                if mesh.get(key) is not None:
                    value = _as_float(
                        mesh.get(key),
                        0.0,
                        field_name=f"mesh.{key}",
                        errors=errors,
                    )
                    if value <= 0.0:
                        errors.append(f"mesh.{key} must be > 0.")
            manual = mesh.get("manual_lines")
            if manual is not None:
                if not isinstance(manual, dict):
                    errors.append("mesh.manual_lines must be an object.")
                else:
                    for axis in ("x", "y", "z"):
                        values = manual.get(axis)
                        if values is None:
                            continue
                        if not isinstance(values, list):
                            errors.append(f"mesh.manual_lines.{axis} must be a list.")
                            continue
                        for i, value in enumerate(values):
                            _as_float(
                                value,
                                0.0,
                                field_name=f"mesh.manual_lines.{axis}[{i}]",
                                errors=errors,
                            )
            inspection.mesh = dict(mesh)

    sim = data.get("sim")
    if sim is not None:
        if not isinstance(sim, dict):
            errors.append("sim must be an object.")
        else:
            inspection.sim = dict(sim)

    inspection.format = str(data.get("format") or SOLIDCRAFT_FORMAT)
    inspection.source = (
        dict(data.get("source") or {}) if isinstance(data.get("source"), dict) else {}
    )
    inspection.options = (
        dict(data.get("options") or {}) if isinstance(data.get("options"), dict) else {}
    )
    inspection.ok = not errors
    return inspection


# --------------------------------------------------------------------------- #
# Geometry loading
# --------------------------------------------------------------------------- #


def _prepare_mesh_entry(
    *,
    name: str,
    triangles: np.ndarray,
    mesh_dir: Path,
    source_path: Path,
    source_format: str,
    taken_files: set[str],
    transform: dict[str, Any],
    options: SolidcraftImportOptions,
    warnings: list[str],
) -> CadMeshObject | None:
    tris = _transform_triangles(triangles, transform)
    count = int(len(tris))
    if count <= 0:
        warnings.append(f"Body {name!r}: mesh has no triangles; skipped.")
        return None
    if count > max(1, int(options.max_triangles_per_body)):
        warnings.append(
            f"Body {name!r}: {count} triangles exceed the limit "
            f"{options.max_triangles_per_body}; skipped."
        )
        return None
    stem = _safe_file_stem(name, taken_files)
    npy_path = mesh_dir / f"{stem}.npy"
    stl_path = mesh_dir / f"{stem}.stl"
    np.save(str(npy_path), tris)
    write_binary_stl(stl_path, tris)
    points = tris.reshape(-1, 3)
    return CadMeshObject(
        name=name,
        format=source_format,
        source_path=str(source_path),
        stl_path=str(stl_path),
        npy_path=str(npy_path),
        bounds_min=points.min(axis=0).tolist(),
        bounds_max=points.max(axis=0).tolist(),
        triangle_count=count,
        notes=f"Solidcraft {source_format} body",
    )


def _load_stl_bodies(
    inspection: SolidcraftInspection,
    mesh_dir: Path,
    transform: dict[str, Any],
    options: SolidcraftImportOptions,
    warnings: list[str],
) -> dict[str, CadMeshObject]:
    root = Path(inspection.root)
    result: dict[str, CadMeshObject] = {}
    taken: set[str] = set()
    for body in inspection.bodies:
        name = str(body.get("name") or "").strip()
        mesh_path = _resolve_package_path(
            root,
            body.get("mesh"),
            label=f"body {name!r} mesh",
            errors=warnings,
        )
        if mesh_path is None:
            continue
        try:
            tris = load_stl_or_obj_triangles(mesh_path)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Body {name!r}: cannot read mesh: {exc}")
            continue
        if tris is None or len(tris) == 0:
            warnings.append(f"Body {name!r}: mesh has no triangles.")
            continue
        entry = _prepare_mesh_entry(
            name=name,
            triangles=np.asarray(tris, dtype=float),
            mesh_dir=mesh_dir,
            source_path=mesh_path,
            source_format="stl",
            taken_files=taken,
            transform=transform,
            options=options,
            warnings=warnings,
        )
        if entry is not None:
            result[name.casefold()] = entry
    return result


def _load_snapshot_bodies(
    inspection: SolidcraftInspection,
    mesh_dir: Path,
    transform: dict[str, Any],
    options: SolidcraftImportOptions,
    warnings: list[str],
) -> tuple[dict[str, CadMeshObject], dict[str, dict[str, Any]]]:
    root = Path(inspection.root)
    snapshot_path = _resolve_package_path(
        root,
        inspection.geometry.get("snapshot"),
        label="geometry.snapshot",
        errors=warnings,
    )
    if snapshot_path is None:
        return {}, {}
    try:
        data = json.loads(snapshot_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"Cannot read snapshot {snapshot_path}: {exc}")
        return {}, {}
    if int(data.get("schema", 0) or 0) != 1:
        warnings.append(
            f"Snapshot schema {data.get('schema')!r} is not supported (expected 1)."
        )
        return {}, {}
    if str(data.get("unit") or "").lower() != "mm":
        warnings.append(
            f"Snapshot unit {data.get('unit')!r} is not mm; coordinates are "
            "interpreted as mm."
        )
    snapshot_by_name: dict[str, dict[str, Any]] = {}
    for raw in data.get("bodies") or []:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        if name:
            snapshot_by_name[name.casefold()] = raw

    result: dict[str, CadMeshObject] = {}
    source_by_name: dict[str, dict[str, Any]] = {}
    taken: set[str] = set()
    for body in inspection.bodies:
        name = str(body.get("name") or "").strip()
        snapshot_name = str(body.get("snapshot_body") or name).strip()
        raw = snapshot_by_name.get(snapshot_name.casefold())
        if raw is None:
            warnings.append(
                f"Body {name!r}: snapshot body {snapshot_name!r} not found."
            )
            continue
        positions = np.asarray(raw.get("positions") or [], dtype=float)
        if positions.ndim != 2 or positions.shape[1:] != (3,):
            warnings.append(f"Body {name!r}: snapshot positions are invalid.")
            continue
        triangle_indices: list[Any] = []
        if isinstance(raw.get("triangles"), list):
            triangle_indices.extend(raw.get("triangles") or [])
        for face in raw.get("faces") or []:
            if isinstance(face, dict) and isinstance(face.get("triangles"), list):
                triangle_indices.extend(face.get("triangles") or [])
        if not triangle_indices:
            warnings.append(f"Body {name!r}: snapshot has no triangles.")
            continue
        try:
            indices = np.asarray(triangle_indices, dtype=int)
            if indices.ndim != 2 or indices.shape[1] != 3:
                raise ValueError(f"bad triangle index shape {indices.shape}")
            if indices.min() < 0 or indices.max() >= len(positions):
                raise ValueError("triangle index out of range")
            tris = positions[indices]
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Body {name!r}: cannot build triangles: {exc}")
            continue
        entry = _prepare_mesh_entry(
            name=name,
            triangles=tris,
            mesh_dir=mesh_dir,
            source_path=snapshot_path,
            source_format="snapshot",
            taken_files=taken,
            transform=transform,
            options=options,
            warnings=warnings,
        )
        if entry is not None:
            result[name.casefold()] = entry
            source_by_name[name.casefold()] = raw
    return result, source_by_name


def _load_step_bodies(
    inspection: SolidcraftInspection,
    mesh_dir: Path,
    transform: dict[str, Any],
    options: SolidcraftImportOptions,
    warnings: list[str],
    freecad_cmd: str,
) -> dict[str, CadMeshObject]:
    if not str(freecad_cmd or "").strip():
        warnings.append(
            "geometry.mode='step' needs FreeCADCmd (Settings -> Paths -> FreeCADCmd)."
        )
        return {}
    if (
        abs(float(transform.get("scale", 1.0) or 1.0) - 1.0) > 1e-15
        or abs(_rotation_degrees(transform)) > 1e-9
        or _as_bool(transform.get("flip_y", False))
        or any(
            abs(float(v)) > 1e-15
            for v in (transform.get("translate_mm") or [0.0, 0.0, 0.0])
        )
    ):
        warnings.append(
            "geometry.mode='step' supports only the identity transform in "
            "schema 1; use STL/snapshot for transforms."
        )
        return {}
    root = Path(inspection.root)
    step_path = _resolve_package_path(
        root,
        inspection.geometry.get("step"),
        label="geometry.step",
        errors=warnings,
    )
    if step_path is None:
        return {}
    loaded = tessellate_cad_to_meshes(
        step_path,
        freecad_cmd=freecad_cmd,
        out_dir=mesh_dir,
        linear_deflection=float(options.linear_deflection or 0.15),
    )
    warnings.extend(loaded.warnings)
    if not loaded.ok:
        return {}
    by_name = {str(obj.name).casefold(): obj for obj in loaded.objects}
    result: dict[str, CadMeshObject] = {}
    bodies = list(inspection.bodies)
    # Solidcraft's STEP writer may name the product after the file, not the
    # body.  Map a single body/object pair, or equal-count objects by order,
    # and say so.  Snapshot/STL keep exact names and remain preferred.
    ordered = list(loaded.objects)
    fallback_single = len(bodies) == 1 and len(ordered) == 1
    fallback_order = len(bodies) == len(ordered) and len(bodies) > 1
    for index, body in enumerate(bodies):
        name = str(body.get("name") or "").strip()
        step_name = str(body.get("step_product") or name).strip()
        obj = by_name.get(step_name.casefold())
        if obj is None and fallback_single:
            obj = ordered[0]
            warnings.append(
                f"Body {name!r}: STEP product is named {obj.name!r}; "
                "mapped because the package contains one body."
            )
        elif obj is None and fallback_order:
            obj = ordered[index]
            warnings.append(
                f"Body {name!r}: STEP product names do not match; "
                f"mapped by order to {obj.name!r}."
            )
        if obj is None:
            warnings.append(
                f"Body {name!r}: STEP product {step_name!r} not found."
            )
            continue
        result[name.casefold()] = obj
    return result


# --------------------------------------------------------------------------- #
# Material and port mapping
# --------------------------------------------------------------------------- #


def _material_color(value: Any, kind: str) -> tuple[float, float, float, float]:
    if isinstance(value, (list, tuple)) and len(value) == 4:
        try:
            return tuple(float(v) for v in value)  # type: ignore[return-value]
        except (TypeError, ValueError):
            pass
    return _DEFAULT_COLORS.get(kind, (0.8, 0.8, 0.8, 1.0))


def _material_dicts(
    inspection: SolidcraftInspection,
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    by_name: dict[str, dict[str, Any]] = {}
    source_map: dict[str, str] = {}
    for material in inspection.materials:
        name = str(material.get("name") or "").strip()
        if not name:
            continue
        by_name[name.casefold()] = dict(material)
        source = material.get("source")
        if isinstance(source, str):
            source = [source]
        for item in source or []:
            key = str(item or "").strip().casefold()
            if key:
                source_map[key] = name
    return by_name, source_map


def _target_material_for_body(
    body: dict[str, Any],
    *,
    materials_by_name: dict[str, dict[str, Any]],
    source_map: dict[str, str],
    snapshot_body: dict[str, Any] | None,
    options: SolidcraftImportOptions,
    warnings: list[str],
) -> str | None:
    name = str(body.get("name") or "").strip()
    wanted = str(body.get("material") or "").strip()
    if wanted:
        actual = materials_by_name.get(wanted.casefold())
        if actual is not None:
            return str(actual.get("name") or wanted)
        mapped = source_map.get(wanted.casefold())
        if mapped:
            return mapped
        if options.infer_materials and any(
            token in wanted.casefold() for token in _METAL_TOKENS
        ):
            return "PEC"
        raise ValueError(
            f"Body {name!r}: material {wanted!r} is not defined in the manifest "
            "and is not a known Solidcraft material name."
        )

    source_name = str(body.get("solidcraft_material") or "").strip()
    if not source_name and snapshot_body is not None:
        source_name = str(snapshot_body.get("material") or "").strip()
    if source_name:
        manual = {
            str(key).casefold(): str(value)
            for key, value in (options.material_map or {}).items()
        }.get(source_name.casefold())
        if manual:
            return manual
        mapped = source_map.get(source_name.casefold())
        if mapped:
            return mapped
        if options.infer_materials and any(
            token in source_name.casefold() for token in _METAL_TOKENS
        ):
            return "PEC"
        raise ValueError(
            f"Body {name!r}: Solidcraft material {source_name!r} has no EM "
            "mapping. Add it to materials[].source or set bodies[].material."
        )

    fallback = str(options.unmapped_material or "error").strip()
    if fallback == "ignore":
        warnings.append(f"Body {name!r}: no material; skipped.")
        return None
    if fallback == "error" or not fallback:
        raise ValueError(
            f"Body {name!r}: no material mapping and unmapped_material='error'."
        )
    return fallback


def _ensure_material(
    project: Project,
    material: dict[str, Any],
    warnings: list[str],
) -> tuple[MaterialDef, bool]:
    name = str(material.get("name") or "").strip()
    kind = str(material.get("kind") or "").lower()
    if kind not in MATERIAL_KINDS:
        raise ValueError(f"Material {name!r}: unsupported kind {kind!r}.")
    kwargs: dict[str, Any] = {}
    for key in ("epsilon", "permeability", "kappa", "tand"):
        if material.get(key) is not None:
            try:
                value = float(material[key])
            except (TypeError, ValueError):
                warnings.append(
                    f"Material {name!r}: invalid {key}; using the default."
                )
                continue
            if not math.isfinite(value):
                warnings.append(
                    f"Material {name!r}: invalid {key}; using the default."
                )
                continue
            if key in ("epsilon", "permeability") and value <= 0.0:
                warnings.append(
                    f"Material {name!r}: {key} must be > 0; using 1.0."
                )
                value = 1.0
            if key in ("kappa", "tand") and value < 0.0:
                warnings.append(
                    f"Material {name!r}: {key} must be >= 0; using 0.0."
                )
                value = 0.0
            kwargs[key] = value
    kwargs["color"] = _material_color(material.get("color"), kind)
    existing = next(
        (item for item in project.materials if item.name.casefold() == name.casefold()),
        None,
    )
    if existing is None:
        existing = MaterialDef(name=name, kind=kind, **kwargs)  # type: ignore[arg-type]
        project.materials.append(existing)
        return existing, True
    existing.kind = kind  # type: ignore[assignment]
    for key, value in kwargs.items():
        setattr(existing, key, value)
    return existing, False


def _options_from_manifest(
    inspection: SolidcraftInspection,
) -> SolidcraftImportOptions:
    raw = dict(inspection.options or {})
    if not raw:
        return SolidcraftImportOptions()
    mode = str(raw.get("import_mode") or "merge").lower()
    if mode not in {"merge", "replace_geometry", "replace_all"}:
        mode = "merge"
    try:
        limit = int(raw.get("max_triangles_per_body", 2_000_000))
    except (TypeError, ValueError):
        limit = 2_000_000
    try:
        sheet = float(raw.get("sheet_thickness_mm", 0.1))
    except (TypeError, ValueError):
        sheet = 0.1
    return SolidcraftImportOptions(
        import_mode=mode,
        replace_ports=_as_bool(raw.get("replace_ports", False)),
        unmapped_material=str(raw.get("unmapped_material") or "error"),
        infer_materials=_as_bool(raw.get("infer_materials", False)),
        allow_missing_bodies=_as_bool(raw.get("allow_missing_bodies", False)),
        require_excitation=_as_bool(raw.get("require_excitation", True), True),
        max_triangles_per_body=limit,
        sheet_thickness_mm=sheet,
        use_primitives=_as_bool(raw.get("use_primitives", True), True),
        material_map={
            str(key): str(value)
            for key, value in (raw.get("material_map") or {}).items()
            if str(key).strip() and str(value).strip()
        }
        if isinstance(raw.get("material_map"), dict)
        else {},
        extra_ports=[
            dict(item)
            for item in (raw.get("extra_ports") or [])
            if isinstance(item, dict)
        ]
        if isinstance(raw.get("extra_ports"), list)
        else [],
        copy_geometry_into_project=_as_bool(
            raw.get("copy_geometry_into_project", True), True
        ),
    )


def _build_ports(
    inspection: SolidcraftInspection,
    transform: dict[str, Any],
    options: SolidcraftImportOptions,
    warnings: list[str],
) -> list[PortDef]:
    scale = float(transform.get("scale", 1.0) or 1.0)
    angle = _rotation_degrees(transform)
    result: list[PortDef] = []
    excite_count = 0
    seen: set[str] = set()
    known_faces = {
        str(face.get("name") or "").strip() for face in inspection.faces
    }
    raw_ports = list(inspection.ports) + list(options.extra_ports or [])
    for raw in raw_ports:
        if not isinstance(raw, dict):
            raise ValueError("Port entries must be objects.")
        name = str(raw.get("name") or "").strip()
        source_face = str(raw.get("source_face") or "").strip()
        if source_face and known_faces:
            missing = [
                part
                for part in source_face.split("|")
                if part and part not in known_faces
            ]
            if missing:
                warnings.append(
                    f"Port {name!r}: source face(s) {', '.join(missing)!r} "
                    "are not in this snapshot; using the stored start/stop."
                )
        port_type = str(raw.get("type") or "").lower()
        if name.casefold() in seen:
            raise ValueError(f"Duplicate port name: {name!r}.")
        seen.add(name.casefold())
        if port_type not in PORT_TYPES:
            raise ValueError(f"Port {name!r}: unsupported type {port_type!r}.")
        start = _transform_point(
            _as_vec3(raw.get("start"), field_name=f"port {name} start", errors=warnings),
            transform,
        )
        stop = _transform_point(
            _as_vec3(raw.get("stop"), field_name=f"port {name} stop", errors=warnings),
            transform,
        )
        direction = raw.get("direction")
        prop_direction = raw.get("prop_direction")
        exc_direction = raw.get("exc_direction")
        if direction:
            direction = _axis_after_rotation(str(direction), angle)
        if prop_direction:
            prop_direction = _axis_after_rotation(str(prop_direction), angle)
        if exc_direction:
            exc_direction = _axis_after_rotation(str(exc_direction), angle)
        port = PortDef(
            name=name,
            type=port_type,  # type: ignore[arg-type]
            start=start,
            stop=stop,
            resistance=float(raw.get("resistance", 50.0) or 50.0),
            direction=str(direction or "x"),
            prop_direction=str(prop_direction or ""),
            exc_direction=str(exc_direction or ""),
            excite_port=_as_bool(raw.get("excite", False)),
            excite_phase_deg=float(raw.get("excite_phase_deg", 0.0) or 0.0),
            active=_as_bool(raw.get("active", True), True),
            reverse=_as_bool(raw.get("reverse", False)),
            metal=str(raw.get("metal") or ""),
            wg_a=float(raw.get("wg_a", 0.0) or 0.0) * scale,
            wg_b=float(raw.get("wg_b", 0.0) or 0.0) * scale,
            wg_radius=float(raw.get("wg_radius", 0.0) or 0.0) * scale,
            wg_mode=str(raw.get("wg_mode") or "TE10"),
            wg_pol_ang=float(raw.get("wg_pol_ang", 0.0) or 0.0),
            coax_r_i=float(raw.get("coax_r_i", 0.0) or 0.0) * scale,
            coax_r_o=float(raw.get("coax_r_o", 0.0) or 0.0) * scale,
            coax_r_os=float(raw.get("coax_r_os", 0.0) or 0.0) * scale,
            coax_pec_material=str(raw.get("coax_pec_material") or ""),
            coax_dielectric_material=str(raw.get("coax_dielectric_material") or ""),
            strip_height=float(raw.get("strip_height", 0.0) or 0.0) * scale,
            cpw_gap=float(raw.get("cpw_gap", 0.0) or 0.0) * scale,
            sparam_ref_mode=str(raw.get("sparam_ref_mode") or "auto"),
            sparam_ref_z0=float(raw.get("sparam_ref_z0", 50.0) or 50.0),
            options={
                "solidcraft": {
                    "source_face": str(raw.get("source_face") or ""),
                    "source_body": str(raw.get("source_body") or ""),
                    "name": name,
                }
            },
        )
        error = validate_port(port)
        if error:
            raise ValueError(f"Port {name!r}: {error}")
        if port.excite_port:
            excite_count += 1
        result.append(port)
    if options.require_excitation and result and excite_count != 1:
        raise ValueError(
            "Exactly one port must have excite=true "
            f"(found {excite_count})."
        )
    return result


# --------------------------------------------------------------------------- #
# Project import
# --------------------------------------------------------------------------- #


def _boolean_representation(
    body: dict[str, Any],
    entry: CadMeshObject,
    options: SolidcraftImportOptions,
    warnings: list[str],
) -> str:
    declared = str(body.get("representation") or "auto").lower()
    if declared in {"solid", "sheet"}:
        return declared
    bmin = entry.bounds_min or [0.0, 0.0, 0.0]
    bmax = entry.bounds_max or [0.0, 0.0, 0.0]
    extent = [abs(float(b) - float(a)) for a, b in zip(bmin, bmax)]
    if extent and min(extent) <= float(options.sheet_thickness_mm):
        warnings.append(
            f"Body {entry.name!r}: auto representation = sheet "
            f"(min extent {min(extent):g} mm)."
        )
        return "sheet"
    return "solid"


def _primitive_bounds(primitive: dict[str, Any]) -> tuple[list[float], list[float]]:
    kind = str(primitive.get("kind") or "").lower()
    if kind == "box":
        start = [float(v) for v in primitive.get("start") or [0, 0, 0]]
        stop = [float(v) for v in primitive.get("stop") or [0, 0, 0]]
        return (
            [min(a, b) for a, b in zip(start, stop)],
            [max(a, b) for a, b in zip(start, stop)],
        )
    if kind == "cylinder":
        start = [float(v) for v in primitive.get("start") or [0, 0, 0]]
        stop = [float(v) for v in primitive.get("stop") or [0, 0, 0]]
        radius = float(primitive.get("radius", 0.0) or 0.0)
        return (
            [min(a, b) - radius for a, b in zip(start, stop)],
            [max(a, b) + radius for a, b in zip(start, stop)],
        )
    if kind == "sphere":
        center = [float(v) for v in primitive.get("center") or [0, 0, 0]]
        radius = float(primitive.get("radius", 0.0) or 0.0)
        return (
            [v - radius for v in center],
            [v + radius for v in center],
        )
    if kind == "polygon":
        axis = str(primitive.get("axis") or "z").lower()
        if axis not in {"x", "y", "z"}:
            raise ValueError(f"Unsupported polygon axis {axis!r}.")
        axis_idx = "xyz".index(axis)
        dims = ((axis_idx + 1) % 3, (axis_idx + 2) % 3)
        points = [
            [float(point[0]), float(point[1])]
            for point in primitive.get("points") or []
        ]
        if len(points) < 3:
            raise ValueError("Polygon primitive needs >= 3 points.")
        coord = float(primitive.get("coord", 0.0) or 0.0)
        length = float(primitive.get("length", 0.0) or 0.0)
        lo = [min(point[i] for point in points) for i in range(2)]
        hi = [max(point[i] for point in points) for i in range(2)]
        bmin = [0.0, 0.0, 0.0]
        bmax = [0.0, 0.0, 0.0]
        bmin[axis_idx] = min(coord, coord + length)
        bmax[axis_idx] = max(coord, coord + length)
        bmin[dims[0]] = lo[0]
        bmax[dims[0]] = hi[0]
        bmin[dims[1]] = lo[1]
        bmax[dims[1]] = hi[1]
        return bmin, bmax
    raise ValueError(f"Unsupported primitive kind {kind!r}.")


def _entry_from_primitive(
    name: str,
    primitive: dict[str, Any],
    *,
    source_format: str,
    source_path: str,
    transform: dict[str, Any],
) -> CadMeshObject:
    kind = str(primitive.get("kind") or "").lower()
    scale = float(transform.get("scale", 1.0) or 1.0)
    angle = _rotation_degrees(transform)
    result = dict(primitive)
    if kind == "box":
        if abs(angle) > 1e-9 and abs(angle % 90.0) > 1e-9:
            raise ValueError(
                "A box primitive cannot be rotated by a non-multiple of 90° "
                "and stay an axis-aligned CSX box; use a mesh."
            )
        start = [float(v) for v in primitive.get("start") or [0, 0, 0]]
        stop = [float(v) for v in primitive.get("stop") or [0, 0, 0]]
        corners = [
            [x, y, z]
            for x in (start[0], stop[0])
            for y in (start[1], stop[1])
            for z in (start[2], stop[2])
        ]
        moved = [_transform_point(point, transform) for point in corners]
        lo = [min(point[i] for point in moved) for i in range(3)]
        hi = [max(point[i] for point in moved) for i in range(3)]
        result["start"] = lo
        result["stop"] = hi
    elif kind == "cylinder":
        start = _transform_point(
            [float(v) for v in primitive.get("start") or [0, 0, 0]], transform
        )
        stop = _transform_point(
            [float(v) for v in primitive.get("stop") or [0, 0, 0]], transform
        )
        radius = float(primitive.get("radius", 0.0) or 0.0) * scale
        if radius <= 0.0 or start == stop:
            raise ValueError("Cylinder primitive needs a radius > 0 and two points.")
        result.update({"start": start, "stop": stop, "radius": radius})
    elif kind == "sphere":
        center = _transform_point(
            [float(v) for v in primitive.get("center") or [0, 0, 0]], transform
        )
        radius = float(primitive.get("radius", 0.0) or 0.0) * scale
        if radius <= 0.0:
            raise ValueError("Sphere primitive needs a radius > 0.")
        result.update({"center": center, "radius": radius})
    elif kind == "polygon":
        if abs(angle) > 1e-9 or _as_bool(transform.get("flip_y", False)):
            raise ValueError(
                "A polygon primitive supports only scale/translation in schema 1; "
                "use a mesh for a rotated/mirrored polygon."
            )
        axis = str(primitive.get("axis") or "z").lower()
        if axis not in {"x", "y", "z"}:
            raise ValueError(f"Unsupported polygon axis {axis!r}.")
        axis_idx = "xyz".index(axis)
        dims = ((axis_idx + 1) % 3, (axis_idx + 2) % 3)
        tx, ty, tz = transform.get("translate_mm", [0, 0, 0]) or [0, 0, 0]
        translate = [float(tx), float(ty), float(tz)]
        points = [
            [
                float(point[0]) * scale + translate[dims[0]],
                float(point[1]) * scale + translate[dims[1]],
            ]
            for point in primitive.get("points") or []
        ]
        if len(points) < 3:
            raise ValueError("Polygon primitive needs >= 3 points.")
        coord = float(primitive.get("coord", 0.0) or 0.0) * scale + translate[axis_idx]
        length = float(primitive.get("length", 0.0) or 0.0) * scale
        result.update(
            {
                "axis": axis,
                "coord": coord,
                "points": points,
                "length": max(0.0, length),
            }
        )
    else:
        raise ValueError(f"Unsupported primitive kind {kind!r}.")
    lo, hi = _primitive_bounds(result)
    return CadMeshObject(
        name=name,
        format=source_format,
        source_path=source_path,
        bounds_min=lo,
        bounds_max=hi,
        triangle_count=0,
        notes=f"Solidcraft exact {kind} primitive",
        primitive=result,
    )


def _feature_primitive(feature: dict[str, Any]) -> dict[str, Any] | None:
    kind = feature.get("kind")
    if not isinstance(kind, dict):
        return None
    kind_type = str(kind.get("type") or "").lower()
    operation = str(kind.get("operation") or "new_body").lower()
    if operation not in {
        "new",
        "new_body",
        "newbody",
        "new_component",
        "newcomponent",
    }:
        return None
    if kind_type == "box":
        corner = kind.get("corner")
        size = kind.get("size")
        if not (
            isinstance(corner, list)
            and len(corner) == 3
            and isinstance(size, list)
            and len(size) == 3
        ):
            return None
        start = [float(v) for v in corner]
        stop = [start[i] + float(size[i]) for i in range(3)]
        return {"kind": "box", "start": start, "stop": stop}
    if kind_type == "cylinder":
        base = kind.get("base")
        axis = kind.get("axis")
        radius = kind.get("radius")
        height = kind.get("height")
        if isinstance(axis, str) and axis.strip().upper() in {"X", "Y", "Z"}:
            axis = {
                "X": [1.0, 0.0, 0.0],
                "Y": [0.0, 1.0, 0.0],
                "Z": [0.0, 0.0, 1.0],
            }[axis.strip().upper()]
        if not (
            isinstance(base, list)
            and len(base) == 3
            and isinstance(axis, list)
            and len(axis) == 3
            and radius is not None
            and height is not None
        ):
            return None
        try:
            ax = np.asarray([float(v) for v in axis], dtype=float)
            length = float(np.linalg.norm(ax))
            radius_f = float(radius)
            height_f = float(height)
        except (TypeError, ValueError):
            return None
        if length <= 0.0 or radius_f <= 0.0 or height_f <= 0.0:
            return None
        ax /= length
        start = [float(v) for v in base]
        stop = [start[i] + ax[i] * height_f for i in range(3)]
        return {
            "kind": "cylinder",
            "start": start,
            "stop": stop,
            "radius": radius_f,
        }
    if kind_type == "sphere":
        center = kind.get("center")
        radius = kind.get("radius")
        if not (isinstance(center, list) and len(center) == 3 and radius is not None):
            return None
        try:
            radius_f = float(radius)
        except (TypeError, ValueError):
            return None
        if radius_f <= 0.0:
            return None
        return {
            "kind": "sphere",
            "center": [float(v) for v in center],
            "radius": radius_f,
        }
    if kind_type == "extrude":
        if (
            bool(kind.get("two_sided", False))
            or kind.get("through_all")
            or kind.get("taper") not in (None, 0, 0.0)
            or kind.get("taper2") not in (None, 0, 0.0)
        ):
            return None
        distance = kind.get("distance")
        direction = kind.get("direction")
        sketch = kind.get("sketch")
        if not (
            distance is not None
            and isinstance(direction, list)
            and len(direction) == 3
            and isinstance(sketch, dict)
        ):
            return None
        try:
            distance_f = float(distance)
            direction_v = [float(v) for v in direction]
        except (TypeError, ValueError):
            return None
        if distance_f <= 0.0:
            return None
        # The extrusion direction must be one world axis.
        axis_idx = None
        sign = 0
        for i, value in enumerate(direction_v):
            if abs(abs(value) - 1.0) <= 1e-6:
                axis_idx = i
                sign = 1 if value > 0.0 else -1
                break
            if abs(value) > 1e-6:
                return None
        if axis_idx is None:
            return None
        frame = sketch.get("frame")
        profiles = sketch.get("profiles")
        if not (isinstance(frame, dict) and isinstance(profiles, list)):
            return None
        if len(profiles) != 1 or not isinstance(profiles[0], dict):
            return None
        profile = profiles[0]
        if profile.get("holes"):
            return None  # AddPolygon/AddLinPoly cannot carry holes
        outer = profile.get("outer")
        if not isinstance(outer, list) or len(outer) < 3:
            return None
        if any(
            not isinstance(segment, dict)
            or str(segment.get("type") or "").lower() != "line"
            for segment in outer
        ):
            return None
        try:
            origin = [float(v) for v in frame.get("origin") or [0, 0, 0]]
            x_axis = [float(v) for v in frame.get("x") or [1, 0, 0]]
            y_axis = [float(v) for v in frame.get("y") or [0, 1, 0]]
        except (TypeError, ValueError):
            return None
        if len(origin) != 3 or len(x_axis) != 3 or len(y_axis) != 3:
            return None
        if abs(x_axis[axis_idx]) > 1e-6 or abs(y_axis[axis_idx]) > 1e-6:
            return None
        normal = frame.get("normal")
        if not isinstance(normal, list) or len(normal) != 3:
            return None
        if abs(abs(float(normal[axis_idx])) - 1.0) > 1e-6:
            return None
        points: list[list[float]] = []
        for segment in outer:
            start = segment.get("a")
            if not isinstance(start, list) or len(start) != 2:
                return None
            points.append([float(start[0]), float(start[1])])
        # The chain must close back onto its first point.
        last_end = outer[-1].get("b")
        if not isinstance(last_end, list) or len(last_end) != 2:
            return None
        first_start = outer[0].get("a")
        if not isinstance(first_start, list) or len(first_start) != 2:
            return None
        if max(
            abs(float(last_end[0]) - float(first_start[0])),
            abs(float(last_end[1]) - float(first_start[1])),
        ) > 1e-6:
            return None
        # The sketch frame must be axis-aligned; otherwise AddLinPoly cannot
        # represent the resulting plane.
        axis_letters = ["x", "y", "z"]
        dims = ((axis_idx + 1) % 3, (axis_idx + 2) % 3)
        world_points: list[list[float]] = []
        for u, v in points:
            world = [
                origin[i] + x_axis[i] * u + y_axis[i] * v for i in range(3)
            ]
            world_points.append([world[dims[0]], world[dims[1]]])
        coord = origin[axis_idx] if sign > 0 else origin[axis_idx] - distance_f
        return {
            "kind": "polygon",
            "axis": axis_letters[axis_idx],
            "coord": coord,
            "points": world_points,
            "length": distance_f,
        }
    return None


def _snapshot_primitive_entries(
    inspection: SolidcraftInspection,
    snapshot_bodies: dict[str, dict[str, Any]],
    transform: dict[str, Any],
    options: SolidcraftImportOptions,
    warnings: list[str],
) -> dict[str, CadMeshObject]:
    if not options.use_primitives:
        return {}
    by_body: dict[str, dict[Any, dict[str, Any]]] = {}
    for feature in inspection.features:
        names: list[str] = []
        for key in ("creates", "bodies"):
            value = feature.get(key)
            if isinstance(value, list):
                names.extend(str(item) for item in value)
        feature_key = feature.get("id")
        if feature_key is None:
            feature_key = id(feature)
        for name in names:
            by_body.setdefault(name.casefold(), {})[feature_key] = feature
    result: dict[str, CadMeshObject] = {}
    for body in inspection.bodies:
        name = str(body.get("name") or "").strip()
        if isinstance(body.get("primitive"), dict):
            continue  # explicit manifest primitive wins
        raw = snapshot_bodies.get(name.casefold())
        if raw is not None and not bool(raw.get("closed", True)):
            continue
        features = list((by_body.get(name.casefold()) or {}).values())
        if len(features) != 1:
            continue
        feature = features[0]
        if bool(feature.get("suppressed", False)):
            continue
        primitive = _feature_primitive(feature)
        if primitive is None:
            continue
        try:
            entry = _entry_from_primitive(
                name,
                primitive,
                source_format="snapshot",
                source_path=inspection.manifest_path,
                transform=transform,
            )
        except ValueError as exc:
            warnings.append(f"Body {name!r}: primitive mapping skipped ({exc}).")
            continue
        result[name.casefold()] = entry
        warnings.append(
            f"Body {name!r}: exact {primitive['kind']} primitive from the "
            "Solidcraft timeline (no STL)."
        )
    return result


def _explicit_primitive_entries(
    inspection: SolidcraftInspection,
    transform: dict[str, Any],
    warnings: list[str],
) -> dict[str, CadMeshObject]:
    result: dict[str, CadMeshObject] = {}
    for body in inspection.bodies:
        primitive = body.get("primitive")
        if not isinstance(primitive, dict):
            continue
        name = str(body.get("name") or "").strip()
        try:
            result[name.casefold()] = _entry_from_primitive(
                name,
                primitive,
                source_format="primitive",
                source_path=inspection.manifest_path,
                transform=transform,
            )
        except ValueError as exc:
            raise ValueError(f"Body {name!r}: {exc}") from exc
    return result


def _primitive_from_entry(
    body: dict[str, Any],
    entry: CadMeshObject,
    *,
    material_name: str,
    material_priority: int,
    import_id: str,
    source_key: str,
    representation: str,
) -> dict[str, Any]:
    name = str(body.get("name") or entry.name).strip()
    priority = int(body.get("priority", material_priority) or material_priority)
    if entry.primitive:
        payload = dict(entry.primitive)
        kind = str(payload.pop("kind", "") or "box")
        primitive: dict[str, Any] = {
            "kind": kind,
            "name": name,
            "material": material_name,
            "priority": priority,
            **payload,
        }
        primitive.setdefault("start", list(entry.bounds_min or [0.0, 0.0, 0.0]))
        primitive.setdefault("stop", list(entry.bounds_max or [0.0, 0.0, 0.0]))
    else:
        mesh = entry.npy_path or entry.stl_path
        primitive = {
            "kind": "stl",
            "name": name,
            "material": material_name,
            "priority": priority,
            "path": mesh,
            "mesh_path": mesh,
            "stl_path": entry.stl_path or "",
            "start": list(entry.bounds_min or [0.0, 0.0, 0.0]),
            "stop": list(entry.bounds_max or [0.0, 0.0, 0.0]),
            "triangle_count": int(entry.triangle_count),
        }
    primitive.update(
        {
            "source_format": "solidcraft",
            "source_file": source_key,
            "source_object": name,
            "solidcraft_import_id": import_id,
            "solidcraft_representation": representation,
        }
    )
    return primitive


def import_solidcraft_package(
    project: Project,
    inspection: SolidcraftInspection,
    options: SolidcraftImportOptions | None = None,
    *,
    mesh_dir: Path | str,
    freecad_cmd: str = "",
) -> SolidcraftImportResult:
    """Build a project copy with the package geometry, materials and ports."""
    opts = options if options is not None else _options_from_manifest(inspection)
    opts.import_mode = (
        str(opts.import_mode or "merge").strip().lower().replace("-", "_")
    )
    if opts.import_mode not in {"merge", "replace_geometry", "replace_all"}:
        opts.import_mode = "merge"
    if not inspection.ok:
        raise ValueError(
            "Solidcraft package is invalid:\n"
            + "\n".join(inspection.errors or inspection.warnings)
        )
    if str(opts.target_unit or "mm").lower() != "mm":
        raise ValueError("Solidcraft schema 1 imports only into mm projects.")
    mode = str(inspection.geometry.get("mode") or "").lower()
    mesh_root = Path(mesh_dir)
    mesh_root.mkdir(parents=True, exist_ok=True)
    transform = (
        dict(inspection.geometry.get("transform") or {})
        if isinstance(inspection.geometry.get("transform"), dict)
        else {}
    )
    # The transform lives at the manifest root, not inside geometry.  The
    # inspection keeps the original manifest in source_path; parse it once more
    # is unnecessary: accept both places for forward compatibility.
    if not transform:
        try:
            data = json.loads(Path(inspection.manifest_path).read_text(encoding="utf-8-sig"))
            raw_transform = data.get("transform")
            if isinstance(raw_transform, dict):
                transform = dict(raw_transform)
        except Exception:  # noqa: BLE001
            transform = {}
    warnings: list[str] = []
    project_copy = copy.deepcopy(project)
    source_key = _source_key(
        inspection.source_path if inspection.is_zip else inspection.manifest_path
    )
    import_id = inspection.import_id
    old_spec = getattr(project_copy, "solidcraft", None)
    previous_ids = {
        value
        for value in (
            str(getattr(old_spec, "import_id", "") or ""),
            import_id,
        )
        if value
    }

    # --- geometry ---------------------------------------------------------
    explicit_entries = _explicit_primitive_entries(
        inspection, transform, warnings
    )
    snapshot_sources: dict[str, dict[str, Any]] = {}
    if mode == "primitive":
        entries = dict(explicit_entries)
        missing = [
            str(body.get("name") or "")
            for body in inspection.bodies
            if str(body.get("name") or "").casefold() not in entries
        ]
        if missing:
            raise ValueError(
                "geometry.mode='primitive' needs bodies[].primitive for: "
                + ", ".join(missing)
            )
    elif mode == "snapshot":
        entries, snapshot_sources = _load_snapshot_bodies(
            inspection, mesh_root, transform, opts, warnings
        )
        entries.update(
            _snapshot_primitive_entries(
                inspection, snapshot_sources, transform, opts, warnings
            )
        )
        entries.update(explicit_entries)
    elif mode == "stl":
        mesh_bodies = [
            body
            for body in inspection.bodies
            if str(body.get("name") or "").casefold() not in explicit_entries
        ]
        geo_inspection = copy.copy(inspection)
        geo_inspection.bodies = mesh_bodies
        entries = _load_stl_bodies(
            geo_inspection, mesh_root, transform, opts, warnings
        )
        entries.update(explicit_entries)
    elif mode == "step":
        mesh_bodies = [
            body
            for body in inspection.bodies
            if str(body.get("name") or "").casefold() not in explicit_entries
        ]
        geo_inspection = copy.copy(inspection)
        geo_inspection.bodies = mesh_bodies
        entries = _load_step_bodies(
            geo_inspection,
            mesh_root,
            transform,
            opts,
            warnings,
            freecad_cmd,
        )
        entries.update(explicit_entries)
    else:
        raise ValueError(f"Unsupported geometry mode {mode!r}.")

    # --- materials --------------------------------------------------------
    materials_by_name, source_map = _material_dicts(inspection)
    material_defs: dict[str, MaterialDef] = {}
    materials_added = 0
    for raw in inspection.materials:
        material_name = str(raw.get("name") or "").strip()
        if not material_name:
            continue
        definition, added = _ensure_material(project_copy, raw, warnings)
        material_defs[material_name.casefold()] = definition
        materials_added += int(added)
    if opts.infer_materials and "pec" not in {
        item.name.casefold() for item in project_copy.materials
    }:
        definition, added = _ensure_material(
            project_copy,
            {"name": "PEC", "kind": "pec"},
            warnings,
        )
        material_defs["pec"] = definition
        materials_added += int(added)

    # --- bodies / primitives / assignments --------------------------------
    new_primitives: list[dict[str, Any]] = []
    new_assignments: list[GeomAssignment] = []
    object_names: list[str] = []
    mesh_paths: list[str] = []
    skipped_names: list[str] = []
    for body in inspection.bodies:
        name = str(body.get("name") or "").strip()
        entry = entries.get(name.casefold())
        if entry is None:
            message = f"Body {name!r}: geometry not found."
            if opts.allow_missing_bodies:
                warnings.append(message + " Skipped.")
                skipped_names.append(name)
                continue
            raise ValueError(message)
        raw_material = _target_material_for_body(
            body,
            materials_by_name=materials_by_name,
            source_map=source_map,
            snapshot_body=snapshot_sources.get(name.casefold()),
            options=opts,
            warnings=warnings,
        )
        if raw_material is None:
            skipped_names.append(name)
            continue
        definition = material_defs.get(raw_material.casefold())
        if definition is None:
            # fallback material may be defined in the project already
            definition = next(
                (
                    item
                    for item in project_copy.materials
                    if item.name.casefold() == raw_material.casefold()
                ),
                None,
            )
        if definition is None:
            if str(opts.unmapped_material or "").casefold() == "ignore":
                warnings.append(
                    f"Body {name!r}: target material {raw_material!r} missing; skipped."
                )
                skipped_names.append(name)
                continue
            raise ValueError(
                f"Body {name!r}: target material {raw_material!r} is not defined."
            )
        if definition.kind == "ignore":
            warnings.append(
                f"Body {name!r}: material {definition.name!r} is ignore; skipped."
            )
            skipped_names.append(name)
            continue
        representation = _boolean_representation(body, entry, opts, warnings)
        material_priority = 10
        raw_material_entry = materials_by_name.get(
            str(body.get("material") or definition.name).casefold()
        )
        if raw_material_entry is not None:
            try:
                material_priority = int(raw_material_entry.get("priority", 10))
            except (TypeError, ValueError):
                material_priority = 10
        primitive = _primitive_from_entry(
            body,
            entry,
            material_name=definition.name,
            material_priority=material_priority,
            import_id=import_id,
            source_key=source_key,
            representation=representation,
        )
        new_primitives.append(primitive)
        new_assignments.append(
            GeomAssignment(
                object_name=str(primitive["name"]),
                role=definition.kind,
                material=definition.name,
                priority=int(primitive.get("priority", 10)),
                notes=f"Solidcraft import {import_id}",
            )
        )
        object_names.append(str(primitive["name"]))
        if entry.npy_path:
            mesh_paths.append(entry.npy_path)
        elif entry.stl_path:
            mesh_paths.append(entry.stl_path)

    if not new_primitives:
        raise ValueError("No Solidcraft bodies could be imported.")

    # --- re-import merge --------------------------------------------------
    old_primitives = list(project_copy.primitives or [])
    previous_primitives = [
        item
        for item in old_primitives
        if str(item.get("source_format") or "") == "solidcraft"
        and (
            str(item.get("solidcraft_import_id") or "") in previous_ids
            or _source_key(str(item.get("source_file") or "")) == source_key
        )
    ]
    new_names = {
        str(item.get("name") or "").casefold()
        for item in new_primitives
        if item.get("name")
    }
    removed_primitives: list[dict[str, Any]] = []
    if opts.import_mode == "replace_all":
        kept = []
        removed_primitives = list(previous_primitives)
    elif opts.import_mode == "replace_geometry":
        kept = [item for item in old_primitives if item not in previous_primitives]
        removed_primitives = list(previous_primitives)
    else:
        kept = []
        # A non-Solidcraft body with the same name is a real conflict.
        for item in old_primitives:
            key = str(item.get("name") or "").casefold()
            is_previous = item in previous_primitives
            if key in new_names and not is_previous:
                raise ValueError(
                    f"Body {item.get('name')!r} already exists in the project; "
                    "use replace_geometry or rename it."
                )
            if is_previous and key in new_names:
                removed_primitives.append(item)
            else:
                kept.append(item)
    removed_names = {
        str(item.get("name") or "").casefold()
        for item in removed_primitives
        if item.get("name")
    }
    kept_assignments = (
        []
        if opts.import_mode == "replace_all"
        else [
            item
            for item in (project_copy.assignments or [])
            if str(item.object_name or "").casefold() not in removed_names
        ]
    )
    # Drop a duplicate assignment for a new body, then append the new ones.
    kept_assignments = [
        item
        for item in kept_assignments
        if str(item.object_name or "").casefold() not in new_names
    ]
    project_copy.primitives = kept + new_primitives
    project_copy.assignments = kept_assignments + new_assignments

    # --- ports ------------------------------------------------------------
    new_ports = _build_ports(inspection, transform, opts, warnings)
    previous_port_names = {
        str(name)
        for name in (getattr(old_spec, "port_names", None) or [])
        if str(name)
    }
    new_port_names = {port.name for port in new_ports}
    if opts.import_mode == "replace_all":
        project_copy.ports = []
    elif opts.import_mode == "replace_geometry" or opts.replace_ports:
        project_copy.ports = [
            port
            for port in project_copy.ports
            if port.name not in previous_port_names
        ]
    else:
        # merge: keep imported ports that the new package no longer names;
        # replace a previous imported port only when its name comes back.
        project_copy.ports = [
            port
            for port in project_copy.ports
            if not (
                port.name in previous_port_names and port.name in new_port_names
            )
        ]
    existing_port_names = {port.name.casefold() for port in project_copy.ports}
    ports_added = 0
    imported_port_names: list[str] = []
    for port in new_ports:
        if port.name.casefold() in existing_port_names:
            warnings.append(
                f"Port {port.name!r} already exists; imported port skipped."
            )
            continue
        project_copy.ports.append(port)
        existing_port_names.add(port.name.casefold())
        imported_port_names.append(port.name)
        ports_added += 1

    # --- frequency / boundaries / mesh -----------------------------------
    if inspection.frequency:
        start = float(inspection.frequency.get("start_hz", 0.0) or 0.0)
        stop = float(inspection.frequency.get("stop_hz", 0.0) or 0.0)
        if start > 0.0 and stop > start:
            project_copy.mesh.start_frequency = start
            project_copy.mesh.stop_frequency = stop
            target = inspection.frequency.get("target_hz")
            try:
                target_value = float(target) if target is not None else 0.0
            except (TypeError, ValueError):
                target_value = 0.0
            if target_value > 0.0:
                project_copy.mesh.target_frequency = target_value
            elif not (
                project_copy.mesh.target_frequency
                and start <= float(project_copy.mesh.target_frequency) <= stop
            ):
                project_copy.mesh.target_frequency = 0.5 * (start + stop)

    if inspection.boundaries:
        for side, kind in inspection.boundaries.items():
            if side in BOUNDARY_SIDES and str(kind).upper() in BOUNDARY_KINDS:
                setattr(project_copy.boundary, side, str(kind).upper())
        pml = inspection.boundaries.get("pml_size")
        if pml is not None:
            try:
                project_copy.boundary.pml_size = int(pml)
            except (TypeError, ValueError):
                pass
        margin = inspection.boundaries.get("air_margin_mm")
        if isinstance(margin, list) and len(margin) == 6:
            project_copy.boundary.air_margin = [
                "auto" if str(value).lower() == "auto" else float(value)
                for value in margin
            ]

    if inspection.mesh:
        preset = inspection.mesh.get("preset")
        if preset and str(preset).lower() in MESH_PRESETS:
            project_copy.mesh.preset = str(preset).lower()
        for key in ("min_cellsize_mm", "max_cellsize_mm"):
            if inspection.mesh.get(key) is not None:
                setattr(
                    project_copy.mesh,
                    key,
                    float(inspection.mesh[key]),
                )
        if inspection.mesh.get("cells_per_wavelength") is not None:
            project_copy.mesh.cells_per_wavelength = float(
                inspection.mesh["cells_per_wavelength"]
            )
        if inspection.mesh.get("target_frequency_hz") is not None:
            project_copy.mesh.target_frequency = float(
                inspection.mesh["target_frequency_hz"]
            )
        manual = inspection.mesh.get("manual_lines")
        if isinstance(manual, dict):
            lines = {
                axis: [float(value) for value in manual.get(axis, []) or []]
                for axis in ("x", "y", "z")
                if manual.get(axis)
            }
            if lines:
                project_copy.mesh.manual_mesh_lines = lines

    if inspection.sim:
        for key in ("end_criteria", "max_timesteps", "num_threads"):
            if inspection.sim.get(key) is not None:
                value = inspection.sim[key]
                if key == "max_timesteps":
                    project_copy.sim.max_timesteps = int(value)
                elif key == "num_threads":
                    project_copy.sim.num_threads = int(value)
                else:
                    project_copy.sim.end_criteria = float(value)

    # --- provenance -------------------------------------------------------
    geometry_path = (
        inspection.source_path if inspection.is_zip else inspection.manifest_path
    )
    geometry_file = GeometryFile(
        path=geometry_path,
        format="solidcraft",
        unit="mm",
        object_names=list(object_names),
    )
    project_copy.geometry_files = [
        item
        for item in project_copy.geometry_files
        if _source_key(item.path) != source_key
    ] + [geometry_file]

    spec = old_spec if old_spec is not None else getattr(
        project_copy, "solidcraft", None
    )
    if spec is None:
        from app.models.project import SolidcraftSpec

        spec = SolidcraftSpec()
    spec.source = geometry_path
    spec.design = str(inspection.source.get("design") or "")
    spec.revision = str(inspection.source.get("revision") or "")
    spec.import_id = import_id
    spec.snapshot_schema = int(
        inspection.source.get("snapshot_schema", 0) or 0
    )
    spec.last_import = datetime.now(timezone.utc).isoformat()
    spec.port_names = imported_port_names
    spec.material_map = dict(opts.material_map or {})
    spec.options = {
        "import_mode": opts.import_mode,
        "replace_ports": bool(opts.replace_ports),
        "unmapped_material": opts.unmapped_material,
        "infer_materials": bool(opts.infer_materials),
        "allow_missing_bodies": bool(opts.allow_missing_bodies),
        "require_excitation": bool(opts.require_excitation),
        "max_triangles_per_body": int(opts.max_triangles_per_body),
        "sheet_thickness_mm": float(opts.sheet_thickness_mm),
        "use_primitives": bool(opts.use_primitives),
        "material_map": dict(opts.material_map or {}),
        "extra_ports": [dict(item) for item in (opts.extra_ports or [])],
        "copy_geometry_into_project": bool(opts.copy_geometry_into_project),
    }
    project_copy.solidcraft = spec

    summary = {
        "added": len(new_primitives),
        "replaced": len(removed_primitives),
        "removed": len(removed_primitives),
        "materials_added": materials_added,
        "ports_added": ports_added,
        "ports_replaced": len(previous_port_names),
        "skipped": len(skipped_names),
    }
    return SolidcraftImportResult(
        project=project_copy,
        primitives=new_primitives,
        materials=[
            {
                "name": item.name,
                "kind": item.kind,
                "epsilon": item.epsilon,
                "permeability": item.permeability,
                "kappa": item.kappa,
                "tand": item.tand,
            }
            for item in material_defs.values()
        ],
        ports=new_ports,
        object_names=object_names,
        mesh_paths=mesh_paths,
        warnings=warnings + list(inspection.warnings),
        ok=True,
        source_key=source_key,
        import_id=import_id,
        summary=summary,
    )


def apply_solidcraft_to_project(
    project: Project,
    result: SolidcraftImportResult,
) -> dict[str, int]:
    """Copy the imported fields from ``result.project`` onto ``project``."""
    imported = result.project
    project.primitives = list(imported.primitives or [])
    project.assignments = list(imported.assignments or [])
    project.materials = list(imported.materials or [])
    project.ports = list(imported.ports or [])
    project.geometry_files = list(imported.geometry_files or [])
    project.mesh = copy.deepcopy(imported.mesh)
    project.boundary = copy.deepcopy(imported.boundary)
    project.sim = copy.deepcopy(imported.sim)
    project.solidcraft = copy.deepcopy(imported.solidcraft)
    return dict(result.summary or {})
