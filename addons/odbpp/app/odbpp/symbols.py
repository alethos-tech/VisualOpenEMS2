"""Render ODB++ standard symbols to shapely geometry (millimetres).

Standard symbol names are self-describing, e.g. ``r120`` (round), ``rect20x60``
or ``s_ths200x180x15x5x10xr20``.  Sizes inside the name use the feature file's
unit scale: microns (MM files) or mils (INCH files), unless the symbol reference
in the ``$`` section carries an explicit ``I``/``M`` suffix.

The renderer covers all basic standard symbols and the common thermal/stencil
shapes.  Exotic stencil-only shapes are approximated to a non-empty outline of
the same nominal size instead of dropping the pad.
"""

from __future__ import annotations

import math
import re
from typing import Callable

from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union


#: Longest prefixes first so ``rect`` wins over ``r`` etc.
PREFIXES = tuple(
    sorted(
        (
            "radhplate", "oblong_ths", "fhplate", "rhplate", "hplate",
            "dshape", "dogbone", "donut_sr", "donut_rc", "donut_r",
            "donut_s", "donut_o", "cross", "dpack", "hex_l", "hex_s",
            "moire", "s_ths", "s_tho", "s_thr", "sr_ths", "rc_ths",
            "rc_tho", "o_ths", "oval_h", "oval", "rect", "thr", "ths",
            "tri", "oct", "bfr", "bfs", "hole", "el", "di", "ext", "r", "s",
        ),
        key=len,
        reverse=True,
    )
)

#: Corner bits in the ODB++ enumeration order: top-right, top-left,
#: bottom-left, bottom-right (1-based digits in the symbol name).
TR, TL, BL, BR = 0, 1, 2, 3


def split_symbol_name(name: str) -> tuple[str, list[str]]:
    """Return ``(prefix, tokens)`` for a standard symbol name."""
    raw = str(name or "").strip().lower()
    for prefix in PREFIXES:
        if not raw.startswith(prefix):
            continue
        rest = raw[len(prefix):]
        if rest and not (rest[0].isdigit() or rest[0] in ".-"):
            continue
        tokens = rest.split("x") if rest else []
        return prefix, tokens
    raise ValueError(f"not a standard ODB++ symbol: {name!r}")


def _f(token: str, default: float = 0.0) -> float:
    try:
        return float(token)
    except (TypeError, ValueError):
        return float(default)


def _nums(tokens: list[str]) -> list[float]:
    out: list[float] = []
    for token in tokens:
        if not token:
            continue
        if token[0] in "rc" and len(token) > 1:
            break
        try:
            out.append(float(token))
        except ValueError:
            continue
    return out


def _corner_mask(token: str | None) -> int:
    """Parse optional corner mask digits (1=TR,2=TL,3=BL,4=BR)."""
    if not token:
        return 0b1111
    if not token.isdigit():
        return 0b1111
    mask = 0
    for ch in token:
        idx = int(ch) - 1
        if 0 <= idx <= 3:
            mask |= 1 << idx
    return mask or 0b1111


def _arc_pts(
    cx: float, cy: float, r: float, a0: float, a1: float, n: int = 8
) -> list[tuple[float, float]]:
    if r <= 0:
        return [(cx, cy)]
    pts = []
    for i in range(n + 1):
        a = math.radians(a0 + (a1 - a0) * i / n)
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def _poly(points: list[tuple[float, float]], *, fix: bool = True) -> Polygon:
    geom = Polygon(points)
    if fix and not geom.is_valid:
        geom = geom.buffer(0)
    return geom


