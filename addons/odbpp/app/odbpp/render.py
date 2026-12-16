"""Convert ODB++ feature records into shapely geometry in millimetres."""

from __future__ import annotations

import math
from typing import Iterable

from shapely import affinity
from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union

from app.odbpp.features import (
    OdbFeature,
    OdbFeaturesFile,
    OdbRing,
    OdbSymbolRef,
    arc_points,
)
from app.odbpp.product import OdbppProduct
from app.odbpp.symbols import render_standard_symbol, split_symbol_name


def unit_to_mm(units: str) -> float:
    return 25.4 if str(units or "").upper() == "INCH" else 1.0


def symbol_unit_to_mm(units: str, suffix: str = "") -> float:
    """Micron/mil parameter unit used inside standard symbol names."""
    tag = str(suffix or "").upper()
    if tag not in ("I", "M"):
        tag = "I" if str(units or "").upper() == "INCH" else "M"
    return 0.0254 if tag == "I" else 0.001


def _clean_polygon(points: list[tuple[float, float]]) -> Polygon | None:
    cleaned: list[tuple[float, float]] = []
    for x, y in points:
        if not cleaned or abs(cleaned[-1][0] - x) > 1e-9 or abs(cleaned[-1][1] - y) > 1e-9:
            cleaned.append((float(x), float(y)))
    if len(cleaned) >= 2 and (
        abs(cleaned[0][0] - cleaned[-1][0]) <= 1e-9
        and abs(cleaned[0][1] - cleaned[-1][1]) <= 1e-9
    ):
        cleaned.pop()
    if len(cleaned) < 3:
        return None
    try:
        poly = Polygon(cleaned)
    except Exception:  # noqa: BLE001
        return None
    if not poly.is_valid:
        try:
            poly = poly.buffer(0)
        except Exception:  # noqa: BLE001
            return None
    if poly.is_empty:
        return None
    if poly.geom_type == "Polygon":
        return poly
    parts = [g for g in getattr(poly, "geoms", []) if g.geom_type == "Polygon" and not g.is_empty]
    if not parts:
        return None
    merged = unary_union(parts)
    return merged if merged.geom_type == "Polygon" else None


def surface_geometry(rings: Iterable[OdbRing], scale: float = 1.0):
    """Build a shapely geometry from ordered island/hole polygons.

    ODB++ orders contours outermost-first (island, its holes, islands inside
    those holes).  Painting them in order with union/difference preserves that
    nesting exactly.
    """
    geom = None
    for ring in rings:
        points = [(x * scale, y * scale) for x, y in ring.points]
        poly = _clean_polygon(points)
        if poly is None:
            continue
        if ring.is_hole:
            if geom is None:
                continue
            geom = geom.difference(poly)
        else:
            geom = poly if geom is None else unary_union([geom, poly])
        if geom is not None and geom.is_empty:
            geom = None
    return geom


