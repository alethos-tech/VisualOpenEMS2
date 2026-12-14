"""Custom colour palettes for the VTK-based viewer windows (Qt-free).

The field viewer, the 3D design view and the VTK antenna pattern share many
hard-coded colours (background, axes, outlines, overlays).  These dictionaries
centralise the defaults and the small normalisation helpers used by the
viewers and the Settings -> Viewer colours dialog.

Colours are stored as ``#rrggbb`` strings in ``app_settings.json``.  Unknown
keys and malformed values fall back to the defaults, so an old or hand-edited
settings file can never break a viewer.
"""

from __future__ import annotations

import re
from typing import Any

_HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")


def normalize_color(value: object, default: str) -> str:
    """Return a valid ``#rrggbb`` colour or ``default``."""
    match = _HEX.match(str(value or "").strip())
    if match is None:
        return str(default)
    return "#" + match.group(1).lower()


def rgb01(value: object, default: str) -> tuple[float, float, float]:
    """Convert a colour to VTK's 0..1 RGB tuple."""
    text = normalize_color(value, default)
    return tuple(int(text[index : index + 2], 16) / 255.0 for index in (1, 3, 5))


def normalize_colors(options: dict[str, Any] | None, defaults: dict[str, str]) -> dict[str, str]:
    """Merge colour ``options`` over ``defaults``; invalid values are ignored."""
    result = dict(defaults)
    if isinstance(options, dict):
        for key, default in defaults.items():
            if key in options:
                result[key] = normalize_color(options.get(key), default)
    return result


def normalize_palette(
    options: dict[str, Any] | None, defaults: dict[str, Any]
) -> dict[str, Any]:
    """Merge a mixed palette (hex colours and 0..100 percentages).

    Unknown keys are dropped, malformed colours fall back to the default and
    numeric values are clamped to 0..100.  This keeps hand-edited or old
    ``app_settings.json`` files harmless.
    """
    result = dict(defaults)
    if not isinstance(options, dict):
        return result
    for key, default in defaults.items():
        if key not in options:
            continue
        value = options.get(key)
        if isinstance(default, str):
            result[key] = normalize_color(value, default)
        elif isinstance(default, (int, float)) and not isinstance(default, bool):
            try:
                result[key] = max(0.0, min(100.0, float(value)))
            except (TypeError, ValueError):
                pass
    return result


#: Field Viewer (VTK) and its pop-out.  Mixed values: hex colours and
#: 0..100 percentages (see :func:`normalize_palette`).
DEFAULT_FIELD_COLORS: dict[str, Any] = {
    "background": "#26262e",
    "geometry": "#9eb3e0",
    "geometry_edge": "#596b99",
    "high_contrast_edge": "#ffffff",
    "axis_x": "#f24040",
    "axis_y": "#4dd959",
    "axis_z": "#598cff",
    "axis_label": "#e6e6e6",
    "outline": "#cccccc",
    "colorbar_text": "#ffffff",
    "colorbar_title": "#ffffff",
    # Deckkraft der Geometrie-Ghosts / Transparenz der Feldfläche
    "geometry_opacity": 12.0,
    "surface_transparency": 15.0,
}

#: 3D Design tab (VTK geometry, domain, ports, NF2FF, selection).
DEFAULT_DESIGN_COLORS: dict[str, Any] = {
    "background": "#26262e",
    "high_contrast_edge": "#ffffff",
    "axis_x": "#f24040",
    "axis_y": "#4dd959",
    "axis_z": "#598cff",
    "axis_label": "#e6e6e6",
    "axis_origin": "#d9d9d9",
    "domain": "#c7ccdb",
    "nf2ff": "#9e2eb3",
    "port": "#f23d33",
    "port_inactive": "#949494",
    "selection": "#ffd100",
    # Deckkraft der Geometrie / Transparenz der Domain-/NF2FF-Rahmen
    "geometry_opacity": 88.0,
    "overlay_transparency": 0.0,
}

#: Antenna Pattern tab, its 3D pop-out and the VTK render window.
DEFAULT_ANTENNA_VTK_COLORS: dict[str, Any] = {
    "background_top": "#f7faff",
    "background_bottom": "#dbe6f5",
    "pattern": "#6b7585",
    "graticule": "#6b7585",
    "wireframe": "#14171c",
    "peak": "#d90d26",
    "colorbar_text": "#1e2129",
    "colorbar_title": "#1e2129",
    "title": "#20242a",
    "axis_x": "#f24040",
    "axis_y": "#4dd959",
    "axis_z": "#598cff",
    "axis_label": "#20242a",
    # Deckkraft der Oberfläche / Transparenz von Wireframe und Gitter
    "surface_opacity": 100.0,
    "wireframe_transparency": 75.0,
    "graticule_transparency": 70.0,
}