def rounded_rect(
    w: float,
    h: float,
    rad: float = 0.0,
    corners: int = 0b1111,
    *,
    chamfer: bool = False,
) -> Polygon:
    """Rectangle centred at origin with rounded or chamfered corners."""
    w, h = abs(float(w)), abs(float(h))
    if w <= 0 or h <= 0:
        return Polygon()
    rad = max(0.0, float(rad))
    if rad <= 0 or corners == 0:
        return box(-w / 2, -h / 2, w / 2, h / 2)
    rad = min(rad, w / 2.0 - 1e-9, h / 2.0 - 1e-9)
    if rad <= 0:
        return box(-w / 2, -h / 2, w / 2, h / 2)
    pts: list[tuple[float, float]] = []

    # CCW walk: bottom edge -> BR -> right -> TR -> top -> TL -> BL.
    # BR corner (idx 3): center (w/2-rad, -h/2+rad)
    if corners & (1 << BR):
        if chamfer:
            pts.append((w / 2 - rad, -h / 2))
            pts.append((w / 2, -h / 2 + rad))
        else:
            cx, cy = w / 2 - rad, -h / 2 + rad
            pts.extend(_arc_pts(cx, cy, rad, 270, 360, 10))
    else:
        pts.append((w / 2, -h / 2))
    # TR corner (idx 0)
    if corners & (1 << TR):
        if chamfer:
            pts.append((w / 2, h / 2 - rad))
            pts.append((w / 2 - rad, h / 2))
        else:
            cx, cy = w / 2 - rad, h / 2 - rad
            pts.extend(_arc_pts(cx, cy, rad, 0, 90, 10))
    else:
        pts.append((w / 2, h / 2))
    # TL corner (idx 1)
    if corners & (1 << TL):
        if chamfer:
            pts.append((-w / 2 + rad, h / 2))
            pts.append((-w / 2, h / 2 - rad))
        else:
            cx, cy = -w / 2 + rad, h / 2 - rad
            pts.extend(_arc_pts(cx, cy, rad, 90, 180, 10))
    else:
        pts.append((-w / 2, h / 2))
    # BL corner (idx 2)
    if corners & (1 << BL):
        if chamfer:
            pts.append((-w / 2, -h / 2 + rad))
            pts.append((-w / 2 + rad, -h / 2))
        else:
            cx, cy = -w / 2 + rad, -h / 2 + rad
            pts.extend(_arc_pts(cx, cy, rad, 180, 270, 10))
    else:
        pts.append((-w / 2, -h / 2))
    return _poly(pts)


def _oval(w: float, h: float) -> Polygon:
    w, h = abs(w), abs(h)
    r = min(w, h) / 2.0
    return rounded_rect(w, h, r)


def _ellipse(w: float, h: float) -> Polygon:
    w, h = abs(w), abs(h)
    if w <= 0 or h <= 0:
        return Polygon()
    return _poly(
        [
            (w / 2 * math.cos(2 * math.pi * i / 32),
             h / 2 * math.sin(2 * math.pi * i / 32))
            for i in range(32)
        ]
    )


def _polygon_regular(n: int, radius: float, rot: float = 0.0) -> Polygon:
    return _poly(
        [
            (radius * math.cos(rot + 2 * math.pi * i / n),
             radius * math.sin(rot + 2 * math.pi * i / n))
            for i in range(n)
        ]
    )


def _diamond(w: float, h: float) -> Polygon:
    return _poly([(0, h / 2), (-w / 2, 0), (0, -h / 2), (w / 2, 0)])


def _octagon(w: float, h: float, c: float) -> Polygon:
    c = max(0.0, min(c, w / 2 - 1e-9, h / 2 - 1e-9))
    return _poly([
        (-w / 2 + c, -h / 2), (w / 2 - c, -h / 2),
        (w / 2, -h / 2 + c), (w / 2, h / 2 - c),
        (w / 2 - c, h / 2), (-w / 2 + c, h / 2),
        (-w / 2, h / 2 - c), (-w / 2, -h / 2 + c),
    ])


