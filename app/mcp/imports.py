"""Geometry import helpers for the MCP server (STL/OBJ/STEP/FCStd)."""

from __future__ import annotations

import copy
import shutil
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.freecad_io.cst_import import (
    CST_MANIFEST_NAMES,
    apply_cst_to_project,
    import_cst_package,
    inspect_cst_package,
)
from app.freecad_io.freecad_mesh import tessellate_cad_to_meshes
from app.freecad_io.stl_import import load_stl_meshes, stl_primitives_from_meshes
from app.mcp.session import SessionError
from app.models.project import GeomAssignment, GeometryFile, Project

_MESH_FORMATS = {"stl", "obj", "json"}
_BOARD_FORMATS = {"cst", "gerber", "kicad"}
_GERBER_SUFFIXES = {
    ".gbr",
    ".gtl",
    ".gbl",
    ".gts",
    ".gbs",
    ".gto",
    ".gbo",
    ".drl",
    ".xln",
    ".gbrjob",
}


@dataclass
class GeometryImportResult:
    project: Project
    primitives: list[dict]
    imported_objects: list[dict]
    geometry_file: GeometryFile
    mesh_paths: list[str]
    warnings: list[str]


def _source_stem(source: Path) -> str:
    return source.stem or source.name or "geometry"


def _copy_source(source: Path, geometry_root: Path, copy_into_project: bool) -> Path:
    if not copy_into_project:
        return source
    geometry_root.mkdir(parents=True, exist_ok=True)
    stem = _source_stem(source)
    if source.is_file() and source.suffix.lower() == ".json":
        # A manifest references sibling mesh files; copy the manifest and the
        # mesh files next to it, not the whole folder (which may contain the
        # project itself).
        target_dir = geometry_root / stem
        target_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target_dir / source.name)
        for item in source.parent.iterdir():
            if item.is_file() and item.suffix.lower() in {".stl", ".obj"}:
                shutil.copy2(item, target_dir / item.name)
        return target_dir / source.name
    if source.is_file():
        target_dir = geometry_root / stem
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / source.name
        shutil.copy2(source, target)
        return target
    target = geometry_root / source.name
    shutil.copytree(source, target, dirs_exist_ok=True)
    return target


def _zip_format(source: Path) -> str | None:
    try:
        with zipfile.ZipFile(source) as archive:
            names = archive.namelist()
    except (OSError, zipfile.BadZipFile):
        return None
    basenames = {Path(name).name.lower() for name in names}
    if any(name in basenames for name in CST_MANIFEST_NAMES):
        return "cst"
    if any(Path(name).suffix.lower() in _GERBER_SUFFIXES for name in names):
        return "gerber"
    return None


def _normalize_format(source: Path, requested: str) -> str:
    fmt = str(requested or "auto").strip().lower()
    if fmt in {"step", "stp"}:
        return "step"
    if fmt == "auto":
        if source.is_dir():
            names = {item.name.lower() for item in source.iterdir() if item.is_file()}
            if any(name in names for name in CST_MANIFEST_NAMES):
                return "cst"
            if any(item.suffix.lower() in _GERBER_SUFFIXES for item in source.iterdir() if item.is_file()):
                return "gerber"
            return "stl"
        suffix = source.suffix.lower()
        if suffix == ".zip":
            detected = _zip_format(source)
            if detected:
                return detected
            raise SessionError(
                "E_FORMAT",
                "ZIP contains neither a CST manifest nor Gerber/Excellon files.",
                hint="Pass format='cst' or format='gerber' explicitly.",
            )
        if suffix == ".kicad_pcb":
            return "kicad"
        if suffix == ".cst":
            raise SessionError(
                "E_UNSUPPORTED",
                "The proprietary .cst container is not parsed.",
                hint="Export a CST package (manifest.json + STL) and import that folder or ZIP.",
            )
        if suffix in _GERBER_SUFFIXES:
            return "gerber"
        if suffix in {".step", ".stp"}:
            return "step"
        if suffix == ".fcstd":
            return "fcstd"
        if suffix == ".json":
            return "json"
        if suffix in {".stl", ".obj"}:
            return suffix.lstrip(".")
        raise SessionError(
            "E_FORMAT",
            f"Unsupported geometry source: {source.suffix or source.name}",
            hint="Use STEP, STP, FCStd, STL, OBJ, CST package, Gerber or KiCad.",
        )
    if fmt in {"fcstd", "step", "stl", "obj", "json", "cst", "gerber", "kicad"}:
        return fmt
    raise SessionError(
        "E_UNSUPPORTED",
        f"Geometry format '{fmt}' is not implemented in this prototype.",
        hint="Supported: STEP/STP, FCStd, STL, OBJ, JSON, CST, Gerber and KiCad.",
    )


