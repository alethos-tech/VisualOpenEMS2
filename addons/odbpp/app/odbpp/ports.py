"""Automatic openEMS port suggestions from an ODB++ product model.

ODB++ carries pad/track geometry in ``features`` files and connectivity in an
optional ``netlists/{refnet,cadnet}/netlist`` file plus ``.net_name`` feature
attributes.  This module builds the same lightweight pad/track/via model that
the KiCad port suggester uses and reuses its scoring and geometry helpers, so
generated ports follow the GUI's existing PCB convention.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from shapely import affinity
from shapely.geometry import box

from app.freecad_io.kicad_ports import (
    PortCandidate,
    _edge_distance,
    _make_geometry,
    _nearest_track,
    _safe_name,
    _score_candidate,
    apply_port_candidates,
)
from app.odbpp.importer import (
    OdbppImportOptions,
    _drill_tool_info,
    _cutout_window,
)
from app.odbpp.product import OdbppProduct, open_product_root
from app.odbpp.render import (
    OdbppSymbolLibrary,
    feature_may_intersect_window,
    profile_geometry,
    unit_to_mm,
)


@dataclass
class OdbppPadInfo:
    net: str
    reference: str
    footprint: str
    pad: str
    pad_type: str
    shape: str
    layers: list[str]
    x: float
    y: float
    angle: float
    width: float
    height: float
    drill: float
    explicit_port: str = ""
    explicit_type: str = ""


@dataclass
class OdbppTrackInfo:
    net: str
    layer: str
    start: tuple[float, float]
    end: tuple[float, float]
    width: float
    kind: str = "line"


@dataclass
class OdbppViaInfo:
    net: str
    x: float
    y: float
    layers: list[str]
    drill: float
    size: float


@dataclass
class OdbppBoardModel:
    source: str = ""
    copper_layers: list[str] = field(default_factory=list)
    z_by_layer: dict[str, float] = field(default_factory=dict)
    board_thickness_mm: float = 1.6
    pads: list[OdbppPadInfo] = field(default_factory=list)
    tracks: list[OdbppTrackInfo] = field(default_factory=list)
    vias: list[OdbppViaInfo] = field(default_factory=list)
    outline: Any = None
    outline_bounds: list[float] | None = None
    warnings: list[str] = field(default_factory=list)


def _net_lookup(product: OdbppProduct) -> dict[tuple[float, float], str]:
    netlist = product.netlist()
    scale = unit_to_mm(netlist.units or product.units)
    lookup: dict[tuple[float, float], str] = {}
    for point in netlist.points:
        if not point.net:
            continue
        key = (round(point.x * scale, 1), round(point.y * scale, 1))
        lookup.setdefault(key, point.net)
    return lookup


def _feature_net(feature, lookup: dict[tuple[float, float], str], x: float, y: float, scale: float) -> str:
    net = feature.attr(".net_name", "net_name")
    if net:
        return net
    if feature.kind == "pad":
        return lookup.get((round(feature.x * scale, 1), round(feature.y * scale, 1)), "")
    return lookup.get((round(feature.xs * scale, 1), round(feature.ys * scale, 1)), "")


def load_odbpp_board_model(
    source: str | Path,
    opts: OdbppImportOptions | None = None,
) -> OdbppBoardModel:
    """Parse ODB++ pads/tracks/vias/nets with the importer's coordinate system."""
    opts = opts or OdbppImportOptions()
    model = OdbppBoardModel(source=str(source))
    try:
        with open_product_root(source) as (root, source_path):
            product = OdbppProduct(root, source_path)
            _load_model(product, opts, model)
    except Exception as exc:  # noqa: BLE001 - report to GUI
        model.warnings.append(f"ODB++ product model could not be read: {exc}")
    return model