def _hexagon(w: float, h: float, horizontal: bool) -> Polygon:
    if horizontal:
        c = min(w / 4.0, h / 2.0)
        return _poly([
            (-w / 2, 0), (-w / 2 + c, h / 2), (w / 2 - c, h / 2),
            (w / 2, 0), (w / 2 - c, -h / 2), (-w / 2 + c, -h / 2),
        ])
    c = min(h / 4.0, w / 2.0)
    return _poly([
        (0, h / 2), (w / 2, h / 2 - c), (w / 2, -h / 2 + c),
        (0, -h / 2), (-w / 2, -h / 2 + c), (-w / 2, h / 2 - c),
    ])


def _ring(outer: Polygon, inner: Polygon) -> Polygon:
    if outer.is_empty:
        return outer
    if inner.is_empty or inner.area <= 0:
        return outer
    try:
        return outer.difference(inner)
    except Exception:  # noqa: BLE001
        return outer


def _thermal(
    outer: Polygon,
    inner: Polygon,
    angle: float,
    spokes: int,
    gap: float,
    extent: float,
) -> Polygon:
    ring = _ring(outer, inner)
    n = max(1, int(round(spokes)) if spokes else 1)
    gap = max(0.0, float(gap))
    if gap <= 0 or ring.is_empty:
        return ring
    cutters = []
    for i in range(n):
        theta = angle + i * 360.0 / n
        cutter = box(-gap / 2, 0, gap / 2, extent * 1.5)
        cutter = affinity.rotate(cutter, theta, origin=(0, 0))
        cutters.append(cutter)
    if cutters:
        ring = ring.difference(unary_union(cutters))
    return ring


def _simple_bbox_polygon(w: float, h: float) -> Polygon:
    return box(-abs(w) / 2, -abs(h) / 2, abs(w) / 2, abs(h) / 2)


def _parse_linear_tokens(tokens: list[str]) -> list[float]:
    return _nums(tokens)


def _stencil_fallback(nums: list[float]) -> Polygon:
    w = nums[0] if len(nums) > 0 else 0.2
    h = nums[1] if len(nums) > 1 else w
    return _simple_bbox_polygon(w, h)