#: Human labels for the settings dialog: (key, label, tooltip).
FIELD_COLOR_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("background", "Background", "Render-window background of the field view."),
    ("geometry", "Geometry fill", "Translucent project geometry around the field."),
    ("geometry_edge", "Geometry edges", "Outline of the translucent geometry."),
    ("high_contrast_edge", "High-contrast edge", "Bright outline used by the high-contrast display mode."),
    ("axis_x", "X axis", "X shaft, tip and ruler line."),
    ("axis_y", "Y axis", "Y shaft, tip and ruler line."),
    ("axis_z", "Z axis", "Z shaft, tip and ruler line."),
    ("axis_label", "Axis labels", "Numeric ruler labels and titles."),
    ("outline", "Field outline", "Bounding-box outline around the field grid."),
    ("colorbar_text", "Colour-bar labels", "Numeric labels of the scalar bar."),
    ("colorbar_title", "Colour-bar title", "Title above or beside the scalar bar."),
)

DESIGN_COLOR_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("background", "Background", "Render-window background of the 3D Design tab."),
    ("high_contrast_edge", "High-contrast edge", "Bright outline used by the high-contrast display mode."),
    ("axis_x", "X axis", "X triad/tape and ruler line."),
    ("axis_y", "Y axis", "Y triad/tape and ruler line."),
    ("axis_z", "Z axis", "Z triad/tape and ruler line."),
    ("axis_label", "Axis labels", "Ruler labels and axis titles."),
    ("axis_origin", "Axis origin", "Small sphere at the in-scene triad origin."),
    ("domain", "Domain frame", "Dashed FDTD domain box."),
    ("nf2ff", "NF2FF box", "Far-field integration box."),
    ("port", "Ports (active)", "Active port boxes and markers."),
    ("port_inactive", "Ports (inactive)", "Switched-off ports."),
    ("selection", "Selection outline", "Highlight around the object selected in the tree."),
)

ANTENNA_COLOR_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("background_top", "Background (top)", "Upper gradient colour of the VTK 3D pattern."),
    ("background_bottom", "Background (bottom)", "Lower gradient colour of the VTK 3D pattern."),
    ("pattern", "Pattern fallback", "Surface colour only used when no scalar field is mapped."),
    ("graticule", "Reference grid", "3D reference grid lines around the pattern."),
    ("wireframe", "Wireframe", "Optional wireframe overlay on the 3D surface."),
    ("peak", "Peak marker", "Sphere at the pattern maximum."),
    ("colorbar_text", "Colour-bar labels", "Numeric labels of the gain colour bar."),
    ("colorbar_title", "Colour-bar title", "Title of the gain colour bar."),
    ("title", "Viewer title", "Title label above the VTK 3D pattern."),
    ("axis_x", "X orientation axis", "X colour of the orientation marker."),
    ("axis_y", "Y orientation axis", "Y colour of the orientation marker."),
    ("axis_z", "Z orientation axis", "Z colour of the orientation marker."),
    ("axis_label", "Orientation labels", "x/y/z captions of the orientation marker."),
)

#: Opacity / transparency fields (0..100 %, shown as Deckkraft / Transparenz).
FIELD_EFFECT_FIELDS: tuple[tuple[str, str, str], ...] = (
    (
        "geometry_opacity",
        "Geometry opacity",
        "Opacity of the translucent project geometry (0 = invisible, 100 = solid).",
    ),
    (
        "surface_transparency",
        "Surface transparency",
        "Transparency of the field surface/slices (0 = solid, 100 = invisible).",
    ),
)

DESIGN_EFFECT_FIELDS: tuple[tuple[str, str, str], ...] = (
    (
        "geometry_opacity",
        "Geometry opacity",
        "Global opacity of the project geometry (100 % = solid).",
    ),
    (
        "overlay_transparency",
        "Overlay transparency",
        "Transparency of the domain and NF2FF frames (0 = solid).",
    ),
)

ANTENNA_EFFECT_FIELDS: tuple[tuple[str, str, str], ...] = (
    (
        "surface_opacity",
        "Surface opacity",
        "Opacity of the 3D pattern surface (100 % = solid).",
    ),
    (
        "wireframe_transparency",
        "Wireframe transparency",
        "Transparency of the optional wireframe overlay.",
    ),
    (
        "graticule_transparency",
        "Grid transparency",
        "Transparency of the reference sphere/lines.",
    ),
)
