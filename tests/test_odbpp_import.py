"""Tests for the optional ODB++ add-on (native product-model import)."""

from __future__ import annotations

import gzip
import sys
import zipfile
from pathlib import Path

import pytest

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from app.addons import (  # noqa: E402
    activate_odbpp_addon,
    find_odbpp_addon,
    install_odbpp_addon_zip,
)


def _ensure_addon():
    status = find_odbpp_addon()
    assert status.info is not None, status.error
    ok, error = activate_odbpp_addon(status.info)
    assert ok, error
    return status


_ensure_addon()


# --------------------------------------------------------------------------- #
# Synthetic ODB++ product models
# --------------------------------------------------------------------------- #
def _fixture_files(*, negative_plane: bool = False) -> dict[str, str]:
    if negative_plane:
        copper = [
            ("top", "SIGNAL", "POSITIVE"),
            ("gnd", "POWER_GROUND", "NEGATIVE"),
            ("bottom", "SIGNAL", "POSITIVE"),
        ]
    else:
        copper = [
            ("top", "SIGNAL", "POSITIVE"),
            ("bottom", "SIGNAL", "POSITIVE"),
        ]

    matrix_lines = ["STEP {\nCOL=1\nID=1\nNAME=PCB\n}\n"]
    row = 1
    for index, (name, ltype, polarity) in enumerate(copper):
        uid = 100 + index
        matrix_lines.append(
            f"LAYER {{\nROW={row}\nCONTEXT=BOARD\nTYPE={ltype}\nID={uid}\n"
            f"NAME={name}\nPOLARITY={polarity}\n}}\n"
        )
        row += 1
        if index < len(copper) - 1:
            next_uid = 100 + index + 1
            matrix_lines.append(
                f"LAYER {{\nROW={row}\nCONTEXT=BOARD\nTYPE=DIELECTRIC\n"
                f"ID={200 + index}\nNAME=dielectric_{index + 1}\n"
                f"POLARITY=POSITIVE\nDIELECTRIC_TYPE=CORE\n"
                f"DIELECTRIC_NAME=FR4\nCU_TOP={uid}\nCU_BOTTOM={next_uid}\n}}\n"
            )
            row += 1
    matrix_lines.append(
        f"LAYER {{\nROW={row}\nCONTEXT=BOARD\nTYPE=SOLDER_MASK\nID=400\n"
        f"NAME=solder_mask_top\nPOLARITY=POSITIVE\nREF=100\n}}\n"
    )
    row += 1
    matrix_lines.append(
        f"LAYER {{\nROW={row}\nCONTEXT=BOARD\nTYPE=DRILL\nID=300\n"
        f"NAME=drill\nPOLARITY=POSITIVE\nSTART_NAME=top\n"
        f"END_NAME=bottom\n}}\n"
    )

    files: dict[str, str] = {
        "misc/info": (
            "UNITS=MM\nPRODUCT_MODEL_NAME=demo_odbpp\n"
            "ODB_VERSION_MAJOR=8\nODB_VERSION_MINOR=0\n"
        ),
        "matrix/matrix": "".join(matrix_lines),
        "steps/PCB/stephdr": (
            "UNITS=MM\nX_DATUM=0\nY_DATUM=0\nX_ORIGIN=0\nY_ORIGIN=0\n"
        ),
        "steps/PCB/attrlist": "UNITS=MM\n.board_thickness=1600\n",
        "steps/PCB/profile": (
            "UNITS=MM\nF 1\nS P 0\n"
            "OB 0 0 I\nOS 0 10\nOS 20 10\nOS 20 0\nOS 0 0\nOE\nSE\n"
        ),
        "symbols/my_pad/features": (
            "UNITS=MM\nF 1\n$0 r500\nP 0 0 0 P 0 0\n"
        ),
        "steps/PCB/layers/top/features": (
            "UNITS=MM\nF 14\n"
            "$0 r1000\n$1 rect600x400\n$2 r200\n$3 my_pad\n$4 r300\n"
            "@0 .net_name\n@1 .comp_name\n@2 .pin_name\n"
            "&0 RF_IN\n&1 J1\n&2 1\n"
            "P 2 5 0 P 0 0;0=0,1=1,2=2\n"
            "L 2 5 8 5 2 P 0\n"
            "P 8 5 1 P 0 8 0;0=0\n"
            "P 12 5 1 P 0 8 90\n"
            "P 5 8 3 P 0 0;0=0\n"
            "A 8 2 8 4 8 3 2 P 0 N\n"
            "P 16 5 1 P 0 8 45\n"
            "S P 0\n"
            "OB 1 1 I\nOS 1 4\nOS 5 4\nOS 5 1\nOS 1 1\nOE\n"
            "OB 2 2 H\nOS 4 2\nOS 4 3\nOS 2 3\nOS 2 2\nOE\nSE\n"
            "S N 0\n"
            "OB 1.2 1.2 I\nOS 1.2 1.8\nOS 1.8 1.8\nOS 1.8 1.2\n"
            "OS 1.2 1.2\nOE\nSE\n"
        ),
        "steps/PCB/layers/bottom/features": (
            "UNITS=MM\nF 4\n$0 r1000\n$1 r200\n"
            "P 5 5 0 P 0 0\n"
            "L 5 5 15 5 1 P 0\n"
            "P 15 5 0 P 0 0\n"
            "S P 0\n"
            "OB 10 1 I\nOS 10 4\nOS 18 4\nOS 18 1\nOS 10 1\nOE\nSE\n"
        ),
        "steps/PCB/layers/solder_mask_top/features": (
            "UNITS=MM\n$0 r800\nP 2 5 0 P 0 0\n"
        ),
        "steps/PCB/layers/drill/tools": (
            "UNITS=MM\nTOOLS {\nNUM=1\nTYPE=VIA\nTYPE2=STANDARD\n"
            "FINISH_SIZE=300\nDRILL_SIZE=400\n}\n"
            "TOOLS {\nNUM=2\nTYPE=NON_PLATED\nTYPE2=STANDARD\n"
            "FINISH_SIZE=1000\nDRILL_SIZE=1000\n}\n"
            "TOOLS {\nNUM=3\nTYPE=PLATED\nTYPE2=STANDARD\n"
            "FINISH_SIZE=500\nDRILL_SIZE=600\n}\n"
        ),
        "steps/PCB/layers/drill/features": (
            "UNITS=MM\nF 4\n$0 r300\n$1 r1000\n$2 r500\n"
            "P 5 5 0 P 1 0\n"
            "P 15 2 1 P 2 0\n"
            "P 10 5 2 P 3 0\n"
            "L 6 7 8 7 0 P 3\n"
        ),
    }
    if negative_plane:
        files["steps/PCB/layers/gnd/features"] = (
            "UNITS=MM\nF 1\n$0 r1000\nP 5 5 0 P 0 0\n"
        )
    else:
        files["steps/PCB/netlists/refnet/netlist"] = (
            "UNITS=MM\nH optimize n staggered n\n"
            "$0 RF_IN\n$1 GND\n$2 RF_OUT\n"
            "0 0.002 2 5 T 0.5 0.5 e e\n"
            "1 0.002 5 5 T 0.5 0.5 e e\n"
            "2 0.002 15 5 B 0.5 0.5 e e\n"
        )
    return files