def _material_info(project: Project, material: str) -> tuple[str, str, GeomAssignment]:
    wanted = str(material or "copper").strip() or "copper"
    definition = next(
        (
            item
            for item in project.materials
            if str(item.name).casefold() == wanted.casefold()
        ),
        None,
    )
    if definition is None:
        raise SessionError(
            "E_VALIDATION",
            f"Material '{wanted}' does not exist in the project.",
            hint="Add it with voems_project_patch (add_material) first.",
        )
    role = str(definition.kind or "pec")
    if role not in {"pec", "dielectric", "conducting_sheet", "lumped_rlc", "ignore"}:
        role = "pec"
    return definition.name, role, GeomAssignment(
        object_name="", role=role, material=definition.name
    )


def _analytic_primitive(
    obj,
    *,
    material: str,
    priority: int,
    source_file: str,
    source_format: str,
) -> dict:
    payload = dict(obj.primitive or {})
    kind = str(payload.pop("kind", "") or "")
    primitive: dict[str, Any] = {"kind": kind, "name": obj.name}
    primitive.update(payload)
    primitive.setdefault("start", list(obj.bounds_min or [0, 0, 0]))
    primitive.setdefault("stop", list(obj.bounds_max or [0, 0, 0]))
    primitive["material"] = material
    primitive["priority"] = int(priority)
    primitive["source_format"] = source_format
    primitive["source_file"] = source_file
    return primitive


