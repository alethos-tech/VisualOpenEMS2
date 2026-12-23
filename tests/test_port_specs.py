"""The single port registry: metadata, validation, axes and references."""

from __future__ import annotations

import pytest

from app.models.port_specs import (
    ALL_PORT_TYPES,
    PORT_SPECS,
    UI_PORT_TYPES,
    get_spec,
    is_extended,
    port_axes,
    reference_mode,
    resolved_reference,
    validate_port,
)
from app.models.project import PortDef
from app.simulation.capabilities import PORT_METHODS


def test_registry_covers_all_types_and_ui_order() -> None:
    assert set(PORT_SPECS) == set(ALL_PORT_TYPES)
    assert UI_PORT_TYPES == (
        "lumped",
        "msl",
        "rect_waveguide",
        "circ_waveguide",
        "coaxial",
        "stripline",
        "cpw",
        "curve",
        "waveguide",
    )
    assert "probe" not in UI_PORT_TYPES
    assert get_spec("lumped").method == "AddLumpedPort"
    with pytest.raises(KeyError):
        get_spec("wormhole")


def test_capability_methods_are_derived_from_the_registry() -> None:
    for kind, spec in PORT_SPECS.items():
        if spec.method:
            assert PORT_METHODS[kind] == spec.method
        else:
            assert kind not in PORT_METHODS


def test_extended_flags_match_openems_037() -> None:
    for kind in ("coaxial", "stripline", "cpw", "curve"):
        assert is_extended(kind) is True
    for kind in ("lumped", "msl", "rect_waveguide", "circ_waveguide"):
        assert is_extended(kind) is False


def test_reference_modes() -> None:
    for kind in ("lumped", "curve"):
        assert reference_mode(kind) == "resistance"
    for kind in (
        "msl",
        "rect_waveguide",
        "circ_waveguide",
        "coaxial",
        "stripline",
        "cpw",
        "waveguide",
    ):
        assert reference_mode(kind) == "extracted"
    assert reference_mode("probe") == "none"


def test_resolved_reference_honours_per_port_choice() -> None:
    lumped = PortDef(name="l", type="lumped", resistance=73.0)
    assert resolved_reference(lumped) == ("resistance", 73.0)

    msl = PortDef(name="m", type="msl", resistance=73.0)
    # MSL' Auto default is openEMS' extracted line impedance.
    assert resolved_reference(msl) == ("extracted", 0.0)
    msl.sparam_ref_mode = "port"
    assert resolved_reference(msl) == ("resistance", 73.0)
    msl.sparam_ref_mode = "fixed"
    msl.sparam_ref_z0 = 50.0
    assert resolved_reference(msl) == ("fixed", 50.0)

    wg = PortDef(name="w", type="rect_waveguide")
    wg.sparam_ref_mode = "port"  # no resistance field -> Auto
    assert resolved_reference(wg) == ("extracted", 0.0)

    probe = PortDef(name="p", type="probe")
    probe.sparam_ref_mode = "fixed"
    assert resolved_reference(probe) == ("none", 0.0)


def test_port_sparam_reference_survives_project_roundtrip(tmp_path) -> None:
    from app.models.project import Project

    proj = Project.new_default("ref")
    proj.ports = [
        PortDef(
            name="m",
            type="msl",
            start=[0, 0, 0],
            stop=[10, 0, 1],
            resistance=73.0,
            sparam_ref_mode="fixed",
            sparam_ref_z0=50.0,
        )
    ]
    path = proj.save(tmp_path / "ref.fcsim.json")
    port = Project.load(path).ports[0]
    assert port.sparam_ref_mode == "fixed"
    assert port.sparam_ref_z0 == 50.0
    assert port.resistance == 73.0


def test_axes_resolution_for_msl_stripline_and_cpw() -> None:
    msl = PortDef(
        name="m",
        type="msl",
        start=[0, 0, 0],
        stop=[10, 0, 1],
    )
    assert port_axes(msl) == ("x", "z")

    strip = PortDef(
        name="s",
        type="stripline",
        start=[0, 0, 0],
        stop=[10, 2, 0],
    )
    assert port_axes(strip, strip.start, strip.stop) == ("x", "z")

    cpw = PortDef(
        name="c",
        type="cpw",
        start=[0, 0, 0],
        stop=[10, 2, 0],
    )
    assert port_axes(cpw, cpw.start, cpw.stop) == ("x", "y")
    assert port_axes(PortDef(name="l", type="lumped")) == ()