def _write_odbpp(root: Path, **kwargs) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for relative, text in _fixture_files(**kwargs).items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _write_odbpp_zip(path: Path, *, gzip_features: bool = False) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for relative, text in _fixture_files().items():
            data = text.encode("utf-8")
            if gzip_features and relative.endswith("top/features"):
                data = gzip.compress(data)
            archive.writestr(f"demo_odbpp/{relative}", data)
    return path


def _write_odbpp_inch(root: Path) -> Path:
    files = {
        "misc/info": "UNITS=INCH\nPRODUCT_MODEL_NAME=inch_demo\n",
        "matrix/matrix": (
            "STEP {\nCOL=1\nNAME=PCB\n}\n"
            "LAYER {\nROW=1\nCONTEXT=BOARD\nTYPE=SIGNAL\nNAME=top\n"
            "POLARITY=POSITIVE\n}\n"
            "LAYER {\nROW=2\nCONTEXT=BOARD\nTYPE=DIELECTRIC\n"
            "NAME=dielectric_1\nPOLARITY=POSITIVE\nCU_TOP=top\nCU_BOTTOM=bot\n}\n"
            "LAYER {\nROW=3\nCONTEXT=BOARD\nTYPE=SIGNAL\nNAME=bot\n"
            "POLARITY=POSITIVE\n}\n"
        ),
        "steps/PCB/stephdr": "UNITS=INCH\nX_DATUM=0\nY_DATUM=0\n",
        "steps/PCB/attrlist": "UNITS=INCH\n.board_thickness=62\n",
        "steps/PCB/profile": (
            "UNITS=INCH\nS P 0\n"
            "OB 0 0 I\nOS 0 0.5\nOS 1 0.5\nOS 1 0\nOS 0 0\nOE\nSE\n"
        ),
        "steps/PCB/layers/top/features": (
            "UNITS=INCH\n$0 r40\nP 0.2 0.25 0 P 0 0\n"
        ),
        "steps/PCB/layers/bot/features": (
            "UNITS=INCH\n$0 r40\nP 0.8 0.25 0 P 0 0\n"
        ),
    }
    root.mkdir(parents=True, exist_ok=True)
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


