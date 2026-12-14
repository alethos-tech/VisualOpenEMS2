"""Build a standalone Windows EXE of the GUI with PyInstaller (onefile, pruned).

Usage (with the simulation Python that has all dependencies installed):

    python build_exe.py

The build runs the release gate first (pytest + critical GUI smokes). Set
``VISUALOPENEMS_SKIP_CHECK=1`` for a quick local build without the gate.

Output: dist/VisualopenEMS.exe  (windowed, single file)

The bundle contains the GUI (PySide6, matplotlib, numpy, scipy, h5py,
CSXCAD/openEMS bindings, easyMesh) plus *source* copies of app/, examples/
and third_party/easyMesh4openEMS/ — the generated project_run.py and the
external simulation Python import app.* from the bundled source dir while the
GUI runs (see app/paths.py). The optional AI add-on (app/ai, its UI dialogs and
PyMuPDF/pypdf) is deliberately excluded; build_ai_addon.py packages it
separately.

Documentation, tutorials and FFmpeg are **not** bundled.  They are separate
downloads next to the EXE (Help menu) / a system installation
(``ffmpeg.exe`` on PATH).  This keeps the EXE about 75 MB smaller.

Size pruning (0.6.x): the spec written below drops what the GUI never uses —
unused pure-Python stacks that only enter through optional imports (django,
astropy, sympy, sqlalchemy, networkx, pytest, hypothesis), the Qt Quick/Qml/
Pdf/Network DLLs and their plugins, and the software-OpenGL fallback
(opengl32sw.dll). Set OPENEMS_KEEP_OPENGL_SW=1 to keep the software-OpenGL
fallback for machines without a GPU driver.

Settings (app_settings.json) are stored next to the EXE; the work directory
defaults to the repository work/ folder (changeable in Settings).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
BUILD = ROOT / "build" / "pyi"
SPEC = BUILD / "VisualopenEMS.spec"

#: Optional AI add-on files are not part of the base EXE.  They are packaged by
#: build_ai_addon.py into VisualopenEMS_AI_v<version>.zip.
_AI_APP_FILES = (
    "ai",
    "ui/ai_panel.py",
    "ui/ai_settings_dialog.py",
    "ui/project_generator.py",
    "ui/project_patch_dialog.py",
)
_AI_EXCLUDES = (
    "app.ai",
    "app.ui.ai_panel",
    "app.ui.ai_settings_dialog",
    "app.ui.project_generator",
    "app.ui.project_patch_dialog",
    "fitz",
    "pymupdf",
    "pypdf",
)

# The WinPython environment contains the full scientific/AI stack; the GUI only
# needs PySide6 + numpy/scipy/pandas/matplotlib/h5py/skrf/CSXCAD/VTK. Without
# these excludes PyInstaller pulls ~2 GB of junk (torch, OpenCV, GDAL, ...).
EXCLUDES = [
    # the WinPython env ships PyQt5 next to PySide6 — only PySide6 is used
    "PyQt5", "PyQt6", "PySide2",
    # heavy unused scientific / AI stacks
    "torch", "torchvision", "torchaudio",
    # NOTE: vtk is intentionally NOT excluded — the VTK viewer needs it.
    "cv2", "osgeo", "sklearn", "skimage", "statsmodels",
    "numba", "llvmlite", "blis", "cvxopt",
    "pyarrow", "dask", "xarray", "zarr", "numcodecs", "fsspec",
    "netCDF4", "pyproj", "h5netcdf", "tables",
    # plotting / media extras not used by the GUI
    "bokeh", "panel", "pydeck", "plotly", "dash",
    "moviepy", "av",  # imageio + Pillow cover images/GIF; MP4 uses ffmpeg
    "tokenizers", "transformers",
    # dev / doc / notebook toolchain
    "IPython", "jedi", "black", "yapf", "astroid", "pylint",
    "sphinx", "docutils", "babel", "pygments",
    "zmq",  # pyzmq (only used by IPython/jupyter)
    # crypto / windows COM / excel IO not used by the GUI
    "nacl", "bcrypt", "cryptography",
    "win32com", "pythonwin",
    "openpyxl", "odfpy", "xlsxwriter", "xlrd",
    # tkinter / stdlib dev modules
    "tkinter", "turtle", "idlelib", "pydoc_data",
    # NOTE: keep setuptools/pkg_resources — imageio_ffmpeg imports
    # pkg_resources at module load; excluding it broke MP4 export in the EXE
    # (the ffmpeg binary was bundled, but the import failed).
    # unused Qt modules (PySide6 ships the whole Qt gallery)
    "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtQmlModels",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
    "PySide6.QtMultimedia", "PySide6.QtCharts",
    "PySide6.QtDataVisualization", "PySide6.QtPdf",
    # Pure-Python packages that only enter the graph through optional imports
    # (pandas.io.sql -> sqlalchemy, networkx -> sympy, astropy -> networkx,
    #  astropy tests -> hypothesis/pytest, django via a PyInstaller hook).
    # None of them is imported by the app or by its runtime dependencies.
    "django", "astropy", "sympy", "sqlalchemy", "networkx",
    "pytest", "_pytest", "hypothesis",
    # optional AI add-on: never bundle the model/backend/PDF stack in the base
    *_AI_EXCLUDES,
]

# Destination prefixes (forward slashes) removed from the bundle.
DROP = [
    "PySide6/Qt6Quick.dll",
    "PySide6/Qt6Qml.dll",
    "PySide6/Qt6QmlModels.dll",
    "PySide6/Qt6QmlMeta.dll",
    "PySide6/Qt6QmlWorkerScript.dll",
    "PySide6/Qt6Pdf.dll",
    # QtNetwork is required by the live GUI bridge (QTcpServer).
    # Keep Qt6Network.dll and QtNetwork.pyd.
    "PySide6/plugins/platforms/qdirect2d.dll",
    "PySide6/Qt6VirtualKeyboard.dll",
    "PySide6/plugins/platforminputcontexts/",
    # FFmpeg is a system requirement now; never ship imageio's copy.
    "imageio_ffmpeg/binaries/",
]


def _stage_base_app() -> Path:
    """Copy app/ for the bundled source tree without the AI add-on files."""
    target = BUILD / "app_base"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(
        ROOT / "app",
        target,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    for relative in _AI_APP_FILES:
        path = target / relative
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()
    return target


def _example_datas() -> list[tuple[str, str]]:
    """Example files for the bundle, without generated/tutorial run output.

    ``examples/mcp_tutorial/patch_2g45_gui`` is created by the GUI tutorial
    and git-ignored; it can contain local paths and solver output and must not
    end up in a release EXE.
    """
    base = ROOT / "examples"
    skip = ("mcp_tutorial", "patch_2g45_gui")
    entries: list[tuple[str, str]] = []
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(base)
        if relative.parts[:2] == skip:
            continue
        if "__pycache__" in relative.parts or relative.suffix == ".pyc":
            continue
        entries.append((str(path), (Path("examples") / relative.parent).as_posix()))
    return entries


def _write_spec() -> Path:
    BUILD.mkdir(parents=True, exist_ok=True)
    app_base = _stage_base_app()
    drop = list(DROP)
    if os.environ.get("OPENEMS_KEEP_OPENGL_SW", "") not in ("1", "true", "yes"):
        drop.append("PySide6/opengl32sw.dll")
    spec = f'''# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

datas = [
    (r"{app_base}", "app"),
    (r"{ROOT / 'assets'}", "assets"),
    (r"{ROOT / 'third_party' / 'easyMesh4openEMS'}", "third_party/easyMesh4openEMS"),
    *{_example_datas()!r},
]
binaries = []
hiddenimports = [
    "imageio",
    "imageio_ffmpeg",
    "imageio.plugins.pillow",
    "imageio.plugins.pillowmulti",
    "PIL",
    "PIL.Image",
    "PIL.GifImagePlugin",
    "app.project_templates",
    "app.ui.project_template_dialogs",
]
binaries += collect_dynamic_libs("CSXCAD")
binaries += collect_dynamic_libs("openEMS")
binaries += collect_dynamic_libs("vtk")
hiddenimports += collect_submodules("openEMS")
hiddenimports += collect_submodules("CSXCAD")
# Gerber/Excellon import: gerbonara ships a font data file and optional
# submodules that PyInstaller's static analysis may miss.
datas += collect_data_files("gerbonara")
hiddenimports += collect_submodules("gerbonara")
# MP4 export uses the system FFmpeg: keep the imageio-ffmpeg Python module but
# not its packaged binary (see DROP and app.paths.find_system_ffmpeg).
hiddenimports += collect_submodules("imageio_ffmpeg")

a = Analysis(
    [r"{ROOT / 'main.py'}"],
    pathex=[r"{ROOT}"],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={{}},
    runtime_hooks=[],
    excludes={EXCLUDES!r},
    noarchive=False,
    optimize=0,
)

# --- size pruning: drop unused Qt DLLs/plugins and the bundled ffmpeg ------
_DROP = {drop!r}


def _keep(entry) -> bool:
    name = entry[0].replace("\\\\", "/")
    return not any(part in name for part in _DROP)


a.binaries = [b for b in a.binaries if _keep(b)]
a.datas = [d for d in a.datas if _keep(d)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="VisualopenEMS",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[r"{ROOT / 'assets' / 'app_icon.ico'}"],
)
'''
    BUILD.mkdir(parents=True, exist_ok=True)
    SPEC.write_text(spec, encoding="utf-8")
    return SPEC


def main() -> int:
    skip_check = os.environ.get("VISUALOPENEMS_SKIP_CHECK", "").lower() in (
        "1",
        "true",
        "yes",
    )
    if not skip_check:
        print("Running release checks (pytest + critical GUI smokes) …")
        check = subprocess.run(
            [
                sys.executable,
                str(ROOT / "tools" / "release_check.py"),
                "--skip-exe",
            ],
            cwd=ROOT,
        )
        if check.returncode != 0:
            print("Release checks failed — build aborted.")
            print("Set VISUALOPENEMS_SKIP_CHECK=1 to build without the gate.")
            return 1

    try:
        import PyInstaller.__main__ as pyi
    except ImportError:
        print("PyInstaller not installed — run: pip install pyinstaller")
        return 1

    DIST.mkdir(parents=True, exist_ok=True)
    # stale onefile output locks the target on Windows — drop it first
    exe = DIST / "VisualopenEMS.exe"
    if exe.exists():
        try:
            exe.unlink()
        except OSError as e:
            print(f"Cannot overwrite {exe} (still running?): {e}")
            return 1

    spec = _write_spec()
    print(f"PyInstaller spec: {spec}")
    pyi.run(
        [
            str(spec),
            "--noconfirm",
            "--clean",
            f"--distpath={DIST}",
            f"--workpath={BUILD}",
        ]
    )

    if exe.exists():
        mb = exe.stat().st_size / (1024 * 1024)
        print(f"BUILT {exe} ({mb:.1f} MB)")
        return 0
    print("BUILD FAILED — no exe produced")
    return 1


if __name__ == "__main__":
    sys.exit(main())
