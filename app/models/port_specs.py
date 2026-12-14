"""One registry for every port type.

The model, dialog, run-script generator, mesh preview and S-parameter
extraction all read the same facts from :data:`PORT_SPECS`: the openEMS method,
whether the type needs 0.37, how its axes are derived, how it is validated and
which impedance the S-parameters use.

New type-specific fields should go into ``PortDef.options`` (an additive dict);
the legacy named fields stay for project-file compatibility.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Literal

from app.models.port_coax import coaxial_port_error
from app.models.port_lines import (
    cpw_port_error,
    curve_port_error,
    resolve_cpw_axes,
    resolve_stripline_axes,
    stripline_port_error,
)
from app.models.port_width import lumped_port_direction_error

PortKind = Literal[
    "lumped",
    "msl",
    "rect_waveguide",
    "circ_waveguide",
    "waveguide",
    "coaxial",
    "stripline",
    "cpw",
    "curve",
    "probe",
]

Validator = Callable[[Any, Any, Any], str | None]
AxisResolver = Callable[[Any, Any, Any], tuple[str, ...]]


def _no_error(port: Any, start: Any = None, stop: Any = None) -> str | None:
    return None


def _lumped_error(port: Any, start: Any = None, stop: Any = None) -> str | None:
    return lumped_port_direction_error(port, start=start, stop=stop)


def _rect_error(port: Any, start: Any = None, stop: Any = None) -> str | None:
    name = str(getattr(port, "name", "?") or "?")
    if float(getattr(port, "wg_a", 0.0) or 0.0) <= 0.0 or float(
        getattr(port, "wg_b", 0.0) or 0.0
    ) <= 0.0:
        return (
            f"rect_waveguide port '{name}': the waveguide width a and height b "
            "must be > 0 - set them in the Port dialog "
            "('Waveguide a' / 'Waveguide b')"
        )
    return None


def _circ_error(port: Any, start: Any = None, stop: Any = None) -> str | None:
    name = str(getattr(port, "name", "?") or "?")
    if float(getattr(port, "wg_radius", 0.0) or 0.0) <= 0.0:
        return (
            f"circ_waveguide port '{name}': the waveguide radius must be > 0 - "
            "set it in the Port dialog ('Waveguide radius')"
        )
    mode = str(getattr(port, "wg_mode", "") or "TE11").strip().upper()
    if len(mode) != 4 or not mode.startswith("TE"):
        return (
            f"circ_waveguide port '{name}': mode {mode!r} is not a four-character "
            "TE mode (e.g. TE11)"
        )
    return None


def _mode_port_error(port: Any, start: Any = None, stop: Any = None) -> str | None:
    """Validate a CST-style waveguide port (face box + 2-D mode solver)."""
    name = str(getattr(port, "name", "?") or "?")
    axis = str(getattr(port, "direction", "") or "").strip().lower()
    if axis not in ("x", "y", "z"):
        return f"waveguide port '{name}': the propagation axis must be x, y or z"
    st = list(start if start is not None else getattr(port, "start", [0, 0, 0]))
    sp = list(stop if stop is not None else getattr(port, "stop", [0, 0, 0]))
    ax = "xyz".index(axis)
    for k in ((ax + 1) % 3, (ax + 2) % 3):
        if abs(float(sp[k]) - float(st[k])) <= 0.0:
            return (
                f"waveguide port '{name}': the port face needs a width along "
                f"{'xyz'[k]} - Start and Stop must span the waveguide cross-section "
                f"normal to {axis}"
            )
    if bool(getattr(port, "excite_port", False)) and float(sp[ax]) == float(st[ax]):
        return (
            f"waveguide port '{name}': an excited port needs a length along {axis} "
            "(Start and Stop must differ there; the sign sets the direction into "
            "the structure)"
        )
    opts = dict(getattr(port, "options", {}) or {})
    try:
        mode = int(opts.get("wg_mode_index", 1) or 1)
    except (TypeError, ValueError):
        mode = 0
    if mode < 1:
        return f"waveguide port '{name}': the mode number must be 1 or higher"
    return None


def _msl_axes(port: Any, start: Any = None, stop: Any = None) -> tuple[str, ...]:
    # Lazy import: app.simulation.__init__ imports script_gen, which imports
    # this registry; a module-level import would close that circle.
    from app.simulation.msl import resolve_msl_axes

    return resolve_msl_axes(port)


def _stripline_axes(port: Any, start: Any = None, stop: Any = None) -> tuple[str, ...]:
    return resolve_stripline_axes(port, start, stop)


def _cpw_axes(port: Any, start: Any = None, stop: Any = None) -> tuple[str, ...]:
    return resolve_cpw_axes(port, start, stop)


@dataclass(frozen=True)
class PortSpec:
    kind: str
    label: str
    method: str | None
    extended: bool = False
    #: Default ("auto") S-param reference: "resistance" = port R/Feed_R
    #: (lumped/curve); "extracted" = openEMS' own Z_ref (MSL/coaxial/
    #: stripline/CPW line impedance, analytic waveguide impedance);
    #: "none" = no S-parameter port.
    #: A PortDef may override it with ``sparam_ref_mode``.
    reference: Literal["resistance", "extracted", "none"] = "extracted"
    validate: Validator = _no_error
    axes: AxisResolver | None = None
    ui: bool = True
    # --- port dialog metadata -------------------------------------------------
    show_resistance: bool = True
    show_direction: bool = True
    direction_label: str = "Direction"
    show_dir_fields: bool = False
    prop_label: str = ""
    exc_label: str = ""
    show_lumped_width: bool = False
    show_rect_wg: bool = False
    show_circ_wg: bool = False
    show_wg_mode: bool = False
    show_coax: bool = False
    show_strip_height: bool = False
    show_cpw_gap: bool = False
    show_metal: bool = False
    show_mode_solver: bool = False
    hint: str = ""
    direction_tip: str = ""


PORT_SPECS: dict[str, PortSpec] = {
    "lumped": PortSpec(
        kind="lumped",
        label="Lumped",
        method="AddLumpedPort",
        reference="resistance",
        validate=_lumped_error,
        show_direction=True,
        direction_label="Excitation direction",
        show_lumped_width=True,
        hint=(
            "<b>Excitation direction</b> is the axis the port spans: "
            "Start and Stop must differ here (normally Z, ground → strip). "
            "<i>Width</i> only widens the sheet across the line."
        ),
        direction_tip=(
            "Axis along which the port spans the two conductors.\n"
            "Start and Stop must differ on this axis (normally Z).\n"
            "Width only widens the sheet across the line."
        ),
    ),
    "msl": PortSpec(
        kind="msl",
        label="MSL",
        method="AddMSLPort",
        reference="extracted",
        axes=_msl_axes,
        show_resistance=True,
        show_direction=False,
        direction_label="Direction (unused for MSL)",
        show_dir_fields=True,
        prop_label="MSL line direction",
        exc_label="MSL substrate direction",
        hint=(
            "MSL: <b>line direction</b> runs along the trace; "
            "<b>substrate direction</b> goes through the substrate "
            "(normally Z). The resistance terminates the line (Feed_R, "
            "normally 50 Ω). S-parameters use the line impedance openEMS "
            "extracts unless <i>S-param reference</i> overrides it."
        ),
        direction_tip="MSL uses the line and substrate directions below.",
    ),
    "rect_waveguide": PortSpec(
        kind="rect_waveguide",
        label="Rectangular waveguide",
        method="AddRectWaveGuidePort",
        reference="extracted",
        validate=_rect_error,
        show_resistance=False,
        direction_label="Waveguide axis",
        show_rect_wg=True,
        show_wg_mode=True,
        hint=(
            "<b>Waveguide axis</b> is normal to the port plane "
            "(the propagation axis)."
        ),
        direction_tip="Axis normal to the waveguide port plane.",
    ),
    "circ_waveguide": PortSpec(
        kind="circ_waveguide",
        label="Circular waveguide",
        method="AddWaveGuidePort",
        reference="extracted",
        validate=_circ_error,
        show_resistance=False,
        direction_label="Waveguide axis",
        show_circ_wg=True,
        show_wg_mode=True,
        hint=(
            "<b>Waveguide axis</b> is normal to the port plane "
            "(the propagation axis)."
        ),
        direction_tip="Axis normal to the waveguide port plane.",
    ),
    "coaxial": PortSpec(
        kind="coaxial",
        label="Coaxial",
        method="AddCoaxialPort",
        extended=True,
        reference="extracted",
        validate=lambda p, s=None, e=None: coaxial_port_error(p, start=s, stop=e),
        show_resistance=False,
        direction_label="Propagation direction",
        show_coax=True,
        hint=(
            "Coaxial: <b>propagation direction</b> runs along the cable. "
            "<b>r_i &lt; r_o &lt; r_os</b>; the port creates the inner/outer "
            "conductor and the dielectric itself. Requires openEMS 0.37. "
            "The mesh alignment inserts lines at r_i/r_o/r_os."
        ),
        direction_tip="Coaxial port: axis along the cable (start → stop).",
    ),
    "stripline": PortSpec(
        kind="stripline",
        label="Stripline",
        method="AddStripLinePort",
        extended=True,
        reference="extracted",
        validate=lambda p, s=None, e=None: stripline_port_error(p, start=s, stop=e),
        axes=_stripline_axes,
        show_resistance=False,
        show_direction=False,
        show_dir_fields=True,
        prop_label="Propagation direction",
        exc_label="Height direction",
        show_strip_height=True,
        show_metal=True,
        hint=(
            "Stripline: <b>propagation</b> runs along the strip; "
            "<b>height</b> goes to the ground planes. Start and Stop must "
            "be equal on the height axis; the third extent is the strip "
            "width. Requires openEMS 0.37."
        ),
        direction_tip=(
            "Stripline: propagation along the strip, height to the ground planes."
        ),
    ),
    "cpw": PortSpec(
        kind="cpw",
        label="CPW",
        method="AddCPWPort",
        extended=True,
        reference="extracted",
        validate=lambda p, s=None, e=None: cpw_port_error(p, start=s, stop=e),
        axes=_cpw_axes,
        show_resistance=False,
        show_direction=False,
        show_dir_fields=True,
        prop_label="Propagation direction",
        exc_label="Gap direction",
        show_cpw_gap=True,
        show_metal=True,
        hint=(
            "CPW: <b>propagation</b> runs along the line; <b>gap direction</b> "
            "points across the two slots. Start and Stop must be equal on "
            "the CPW normal axis. Requires openEMS 0.37."
        ),
        direction_tip=(
            "CPW: propagation along the line, gap direction across the slots."
        ),
    ),
    "curve": PortSpec(
        kind="curve",
        label="Curve",
        method="AddCurvePort",
        extended=True,
        reference="resistance",
        validate=lambda p, s=None, e=None: curve_port_error(p, start=s, stop=e),
        show_resistance=True,
        show_direction=False,
        hint=(
            "Curve port: a 1-D port on one mesh edge. The direction comes "
            "from the dominant Start/Stop delta; the resistance is its "
            "reference. Requires openEMS 0.37."
        ),
        direction_tip="Curve port: direction is derived from Start/Stop.",
    ),
    "waveguide": PortSpec(
        kind="waveguide",
        label="Waveguide (2-D mode solver)",
        method="AddWaveGuidePort",
        extended=True,
        reference="extracted",
        validate=_mode_port_error,
        show_resistance=False,
        direction_label="Propagation axis",
        show_mode_solver=True,
        hint=(
            "CST-style waveguide port: draw <b>Start/Stop</b> over the whole "
            "port face (it may be larger than the opening - metal in the face "
            "is excluded, its edge is a wall). A 2-D solver finds the TE/TM "
            "modes of the opening before the run and feeds the selected one; "
            "<b>sign(Stop - Start)</b> along the axis points into the "
            "structure. The guide must continue into the PML behind the port. "
            "Requires openEMS 0.37."
        ),
        direction_tip="Axis normal to the port face (the propagation axis).",
    ),
    "probe": PortSpec(
        kind="probe",
        label="Probe",
        method=None,
        reference="none",
        validate=_no_error,
        ui=False,
    ),
}

#: Order used by the Port dialog and the Meshing port menu.
UI_PORT_TYPES: tuple[str, ...] = tuple(
    kind for kind, spec in PORT_SPECS.items() if spec.ui
)
#: Every type the project file/AI may carry (including unsupported legacy).
ALL_PORT_TYPES: frozenset[str] = frozenset(PORT_SPECS)


def get_spec(kind: Any) -> PortSpec:
    key = str(kind or "").strip().lower()
    spec = PORT_SPECS.get(key)
    if spec is None:
        raise KeyError(f"unknown port type '{kind}'")
    return spec


def validate_port(
    port: Any, start: Any = None, stop: Any = None
) -> str | None:
    """Validate a port with its registered validator (or return an error)."""
    kind = str(getattr(port, "type", "") or "").strip().lower()
    spec = PORT_SPECS.get(kind)
    if spec is None:
        return f"port '{getattr(port, 'name', '?')}': unknown type '{kind}'"
    return spec.validate(port, start, stop)


def port_axes(port: Any, start: Any = None, stop: Any = None) -> tuple[str, ...]:
    """Registered multi-axis resolution (MSL/strip/CPW); raises ValueError."""
    spec = get_spec(getattr(port, "type", ""))
    if spec.axes is None:
        return ()
    return spec.axes(port, start, stop)


def reference_mode(kind: Any) -> str:
    spec = PORT_SPECS.get(str(kind or "").strip().lower())
    return spec.reference if spec is not None else "none"


def resolved_reference(port: Any) -> tuple[str, float]:
    """Return ``(mode, value)`` for a port's S-parameter reference.

    ``mode`` is ``"resistance"`` (value = R / Feed_R), ``"fixed"`` (value =
    ``sparam_ref_z0``), ``"extracted"`` (openEMS' own line/waveguide ``Z_ref``;
    value unused) or ``"none"``.  ``auto`` follows the port type's openEMS
    default; ``port`` only applies to types with a resistance field, and
    ``fixed`` renormalises to ``sparam_ref_z0``.
    """
    kind = str(getattr(port, "type", "") or "").strip().lower()
    spec = PORT_SPECS.get(kind)
    auto = spec.reference if spec is not None else "none"
    if auto == "none":
        return ("none", 0.0)
    choice = str(getattr(port, "sparam_ref_mode", "auto") or "auto").strip().lower()
    if choice == "fixed":
        try:
            z0 = float(getattr(port, "sparam_ref_z0", 50.0) or 50.0)
        except (TypeError, ValueError):
            z0 = 50.0
        if not math.isfinite(z0) or z0 <= 0.0:
            z0 = 50.0
        return ("fixed", z0)
    has_resistance = kind in ("lumped", "msl", "curve")
    if auto == "resistance" or (
        has_resistance and choice in ("port", "resistance")
    ):
        try:
            resistance = float(getattr(port, "resistance", 50.0) or 50.0)
        except (TypeError, ValueError):
            resistance = 50.0
        if not math.isfinite(resistance) or resistance <= 0.0:
            resistance = 50.0
        return ("resistance", resistance)
    return (auto, 0.0)


def is_extended(kind: Any) -> bool:
    spec = PORT_SPECS.get(str(kind or "").strip().lower())
    return bool(spec is not None and spec.extended)