# --------------------------------------------------------------------------- #
# Add-on mechanics
# --------------------------------------------------------------------------- #
def test_odbpp_addon_discovery_and_install_rejection(tmp_path):
    status = find_odbpp_addon()
    assert status.available
    assert status.info is not None
    assert status.info.path.name == "odbpp"
    assert status.info.path.parent.name in ("addons", "plugins")
    assert not status.info.source_tree or status.info.path.parent.name == "addons"
    assert (status.info.path / "addon.json").is_file()
    assert (status.info.path / "app" / "odbpp" / "importer.py").is_file()

    missing = find_odbpp_addon(tmp_path)
    assert not missing.available
    assert "not installed" in missing.error.lower()

    bad_zip = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad_zip, "w") as archive:
        archive.writestr("addon.json", '{"id": "other", "version": "1.0"}')
    ok, message = install_odbpp_addon_zip(bad_zip, tmp_path)
    assert not ok
    assert "id" in message.lower()


def test_standard_symbol_renderer_covers_spec_names():
    from app.odbpp.symbols import render_standard_symbol

    names = [
        "r1000", "s800", "rect600x400", "rect600x400xr100",
        "rect600x400xc100x14", "oval600x400", "di600x400",
        "oct600x400x100", "donut_r1000x500", "donut_s1000x500",
        "donut_sr1000x500", "donut_rc1000x600x100", "donut_o600x400x100",
        "hex_l1000x800x100", "hex_s800x1000x100", "bfr1000", "bfs1000",
        "tri1000x800", "oval_h600x400", "thr1000x500x45x4x100",
        "ths1000x500x45x4x100", "s_ths1000x500x0x4x100",
        "s_tho1000x500x0x4x100", "s_thr1000x500x45x4x100",
        "sr_ths1000x500x45x4x100", "rc_ths1000x600x45x4x100x50",
        "rc_tho1000x600x45x4x100x50", "o_ths1000x600x0x4x100x50",
        "oblong_ths1000x600x0x4x100x50xr", "hplate600x400x100",
        "rhplate600x400x100", "fhplate600x400x100x50",
        "radhplate600x400x100", "dshape600x400x100",
        "cross1000x1000x200x200x500x500xr",
        "dogbone1000x1000x200x200x500xr", "el600x400",
        "moire100x100x2x50x800x0", "hole300xpx0x0",
    ]
    for name in names:
        geom = render_standard_symbol(name, 0.001)
        assert not geom.is_empty, name
        assert geom.area > 0, name
        minx, miny, maxx, maxy = geom.bounds
        assert maxx - minx > 0 and maxy - miny > 0, name
    assert render_standard_symbol("ext1", 0.001).is_empty
    circle = render_standard_symbol("r1000", 0.001)
    assert abs(circle.area - 3.14159265 * 0.5 * 0.5) < 0.01
    rect = render_standard_symbol("rect600x400", 0.001)
    assert abs(rect.area - 0.24) < 1e-6
    rounded = render_standard_symbol("rect600x400xr100", 0.001)
    assert 0.20 < rounded.area < 0.24


# --------------------------------------------------------------------------- #
# Inspection / import
# --------------------------------------------------------------------------- #
def test_inspect_odbpp(tmp_path):
    from app.odbpp.importer import inspect_odbpp

    root = _write_odbpp(tmp_path / "demo_odbpp")
    inspection = inspect_odbpp(root)
    assert inspection.ok, inspection.warnings
    assert inspection.product_name == "demo_odbpp"
    assert inspection.step_name == "PCB"
    assert inspection.units == "MM"
    assert inspection.copper_layers == ["top", "bottom"]
    assert inspection.board_thickness_mm == pytest.approx(1.6)
    assert inspection.via_count == 2  # VIA + PLATED tools
    assert inspection.drill_count == 4  # 3 drill pads + 1 slot
    assert inspection.outline_bounds_mm == pytest.approx([0.0, 0.0, 20.0, 10.0])
    kinds = [layer.kind for layer in inspection.stackup]
    assert kinds.count("copper") == 2
    assert kinds.count("dielectric") == 1
    assert kinds.count("drill") == 1
    assert kinds.count("mask") == 1
    assert inspection.pad_count == 7
    assert inspection.surface_count == 3
    assert inspection.track_count >= 3