def render_standard_symbol(name: str, unit_scale: float) -> Polygon:
    """Render a standard ODB++ symbol at the origin in millimetres.

    ``unit_scale`` converts the symbol's parameter unit (micron or mil) to mm.
    Raises ``ValueError`` for unknown/non-standard names.
    """
    prefix, tokens = split_symbol_name(name)
    s = float(unit_scale)
    nums = _parse_linear_tokens(tokens)

    # --- basic shapes ---------------------------------------------------
    if prefix == "r":
        d = nums[0] if nums else 0.0
        return Point(0, 0).buffer(d * s / 2.0, quad_segs=6) if d * s > 0 else Polygon()
    if prefix == "s":
        side = nums[0] if nums else 0.0
        return _simple_bbox_polygon(side * s, side * s) if side * s > 0 else Polygon()
    if prefix == "rect":
        w = (nums[0] if nums else 0.0) * s
        h = (nums[1] if len(nums) > 1 else nums[0] if nums else 0.0) * s
        if len(nums) < 2:
            h = w
        rad = 0.0
        chamfer = False
        mask = 0b1111
        # tokens after the two dimensions: c/r suffix and optional mask
        for idx, tok in enumerate(tokens[2:], start=2):
            if tok.startswith("c") and len(tok) > 1:
                chamfer = True
                rad = abs(_f(tok[1:])) * s
            elif tok.startswith("r") and len(tok) > 1:
                chamfer = False
                rad = abs(_f(tok[1:])) * s
            elif tok.isdigit() and idx > 2:
                mask = _corner_mask(tok)
            elif tok in ("r", "c"):
                chamfer = tok == "c"
        return rounded_rect(w, h, rad, mask, chamfer=chamfer)
    if prefix in ("oval", "oval_h"):
        w = (nums[0] if nums else 0.0) * s
        h = (nums[1] if len(nums) > 1 else nums[0] if nums else 0.0) * s
        if len(nums) < 2:
            h = w
        if prefix == "oval_h":
            # half oval: flat bottom, semicircular top
            r = min(w, 2 * h) / 2.0
            base = box(-w / 2, -h / 2, w / 2, h / 2)
            if w > 0 and h > 0:
                cap = Point(0, h / 2).buffer(r, quad_segs=16)
                base = base.intersection(box(-w / 2, -h / 2, w / 2, h / 2))
                cap = cap.intersection(box(-w / 2, 0, w / 2, h / 2 * 2))
                base = unary_union([box(-w / 2, -h / 2, w / 2, 0), cap])
            return base
        return _oval(w, h)
    if prefix == "di":
        w = (nums[0] if nums else 0.0) * s
        h = (nums[1] if len(nums) > 1 else nums[0] if nums else 0.0) * s
        return _diamond(w, h)
    if prefix == "oct":
        w = (nums[0] if nums else 0.0) * s
        h = (nums[1] if len(nums) > 1 else nums[0] if nums else 0.0) * s
        c = (nums[2] * s) if len(nums) > 2 else min(w, h) * 0.2929
        return _octagon(w, h, c)
    if prefix == "tri":
        base = (nums[0] if nums else 0.0) * s
        h = (nums[1] if len(nums) > 1 else nums[0] if nums else 0.0) * s
        return _poly([(-base / 2, -h / 2), (base / 2, -h / 2), (0, h / 2)])
    if prefix == "el":
        w = (nums[0] if nums else 0.0) * s
        h = (nums[1] if len(nums) > 1 else nums[0] if nums else 0.0) * s
        return _ellipse(w, h)
    if prefix in ("hex_l", "hex_s"):
        w = (nums[0] if nums else 0.0) * s
        h = (nums[1] if len(nums) > 1 else nums[0] if nums else 0.0) * s
        return _hexagon(w, h, prefix == "hex_l")

    # --- donuts ---------------------------------------------------------
    if prefix == "donut_r":
        od = (nums[0] if nums else 0.0) * s
        idia = (nums[1] if len(nums) > 1 else 0.0) * s
        outer = Point(0, 0).buffer(od / 2.0, quad_segs=6)
        inner = Point(0, 0).buffer(idia / 2.0, quad_segs=6) if idia > 0 else Polygon()
        return _ring(outer, inner)
    if prefix == "donut_s":
        od = (nums[0] if nums else 0.0) * s
        idia = (nums[1] if len(nums) > 1 else 0.0) * s
        rad = 0.0
        mask = 0b1111
        for tok in tokens[2:]:
            if tok.startswith("r") and len(tok) > 1:
                rad = abs(_f(tok[1:])) * s
            elif tok.isdigit():
                mask = _corner_mask(tok)
        outer = rounded_rect(od, od, rad, mask)
        inner = rounded_rect(idia, idia, max(rad - ((od - idia) / 2.0 if od > idia else 0), 0.0), mask) if idia > 0 else Polygon()
        return _ring(outer, inner)
    if prefix == "donut_sr":
        od = (nums[0] if nums else 0.0) * s
        idia = (nums[1] if len(nums) > 1 else 0.0) * s
        outer = _simple_bbox_polygon(od, od)
        inner = Point(0, 0).buffer(idia / 2.0, quad_segs=6) if idia > 0 else Polygon()
        return _ring(outer, inner)
    if prefix == "donut_rc":
        ow = (nums[0] if nums else 0.0) * s
        oh = (nums[1] if len(nums) > 1 else 0.0) * s
        lw = (nums[2] if len(nums) > 2 else 0.0) * s
        rad = 0.0
        mask = 0b1111
        for tok in tokens[3:]:
            if tok.startswith("r") and len(tok) > 1:
                rad = abs(_f(tok[1:])) * s
            elif tok.isdigit():
                mask = _corner_mask(tok)
        outer = rounded_rect(ow, oh, rad, mask)
        iw, ih = max(ow - 2 * lw, 0.0), max(oh - 2 * lw, 0.0)
        inner_rad = max(rad - lw, 0.0) if rad > 0 else 0.0
        inner = rounded_rect(iw, ih, inner_rad, mask) if iw > 0 and ih > 0 else Polygon()
        return _ring(outer, inner)
    if prefix == "donut_o":
        ow = (nums[0] if nums else 0.0) * s
        oh = (nums[1] if len(nums) > 1 else 0.0) * s
        lw = (nums[2] if len(nums) > 2 else 0.0) * s
        return _ring(_oval(ow, oh), _oval(max(ow - 2 * lw, 0), max(oh - 2 * lw, 0)))

    # --- thermals -------------------------------------------------------
    if prefix in ("thr", "ths"):
        od = (nums[0] if nums else 0.0) * s
        idia = (nums[1] if len(nums) > 1 else 0.0) * s
        angle = nums[2] if len(nums) > 2 else 0.0
        spokes = nums[3] if len(nums) > 3 else 4.0
        gap = (nums[4] if len(nums) > 4 else 0.0) * s
        if prefix == "thr":
            outer = Point(0, 0).buffer(od / 2.0, quad_segs=6)
        else:
            outer = _simple_bbox_polygon(od, od)
        inner = Point(0, 0).buffer(idia / 2.0, quad_segs=6) if idia > 0 else Polygon()
        return _thermal(outer, inner, angle, int(spokes), gap, od / 2.0)
    if prefix in ("s_ths", "s_tho", "sr_ths"):
        osize = (nums[0] if nums else 0.0) * s
        isize = (nums[1] if len(nums) > 1 else 0.0) * s
        angle = nums[2] if len(nums) > 2 else 0.0
        spokes = nums[3] if len(nums) > 3 else 4.0
        gap = (nums[4] if len(nums) > 4 else 0.0) * s
        rad = 0.0
        mask = 0b1111
        seen_rad = False
        for tok in tokens[5:]:
            if tok.startswith("r") and len(tok) > 1:
                rad = abs(_f(tok[1:])) * s
                seen_rad = True
            elif seen_rad and tok.isdigit():
                mask = _corner_mask(tok)
        if prefix == "sr_ths":
            outer = rounded_rect(osize, osize, max(osize / 2.0 - 1e-9, 0.0))
            inner = Point(0, 0).buffer(isize / 2.0, quad_segs=6) if isize > 0 else Polygon()
        else:
            outer = rounded_rect(osize, osize, rad, mask)
            inner = rounded_rect(isize, isize, max(rad, 0.0), mask) if isize > 0 else Polygon()
        return _thermal(outer, inner, angle, int(spokes), gap, osize / 2.0)
    if prefix == "s_thr":
        osize = (nums[0] if nums else 0.0) * s
        isize = (nums[1] if len(nums) > 1 else 0.0) * s
        angle = nums[2] if len(nums) > 2 else 45.0
        spokes = nums[3] if len(nums) > 3 else 4.0
        gap = (nums[4] if len(nums) > 4 else 0.0) * s
        outer = _simple_bbox_polygon(osize, osize)
        inner = _simple_bbox_polygon(isize, isize) if isize > 0 else Polygon()
        return _thermal(outer, inner, angle, int(spokes), gap, osize / 2.0)
    if prefix in ("rc_ths", "rc_tho"):
        w = (nums[0] if nums else 0.0) * s
        h = (nums[1] if len(nums) > 1 else 0.0) * s
        angle = nums[2] if len(nums) > 2 else 45.0
        spokes = nums[3] if len(nums) > 3 else 4.0
        gap = (nums[4] if len(nums) > 4 else 0.0) * s
        inner_param = (nums[5] if len(nums) > 5 else 0.0) * s
        rad = 0.0
        mask = 0b1111
        seen_rad = False
        for tok in tokens[5:]:
            if tok.startswith("r") and len(tok) > 1:
                rad = abs(_f(tok[1:])) * s
                seen_rad = True
            elif seen_rad and tok.isdigit():
                mask = _corner_mask(tok)
        outer = rounded_rect(w, h, rad, mask)
        iw, ih = max(w - 2 * inner_param, 0.0), max(h - 2 * inner_param, 0.0)
        inner = rounded_rect(iw, ih, max(rad - inner_param, 0.0), mask) if iw > 0 and ih > 0 else Polygon()
        return _thermal(outer, inner, angle, int(spokes), gap, max(w, h) / 2.0)
    if prefix == "o_ths":
        ow = (nums[0] if nums else 0.0) * s
        oh = (nums[1] if len(nums) > 1 else 0.0) * s
        angle = nums[2] if len(nums) > 2 else 0.0
        spokes = nums[3] if len(nums) > 3 else 4.0
        gap = (nums[4] if len(nums) > 4 else 0.0) * s
        lw = (nums[5] if len(nums) > 5 else 0.0) * s
        outer = _oval(ow, oh)
        inner = _oval(max(ow - 2 * lw, 0), max(oh - 2 * lw, 0))
        return _thermal(outer, inner, angle, int(spokes), gap, max(ow, oh) / 2.0)
    if prefix == "oblong_ths":
        ow = (nums[0] if nums else 0.0) * s
        oh = (nums[1] if len(nums) > 1 else 0.0) * s
        angle = nums[2] if len(nums) > 2 else 0.0
        spokes = nums[3] if len(nums) > 3 else 4.0
        gap = (nums[4] if len(nums) > 4 else 0.0) * s
        lw = (nums[5] if len(nums) > 5 else 0.0) * s
        outer = _oval(ow, oh)
        inner = _oval(max(ow - 2 * lw, 0), max(oh - 2 * lw, 0))
        return _thermal(outer, inner, angle, int(spokes), gap, max(ow, oh) / 2.0)

    # --- hole / null ----------------------------------------------------
    if prefix == "hole":
        d = (nums[0] if nums else 0.0) * s
        return Point(0, 0).buffer(d / 2.0, quad_segs=6) if d > 0 else Polygon()
    if prefix == "ext":
        return Polygon()

    # --- butterfly / stencil shapes (approximated) ----------------------
    if prefix in ("bfr", "bfs"):
        d = (nums[0] if nums else 0.0) * s
        if prefix == "bfr":
            return Point(0, 0).buffer(d / 2.0, quad_segs=6) if d > 0 else Polygon()
        return _simple_bbox_polygon(d, d)
    if prefix == "cross":
        w = (nums[0] if nums else 0.0) * s
        h = (nums[1] if len(nums) > 1 else 0.0) * s
        hs = (nums[2] if len(nums) > 2 else 0.0) * s
        vs = (nums[3] if len(nums) > 3 else 0.0) * s
        hc = (nums[4] if len(nums) > 4 else 0.0) * s
        vc = (nums[5] if len(nums) > 5 else 0.0) * s
        horiz = box(-w / 2 + hc, -hs / 2, w / 2 + hc, hs / 2)
        vert = box(-vs / 2 + vc, -h / 2, vs / 2 + vc, h / 2)
        return unary_union([horiz, vert])
    if prefix == "dogbone":
        w = (nums[0] if nums else 0.0) * s
        h = (nums[1] if len(nums) > 1 else 0.0) * s
        hs = (nums[2] if len(nums) > 2 else 0.0) * s
        vs = (nums[3] if len(nums) > 3 else 0.0) * s
        hc = (nums[4] if len(nums) > 4 else 0.0) * s
        return unary_union([
            box(-w / 2 + hc, -hs / 2, w / 2 + hc, hs / 2),
            box(-vs / 2, -h / 2, vs / 2, h / 2),
        ])
    if prefix == "dpack":
        w = (nums[0] if nums else 0.0) * s
        h = (nums[1] if len(nums) > 1 else 0.0) * s
        hg = (nums[2] if len(nums) > 2 else 0.0) * s
        vg = (nums[3] if len(nums) > 3 else 0.0) * s
        hn = max(1, int(nums[4]) if len(nums) > 4 else 1)
        vn = max(1, int(nums[5]) if len(nums) > 5 else 1)
        pw = (w - hg * (hn - 1)) / hn
        ph = (h - vg * (vn - 1)) / vn
        pads = []
        for ix in range(hn):
            for iy in range(vn):
                cx = -w / 2 + pw / 2 + ix * (pw + hg)
                cy = -h / 2 + ph / 2 + iy * (ph + vg)
                pads.append(box(cx - pw / 2, cy - ph / 2, cx + pw / 2, cy + ph / 2))
        return unary_union(pads) if pads else _simple_bbox_polygon(w, h)
    if prefix == "hplate":
        w = (nums[0] if nums else 0.0) * s
        h = (nums[1] if len(nums) > 1 else 0.0) * s
        c = (nums[2] if len(nums) > 2 else 0.0) * s
        return _poly([
            (-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2 - c),
            (w / 2 - c, h / 2), (-w / 2, h / 2),
        ])
    if prefix == "rhplate":
        w = (nums[0] if nums else 0.0) * s
        h = (nums[1] if len(nums) > 1 else 0.0) * s
        c = (nums[2] if len(nums) > 2 else 0.0) * s
        return _poly([
            (-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2),
            (-w / 2 + c, h / 2), (-w / 2, h / 2 - c),
        ])
    if prefix == "fhplate":
        w = (nums[0] if nums else 0.0) * s
        h = (nums[1] if len(nums) > 1 else 0.0) * s
        hc = (nums[2] if len(nums) > 2 else 0.0) * s
        vc = (nums[3] if len(nums) > 3 else 0.0) * s
        return _poly([
            (-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2 - vc),
            (w / 2 - hc, h / 2 - vc), (w / 2 - hc, h / 2),
            (-w / 2, h / 2),
        ])
    if prefix == "radhplate":
        w = (nums[0] if nums else 0.0) * s
        h = (nums[1] if len(nums) > 1 else 0.0) * s
        ms = (nums[2] if len(nums) > 2 else 0.0) * s
        base = _simple_bbox_polygon(w, h)
        cap = Point(0, -h / 2).buffer(max(w - ms, 0.0) / 2.0, quad_segs=16)
        return base.intersection(box(-w / 2, -h / 2, w / 2, h / 2)) if cap.is_empty else base
    if prefix == "dshape":
        w = (nums[0] if nums else 0.0) * s
        h = (nums[1] if len(nums) > 1 else 0.0) * s
        r = (nums[2] if len(nums) > 2 else 0.0) * s
        base = box(-w / 2, -h / 2, w / 2, h / 2)
        if r > 0:
            relief = Point(w / 2, 0).buffer(r, quad_segs=16)
            base = base.difference(relief)
        return base
    if prefix == "moire":
        rw = (nums[0] if nums else 0.0) * s
        rg = (nums[1] if len(nums) > 1 else 0.0) * s
        nr = max(1, int(nums[2]) if len(nums) > 2 else 1)
        lw = (nums[3] if len(nums) > 3 else 0.0) * s
        ll = (nums[4] if len(nums) > 4 else 0.0) * s
        rings = []
        outer_d = max((rw + rg) * (2 * nr), ll)
        for i in range(nr):
            r_out = outer_d / 2.0 - i * (rw + rg)
            r_in = max(r_out - rw, 0.0)
            outer = Point(0, 0).buffer(r_out, quad_segs=16) if r_out > 0 else Polygon()
            inner = Point(0, 0).buffer(r_in, quad_segs=16) if r_in > 0 else Polygon()
            rings.append(_ring(outer, inner))
        if lw > 0 and ll > 0:
            rings.append(LineString([(-ll / 2, 0), (ll / 2, 0)]).buffer(lw / 2.0, cap_style=1))
        merged = unary_union([g for g in rings if not g.is_empty]) if rings else Polygon()
        return merged if not merged.is_empty else _simple_bbox_polygon(outer_d, outer_d)

    return _stencil_fallback(nums)