def _load_model(
    product: OdbppProduct,
    opts: OdbppImportOptions,
    model: OdbppBoardModel,
) -> None:
    model.warnings.extend(product.warnings)
    all_copper_defs = product.copper_layers()
    selected_names = {
        str(name).strip()
        for name in (opts.selected_copper_layers or [])
        if str(name).strip()
    }
    if selected_names:
        copper_defs = [
            layer for layer in all_copper_defs if layer.name in selected_names
        ]
    else:
        copper_defs = list(all_copper_defs)
    model.copper_layers = [layer.name for layer in copper_defs]
    model.board_thickness_mm = product.board_thickness_mm(opts.board_thickness_mm)
    if not model.copper_layers:
        model.warnings.append("No selected copper layers found in the matrix.")
        return
    n_all = len(all_copper_defs)
    if n_all == 1:
        z_all = {all_copper_defs[0].name: 0.0}
    else:
        top = model.board_thickness_mm / 2.0
        bottom = -top
        step = (top - bottom) / (n_all - 1)
        z_all = {
            layer.name: top - i * step
            for i, layer in enumerate(all_copper_defs)
        }
    z_by = {layer.name: float(z_all[layer.name]) for layer in copper_defs}
    model.z_by_layer = z_by
    try:
        window = _cutout_window(opts)
    except ValueError as exc:
        model.warnings.append(str(exc))
        return

    symbols = OdbppSymbolLibrary(product, arc_error=opts.arc_error_mm, warnings=model.warnings)
    profile = product.profile_features(arc_error=opts.arc_error_mm)
    raw_outline = None
    if profile is not None:
        raw_outline = profile_geometry(profile, symbols)
        if raw_outline is not None and window is not None:
            raw_outline = raw_outline.intersection(window)
            if raw_outline.is_empty or raw_outline.area <= 0:
                model.warnings.append(
                    "Requested ODB++ cutout does not intersect the board outline."
                )
                return
    if raw_outline is None or raw_outline.is_empty:
        if window is not None:
            raw_outline = window
        else:
            # Fallback: feature coordinate bounds converted per layer units.
            bounds = []
            for layer in copper_defs:
                features = product.layer_features(layer.name, arc_error=opts.arc_error_mm)
                if not features.features:
                    continue
                scale = unit_to_mm(features.units or product.units)
                xs, ys = [], []
                for f in features.features:
                    if f.kind == "pad":
                        xs.append(f.x * scale)
                        ys.append(f.y * scale)
                    elif f.kind in ("line", "arc"):
                        xs.extend([f.xs * scale, f.xe * scale])
                        ys.extend([f.ys * scale, f.ye * scale])
                    elif f.kind == "surface":
                        for ring in f.rings:
                            for px, py in ring.points:
                                xs.append(px * scale)
                                ys.append(py * scale)
                if xs:
                    bounds.append((min(xs), min(ys), max(xs), max(ys)))
            if bounds:
                raw_outline = box(
                    min(b[0] for b in bounds), min(b[1] for b in bounds),
                    max(b[2] for b in bounds), max(b[3] for b in bounds),
                )
                model.warnings.append(
                    "No step profile found; port coordinates fall back to feature "
                    "coordinate bounds."
                )
            if raw_outline is not None and window is not None:
                raw_outline = raw_outline.intersection(window)
    flip = bool(opts.flip_y)
    if raw_outline is not None and not raw_outline.is_empty:
        if flip:
            raw_outline = affinity.scale(raw_outline, xfact=1.0, yfact=-1.0, origin=(0, 0))
        centre = raw_outline.centroid
        dx, dy = -float(centre.x), -float(centre.y)
        outline = affinity.translate(raw_outline, dx, dy)
        model.outline = outline
        model.outline_bounds = [float(v) for v in outline.bounds]
    else:
        dx = dy = 0.0

    def transform_point(x_mm: float, y_mm: float) -> tuple[float, float]:
        return x_mm + dx, ((-y_mm) if flip else y_mm) + dy

    lookup = _net_lookup(product)
    for layer in copper_defs:
        features = product.layer_features(layer.name, arc_error=opts.arc_error_mm)
        file_units = features.units or product.units
        scale = unit_to_mm(file_units)
        if layer.is_negative:
            # Negative layers store clearances; not signal pads/tracks.
            continue
        for feature in features.features:
            if window is not None and not feature_may_intersect_window(
                feature, features, symbols, file_units, scale, window
            ):
                continue
            if feature.kind == "pad":
                ref = features.symbols.get(feature.sym)
                width, height = symbols.pad_size(ref, file_units)
                x_mm, y_mm = feature.x * scale, feature.y * scale
                if window is not None:
                    xmin, ymin, xmax, ymax = window.bounds
                    if not (xmin <= x_mm <= xmax and ymin <= y_mm <= ymax):
                        continue
                tx, ty = transform_point(x_mm, y_mm)
                net = _feature_net(feature, lookup, x_mm, y_mm, scale)
                comp = feature.attr(".comp_name", "comp_name", ".component", "component")
                pin = feature.attr(".pin_name", "pin_name", ".pin")
                explicit_port = feature.attr(".openems_port", "openems_port")
                explicit_type = feature.attr(".openems_port_type", "openems_port_type")
                model.pads.append(
                    OdbppPadInfo(
                        net=net,
                        reference=comp,
                        footprint=comp,
                        pad=pin,
                        pad_type="smd",
                        shape="rect",
                        layers=[layer.name],
                        x=float(tx),
                        y=float(ty),
                        angle=float(feature.angle),
                        width=float(width),
                        height=float(height),
                        drill=0.0,
                        explicit_port=explicit_port,
                        explicit_type=explicit_type,
                    )
                )
            elif feature.kind in ("line", "arc"):
                ref = features.symbols.get(feature.sym)
                width = symbols.symmetric_line_width(ref, file_units)
                if width <= 0 and ref is not None:
                    geom = symbols.symbol_geometry(ref, file_units)
                    if not geom.is_empty:
                        minx, miny, maxx, maxy = geom.bounds
                        width = max(maxx - minx, maxy - miny)
                if width <= 0:
                    continue
                if window is not None:
                    xmin, ymin, xmax, ymax = window.bounds
                    wx1, wy1 = feature.xs * scale, feature.ys * scale
                    wx2, wy2 = feature.xe * scale, feature.ye * scale
                    if (
                        max(wx1, wx2) + width / 2.0 < xmin
                        or min(wx1, wx2) - width / 2.0 > xmax
                        or max(wy1, wy2) + width / 2.0 < ymin
                        or min(wy1, wy2) - width / 2.0 > ymax
                    ):
                        continue
                sx, sy = transform_point(feature.xs * scale, feature.ys * scale)
                ex, ey = transform_point(feature.xe * scale, feature.ye * scale)
                net = _feature_net(feature, lookup, sx, sy, scale)
                model.tracks.append(
                    OdbppTrackInfo(
                        net=net,
                        layer=layer.name,
                        start=(float(sx), float(sy)),
                        end=(float(ex), float(ey)),
                        width=float(width),
                        kind=feature.kind,
                    )
                )

    # Vias / plated drill hits for net grouping.
    copper_names = model.copper_layers
    for layer in product.drill_layers():
        features = product.layer_features(layer.name, arc_error=opts.arc_error_mm)
        tool_units, tools = product.tools(layer.name)
        file_units = features.units or product.units
        scale = unit_to_mm(file_units)
        start_name = layer.start_name or copper_names[0]
        end_name = layer.end_name or copper_names[-1]
        if start_name not in z_by:
            start_name = copper_names[0]
        if end_name not in z_by:
            end_name = copper_names[-1]
        for feature in features.features:
            if feature.kind != "pad":
                continue
            tool_type, diameter = _drill_tool_info(
                product, layer, feature, features, symbols, tools, tool_units
            )
            if tool_type == "NON_PLATED":
                continue
            if diameter <= 0:
                continue
            x_mm, y_mm = feature.x * scale, feature.y * scale
            if window is not None:
                xmin, ymin, xmax, ymax = window.bounds
                if not (xmin <= x_mm <= xmax and ymin <= y_mm <= ymax):
                    continue
            tx, ty = transform_point(x_mm, y_mm)
            net = _feature_net(feature, lookup, x_mm, y_mm, scale)
            model.vias.append(
                OdbppViaInfo(
                    net=net,
                    x=float(tx),
                    y=float(ty),
                    layers=[start_name, end_name],
                    drill=float(diameter),
                    size=float(diameter),
                )
            )