def test_import_odbpp_layers_vias_slots_and_substrate(tmp_path):
    from app.odbpp.importer import OdbppImportOptions, import_odbpp

    root = _write_odbpp(tmp_path / "demo_odbpp")
    opts = OdbppImportOptions(flip_y=False, include_npth=True)
    result = import_odbpp(root, opts)
    assert result.ok, result.warnings
    assert any(
        p.get("layer_name") == "top" and p.get("source_layer") == "cu_top"
        for p in result.primitives
    )
    assert any(
        p.get("layer_name") == "bottom" and p.get("source_layer") == "cu_bottom"
        for p in result.primitives
    )
    assert result.product_name == "demo_odbpp"
    assert result.step_name == "PCB"
    assert result.board_thickness_mm == pytest.approx(1.6)
    assert len(result.layers) == 2
    assert [l["name"] for l in result.layers] == ["top", "bottom"]
    assert result.layers[0]["z_mm"] == pytest.approx(0.8)
    assert result.layers[1]["z_mm"] == pytest.approx(-0.8)
    assert result.layers[0]["area_mm2"] > 0
    assert result.layers[1]["area_mm2"] > 0
    assert result.via_count == 1
    assert result.pad_barrel_count == 1
    assert result.npth_count == 1
    assert result.slot_count == 1
    assert result.pad_count == 7
    assert result.surface_count == 3

    materials = {m["name"]: m for m in result.materials}
    assert materials["copper"]["kind"] == "pec"
    assert materials["odbpp_substrate"]["kind"] == "dielectric"
    assert materials["odbpp_substrate"]["epsilon"] == pytest.approx(4.4)
    assert materials["vacuum"]["epsilon"] == pytest.approx(1.0)

    substrate = next(
        p for p in result.primitives if p.get("source_layer") == "odbpp_substrate"
    )
    assert substrate["kind"] == "polygon"
    assert substrate["coord"] == pytest.approx(-0.8)
    assert substrate["length"] == pytest.approx(1.6)
    assert substrate["start"][0] == pytest.approx(-10.0)
    assert substrate["start"][1] == pytest.approx(-5.0)

    vias = [p for p in result.primitives if p.get("source_layer") == "via"]
    assert len(vias) == 1
    via = vias[0]
    assert via["kind"] == "cylinder"
    assert via["drill_mm"] == pytest.approx(0.3)  # FINISH_SIZE=300 microns
    assert via["radius"] == pytest.approx(0.15 + 0.025)
    assert via["start"][2] == pytest.approx(-0.8)
    assert via["stop"][2] == pytest.approx(0.8)
    assert via["span"] == ["top", "bottom"]
    assert via["start"][0] == pytest.approx(-5.0)
    assert via["start"][1] == pytest.approx(0.0)

    barrels = [p for p in result.primitives if p.get("source_layer") == "pad_barrel"]
    assert len(barrels) == 1
    assert barrels[0]["drill_mm"] == pytest.approx(0.5)
    npth = [p for p in result.primitives if p.get("source_layer") == "npth"]
    assert len(npth) == 1
    assert npth[0]["material"] == "vacuum"
    assert npth[0]["radius"] == pytest.approx(0.5)
    # Dynamic layer data really came from the model.
    slot = next(p for p in result.primitives if p.get("source_layer") == "slot")
    assert slot["kind"] == "polygon"
    assert slot["span"] == ["top", "bottom"]
    assert slot["coord"] == pytest.approx(-0.8)
    assert slot["length"] == pytest.approx(1.6)


def test_import_negative_plane_layer(tmp_path):
    from app.odbpp.importer import OdbppImportOptions, import_odbpp

    root = _write_odbpp(tmp_path / "demo_odbpp", negative_plane=True)
    result = import_odbpp(root, OdbppImportOptions())
    assert result.ok, result.warnings
    assert [l["name"] for l in result.layers] == ["top", "gnd", "bottom"]
    gnd = next(l for l in result.layers if l["name"] == "gnd")
    assert gnd["polarity"] == "NEGATIVE"
    # Board is 20x10 mm (200 mm^2); gnd carries a 1 mm round clearance.
    expected = 200.0 - 3.14159265 * 0.25
    assert gnd["area_mm2"] == pytest.approx(expected, rel=0.01)
    assert gnd["z_mm"] == pytest.approx(0.0)
    assert next(l for l in result.layers if l["name"] == "top")["z_mm"] == pytest.approx(0.8)


def test_flip_y_mirrors_drill_coordinates(tmp_path):
    from app.odbpp.importer import OdbppImportOptions, import_odbpp

    root = _write_odbpp(tmp_path / "demo_odbpp")
    normal = import_odbpp(root, OdbppImportOptions(include_npth=True))
    flipped = import_odbpp(
        root, OdbppImportOptions(include_npth=True, flip_y=True)
    )
    n_npth = next(p for p in normal.primitives if p.get("source_layer") == "npth")
    f_npth = next(p for p in flipped.primitives if p.get("source_layer") == "npth")
    # NPTH at (15, 2), board centre (10, 5) -> y=-3 normal, +3 flipped.
    assert n_npth["start"][1] == pytest.approx(-3.0)
    assert f_npth["start"][1] == pytest.approx(3.0)
    assert n_npth["start"][0] == pytest.approx(f_npth["start"][0])