def test_validation_is_shared() -> None:
    bad_lumped = PortDef(
        name="l", type="lumped", start=[0, 0, 1], stop=[1, 0, 1], direction="z"
    )
    assert "excitation direction Z" in (validate_port(bad_lumped) or "")

    bad_coax = PortDef(
        name="c",
        type="coaxial",
        start=[0, 0, 0],
        stop=[0, 0, 1],
        direction="z",
        coax_r_i=2.0,
        coax_r_o=1.0,
        coax_r_os=1.5,
    )
    assert "r_o" in (validate_port(bad_coax) or "")

    bad_strip = PortDef(
        name="s",
        type="stripline",
        start=[0, 0, 0],
        stop=[10, 2, 1],
        strip_height=0.5,
    )
    assert "height axis" in (validate_port(bad_strip) or "")

    bad_cpw = PortDef(
        name="c",
        type="cpw",
        start=[0, 0, 0],
        stop=[10, 2, 0],
        cpw_gap=0.0,
    )
    assert "gap width" in (validate_port(bad_cpw) or "")

    bad_curve = PortDef(
        name="q",
        type="curve",
        start=[0, 0, 0],
        stop=[0, 0, 0],
        resistance=50.0,
    )
    assert "identical" in (validate_port(bad_curve) or "")

    good = PortDef(
        name="c",
        type="coaxial",
        start=[0, 0, 0],
        stop=[0, 0, 1],
        direction="z",
        coax_r_i=0.5,
        coax_r_o=1.5,
        coax_r_os=1.8,
    )
    assert validate_port(good) is None


def test_options_bag_survives_roundtrip(tmp_path) -> None:
    from app.models.project import Project

    proj = Project.new_default("options")
    proj.ports = [
        PortDef(
            name="future",
            type="lumped",
            start=[0, 0, 0],
            stop=[1, 0, 0],
            options={"future_field": 3.5},
        )
    ]
    path = proj.save(tmp_path / "p.fcsim.json")
    assert Project.load(path).ports[0].options == {"future_field": 3.5}


def test_every_ui_port_is_emitted_and_the_script_compiles(tmp_path) -> None:
    from app.models.project import Project
    from app.simulation.script_gen import generate_run_script

    proj = Project.new_default("all_ports")
    proj.ports = [
        PortDef(name="lumped", type="lumped", start=[0, 0, 0], stop=[0, 0, 1], direction="z"),
        PortDef(name="msl", type="msl", start=[0, 0, 0], stop=[10, 0, 1]),
        PortDef(
            name="rect",
            type="rect_waveguide",
            start=[0, 0, 0],
            stop=[0, 0, 1],
            direction="z",
            wg_a=10.0,
            wg_b=5.0,
        ),
        PortDef(
            name="circ",
            type="circ_waveguide",
            start=[0, 0, 0],
            stop=[0, 0, 1],
            direction="z",
            wg_radius=5.0,
            wg_mode="TE11",
        ),
        PortDef(
            name="coax",
            type="coaxial",
            start=[0, 0, 0],
            stop=[0, 0, 1],
            direction="z",
            coax_r_i=0.5,
            coax_r_o=1.5,
            coax_r_os=1.8,
        ),
        PortDef(
            name="strip",
            type="stripline",
            start=[0, 0, 0],
            stop=[10, 2, 0],
            strip_height=0.5,
        ),
        PortDef(
            name="cpw",
            type="cpw",
            start=[0, 0, 0],
            stop=[10, 2, 0],
            cpw_gap=0.2,
        ),
        PortDef(
            name="curve",
            type="curve",
            start=[0, 0, 0],
            stop=[0, 0, 1],
            resistance=50.0,
        ),
    ]
    script = generate_run_script(
        proj, tmp_path / "ports.fcsim.json", tmp_path, primitives=[]
    )
    text = script.read_text(encoding="utf-8")
    for spec in PORT_SPECS.values():
        if spec.method:
            assert spec.method in text, spec.kind
    compile(text, str(script), "exec")