def suggest_odbpp_ports(
    source: str | Path,
    opts: OdbppImportOptions | None = None,
) -> list[PortCandidate]:
    """Return scored port suggestions for an ODB++ product model."""
    model = load_odbpp_board_model(source, opts)
    if model.warnings and not model.pads:
        return []

    by_net: dict[str, list[OdbppPadInfo]] = {}
    for pad in model.pads:
        if pad.net:
            by_net.setdefault(pad.net, []).append(pad)
    tracks_by_net: dict[str, list[OdbppTrackInfo]] = {}
    for track in model.tracks:
        if track.net:
            tracks_by_net.setdefault(track.net, []).append(track)

    candidates: list[PortCandidate] = []
    used_in = 0
    used_out = 0
    for net, pads in by_net.items():
        tracks = tracks_by_net.get(net, [])
        score, reason = _score_candidate(net, pads, tracks, model)
        if score < 0.25:
            continue
        explicit = next(
            (p for p in pads if getattr(p, "explicit_port", "")), None
        )
        from app.freecad_io.kicad_ports import _CONNECTOR_RE

        connector = next(
            (
                p for p in pads
                if _CONNECTOR_RE.search(p.footprint) or _CONNECTOR_RE.search(p.reference)
            ),
            None,
        )
        pad = explicit or connector or min(
            pads, key=lambda p: _edge_distance(model, p.x, p.y)
        )
        track = _nearest_track(model, pad)
        explicit_name = (pad.explicit_port or "").strip()
        port_type = (pad.explicit_type or "").strip().lower()
        if port_type not in ("lumped", "msl", "probe"):
            port_type = "lumped"
        if explicit_name:
            name = explicit_name
        else:
            upper = net.upper()
            if any(token in upper for token in ("IN", "TX", "FEED")):
                used_in += 1
                name = f"in{used_in}"
            elif any(token in upper for token in ("OUT", "RX", "ANT")):
                used_out += 1
                name = f"out{used_out}"
            else:
                name = _safe_name(net, f"port{len(candidates) + 1}")
        candidate = _make_geometry(
            model,
            pad,
            track,
            port_type=port_type,
            name=name,
            net=net,
            excite=False,
            confidence=score,
            reason=reason,
        )
        if candidate is not None:
            candidates.append(candidate)

    if not candidates:
        # No netlist: low-confidence pads near the board edge.
        for pad in model.pads:
            if _edge_distance(model, pad.x, pad.y) > 3.0:
                continue
            track = _nearest_track(model, pad)
            name = _safe_name(
                f"{pad.reference}_{pad.pad}" if pad.reference else "",
                f"port{len(candidates) + 1}",
            )
            candidate = _make_geometry(
                model,
                pad,
                track,
                port_type="lumped",
                name=name,
                net=pad.net,
                excite=False,
                confidence=0.30,
                reason="pad near board edge; no net data",
            )
            if candidate is not None:
                candidates.append(candidate)

    unique: dict[tuple, PortCandidate] = {}
    for candidate in candidates:
        key = (
            candidate.net,
            tuple(round(v, 3) for v in candidate.start),
            tuple(round(v, 3) for v in candidate.stop),
        )
        if key not in unique or candidate.confidence > unique[key].confidence:
            unique[key] = candidate
    candidates = sorted(
        unique.values(), key=lambda c: (-c.confidence, c.name)
    )
    if candidates:
        excitation = next(
            (
                c for c in candidates
                if any(token in c.name.upper() for token in ("IN", "TX", "FEED"))
            ),
            candidates[0],
        )
        for candidate in candidates:
            candidate.excite = candidate is excitation
    return candidates


__all__ = [
    "OdbppBoardModel",
    "OdbppPadInfo",
    "OdbppTrackInfo",
    "OdbppViaInfo",
    "PortCandidate",
    "apply_port_candidates",
    "load_odbpp_board_model",
    "suggest_odbpp_ports",
]