def test_import_copper_modes_prism_and_mesh(tmp_path):
    from app.odbpp.importer import OdbppImportOptions, import_odbpp

    root = _write_odbpp(tmp_path / "demo_odbpp")
    prism = import_odbpp(
        root,
        OdbppImportOptions(copper_mode="prism", copper_thickness_mm=0.035),
    )
    assert prism.ok, prism.warnings
    top = next(
        p for p in prism.primitives
        if p.get("source_layer", "").startswith("cu_")
        and p.get("priority") == 100
    )
    assert top["kind"] == "polygon"
    assert top["length"] == pytest.approx(0.035)
    assert top["coord"] == pytest.approx(0.8 - 0.035 / 2.0)
    via = next(p for p in prism.primitives if p.get("source_layer") == "via")
    assert via["start"][2] == pytest.approx(-0.8 - 0.035 / 2.0)
    assert via["stop"][2] == pytest.approx(0.8 + 0.035 / 2.0)

    mesh_dir = tmp_path / "mesh_out"
    mesh = import_odbpp(
        root, OdbppImportOptions(copper_mode="mesh"), mesh_dir=mesh_dir
    )
    assert mesh.ok, mesh.warnings
    stl_prims = [p for p in mesh.primitives if p.get("kind") == "stl"]
    assert len(stl_prims) == 2
    assert all(Path(p["path"]).is_file() for p in stl_prims)
    assert all(p["path"].endswith(".npy") for p in stl_prims)
    assert {p.get("layer_name") for p in stl_prims} == {"top", "bottom"}


def test_auto_mesh_fallback_and_progress(tmp_path):
    from app.odbpp.importer import OdbppImportOptions, import_odbpp

    root = _write_odbpp(tmp_path / "demo_odbpp")
    calls = []
    result = import_odbpp(
        root,
        OdbppImportOptions(auto_mesh_threshold=1, include_npth=True),
        progress=calls.append,
    )
    assert result.ok, result.warnings
    assert [layer["mode"] for layer in result.layers] == ["mesh", "mesh"]
    assert all(layer["primitive_count"] == 1 for layer in result.layers)
    assert len([p for p in result.primitives if p.get("kind") == "stl"]) == 2
    assert any("mesh primitive" in w for w in result.warnings)
    assert any("Kupferlage" in m for m in calls)
    assert any("abgeschlossen" in m for m in calls)

    # The primitive-count trigger works independently of the triangle trigger.
    parts = import_odbpp(
        root,
        OdbppImportOptions(
            auto_mesh_threshold=0, auto_mesh_max_primitives=1
        ),
    )
    assert parts.ok, parts.warnings
    assert [layer["mode"] for layer in parts.layers] == ["mesh", "mesh"]
    assert any("separate primitives" in w for w in parts.warnings)

    # Both thresholds 0 disable the automatic fallback again (sheet polygons).
    sheet = import_odbpp(
        root,
        OdbppImportOptions(
            auto_mesh_threshold=0, auto_mesh_max_primitives=0
        ),
    )
    assert sheet.ok, sheet.warnings
    assert [layer["mode"] for layer in sheet.layers] == ["sheet", "sheet"]
    assert all(layer["primitive_count"] > 1 for layer in sheet.layers)


def test_import_inch_units(tmp_path):
    from app.odbpp.importer import OdbppImportOptions, import_odbpp

    root = _write_odbpp_inch(tmp_path / "inch_demo")
    result = import_odbpp(root, OdbppImportOptions(flip_y=False))
    assert result.ok, result.warnings
    assert result.units == "INCH"
    assert result.board_thickness_mm == pytest.approx(62 * 0.0254)
    assert len(result.layers) == 2
    substrate = next(
        p for p in result.primitives if p.get("source_layer") == "odbpp_substrate"
    )
    assert substrate["stop"][0] - substrate["start"][0] == pytest.approx(25.4)
    assert substrate["stop"][1] - substrate["start"][1] == pytest.approx(12.7)
    # r40 = 40 mil round pad -> 1.016 mm diameter, area ~0.81 mm^2 per layer.
    assert result.layers[0]["area_mm2"] == pytest.approx(
        3.14159265 * (0.508 ** 2), rel=0.02
    )
    top = next(
        p for p in result.primitives
        if p.get("source_layer", "").startswith("cu_")
        and p.get("priority") == 100
    )
    xs = [pt[0] for pt in top["points"]]
    assert 0 < max(xs) - min(xs) < 1.2


