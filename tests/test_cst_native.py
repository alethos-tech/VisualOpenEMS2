"""Native .cst import (Variant B): container, history and package hand-off.

The fixture builds a CST-style container by hand (``DE`` signatures, the extra
time-stamp bytes CST writes) holding a brick, a port picked on it and a
parameter-driven translation, so no CST installation and no FreeCAD are needed.
"""

from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

import pytest

from app.freecad_io.cst_import import import_cst_package, inspect_cst_package
from app.freecad_io.cst_native import CstNativeError, evaluate, unpack_cst

HISTORY = {
    "general": {"version": "2025.5", "length": "mm",
                "frequency": {"unit": "GHz", "minimum": "76", "maximum": "81"}},
    "history": [
        {"caption": "use template: Some_Template.cfg", "type": "vba", "code": [
            "With Units", '    .SetUnit "Length", "mm"', '    .SetUnit "Frequency", "GHz"', "End With",
            'Solver.FrequencyRange "76", "81"  \' band of interest',
            "With Boundary", '     .Xmin "expanded open"', '     .Xmax "expanded open"',
            '     .Ymin "electric"', '     .Ymax "expanded open"', '     .Zmin "expanded open"',
            '     .Zmax "expanded open"', '     .Xsymmetry "none"', "End With",
            'Mesh.MinimumStepNumber "5"',
            "With MeshSettings", '     .SetMeshType "Hex"', '     .Set "RatioLimitGeometry", "20"', "End With",
            'ChangeSolverType("HF Time Domain")',
        ]},
        {"caption": "define brick: component1:block", "type": "vba", "code": [
            "With Brick", '     .Reset', '     .Name "block"', '     .Component "component1"',
            '     .Material "PEC"', '     .Xrange "-2", "2"', '     .Yrange "-1", "1"',
            '     .Zrange "0", "4"', "     .Create", "End With",
        ]},
        {"caption": "pick face", "type": "vba", "code": ['Pick.PickFaceFromId "component1:block", "1"']},
        {"caption": "define port: 1", "type": "vba", "code": [
            "With Port ", '     .PortNumber "1" ', '     .NumberOfModes "1"', '     .Coordinates "Picks"',
            '     .Xrange "-1.5", "1.5"', '     .Yrange "-0.75", "0.75"', '     .Zrange "4", "4"',
            "     .Create ", "End With",
        ]},
        {"caption": "transform: translate selected", "type": "vba", "code": [
            "With Transform ", '     .Name "port$port1" ', '     .AddName "solid$component1:block" ',
            '     .Vector "Dx", "0", "2*h" ', '     .Transform "Mixed", "Translate" ', "End With",
        ]},
        {"caption": "an operation this reader does not know", "type": "vba",
         "code": ['Wire.Create "w1"']},
    ],
}
PARAMETERS = {"parameters": [{"name": "Dx", "expr": "1", "value": "1"},
                             {"name": "h", "expr": "0.5", "value": "0.5"}]}


def _cst_container(members: dict[str, bytes]) -> bytes:
    """Write members the way CST does: 34-byte local and 50-byte central headers."""
    body, central = b"", b""
    for name, data in members.items():
        comp = zlib.compressobj(9, zlib.DEFLATED, -15)
        packed = comp.compress(data) + comp.flush()
        crc = zlib.crc32(data) & 0xFFFFFFFF
        raw = name.encode()
        offset = len(body)
        body += (b"DE\x03\x04" + struct.pack("<HHH8sIIIHH", 20, 6, 8, b"\0" * 8, crc,
                                            len(packed), len(data), len(raw), 0) + raw + packed)
        central += (b"DE\x01\x02" + struct.pack("<HHHH8sIIIHHHHHII", 46, 20, 6, 8, b"\0" * 8, crc,
                                               len(packed), len(data), len(raw), 0, 0, 0, 0, 0,
                                               offset) + raw)
    eocd = struct.pack("<4sHHHHIIH", b"PK\x05\x06", 0, 0, len(members), len(members),
                       len(central), len(body), 0)
    return body + central + eocd


@pytest.fixture
def cst_file(tmp_path: Path) -> Path:
    path = tmp_path / "Launcher.cst"
    path.write_bytes(_cst_container({
        "Model/3D/ModelHistory.json": json.dumps(HISTORY).encode(),
        "Model/Parameters.json": json.dumps(PARAMETERS).encode(),
        "../evil.txt": b"must not escape the target folder",
    }))
    return path


def test_native_cst_is_read_and_imported_with_its_provenance(cst_file: Path, tmp_path: Path) -> None:
    ins = inspect_cst_package(cst_file, work_dir=tmp_path / "work", freecad_cmd=None)
    assert ins.ok and ins.is_native
    assert not (tmp_path / "work" / "evil.txt").exists()

    # Geometry: the brick, moved by (Dx, 0, 2*h) = (1, 0, 1) mm.
    (block,) = ins.objects
    assert block.name == "component1:block" and block.material == "PEC"
    assert block.bounds_min == pytest.approx([-1, -1, 1]) and block.bounds_max == pytest.approx([3, 1, 5])

    # Port: moved with the brick, given a length into the brick (-z), mode-solver type, excited.
    (port,) = ins.ports
    assert port.type == "waveguide" and port.direction == "z" and port.excite_port
    assert port.start == pytest.approx([-0.5, -0.75, 5.0])
    assert port.stop[2] < port.start[2]

    assert ins.frequency is not None
    assert (ins.frequency.start_hz, ins.frequency.stop_hz) == pytest.approx((76e9, 81e9))
    assert ins.boundaries["ymin"] == "PEC" and ins.boundaries["xmin"] == "PML"
    assert ins.pml_size == 8

    status = {(f.group, f.item): f.status for f in ins.native_facts}
    assert status[("Units", "Length")] == "read"
    assert status[("Boundaries", "Xmin")] == "assumed"  # 'expanded open' -> PML
    assert status[("Ports", "Port 1 length/direction")] == "assumed"
    assert status[("Mesh (CST)", "MeshSettings[Hex].RatioLimitGeometry")] == "ignored"
    assert status[("Mesh (CST)", "Cells per wavelength")] == "missing"
    assert status[("History", "an operation this reader does not know")] == "ignored"
    assert ("Project", "Template") in status

    result = import_cst_package(ins, out_dir=tmp_path / "meshes")
    assert result.ok and len(result.primitives) == 1
    assert [(p.name, p.type) for p in result.ports] == [("1", "waveguide")]


def test_old_ole_cst_and_foreign_files_are_refused_clearly(tmp_path: Path) -> None:
    ole = tmp_path / "old.cst"
    ole.write_bytes(bytes.fromhex("d0cf11e0a1b11ae1") + b"\0" * 64)
    with pytest.raises(CstNativeError, match="pre-2020"):
        unpack_cst(ole, tmp_path / "x")
    ins = inspect_cst_package(ole, work_dir=tmp_path / "work")
    assert not ins.ok and any("pre-2020" in w for w in ins.warnings)


def test_parameter_expressions() -> None:
    assert evaluate("2*h + Dx^2", {"h": 0.5, "Dx": 3}) == pytest.approx(10.0)
    assert evaluate("sqr(16) - pi", {}) == pytest.approx(4 - 3.141592653589793)
    with pytest.raises(ValueError):
        evaluate("__import__('os')", {})
