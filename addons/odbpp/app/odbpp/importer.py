"""Native ODB++ import as CSXCAD primitives.

Reads an ODB++ product-model folder, ZIP or tar archive without external
ODB++ libraries.  The matrix supplies the copper layer order, polarity and
drill spans; step profile, per-layer features, drill tool tables and optional
netlists supply the geometry and port metadata.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from shapely import affinity
from shapely.geometry import box
from shapely.ops import unary_union

from app.freecad_io.gerber_import import _iter_polygons, _polygon_primitives
from app.freecad_io.kicad_import import _copper_mesh_primitives
from app.odbpp.features import OdbFeaturesFile
from app.odbpp.product import (
    OdbppLayerDef,
    OdbppProduct,
    open_product_root,
    features_bounds,
)
from app.odbpp.render import (
    OdbppSymbolLibrary,
    layer_feature_image,
    profile_geometry,
    unit_to_mm,
)


# --------------------------------------------------------------------------- #
# Settings / results
# --------------------------------------------------------------------------- #
@dataclass
class OdbppImportOptions:
    #: fallback total board thickness when the step attrlist has none
    board_thickness_mm: float = 1.6
    copper_thickness_mm: float = 0.035
    copper_as_sheet: bool = True
    #: "" = derive from copper_as_sheet; "sheet" | "prism" | "mesh"
    copper_mode: str = ""
    #: Automatically emit one STL/Polyhedron mesh primitive for a copper layer
    #: whose polygon-with-holes triangulation would exceed this many triangles.
    #: Prevents hundreds of thousands of tiny AddPolygon primitives on large
    #: PCB pours.  0 disables this triangle-complexity trigger.
    auto_mesh_threshold: int = 1500
    #: Also fall back to one mesh primitive per copper layer when the layer
    #: would produce more than this many separate AddPolygon parts (e.g. a
    #: signal layer with hundreds of isolated pads/traces/no-hole pours).
    #: 0 disables this primitive-count trigger.
    auto_mesh_max_primitives: int = 128
    #: Optional rectangular cutout in original ODB++ coordinates (mm, Y-up):
    #: [x_min, y_min, x_max, y_max].  Empty/None imports the full board.
    cutout_bounds_mm: list[float] | None = None
    #: Optional subset of copper layer names (matrix order preserved);
    #: empty = all copper layers.
    selected_copper_layers: list[str] = field(default_factory=list)
    substrate_material: str = "odbpp_substrate"
    substrate_epsilon: float = 4.4
    substrate_tand: float = 0.02
    via_plating_radius_mm: float = 0.025
    #: VIA tools (laser/photo/standard vias)
    include_vias: bool = True
    #: PLATED drill tools (component / press-fit holes)
    include_plated_holes: bool = True
    include_npth: bool = False
    #: ODB++ Y is already standard math orientation (Y up); default off.
    flip_y: bool = False
    arc_error_mm: float = 0.01
    simplify_mm: float = 0.0
    min_area_mm2: float = 0.005
    clip_to_outline: bool = True
    create_substrate: bool = True


@dataclass
class OdbppStackupLayer:
    name: str
    kind: str = "copper"  # copper | dielectric | drill | mask | silk | other
    layer_type: str = ""
    polarity: str = "POSITIVE"
    thickness_mm: float = 0.0
    row: int = 0
    feature_count: int = 0


@dataclass
class OdbppInspection:
    board_name: str = ""
    product_name: str = ""
    step_name: str = ""
    units: str = "INCH"
    copper_layers: list[str] = field(default_factory=list)
    stackup: list[OdbppStackupLayer] = field(default_factory=list)
    board_thickness_mm: float = 0.0
    via_count: int = 0
    drill_count: int = 0
    pad_count: int = 0
    track_count: int = 0
    surface_count: int = 0
    outline_bounds_mm: list[float] | None = None
    warnings: list[str] = field(default_factory=list)
    ok: bool = False


@dataclass
class OdbppImportResult:
    primitives: list[dict[str, Any]] = field(default_factory=list)
    layers: list[dict[str, Any]] = field(default_factory=list)
    materials: list[dict[str, Any]] = field(default_factory=list)
    stackup: list[OdbppStackupLayer] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    board_name: str = ""
    product_name: str = ""
    step_name: str = ""
    units: str = "INCH"
    board_thickness_mm: float = 0.0
    via_count: int = 0
    pad_count: int = 0
    track_count: int = 0
    surface_count: int = 0
    pad_barrel_count: int = 0
    npth_count: int = 0
    slot_count: int = 0
    ok: bool = False


def _extend_unique(target: list[str], items: list[str]) -> None:
    seen = set(target)
    for item in items:
        if item and item not in seen:
            target.append(item)
            seen.add(item)


def normalize_cutout_bounds(
    value: Any,
) -> tuple[float, float, float, float] | None:
    """Validate/normalize ``[x_min, y_min, x_max, y_max]`` in mm."""
    if value is None:
        return None
    if isinstance(value, str):
        value = [part.strip() for part in value.split(",") if part.strip()]
    try:
        items = [float(v) for v in value]
    except (TypeError, ValueError):
        raise ValueError(
            "cutout_bounds_mm must be [x_min, y_min, x_max, y_max] in mm."
        ) from None
    if len(items) != 4:
        raise ValueError(
            "cutout_bounds_mm must contain exactly four numbers "
            "[x_min, y_min, x_max, y_max]."
        )
    xmin, ymin, xmax, ymax = items
    if not (xmin < xmax and ymin < ymax):
        raise ValueError(
            "cutout_bounds_mm requires x_min < x_max and y_min < y_max."
        )
    return xmin, ymin, xmax, ymax


def _cutout_window(opts: OdbppImportOptions):
    bounds = normalize_cutout_bounds(opts.cutout_bounds_mm)
    if bounds is None:
        return None
    xmin, ymin, xmax, ymax = bounds
    return box(xmin, ymin, xmax, ymax)


def _layer_kind(layer: OdbppLayerDef) -> str:
    if layer.is_copper:
        return "copper"
    if layer.is_dielectric:
        return "dielectric"
    if layer.is_drill:
        return "drill"
    ltype = layer.type.upper()
    if "SOLDER_MASK" in ltype or ltype == "MASK":
        return "mask"
    if "SILK" in ltype:
        return "silk"
    return "other"


def _stackup_entries(
    product: OdbppProduct,
    opts: OdbppImportOptions,
    *,
    feature_counts: dict[str, int] | None = None,
) -> list[OdbppStackupLayer]:
    counts = feature_counts or {}
    entries: list[OdbppStackupLayer] = []
    for layer in product.layers:
        kind = _layer_kind(layer)
        thickness = 0.0
        if kind == "copper":
            thickness = float(opts.copper_thickness_mm)
        elif kind == "dielectric":
            thickness = product.dielectric_thickness_mm(layer.name)
        entries.append(
            OdbppStackupLayer(
                name=layer.name,
                kind=kind,
                layer_type=layer.type,
                polarity=layer.polarity,
                thickness_mm=float(thickness),
                row=int(layer.row),
                feature_count=int(counts.get(layer.name, 0)),
            )
        )
    return entries


def _tool_size_mm(tool, factor: float) -> float:
    for raw in (tool.finish_size, tool.drill_size):
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = -1.0
        if value > 0:
            return value * factor
    return 0.0


def _drill_tool_info(
    product: OdbppProduct,
    layer: OdbppLayerDef,
    feature,
    features: OdbFeaturesFile,
    symbols: OdbppSymbolLibrary,
    tools: dict,
    tool_units: str,
) -> tuple[str, float]:
    """Return ``(tool_type, diameter_mm)`` for one drill feature."""
    factor = 0.0254 if str(tool_units or "").upper() == "INCH" else 0.001
    tool = tools.get(int(feature.dcode))
    symbol_diameter = 0.0
    file_units = features.units or product.units
    ref = features.symbols.get(feature.sym)
    if ref is not None:
        geom = symbols.symbol_geometry(ref, file_units)
        if not geom.is_empty:
            minx, miny, maxx, maxy = geom.bounds
            symbol_diameter = max(maxx - minx, maxy - miny)
    if tool is None and tools:
        # Some exporters leave dcode=0 and rely on the hole symbol size (or
        # the single tool in the table); match by finished/drilled diameter.
        matches = []
        if symbol_diameter > 0:
            for candidate in tools.values():
                sizes = [
                    size
                    for size in (
                        _tool_size_mm_from(candidate.finish_size, factor),
                        _tool_size_mm_from(candidate.drill_size, factor),
                    )
                    if size > 0
                ]
                tol = max(0.01, 0.05 * symbol_diameter)
                if any(abs(size - symbol_diameter) <= tol for size in sizes):
                    matches.append(candidate)
        if len(matches) == 1:
            tool = matches[0]
        elif len(tools) == 1:
            tool = next(iter(tools.values()))
    tool_type = str(getattr(tool, "type", "PLATED") or "PLATED").upper()
    diameter = 0.0
    if tool is not None:
        diameter = _tool_size_mm(tool, factor)
    if diameter <= 0:
        diameter = symbol_diameter
    return tool_type, float(diameter)


def _tool_size_mm_from(raw, factor: float) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0.0
    return value * factor if value > 0 else 0.0


def _estimate_layer_output(geom) -> tuple[int, int]:
    """Return ``(estimated_triangles, estimated_primitives)`` for a layer.

    Simple polygons become one AddPolygon each.  Polygons with holes are
    triangulated: Delaunay of all boundary vertices produces roughly twice as
    many candidate triangles as vertices, and the inside filter keeps a large
    fraction (roughly one per vertex).
    """
    triangles = 0
    primitives = 0
    for poly in _iter_polygons(geom):
        interiors = getattr(poly, "interiors", None)
        if not interiors:
            triangles += 1
            primitives += 1
            continue
        vertex_count = len(poly.exterior.coords)
        for ring in interiors:
            vertex_count += len(ring.coords)
        triangles += max(1, 2 * vertex_count)
        primitives += max(1, vertex_count)
    return int(triangles), int(primitives)


def _estimate_polygon_triangles(geom) -> int:
    """Cheap upper estimate of triangles needed for polygon-with-holes output."""
    return _estimate_layer_output(geom)[0]


def _transform_geom(geom, flip_y: bool, dx: float, dy: float):
    if geom is None or geom.is_empty:
        return geom
    if flip_y:
        geom = affinity.scale(geom, xfact=1.0, yfact=-1.0, origin=(0, 0))
    return affinity.translate(geom, dx, dy)


def _outline_from_product(
    product: OdbppProduct,
    opts: OdbppImportOptions,
    symbols: OdbppSymbolLibrary,
    warnings: list[str],
):
    profile = product.profile_features(arc_error=opts.arc_error_mm)
    if profile is not None:
        _extend_unique(warnings, profile.warnings)
        geom = profile_geometry(profile, symbols)
        if geom is not None and not geom.is_empty:
            return geom
        warnings.append(
            "Step profile has no usable surface geometry; falling back to the "
            "copper bounding box."
        )
        return None
    warnings.append(
        "No step profile found; board outline falls back to the copper "
        "bounding box."
    )
    return None


# --------------------------------------------------------------------------- #
# Inspection
# --------------------------------------------------------------------------- #
def inspect_odbpp(
    source: str | Path,
    opts: OdbppImportOptions | None = None,
) -> OdbppInspection:
    """Cheap pre-import view of an ODB++ product model for the dialog."""
    opts = opts or OdbppImportOptions()
    result = OdbppInspection(board_name=Path(source).stem)
    try:
        with open_product_root(source) as (root, source_path):
            product = OdbppProduct(root, source_path)
    except Exception as exc:  # noqa: BLE001 - report to GUI
        result.warnings.append(f"ODB++ product model could not be read: {exc}")
        return result

    result.product_name = product.name
    result.step_name = product.step_name
    result.units = product.units
    result.board_name = product.name or result.board_name
    result.board_thickness_mm = product.board_thickness_mm(opts.board_thickness_mm)
    _extend_unique(result.warnings, product.warnings)

    feature_counts: dict[str, int] = {}
    feature_bounds_mm: list[tuple[float, float, float, float]] = []
    warnings: list[str] = []
    symbols = OdbppSymbolLibrary(product, arc_error=opts.arc_error_mm, warnings=warnings)
    for layer in product.layers:
        if layer.is_copper:
            features = product.layer_features(layer.name, arc_error=opts.arc_error_mm)
            raw_bounds = features_bounds(features.features)
            if raw_bounds is not None:
                fb_scale = unit_to_mm(features.units or product.units)
                feature_bounds_mm.append(
                    tuple(v * fb_scale for v in raw_bounds)  # type: ignore[arg-type]
                )
            feature_counts[layer.name] = len(
                [f for f in features.features if f.kind != "text"]
            )
            for f in features.features:
                if f.kind == "pad":
                    result.pad_count += 1
                elif f.kind in ("line", "arc"):
                    result.track_count += 1
                elif f.kind == "surface":
                    result.surface_count += 1
        elif layer.is_drill:
            features = product.layer_features(layer.name, arc_error=opts.arc_error_mm)
            tools_units, tools = product.tools(layer.name)
            for f in features.features:
                if f.kind == "pad":
                    result.drill_count += 1
                    tool_type, _diameter = _drill_tool_info(
                        product, layer, f, features, symbols, tools, tools_units
                    )
                    if tool_type in ("VIA", "PLATED"):
                        result.via_count += 1
                elif f.kind in ("line", "arc"):
                    result.drill_count += 1
    result.copper_layers = [layer.name for layer in product.copper_layers()]
    result.stackup = _stackup_entries(product, opts, feature_counts=feature_counts)
    outline = _outline_from_product(product, opts, symbols, warnings)
    if outline is not None:
        result.outline_bounds_mm = [float(v) for v in outline.bounds]
    elif feature_bounds_mm:
        result.outline_bounds_mm = [
            float(min(b[0] for b in feature_bounds_mm)),
            float(min(b[1] for b in feature_bounds_mm)),
            float(max(b[2] for b in feature_bounds_mm)),
            float(max(b[3] for b in feature_bounds_mm)),
        ]
    if not result.copper_layers:
        warnings.append("No copper layers found in the ODB++ matrix.")
    _extend_unique(result.warnings, warnings)
    result.ok = True
    return result


# --------------------------------------------------------------------------- #
# Import
# --------------------------------------------------------------------------- #
def import_odbpp(
    source: str | Path,
    opts: OdbppImportOptions | None = None,
    mesh_dir: str | Path | None = None,
    progress=None,
) -> OdbppImportResult:
    """Import an ODB++ product-model folder/ZIP/tar archive.

    ``progress`` is an optional ``callable(str)`` receiving short stage
    messages (used by the GUI background worker).
    """
    opts = opts or OdbppImportOptions()
    result = OdbppImportResult(board_name=Path(source).stem)
    try:
        with open_product_root(source) as (root, source_path):
            product = OdbppProduct(root, source_path)
            _import_product(
                product, Path(source), opts, mesh_dir, result, progress=progress
            )
    except Exception as exc:  # noqa: BLE001 - surface parser errors to GUI
        result.warnings.append(f"ODB++ product model could not be read: {exc}")
        result.ok = False
        return result
    # Product-level fatal conditions are reported by returning before ok=True.
    if result.ok:
        return result
    if not result.warnings:
        result.warnings.append("ODB++ product model produced no primitives.")
    return result


def _import_product(
    product: OdbppProduct,
    source_path: Path,
    opts: OdbppImportOptions,
    mesh_dir: str | Path | None,
    result: OdbppImportResult,
    progress=None,
) -> None:
    def _progress(message: str) -> None:
        if progress is not None:
            try:
                progress(message)
            except Exception:  # noqa: BLE001 - progress must never break import
                pass

    result.product_name = product.name
    result.step_name = product.step_name
    result.units = product.units
    result.board_name = product.name or result.board_name
    _extend_unique(result.warnings, product.warnings)
    warnings = result.warnings
    _progress(
        f"ODB++: Produktmodell gelesen (Step '{product.step_name}', "
        f"{product.units}, {len(product.copper_layers())} Kupferlagen)"
    )

    symbols = OdbppSymbolLibrary(
        product, arc_error=opts.arc_error_mm, warnings=warnings
    )
    board_thickness = float(
        product.board_thickness_mm(opts.board_thickness_mm)
    )
    if not (board_thickness > 0):
        board_thickness = float(opts.board_thickness_mm or 1.6)
    result.board_thickness_mm = board_thickness

    all_copper_defs = product.copper_layers()
    if not all_copper_defs:
        warnings.append("No copper layers found in the ODB++ matrix.")
        return
    all_copper_names = [layer.name for layer in all_copper_defs]
    selected_names = {
        str(name).strip()
        for name in (opts.selected_copper_layers or [])
        if str(name).strip()
    }
    if selected_names:
        unknown = sorted(selected_names - set(all_copper_names))
        if unknown:
            warnings.append(
                "Selected copper layer(s) not found in matrix: "
                + ", ".join(unknown)
            )
        copper_defs = [
            layer for layer in all_copper_defs if layer.name in selected_names
        ]
        if not copper_defs:
            warnings.append("No selected copper layers found in the matrix.")
            return
    else:
        copper_defs = list(all_copper_defs)
    copper_names = [layer.name for layer in copper_defs]

    try:
        window = _cutout_window(opts)
    except ValueError as exc:
        warnings.append(str(exc))
        return
    if window is not None:
        xmin, ymin, xmax, ymax = window.bounds
        _progress(
            f"ODB++: Ausschnitt x=[{xmin:g}, {xmax:g}] mm, "
            f"y=[{ymin:g}, {ymax:g}] mm aktiv"
        )

    # Board outline in original file coordinates (mm).
    raw_outline = _outline_from_product(product, opts, symbols, warnings)
    if raw_outline is not None and window is not None:
        try:
            raw_outline = raw_outline.intersection(window)
        except Exception:  # noqa: BLE001
            raw_outline = None
        if raw_outline is None or raw_outline.is_empty or raw_outline.area <= 0:
            warnings.append(
                "Requested ODB++ cutout does not intersect the board outline."
            )
            return

    # Raw layer images (before flip/centre/clip).
    raw_copper: dict[str, Any] = {}
    layer_feature_files: dict[str, OdbFeaturesFile] = {}
    feature_counts: dict[str, int] = {}
    for layer in copper_defs:
        _progress(f"ODB++: Kupferlage '{layer.name}' wird gelesen/vereinigt …")
        features = product.layer_features(layer.name, arc_error=opts.arc_error_mm)
        layer_feature_files[layer.name] = features
        _extend_unique(warnings, features.warnings)
        feature_counts[layer.name] = len(
            [f for f in features.features if f.kind != "text"]
        )
        for f in features.features:
            if f.kind == "pad":
                result.pad_count += 1
            elif f.kind in ("line", "arc"):
                result.track_count += 1
            elif f.kind == "surface":
                result.surface_count += 1
        image = layer_feature_image(
            features,
            symbols,
            simplify_mm=opts.simplify_mm,
            min_area_mm2=0.0,
            clip_window=window,
        )
        if layer.is_negative:
            if raw_outline is not None:
                if image is None:
                    raw_copper[layer.name] = raw_outline
                else:
                    raw_copper[layer.name] = raw_outline.difference(image)
            else:
                raw_copper[layer.name] = None
                warnings.append(
                    f"Negative layer '{layer.name}' cannot be built without "
                    "a board outline; skipped."
                )
        else:
            raw_copper[layer.name] = image

    if raw_outline is None:
        if window is not None:
            raw_outline = window
            warnings.append(
                "No step profile found; the requested cutout rectangle is "
                "used as board outline."
            )
        else:
            positive_geoms = [
                geom for geom in raw_copper.values()
                if geom is not None and not geom.is_empty
            ]
            if positive_geoms:
                try:
                    merged = unary_union(positive_geoms)
                    minx, miny, maxx, maxy = merged.bounds
                    raw_outline = box(minx, miny, maxx, maxy)
                    warnings.append(
                        "Board outline falls back to the copper bounding box."
                    )
                except Exception:  # noqa: BLE001
                    raw_outline = None
            if raw_outline is None:
                # Last resort: feature coordinate bounds even if no geometry
                # was rendered (e.g. empty or reserved symbol names).
                bounds_list = []
                for layer in copper_defs:
                    feat = layer_feature_files.get(layer.name)
                    if feat:
                        bounds = features_bounds(feat.features)
                        if bounds is not None:
                            bounds_list.append(bounds)
                if bounds_list:
                    minx = min(b[0] for b in bounds_list)
                    miny = min(b[1] for b in bounds_list)
                    maxx = max(b[2] for b in bounds_list)
                    maxy = max(b[3] for b in bounds_list)
                    raw_outline = box(minx, miny, maxx, maxy)
                    warnings.append(
                        "Board outline falls back to the feature coordinate "
                        "bounds."
                    )
                else:
                    warnings.append(
                        "No board outline or copper geometry available."
                    )
                    return

    # Rebuild negative layers if outline was only discovered after the loop.
    for layer in copper_defs:
        if not layer.is_negative:
            continue
        if raw_copper.get(layer.name) is None:
            features = layer_feature_files[layer.name]
            image = layer_feature_image(
                features,
                symbols,
                simplify_mm=opts.simplify_mm,
                clip_window=window,
            )
            raw_copper[layer.name] = (
                raw_outline if image is None else raw_outline.difference(image)
            )

    # Flip/centre transform (board centre at origin).
    flip = bool(opts.flip_y)
    if flip:
        raw_outline = affinity.scale(raw_outline, xfact=1.0, yfact=-1.0, origin=(0, 0))
        raw_copper = {
            name: (
                affinity.scale(geom, xfact=1.0, yfact=-1.0, origin=(0, 0))
                if geom is not None and not geom.is_empty else geom
            )
            for name, geom in raw_copper.items()
        }
    centre = raw_outline.centroid
    dx, dy = -float(centre.x), -float(centre.y)
    outline = affinity.translate(raw_outline, dx, dy)
    raw_copper = {
        name: (
            affinity.translate(geom, dx, dy)
            if geom is not None and not geom.is_empty else geom
        )
        for name, geom in raw_copper.items()
    }

    # z planes evenly distributed through the FULL copper stack, so a selected
    # subset keeps its true vertical positions in the substrate.
    n_all = len(all_copper_names)
    if n_all == 1:
        z_by_all = {all_copper_names[0]: 0.0}
    else:
        top, bottom = board_thickness / 2.0, -board_thickness / 2.0
        step = (top - bottom) / (n_all - 1)
        z_by_all = {
            name: top - i * step for i, name in enumerate(all_copper_names)
        }
    z_by = {name: float(z_by_all[name]) for name in copper_names}
    n = len(copper_names)
    if selected_names:
        _progress(
            "ODB++: ausgewählte Kupferlagen: " + ", ".join(copper_names)
        )

    # --- substrate -----------------------------------------------------
    substrate_material = str(opts.substrate_material or "odbpp_substrate")
    created_materials: dict[str, dict[str, Any]] = {}
    if opts.create_substrate:
        created_materials[substrate_material] = {
            "name": substrate_material,
            "kind": "dielectric",
            "epsilon": float(opts.substrate_epsilon),
            "tand": float(opts.substrate_tand),
        }
        result.primitives.extend(
            _polygon_primitives(
                substrate_material,
                outline,
                -board_thickness / 2.0,
                board_thickness,
                substrate_material,
                10,
            )
        )

    # --- copper --------------------------------------------------------
    copper_mode = str(opts.copper_mode or "").lower()
    if copper_mode not in ("sheet", "prism", "mesh"):
        copper_mode = "sheet" if opts.copper_as_sheet else "prism"
    copper_thickness = float(opts.copper_thickness_mm)
    base = Path(source_path)
    mesh_path = (
        Path(mesh_dir)
        if mesh_dir
        else base.parent / f"{base.stem or 'odbpp'}_openems"
    )
    for index, layer in enumerate(copper_defs):
        geom = raw_copper.get(layer.name)
        if geom is None or geom.is_empty:
            warnings.append(f"No usable features on layer '{layer.name}'.")
            continue
        if opts.clip_to_outline:
            try:
                geom = geom.intersection(outline)
            except Exception:  # noqa: BLE001
                pass
        if geom.is_empty:
            warnings.append(f"Layer '{layer.name}' is empty after outline clip.")
            continue
        if opts.min_area_mm2 > 0:
            parts = [
                part for part in getattr(geom, "geoms", [geom])
                if getattr(part, "area", 0.0) >= float(opts.min_area_mm2)
            ]
            if not parts:
                warnings.append(f"Layer '{layer.name}' is below min area.")
                continue
            geom = unary_union(parts) if len(parts) > 1 else parts[0]
        z = float(z_by[layer.name])
        thickness = copper_thickness
        prefix = f"cu_{re.sub(r'[^A-Za-z0-9_]+', '_', layer.name)}"
        before = len(result.primitives)
        estimated_triangles, estimated_parts = _estimate_layer_output(geom)
        triangle_limit = int(opts.auto_mesh_threshold)
        primitive_limit = int(getattr(opts, "auto_mesh_max_primitives", 128))
        too_complex = triangle_limit > 0 and estimated_triangles > triangle_limit
        too_many_parts = (
            primitive_limit > 0 and estimated_parts > primitive_limit
        )
        auto_mesh = copper_mode != "mesh" and (too_complex or too_many_parts)
        use_mesh = copper_mode == "mesh" or auto_mesh
        if use_mesh:
            _progress(
                f"ODB++: Kupferlage '{layer.name}': Mesh wird erzeugt "
                f"(~{estimated_triangles} Dreiecke / ~{estimated_parts} "
                f"Primitive, {geom.area:.1f} mm²) …"
            )
        else:
            _progress(
                f"ODB++: Kupferlage '{layer.name}': Primitive werden erzeugt "
                f"(~{estimated_parts} Primitive, {geom.area:.1f} mm²) …"
            )
        if use_mesh:
            z0, z1 = z - thickness / 2.0, z + thickness / 2.0
            mesh_parts = _copper_mesh_primitives(
                prefix, geom, z0, z1, "copper", 100 + index, mesh_path
            )
            for part in mesh_parts:
                part["layer_name"] = layer.name
            result.primitives.extend(mesh_parts)
            if auto_mesh:
                reason = (
                    f"~{estimated_triangles} triangles"
                    if too_complex
                    else f"~{estimated_parts} separate primitives"
                )
                warnings.append(
                    f"Layer '{layer.name}' is very fragmented/complex "
                    f"({reason}); emitted as one mesh primitive instead of "
                    "many AddPolygon primitives (copper_mode='mesh' makes "
                    "this explicit; simplify or raise 'auto_mesh_threshold' "
                    "/ 'auto_mesh_max_primitives' to change it)."
                )
        else:
            use_thickness = 0.0 if copper_mode == "sheet" else thickness
            z0 = z if copper_mode == "sheet" else z - use_thickness / 2.0
            poly_parts = _polygon_primitives(
                prefix, geom, z0, use_thickness, "copper", 100 + index
            )
            for part in poly_parts:
                part["layer_name"] = layer.name
            result.primitives.extend(poly_parts)
        result.layers.append(
            {
                "name": layer.name,
                "type": layer.type,
                "polarity": layer.polarity,
                "mode": "mesh" if use_mesh else copper_mode,
                "z_mm": z,
                "area_mm2": float(geom.area),
                "primitive_count": len(result.primitives) - before,
                "feature_count": int(feature_counts.get(layer.name, 0)),
                "estimated_triangles": int(estimated_triangles),
                "estimated_primitives": int(estimated_parts),
            }
        )

    # --- drill layers (vias, plated holes, NPTH, slots) ----------------
    drill_defs = product.drill_layers()
    if not drill_defs:
        warnings.append("No drill layers found in the ODB++ matrix.")
    else:
        _progress(
            f"ODB++: {len(drill_defs)} Bohrlage(n) werden verarbeitet …"
        )
    for layer in drill_defs:
        _progress(f"ODB++: Bohrlage '{layer.name}' …")
        features = product.layer_features(layer.name, arc_error=opts.arc_error_mm)
        _extend_unique(warnings, features.warnings)
        tool_units, tools = product.tools(layer.name)
        feature_units = features.units or product.units
        scale = unit_to_mm(feature_units)
        start_name = layer.start_name or all_copper_names[0]
        end_name = layer.end_name or all_copper_names[-1]
        if start_name not in z_by_all:
            start_name = all_copper_names[0]
        if end_name not in z_by_all:
            end_name = all_copper_names[-1]
        if n_all == 1:
            z0, z1 = -board_thickness / 2.0, board_thickness / 2.0
        else:
            z0, z1 = sorted(
                (float(z_by_all[start_name]), float(z_by_all[end_name]))
            )
        if copper_mode == "prism":
            z0 -= copper_thickness / 2.0
            z1 += copper_thickness / 2.0
        span_names = [start_name, end_name]
        for feature in features.features:
            if feature.kind not in ("pad", "line", "arc"):
                continue
            tool_type, diameter = _drill_tool_info(
                product, layer, feature, features, symbols, tools, tool_units
            )
            if feature.kind == "pad":
                raw_x, raw_y = feature.x * scale, feature.y * scale
                if window is not None:
                    xmin, ymin, xmax, ymax = window.bounds
                    if not (xmin <= raw_x <= xmax and ymin <= raw_y <= ymax):
                        continue
                if diameter <= 0:
                    warnings.append(
                        f"Drill feature on '{layer.name}' has no usable tool "
                        "diameter; skipped."
                    )
                    continue
                is_npth = tool_type == "NON_PLATED"
                is_via = tool_type == "VIA"
                if is_npth:
                    if not opts.include_npth:
                        continue
                    x = raw_x + dx
                    y = (-raw_y if flip else raw_y) + dy
                    result.primitives.append(
                        {
                            "kind": "cylinder",
                            "name": f"npth_{result.npth_count:05d}",
                            "start": [x, y, float(z0)],
                            "stop": [x, y, float(z1)],
                            "radius": diameter / 2.0,
                            "material": "vacuum",
                            "priority": 130,
                            "source_layer": "npth",
                            "drill_mm": float(diameter),
                            "span": list(span_names),
                        }
                    )
                    result.npth_count += 1
                elif is_via:
                    if not opts.include_vias:
                        continue
                    x = raw_x + dx
                    y = (-raw_y if flip else raw_y) + dy
                    result.primitives.append(
                        {
                            "kind": "cylinder",
                            "name": f"via_{result.via_count:05d}",
                            "start": [x, y, float(z0)],
                            "stop": [x, y, float(z1)],
                            "radius": diameter / 2.0
                            + float(opts.via_plating_radius_mm),
                            "material": "copper",
                            "priority": 120,
                            "source_layer": "via",
                            "drill_mm": float(diameter),
                            "span": list(span_names),
                        }
                    )
                    result.via_count += 1
                else:
                    if not opts.include_plated_holes:
                        continue
                    x = raw_x + dx
                    y = (-raw_y if flip else raw_y) + dy
                    result.primitives.append(
                        {
                            "kind": "cylinder",
                            "name": f"padbarrel_{result.pad_barrel_count:05d}",
                            "start": [x, y, float(z0)],
                            "stop": [x, y, float(z1)],
                            "radius": diameter / 2.0
                            + float(opts.via_plating_radius_mm),
                            "material": "copper",
                            "priority": 121,
                            "source_layer": "pad_barrel",
                            "drill_mm": float(diameter),
                            "span": list(span_names),
                        }
                    )
                    result.pad_barrel_count += 1
                continue

            # Slots / routed cutouts on the drill layer.
            is_npth = tool_type == "NON_PLATED"
            if is_npth and not opts.include_npth:
                continue
            if tool_type == "PLATED" and not opts.include_plated_holes:
                continue
            if tool_type == "VIA" and not opts.include_vias:
                continue
            geom = symbols.feature_geometry(
                feature, features, feature_units, scale
            )
            if geom is None or geom.is_empty:
                continue
            if window is not None:
                try:
                    geom = geom.intersection(window)
                except Exception:  # noqa: BLE001
                    geom = None
                if geom is None or geom.is_empty:
                    continue
            geom = _transform_geom(geom, flip, dx, dy)
            thickness_z = float(z1 - z0)
            if thickness_z <= 0:
                continue
            parts = _polygon_primitives(
                f"slot_{result.slot_count:04d}",
                geom,
                float(z0),
                thickness_z,
                "vacuum" if is_npth else "copper",
                130 if is_npth else 120,
            )
            for part in parts:
                part["source_layer"] = "slot"
                part["slot_mm"] = float(diameter)
                part["span"] = list(span_names)
            result.primitives.extend(parts)
            result.slot_count += 1

    result.stackup = _stackup_entries(
        product, opts, feature_counts=feature_counts
    )
    result.materials = [{"name": "copper", "kind": "pec"}, *created_materials.values()]
    if opts.include_npth:
        result.materials.append(
            {"name": "vacuum", "kind": "dielectric", "epsilon": 1.0}
        )
    if len(result.primitives) > 5000:
        warnings.append(
            f"Large geometry: {len(result.primitives)} primitives. Consider "
            "raising 'simplify' or switching copper mode to mesh."
        )
    _progress(
        f"ODB++: Import abgeschlossen ({len(result.primitives)} Primitive, "
        f"{len(result.layers)} Kupferlagen)."
    )
    result.ok = True


# --------------------------------------------------------------------------- #
# Project merge
# --------------------------------------------------------------------------- #
def apply_odbpp_to_project(
    project,
    result: OdbppImportResult,
    source: str | Path,
    spec=None,
) -> dict[str, int]:
    """Merge an ODB++ import into ``project`` (re-import safe)."""
    from app.models.project import GeometryFile, MaterialDef

    source_str = str(source)
    old = list(getattr(project, "primitives", None) or [])
    replaced = [p for p in old if p.get("source_file") == source_str]
    kept = [p for p in old if p.get("source_file") != source_str]
    overrides = {
        str(p.get("name")): (p.get("material"), int(p.get("priority", 10)))
        for p in replaced
        if p.get("name")
    }

    added: list[dict[str, Any]] = []
    for raw in result.primitives:
        prim = dict(raw)
        prim["source_file"] = source_str
        prim["source_format"] = "odbpp"
        override = overrides.get(str(prim.get("name")))
        if override is not None:
            material, priority = override
            if material:
                prim["material"] = material
            prim["priority"] = priority
        added.append(prim)
    project.primitives = kept + added

    def ensure_material(name: str, kind: str, **kwargs):
        existing = next((m for m in project.materials if m.name == name), None)
        if existing is None:
            existing = MaterialDef(name=name, kind=kind, **kwargs)
            project.materials.append(existing)
        else:
            for key, value in kwargs.items():
                setattr(existing, key, value)
        return existing

    for mat in result.materials:
        name = str(mat.get("name", "")).strip()
        if not name:
            continue
        ensure_material(
            name,
            str(mat.get("kind", "dielectric")),
            **{
                key: mat[key]
                for key in ("epsilon", "tand", "kappa")
                if key in mat
            },
        )

    names = sorted({str(layer.get("name")) for layer in result.layers})
    geometry_file = GeometryFile(
        path=source_str, format="odbpp", unit="mm", object_names=names
    )
    project.geometry_files = [
        gf for gf in project.geometry_files if gf.path != source_str
    ] + [geometry_file]

    if spec is not None:
        spec.source = source_str
        project.odbpp = spec

    return {"added": len(added), "replaced": len(replaced), "kept": len(kept)}


__all__ = [
    "OdbppImportOptions",
    "OdbppImportResult",
    "OdbppInspection",
    "OdbppStackupLayer",
    "apply_odbpp_to_project",
    "import_odbpp",
    "inspect_odbpp",
]