def test_import_zip_with_gzip_features(tmp_path):
    from app.odbpp.importer import OdbppImportOptions, import_odbpp

    folder = _write_odbpp(tmp_path / "demo_odbpp")
    archive = _write_odbpp_zip(tmp_path / "demo.zip", gzip_features=True)
    from_dir = import_odbpp(folder, OdbppImportOptions(flip_y=False))
    from_zip = import_odbpp(archive, OdbppImportOptions(flip_y=False))
    assert from_dir.ok, from_dir.warnings
    assert from_zip.ok, from_zip.warnings
    assert len(from_zip.layers) == len(from_dir.layers) == 2
    assert from_zip.layers[0]["area_mm2"] == pytest.approx(
        from_dir.layers[0]["area_mm2"], rel=1e-6
    )
    assert from_zip.via_count == from_dir.via_count == 1


def test_drill_tool_matching_by_symbol_size_without_dcode(tmp_path):
    from app.odbpp.importer import OdbppImportOptions, import_odbpp

    root = _write_odbpp(tmp_path / "demo_odbpp")
    drill_features = root / "steps" / "PCB" / "layers" / "drill" / "features"
    drill_features.write_text(
        "UNITS=MM\nF 4\n$0 r300\n$1 r1000\n$2 r500\n"
        "P 5 5 0 P 0 0\nP 15 2 1 P 0 0\nP 10 5 2 P 0 0\n"
        "L 6 7 8 7 0 P 0\n",
        encoding="utf-8",
    )
    result = import_odbpp(root, OdbppImportOptions(include_npth=True))
    assert result.ok, result.warnings
    # dcode=0 on every feature -> tools found via symbol diameter.
    assert result.via_count == 1
    assert result.pad_barrel_count == 1
    assert result.npth_count == 1
    assert result.slot_count == 1


def test_board_thickness_fallbacks(tmp_path):
    from app.odbpp.importer import OdbppImportOptions, import_odbpp

    root = _write_odbpp(tmp_path / "demo_odbpp")
    # Without step .board_thickness: sum of dielectric .layer_dielectric
    # attributes (file units, mm here) wins over the option fallback.
    (root / "steps" / "PCB" / "attrlist").write_text(
        "UNITS=MM\n", encoding="utf-8"
    )
    diel_dir = root / "steps" / "PCB" / "layers" / "dielectric_1"
    diel_dir.mkdir(parents=True, exist_ok=True)
    (diel_dir / "attrlist").write_text(
        "UNITS=MM\n.layer_dielectric=1.25\n", encoding="utf-8"
    )
    claimed = import_odbpp(root, OdbppImportOptions(board_thickness_mm=2.0))
    assert claimed.ok, claimed.warnings
    assert claimed.board_thickness_mm == pytest.approx(1.25)
    # No dielectric attribute either -> option fallback.
    (diel_dir / "attrlist").unlink()
    fallback = import_odbpp(root, OdbppImportOptions(board_thickness_mm=2.0))
    assert fallback.ok, fallback.warnings
    assert fallback.board_thickness_mm == pytest.approx(2.0)


def test_cutout_region_import_and_ports(tmp_path):
    from app.odbpp.importer import OdbppImportOptions, import_odbpp
    from app.odbpp.ports import load_odbpp_board_model, suggest_odbpp_ports

    root = _write_odbpp(tmp_path / "demo_odbpp")
    opts = OdbppImportOptions(
        flip_y=False, include_npth=True, cutout_bounds_mm=[0, 0, 10, 10]
    )
    result = import_odbpp(root, opts)
    assert result.ok, result.warnings
    assert len(result.layers) == 2
    # Cutout 10 x 10 mm of the 20 x 10 board, centred at the origin.
    substrate = next(
        p for p in result.primitives if p.get("source_layer") == "odbpp_substrate"
    )
    assert substrate["start"][0] == pytest.approx(-5.0)
    assert substrate["stop"][0] == pytest.approx(5.0)
    assert substrate["start"][1] == pytest.approx(-5.0)
    assert substrate["stop"][1] == pytest.approx(5.0)
    # NPTH at raw (15, 2) is outside the cutout; VIA at raw (5, 5) is inside
    # and ends up at the cutout centre.
    assert result.npth_count == 0
    assert not any(p.get("source_layer") == "npth" for p in result.primitives)
    via = next(p for p in result.primitives if p.get("source_layer") == "via")
    assert via["start"][0] == pytest.approx(0.0)
    assert via["start"][1] == pytest.approx(0.0)
    # Bottom pad at raw x=15 is gone, so the clipped bottom area is smaller
    # than the clipped top/board area.
    assert result.layers[1]["area_mm2"] < result.layers[0]["area_mm2"] + 20.0

    model = load_odbpp_board_model(root, opts)
    assert model.outline_bounds is not None
    assert model.outline_bounds[0] == pytest.approx(-5.0)
    assert model.outline_bounds[2] == pytest.approx(5.0)
    assert all(-5.0 - 1e-6 <= p.x <= 5.0 + 1e-6 for p in model.pads)
    nets = {c.net for c in suggest_odbpp_ports(root, opts)}
    assert "RF_IN" in nets
    assert "RF_OUT" not in nets