def _board_import(
    project: Project,
    import_source: Path,
    fmt: str,
    mesh_dir: Path,
    warnings: list[str],
) -> GeometryImportResult:
    project_copy = copy.deepcopy(project)
    if fmt == "cst":
        try:
            inspection = inspect_cst_package(import_source)
        except Exception as exc:  # noqa: BLE001
            raise SessionError(
                "E_IMPORT", f"CST package could not be inspected: {exc}"
            ) from exc
        if not inspection.ok and not inspection.objects:
            raise SessionError(
                "E_IMPORT",
                "No usable CST objects in the package.",
                details={"warnings": list(inspection.warnings)},
            )
        options = project_copy.cst.import_options("mm")
        result = import_cst_package(inspection, options, out_dir=mesh_dir)
        warnings.extend(result.warnings)
        if not result.ok:
            raise SessionError(
                "E_IMPORT",
                "CST package produced no primitives.",
                details={"warnings": list(result.warnings)},
            )
        apply_cst_to_project(project_copy, result, import_source, project_copy.cst)
        primitives = list(result.primitives)
        object_names = [str(item.get("name")) for item in primitives if item.get("name")]
    elif fmt == "gerber":
        try:
            from app.freecad_io.gerber_import import (
                apply_gerber_to_project,
                import_gerber_set,
            )
        except Exception as exc:  # noqa: BLE001
            raise SessionError(
                "E_ENGINE", f"Gerber importer unavailable: {exc}"
            ) from exc
        try:
            result = import_gerber_set(
                import_source, project_copy.gerber.import_options()
            )
        except ImportError as exc:
            raise SessionError(
                "E_ENGINE",
                f"Gerber import needs gerbonara: {exc}",
                hint="Install gerbonara in .venv-mcp.",
            ) from exc
        except Exception as exc:  # noqa: BLE001 - parser errors are user-facing
            raise SessionError(
                "E_IMPORT", f"Gerber import failed: {exc}"
            ) from exc
        warnings.extend(result.warnings)
        if not result.ok:
            raise SessionError(
                "E_IMPORT",
                "Gerber package produced no primitives.",
                details={"warnings": list(result.warnings)},
            )
        apply_gerber_to_project(
            project_copy, result, import_source, project_copy.gerber
        )
        primitives = list(result.primitives)
        object_names = [str(item.get("name")) for item in primitives if item.get("name")]
    elif fmt == "kicad":
        try:
            from app.freecad_io.kicad_import import (
                apply_kicad_to_project,
                import_kicad_pcb,
            )
        except Exception as exc:  # noqa: BLE001
            raise SessionError(
                "E_ENGINE", f"KiCad importer unavailable: {exc}"
            ) from exc
        try:
            result = import_kicad_pcb(
                import_source,
                project_copy.kicad.import_options(),
                mesh_dir=mesh_dir,
            )
        except Exception as exc:  # noqa: BLE001
            raise SessionError(
                "E_IMPORT", f"KiCad import failed: {exc}"
            ) from exc
        warnings.extend(result.warnings)
        if not result.ok:
            raise SessionError(
                "E_IMPORT",
                "KiCad board produced no primitives.",
                details={"warnings": list(result.warnings)},
            )
        apply_kicad_to_project(
            project_copy, result, import_source, project_copy.kicad
        )
        primitives = list(result.primitives)
        object_names = [str(item.get("name")) for item in primitives if item.get("name")]
    else:  # pragma: no cover - guarded by the caller
        raise SessionError("E_UNSUPPORTED", f"Unsupported board format: {fmt}")

    mesh_paths = [
        str(item.get("path") or item.get("mesh_path") or "")
        for item in primitives
        if item.get("path") or item.get("mesh_path")
    ]
    existing_geometry = None
    for index, item in enumerate(project_copy.geometry_files):
        try:
            same = Path(item.path).resolve() == Path(import_source).resolve()
        except OSError:
            same = False
        if same:
            existing_geometry = index
            break
    geometry_file = GeometryFile(
        path=str(import_source),
        format=fmt,
        unit="mm",
        mesh_path=mesh_paths[0] if mesh_paths else "",
        object_names=object_names,
    )
    if existing_geometry is None:
        project_copy.geometry_files.append(geometry_file)
    else:
        project_copy.geometry_files[existing_geometry] = geometry_file

    imported_objects = [
        {
            "name": str(item.get("name") or ""),
            "format": fmt,
            "triangles": int(item.get("triangle_count", 0) or 0),
            "bounds_mm": {
                "min": list(item.get("start") or [0, 0, 0]),
                "max": list(item.get("stop") or [0, 0, 0]),
            },
            "primitive_kind": item.get("kind"),
            "material": item.get("material"),
            "priority": item.get("priority"),
        }
        for item in primitives
    ]
    return GeometryImportResult(
        project=project_copy,
        primitives=list(project_copy.primitives or []),
        imported_objects=imported_objects,
        geometry_file=geometry_file,
        mesh_paths=mesh_paths,
        warnings=warnings,
    )


