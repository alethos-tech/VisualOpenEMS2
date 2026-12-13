"""Pure tests for the S-parameter reference impedance (app.postproc.sparams).

Auto follows openEMS: the port resistance for lumped/curve ports, the extracted
line/waveguide impedance for MSL and the other transmission-line ports.  A
per-port override can force the resistance or a fixed value.
"""

from __future__ import annotations

import numpy as np

from app.postproc import sparams as sp


class _FakePort:
    def __init__(self, number: int, inc: np.ndarray, ref: np.ndarray) -> None:
        self.number = number
        self._inc = inc
        self._ref = ref
        self.calls: list = []

    def CalcPort(self, datadir, freqs, ref_impedance=None, **kw):  # noqa: N802
        self.calls.append(ref_impedance)
        self.uf_inc = self._inc
        self.uf_ref = self._ref


class _FakeDef:
    def __init__(
        self,
        name: str,
        excite: bool,
        *,
        type: str = "lumped",  # noqa: A002 - mirrors PortDef.type
        resistance: float = 50.0,
        sparam_ref_mode: str = "auto",
        sparam_ref_z0: float = 50.0,
    ) -> None:
        self.name = name
        self.excite_port = excite
        self.type = type
        self.resistance = resistance
        self.sparam_ref_mode = sparam_ref_mode
        self.sparam_ref_z0 = sparam_ref_z0


def _table():
    freqs = np.linspace(1.0e9, 2.0e9, 3)
    inc = np.ones(3, dtype=complex)
    ref = np.full(3, 0.25 + 0.1j, dtype=complex)
    port = _FakePort(1, inc, ref)
    return freqs, port, inc, ref


def test_lumped_auto_uses_its_resistance(tmp_path):
    freqs, port, inc, ref = _table()
    table = sp.compute_sparams_from_ports(
        tmp_path, [(_FakeDef("p1", True, resistance=73.0), port)], freqs
    )
    assert port.calls == [73.0]
    np.testing.assert_allclose(table["S11"], ref / inc)


def test_extracted_auto_calls_calcport_without_reference(tmp_path):
    freqs, port, inc, ref = _table()
    sp.compute_sparams_from_ports(
        tmp_path,
        [(_FakeDef("m1", True, type="msl", resistance=73.0), port)],
        freqs,
    )
    # no ref_impedance: openEMS uses its extracted line impedance
    assert port.calls == [None]


def test_explicit_reference_is_forwarded(tmp_path):
    freqs, port, inc, ref = _table()
    sp.compute_sparams_from_ports(
        tmp_path, [(_FakeDef("p1", True), port)], freqs, ref_impedance=60.0
    )
    assert port.calls == [60.0]


def test_msl_port_resistance_override(tmp_path):
    freqs, port, inc, ref = _table()
    sp.compute_sparams_from_ports(
        tmp_path,
        [
            (
                _FakeDef(
                    "m1",
                    True,
                    type="msl",
                    resistance=73.0,
                    sparam_ref_mode="port",
                ),
                port,
            )
        ],
        freqs,
    )
    assert port.calls == [73.0]


def test_fixed_reference_override(tmp_path):
    freqs, port, inc, ref = _table()
    sp.compute_sparams_from_ports(
        tmp_path,
        [
            (
                _FakeDef(
                    "m1",
                    True,
                    type="msl",
                    resistance=73.0,
                    sparam_ref_mode="fixed",
                    sparam_ref_z0=50.0,
                ),
                port,
            )
        ],
        freqs,
    )
    assert port.calls == [50.0]


def test_port_reference_impedance_reads_extracted_zref():
    class _Extracted:
        Z_ref = np.array([49.0, 50.0, 51.0])

    msl = _FakeDef("m1", True, type="msl", resistance=73.0)
    assert sp.port_reference_impedance(msl, _Extracted()) == 50.0
    assert sp.port_reference_impedance(
        _FakeDef("l1", True, resistance=73.0), _Extracted()
    ) == 73.0


def test_z0_helpers_use_the_resolved_reference(tmp_path):
    from app.mcp.exports import z0_from_project, z0_from_sparams_file

    class _Project:
        ports = [
            _FakeDef(
                "m",
                True,
                type="msl",
                resistance=73.0,
                sparam_ref_mode="fixed",
                sparam_ref_z0=50.0,
            )
        ]

    assert z0_from_project(_Project()) == 50.0
    path = tmp_path / "sparams.json"
    path.write_text('{"freq": [], "z0": 73.0}', encoding="utf-8")
    assert z0_from_sparams_file(path) == 73.0
    assert z0_from_sparams_file(tmp_path / "missing.json") is None


def test_export_sparams_accepts_reference_z0(tmp_path):
    freqs, port, inc, ref = _table()
    table = sp.compute_sparams_from_ports(
        tmp_path, [(_FakeDef("p1", True), port)], freqs
    )
    written = sp.export_sparams(table, tmp_path / "sparams", basename="sparams", z0=73.0)
    assert "json" in written and written["json"].exists()