def test_selected_copper_layers_keep_stackup_z(tmp_path):
    from app.odbpp.importer import OdbppImportOptions, import_odbpp

    root = _write_odbpp(tmp_path / "demo_odbpp", negative_plane=True)
    top_only = import_odbpp(
        root, OdbppImportOptions(selected_copper_layers=["top"])
    )
    assert top_only.ok, top_only.warnings
    assert [layer["name"] for layer in top_only.layers] == ["top"]
    assert top_only.layers[0]["z_mm"] == pytest.approx(0.8)
    assert not any(
        p.get("source_layer") == "cu_gnd" for p in top_only.primitives
    )

    top_gnd = import_odbpp(
        root, OdbppImportOptions(selected_copper_layers=["top", "gnd"])
    )
    assert top_gnd.ok, top_gnd.warnings
    assert [layer["name"] for layer in top_gnd.layers] == ["top", "gnd"]
    assert [layer["z_mm"] for layer in top_gnd.layers] == pytest.approx(
        [0.8, 0.0]
    )
    model_warn = import_odbpp(
        root, OdbppImportOptions(selected_copper_layers=["does_not_exist"])
    )
    assert not model_warn.ok
    assert any("not found" in w.lower() for w in model_warn.warnings)


def test_cutout_validation_and_miss(tmp_path):
    from app.odbpp.importer import OdbppImportOptions, import_odbpp

    root = _write_odbpp(tmp_path / "demo_odbpp")
    bad = import_odbpp(root, OdbppImportOptions(cutout_bounds_mm=[5, 5, 1, 1]))
    assert not bad.ok
    assert any("x_min < x_max" in w for w in bad.warnings)
    miss = import_odbpp(
        root, OdbppImportOptions(cutout_bounds_mm=[100, 100, 110, 110])
    )
    assert not miss.ok
    assert any("does not intersect" in w.lower() for w in miss.warnings)


def test_spec_cutout_and_layers_roundtrip(tmp_path):
    from app.models.project import OdbppSpec, Project

    project = Project.new_default("cutout_spec")
    spec = OdbppSpec(
        cutout_bounds_mm=[1.0, 2.0, 11.0, 8.0],
        selected_copper_layers=["top", "gnd"],
    )
    project.odbpp = spec
    loaded = Project.load(project.save(tmp_path / "cutout.json"))
    assert loaded.odbpp.cutout_bounds_mm == pytest.approx([1.0, 2.0, 11.0, 8.0])
    assert loaded.odbpp.selected_copper_layers == ["top", "gnd"]
    opts = loaded.odbpp.import_options()
    assert opts.cutout_bounds_mm == pytest.approx([1.0, 2.0, 11.0, 8.0])
    assert opts.selected_copper_layers == ["top", "gnd"]


def test_missing_matrix_and_bad_source_report_errors(tmp_path):
    from app.odbpp.importer import import_odbpp, inspect_odbpp

    empty = tmp_path / "empty"
    empty.mkdir()
    inspection = inspect_odbpp(empty)
    assert not inspection.ok
    assert any("matrix/matrix" in w for w in inspection.warnings)
    result = import_odbpp(empty)
    assert not result.ok
    assert any("matrix/matrix" in w for w in result.warnings)
    missing = import_odbpp(tmp_path / "does_not_exist")
    assert not missing.ok
    assert any("not found" in w.lower() for w in missing.warnings)