class OdbppSymbolLibrary:
    """Resolve standard and user-defined symbols with caching/warnings."""

    def __init__(
        self,
        product: OdbppProduct,
        *,
        arc_error: float = 0.01,
        warnings: list[str] | None = None,
    ) -> None:
        self.product = product
        self.arc_error = float(arc_error)
        self.warnings = warnings if warnings is not None else []
        self._warned: set[str] = set()
        self._cache: dict[tuple[str, str, str], object] = {}
        self._radius_cache: dict[tuple[str, str, str], float] = {}

    def warn(self, message: str) -> None:
        if message in self._warned:
            return
        self._warned.add(message)
        if len(self.warnings) < 200:
            self.warnings.append(message)

    def _standard_geometry(self, ref: OdbSymbolRef, file_units: str):
        prefix, _tokens = split_symbol_name(ref.name)
        scale = symbol_unit_to_mm(file_units, ref.unit_suffix)
        return render_standard_symbol(ref.name, scale), prefix

    def symbol_geometry(
        self, ref: OdbSymbolRef | None, file_units: str, stack: tuple[str, ...] = ()
    ):
        if ref is None:
            return Polygon()
        name = str(ref.name or "").strip()
        if not name:
            return Polygon()
        key = (name, str(ref.unit_suffix or "").upper(), str(file_units or "").upper())
        cached = self._cache.get(key)
        if cached is not None:
            return cached.copy() if hasattr(cached, "copy") else cached
        geom = Polygon()
        try:
            geom, _prefix = self._standard_geometry(ref, file_units)
        except ValueError:
            geom = self._user_symbol_geometry(name, stack)
        if geom is None or geom.is_empty:
            geom = Polygon()
        self._cache[key] = geom
        return geom.copy() if hasattr(geom, "copy") else geom

    def _user_symbol_geometry(self, name: str, stack: tuple[str, ...]):
        if name in stack or len(stack) >= 16:
            self.warn(f"Circular reference in user-defined symbol '{name}'.")
            return Polygon()
        features = self.product.user_symbol_features(name, arc_error=self.arc_error)
        if features is None:
            self.warn(f"Symbol '{name}' is not a standard symbol and symbols/{name}/features was not found.")
            return Polygon()
        file_units = features.units or self.product.units
        scale = unit_to_mm(file_units)
        positives: list = []
        negatives: list = []
        for feature in features.features:
            geom = self.feature_geometry(
                feature, features, file_units, scale, stack=stack + (name,)
            )
            if geom is None or geom.is_empty:
                continue
            (negatives if feature.is_negative else positives).append(geom)
        if not positives:
            return Polygon()
        result = unary_union(positives)
        if negatives:
            result = result.difference(unary_union(negatives))
        return result

    # -- feature geometry ----------------------------------------------
    def feature_geometry(
        self,
        feature: OdbFeature,
        container: OdbFeaturesFile,
        file_units: str,
        scale: float,
        *,
        stack: tuple[str, ...] = (),
    ):
        kind = feature.kind
        if kind == "surface":
            return surface_geometry(feature.rings, scale)
        if kind == "pad":
            ref = container.symbols.get(feature.sym)
            if ref is None:
                self.warn(f"Pad references unknown symbol index {feature.sym}.")
                return Polygon()
            geom = self.symbol_geometry(ref, file_units, stack)
            if geom.is_empty:
                return Polygon()
            if feature.resize is not None:
                resize_mm = float(feature.resize) * symbol_unit_to_mm(
                    file_units, ref.unit_suffix
                )
                if abs(resize_mm) > 1e-12:
                    try:
                        geom = geom.buffer(resize_mm, join_style=1, quad_segs=8)
                    except Exception:  # noqa: BLE001
                        pass
            if feature.angle:
                geom = affinity.rotate(geom, -float(feature.angle), origin=(0, 0))
            if feature.mirror:
                geom = affinity.scale(geom, xfact=-1.0, yfact=1.0, origin=(0, 0))
            geom = affinity.translate(geom, feature.x * scale, feature.y * scale)
            return geom
        if kind in ("line", "arc"):
            ref = container.symbols.get(feature.sym)
            if ref is None:
                self.warn(
                    f"{kind.capitalize()} references unknown symbol index {feature.sym}."
                )
                return Polygon()
            return self._sweep_feature(
                feature, ref, file_units, scale, stack=stack
            )
        return Polygon()

    def _centerline(self, feature: OdbFeature, scale: float) -> list[tuple[float, float]]:
        if feature.kind == "line":
            return [
                (feature.xs * scale, feature.ys * scale),
                (feature.xe * scale, feature.ye * scale),
            ]
        pts = [(feature.xs * scale, feature.ys * scale)]
        sampled = arc_points(
            feature.xs, feature.ys,
            feature.xe, feature.ye,
            feature.xc, feature.yc,
            feature.cw,
            max(self.arc_error, 1e-6),
        )
        pts.extend((x * scale, y * scale) for x, y in sampled)
        return pts

    def _sweep_feature(
        self,
        feature: OdbFeature,
        ref: OdbSymbolRef,
        file_units: str,
        scale: float,
        *,
        stack: tuple[str, ...] = (),
    ):
        geom0 = self.symbol_geometry(ref, file_units, stack)
        if geom0.is_empty:
            return Polygon()
        minx, miny, maxx, maxy = geom0.bounds
        width = max(maxx - minx, maxy - miny)
        if width <= 0:
            return Polygon()
        prefix = ""
        try:
            prefix, _ = split_symbol_name(ref.name)
        except ValueError:
            prefix = ""
        symmetric = prefix in ("r", "s")
        if symmetric:
            centerline = self._centerline(feature, scale)
            if len(centerline) < 2:
                return Polygon()
            try:
                line = LineString(centerline)
                cap_style = 2 if prefix == "s" else 1
                resolution = max(4, min(32, int(round(width / 0.02)) if width > 0 else 8))
                return line.buffer(
                    width / 2.0,
                    cap_style=cap_style,
                    join_style=1,
                    quad_segs=min(16, resolution // 2 or 4),
                ).buffer(0)
            except Exception:  # noqa: BLE001
                return Polygon()
        # Non-symmetric symbol: approximate the swept region by translated
        # copies along the path.
        self.warn(
            f"Non-symmetric symbol '{ref.name}' used for a {feature.kind}; "
            "sweeping it approximately."
        )
        centerline = self._centerline(feature, scale)
        if len(centerline) < 2:
            return Polygon()
        # Measure path length and choose a bounded number of copies.
        total = 0.0
        for a, b in zip(centerline[:-1], centerline[1:]):
            total += math.hypot(b[0] - a[0], b[1] - a[1])
        step = max(width / 4.0, total / 64.0, 1e-4)
        count = max(2, min(96, int(math.ceil(total / step)) + 1))
        sampled: list[tuple[float, float]] = []
        segments = list(zip(centerline[:-1], centerline[1:]))
        seg_lengths = [
            math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in segments
        ]
        total_len = sum(seg_lengths) or 1.0
        target_dist = 0.0
        si = 0
        acc = 0.0
        for i in range(count):
            target = total_len * i / max(1, count - 1)
            while si < len(segments) - 1 and acc + seg_lengths[si] < target:
                acc += seg_lengths[si]
                si += 1
            if not segments:
                break
            a, b = segments[min(si, len(segments) - 1)]
            local = 0.0 if seg_lengths[si] <= 0 else (target - acc) / seg_lengths[si]
            local = max(0.0, min(1.0, local))
            sampled.append((a[0] + (b[0] - a[0]) * local, a[1] + (b[1] - a[1]) * local))
            target_dist += 0.0
        if not sampled:
            return Polygon()
        shapes = [affinity.translate(geom0, x, y) for x, y in sampled]
        try:
            return unary_union(shapes)
        except Exception:  # noqa: BLE001
            return Polygon()

    # -- symbol properties for tracks/pads -----------------------------
    def symmetric_line_width(self, ref: OdbSymbolRef | None, file_units: str) -> float:
        if ref is None:
            return 0.0
        try:
            prefix, _ = split_symbol_name(ref.name)
        except ValueError:
            return 0.0
        if prefix not in ("r", "s"):
            return 0.0
        geom = self.symbol_geometry(ref, file_units)
        if geom.is_empty:
            return 0.0
        minx, miny, maxx, maxy = geom.bounds
        dims = [maxx - minx, maxy - miny]
        return float(max(dims)) if dims else 0.0

    def pad_size(self, ref: OdbSymbolRef | None, file_units: str) -> tuple[float, float]:
        if ref is None:
            return 0.0, 0.0
        geom = self.symbol_geometry(ref, file_units)
        if geom.is_empty:
            return 0.0, 0.0
        minx, miny, maxx, maxy = geom.bounds
        return float(maxx - minx), float(maxy - miny)

    def symbol_radius(self, ref: OdbSymbolRef | None, file_units: str) -> float:
        """Conservative origin-to-symbol reach (mm) for bbox pre-filtering."""
        if ref is None:
            return 0.0
        key = (
            str(ref.name or ""),
            str(ref.unit_suffix or "").upper(),
            str(file_units or "").upper(),
        )
        if key in self._radius_cache:
            return self._radius_cache[key]
        geom = self.symbol_geometry(ref, file_units)
        radius = 0.0
        if geom is not None and not geom.is_empty:
            minx, miny, maxx, maxy = geom.bounds
            radius = float(
                max(abs(minx), abs(maxx), abs(miny), abs(maxy))
            )
        self._radius_cache[key] = radius
        return radius


def profile_geometry(
    features: OdbFeaturesFile,
    symbols: OdbppSymbolLibrary,
) -> object | None:
    """Extract the board outline from a step profile features file."""
    file_units = features.units or symbols.product.units
    scale = unit_to_mm(file_units)
    surfaces = []
    for feature in features.features:
        if feature.kind != "surface":
            continue
        geom = surface_geometry(feature.rings, scale)
        if geom is not None and not geom.is_empty:
            surfaces.append(geom)
    if not surfaces:
        # Tolerate a broken exporter that stored only lines/pads in profile.
        geoms = []
        for feature in features.features:
            if feature.kind == "text":
                continue
            geom = symbols.feature_geometry(feature, features, file_units, scale)
            if geom is not None and not geom.is_empty:
                geoms.append(geom)
        if geoms:
            try:
                merged = unary_union(geoms)
                if not merged.is_empty:
                    return merged
            except Exception:  # noqa: BLE001
                return None
        return None
    try:
        merged = unary_union(surfaces)
    except Exception:  # noqa: BLE001
        merged = surfaces[0]
    return merged if not merged.is_empty else None


def feature_may_intersect_window(
    feature: OdbFeature,
    container: OdbFeaturesFile,
    symbols: OdbppSymbolLibrary,
    file_units: str,
    scale: float,
    window,
) -> bool:
    """Quick conservative bbox reject for features outside a cutout window."""
    wminx, wminy, wmaxx, wmaxy = window.bounds
    kind = feature.kind
    if kind == "pad":
        ref = container.symbols.get(feature.sym)
        radius = symbols.symbol_radius(ref, file_units)
        if feature.resize is not None:
            radius += abs(float(feature.resize)) * symbol_unit_to_mm(
                file_units, ref.unit_suffix if ref is not None else ""
            )
        cx, cy = feature.x * scale, feature.y * scale
        return (
            cx + radius >= wminx
            and cx - radius <= wmaxx
            and cy + radius >= wminy
            and cy - radius <= wmaxy
        )
    if kind in ("line", "arc"):
        ref = container.symbols.get(feature.sym)
        radius = symbols.symbol_radius(ref, file_units)
        if kind == "line":
            x1, y1 = feature.xs * scale, feature.ys * scale
            x2, y2 = feature.xe * scale, feature.ye * scale
            minx, maxx = min(x1, x2) - radius, max(x1, x2) + radius
            miny, maxy = min(y1, y2) - radius, max(y1, y2) + radius
        else:
            cx, cy = feature.xc * scale, feature.yc * scale
            arc_r = math.hypot(
                (feature.xs - feature.xc) * scale,
                (feature.ys - feature.yc) * scale,
            )
            reach = arc_r + radius
            minx, maxx = cx - reach, cx + reach
            miny, maxy = cy - reach, cy + reach
        return (
            maxx >= wminx and minx <= wmaxx
            and maxy >= wminy and miny <= wmaxy
        )
    if kind == "surface":
        xs: list[float] = []
        ys: list[float] = []
        for ring in feature.rings:
            for px, py in ring.points:
                xs.append(px * scale)
                ys.append(py * scale)
        if not xs:
            return False
        return (
            max(xs) >= wminx and min(xs) <= wmaxx
            and max(ys) >= wminy and min(ys) <= wmaxy
        )
    return True


def layer_feature_image(
    features: OdbFeaturesFile,
    symbols: OdbppSymbolLibrary,
    *,
    simplify_mm: float = 0.0,
    min_area_mm2: float = 0.0,
    include_kinds: set[str] | None = None,
    clip_window=None,
) -> object | None:
    """Vectorize all features of one container with positive/negative paint.

    ``clip_window`` (shapely box in mm, original ODB++ coordinates) restricts
    the result to a rectangular cutout and rejects out-of-window features
    before constructing their geometry.
    """
    file_units = features.units or symbols.product.units
    scale = unit_to_mm(file_units)
    wbounds = clip_window.bounds if clip_window is not None else None
    positives: list = []
    negatives: list = []
    for feature in features.features:
        if include_kinds is not None and feature.kind not in include_kinds:
            continue
        if feature.kind in ("text", "barcode"):
            continue
        if clip_window is not None and not feature_may_intersect_window(
            feature, features, symbols, file_units, scale, clip_window
        ):
            continue
        geom = symbols.feature_geometry(feature, features, file_units, scale)
        if geom is None or geom.is_empty:
            continue
        if clip_window is not None and wbounds is not None:
            minx, miny, maxx, maxy = geom.bounds
            if (
                maxx <= wbounds[0] or minx >= wbounds[2]
                or maxy <= wbounds[1] or miny >= wbounds[3]
            ):
                continue
            if (
                minx < wbounds[0] or maxx > wbounds[2]
                or miny < wbounds[1] or maxy > wbounds[3]
            ):
                try:
                    geom = geom.intersection(clip_window)
                except Exception:  # noqa: BLE001
                    continue
                if geom is None or geom.is_empty:
                    continue
        if min_area_mm2 > 0 and feature.kind != "line" and feature.kind != "arc":
            # tiny pad/surface primitives are filtered after union below;
            # keep lines/arcs since their individual area can be small.
            pass
        (negatives if feature.is_negative else positives).append(geom)
    if not positives:
        return None
    try:
        result = unary_union(positives)
    except Exception:  # noqa: BLE001
        result = positives[0]
    if negatives:
        try:
            result = result.difference(unary_union(negatives))
        except Exception:  # noqa: BLE001
            pass
    if simplify_mm > 0:
        try:
            result = result.simplify(float(simplify_mm), preserve_topology=True)
        except Exception:  # noqa: BLE001
            pass
    if min_area_mm2 > 0 and not result.is_empty:
        parts = []
        for part in getattr(result, "geoms", [result]):
            if getattr(part, "area", 0.0) >= float(min_area_mm2):
                parts.append(part)
        if not parts:
            return None
        result = unary_union(parts)
    return result if not result.is_empty else None


__all__ = [
    "OdbppSymbolLibrary",
    "feature_may_intersect_window",
    "layer_feature_image",
    "profile_geometry",
    "surface_geometry",
    "symbol_unit_to_mm",
    "unit_to_mm",
]