def import_geometry(
    project: Project,
    source: Path,
    *,
    requested_format: str,
    material: str,
    priority: int,
    replace: bool,
    copy_into_project: bool,
    geometry_root: Path,
    mesh_dir: Path,
    freecad_cmd: str,
    linear_deflection: float = 0.15,
) -> GeometryImportResult:
    fmt = _normalize_format(source, requested_format)
    if priority < 0:
        raise SessionError("E_SCHEMA", "priority must be >= 0.")
    if linear_deflection <= 0:
        raise SessionError("E_SCHEMA", "linear_deflection must be > 0.")

    warnings: list[str] = []
    mesh_dir.mkdir(parents=True, exist_ok=True)

    import_source = _copy_source(source, geometry_root, copy_into_project)
    if import_source != source:
        warnings.append(f"Copied geometry into {import_source}")

    if fmt in _BOARD_FORMATS:
        if material != "copper" or priority != 10 or linear_deflection != 0.15:
            warnings.append(
                "material/priority/linear_deflection are ignored for "
                "CST/Gerber/KiCad; their own materials and stackup win."
            )
        return _board_import(project, import_source, fmt, mesh_dir, warnings)

    material_name, role, _assignment_template = _material_info(project, material)
    if fmt in _MESH_FORMATS:
        loaded = load_stl_meshes(import_source, out_dir=mesh_dir)
        warnings.extend(loaded.warnings)
        if not loaded.ok:
            raise SessionError(
                "E_IMPORT",
                f"No meshes could be read from {import_source}.",
                details={"warnings": loaded.warnings},
            )
        objects = list(loaded.objects)
    else:
        if not str(freecad_cmd or "").strip():
            raise SessionError(
                "E_FREECAD",
                "FreeCADCmd is not configured; STEP/FCStd cannot be tessellated.",
                hint="Set Tools -> Settings -> Paths -> FreeCADCmd in the app.",
            )
        loaded = tessellate_cad_to_meshes(
            import_source,
            freecad_cmd=freecad_cmd,
            out_dir=mesh_dir,
            linear_deflection=float(linear_deflection),
        )
        warnings.extend(loaded.warnings)
        if not loaded.ok:
            raise SessionError(
                "E_FREECAD",
                f"FreeCAD tessellation failed for {import_source}.",
                details={"warnings": loaded.warnings, "log": loaded.log[-2000:]},
            )
        objects = list(loaded.objects)

    if not objects:
        raise SessionError("E_IMPORT", f"No usable geometry objects in {import_source}.")

    project_copy = copy.deepcopy(project)
    primitives = list(project_copy.primitives or [])
    existing_by_name = {
        str(item.get("name") or "").casefold(): index
        for index, item in enumerate(primitives)
    }
    object_names = [str(obj.name) for obj in objects]
    collisions = [
        name for name in object_names if name.casefold() in existing_by_name
    ]
    if collisions and not replace:
        raise SessionError(
            "E_VALIDATION",
            "Geometry object names already exist in the project.",
            hint="Use replace=true to update them, or remove/rename the existing primitives.",
            details={"collisions": collisions},
        )

    new_primitives: list[dict] = []
    imported_objects: list[dict] = []
    mesh_paths: list[str] = []
    assignment_by_name = {
        str(item.object_name).casefold(): item for item in project_copy.assignments
    }
    for obj in objects:
        if obj.primitive:
            primitive = _analytic_primitive(
                obj,
                material=material_name,
                priority=int(priority),
                source_file=str(import_source),
                source_format=fmt,
            )
        else:
            built = stl_primitives_from_meshes(
                [obj],
                material=material_name,
                priority=int(priority),
                source_file=str(import_source),
                source_format=fmt,
            )
            if not built:
                warnings.append(f"No simulation mesh for {obj.name}")
                continue
            primitive = built[0]
        mesh_path = obj.npy_path or obj.stl_path
        if mesh_path:
            mesh_paths.append(mesh_path)
        new_primitives.append(primitive)

        assignment = assignment_by_name.get(str(obj.name).casefold())
        if assignment is None:
            assignment = GeomAssignment(
                object_name=str(obj.name),
                role=role,
                material=material_name,
                priority=int(priority),
            )
            project_copy.assignments.append(assignment)
            assignment_by_name[str(obj.name).casefold()] = assignment
        else:
            assignment.role = role
            assignment.material = material_name
            assignment.priority = int(priority)

        imported_objects.append(
            {
                "name": primitive["name"],
                "format": fmt,
                "triangles": int(getattr(obj, "triangle_count", 0) or 0),
                "bounds_mm": {
                    "min": list(obj.bounds_min or [0, 0, 0]),
                    "max": list(obj.bounds_max or [0, 0, 0]),
                },
                "primitive_kind": primitive.get("kind"),
                "material": material_name,
                "priority": int(priority),
            }
        )

    if not new_primitives:
        raise SessionError("E_IMPORT", "No primitives could be built from the geometry.")

    for primitive in new_primitives:
        key = str(primitive["name"]).casefold()
        if key in existing_by_name:
            primitives[existing_by_name[key]] = primitive
        else:
            existing_by_name[key] = len(primitives)
            primitives.append(primitive)
    project_copy.primitives = primitives

    geometry_file = GeometryFile(
        path=str(import_source),
        format=fmt,
        unit="mm",
        mesh_path=mesh_paths[0] if mesh_paths else "",
        object_names=object_names,
    )
    existing_geometry = None
    for index, item in enumerate(project_copy.geometry_files):
        try:
            same = Path(item.path).resolve() == Path(import_source).resolve()
        except OSError:
            same = False
        if same:
            existing_geometry = index
            break
    if existing_geometry is None:
        project_copy.geometry_files.append(geometry_file)
    else:
        project_copy.geometry_files[existing_geometry] = geometry_file

    return GeometryImportResult(
        project=project_copy,
        primitives=primitives,
        imported_objects=imported_objects,
        geometry_file=geometry_file,
        mesh_paths=mesh_paths,
        warnings=warnings,
    )