# --------------------------------------------------------------------------- #
# Project / MCP / ports
# --------------------------------------------------------------------------- #
def test_apply_reimport_overrides_and_spec_roundtrip(tmp_path):
    from app.models.project import OdbppSpec, Project
    from app.odbpp.importer import apply_odbpp_to_project, import_odbpp

    root = _write_odbpp(tmp_path / "demo_odbpp")
    spec = OdbppSpec(
        include_npth=True,
        substrate_epsilon=4.1,
        auto_mesh_threshold=2500,
        auto_mesh_max_primitives=77,
    )
    result = import_odbpp(root, spec.import_options())
    assert result.ok, result.warnings

    project = Project.new_default("demo")
    project.primitives = []
    summary = apply_odbpp_to_project(project, result, root, spec)
    assert summary["added"] == len(result.primitives)
    assert summary["replaced"] == 0
    assert project.odbpp is spec
    assert spec.source == str(root)
    assert any(
        gf.format == "odbpp" and Path(gf.path) == root
        for gf in project.geometry_files
    )
    mats = {m.name: m for m in project.materials}
    assert "odbpp_substrate" in mats
    assert mats["odbpp_substrate"].epsilon == pytest.approx(4.1)
    assert all(
        p.get("source_format") == "odbpp"
        and p.get("source_file") == str(root)
        for p in project.primitives
    )

    target_name = project.primitives[0]["name"]
    project.primitives[0]["material"] = "conducting_sheet"
    project.primitives[0]["priority"] = 777
    result2 = import_odbpp(root, spec.import_options())
    summary2 = apply_odbpp_to_project(project, result2, root, spec)
    assert summary2["added"] == len(result2.primitives)
    assert summary2["replaced"] == len(result.primitives)
    assert summary2["kept"] == 0
    preserved = next(p for p in project.primitives if p["name"] == target_name)
    assert preserved["material"] == "conducting_sheet"
    assert preserved["priority"] == 777

    path = project.save(tmp_path / "demo.json")
    loaded = Project.load(path)
    assert isinstance(loaded.odbpp, OdbppSpec)
    assert Path(loaded.odbpp.source) == root
    assert loaded.odbpp.include_npth is True
    assert loaded.odbpp.substrate_epsilon == pytest.approx(4.1)
    assert loaded.odbpp.auto_mesh_threshold == 2500
    assert loaded.odbpp.auto_mesh_max_primitives == 77
    # Legacy project JSON without odbpp section gets defaults.
    legacy = Project.from_dict({"name": "old"})
    assert isinstance(legacy.odbpp, OdbppSpec)
    assert legacy.odbpp.source == ""


def test_mcp_format_detection_and_import(tmp_path):
    from app.mcp.imports import _normalize_format, import_geometry
    from app.models.project import Project

    root = _write_odbpp(tmp_path / "demo_odbpp")
    archive = _write_odbpp_zip(tmp_path / "demo.zip")
    assert _normalize_format(root, "auto") == "odbpp"
    assert _normalize_format(root, "odb++") == "odbpp"
    assert _normalize_format(root, "odb") == "odbpp"
    assert _normalize_format(archive, "auto") == "odbpp"

    project = Project.new_default("mcp_demo")
    project.primitives = []
    result = import_geometry(
        project,
        root,
        requested_format="auto",
        material="copper",
        priority=20,
        replace=False,
        copy_into_project=False,
        geometry_root=tmp_path / "geometry",
        mesh_dir=tmp_path / "mesh",
        freecad_cmd="",
    )
    assert result.geometry_file.format == "odbpp"
    assert result.geometry_file.path == str(root)
    assert result.imported_objects
    assert result.project.odbpp.source == str(root)
    assert any(
        p.get("source_format") == "odbpp" for p in result.primitives
    )
    assert any("ignored" in w.lower() for w in result.warnings)


def test_suggest_odbpp_ports_and_apply(tmp_path):
    from app.models.project import Project
    from app.odbpp.ports import (
        apply_port_candidates,
        load_odbpp_board_model,
        suggest_odbpp_ports,
    )

    root = _write_odbpp(tmp_path / "demo_odbpp")
    model = load_odbpp_board_model(root)
    assert not model.warnings or model.pads
    assert model.copper_layers == ["top", "bottom"]
    assert model.pads
    assert model.tracks
    assert model.vias
    assert model.z_by_layer["top"] == pytest.approx(0.8)
    assert model.z_by_layer["bottom"] == pytest.approx(-0.8)

    candidates = suggest_odbpp_ports(root)
    assert candidates
    nets = {c.net for c in candidates}
    assert "RF_IN" in nets
    assert "RF_OUT" in nets
    assert sum(1 for c in candidates if c.excite) == 1
    rf_in = next(c for c in candidates if c.net == "RF_IN")
    assert rf_in.name == "in1"
    assert len(rf_in.start) == 3 and len(rf_in.stop) == 3
    assert abs(rf_in.stop[2] - rf_in.start[2]) > 0.1
    assert rf_in.excite is True
    rf_out = next(c for c in candidates if c.net == "RF_OUT")
    assert rf_out.name == "out1"

    project = Project.new_default("ports_demo")
    added = apply_port_candidates(project, candidates)
    assert added == len(candidates)
    assert any(p.name == "in1" and p.excite_port for p in project.ports)
    assert apply_port_candidates(project, candidates) == 0
