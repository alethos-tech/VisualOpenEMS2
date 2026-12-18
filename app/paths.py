"""Filesystem locations: repository root in dev, bundle dir when frozen.

When frozen with PyInstaller, ``sys._MEIPASS`` is the extraction directory of
the onefile bundle (or the ``_internal`` dir of an onedir build). It contains
the bundled *source* copies of ``app/``, ``third_party/easyMesh4openEMS/`` and
``examples/`` — real files on disk, so:

  * the external simulation Python can import ``app.*`` via PYTHONPATH /
    the APP_ROOT baked into generated ``project_run.py`` scripts, and
  * FreeCADCmd can run ``examples/freecad_export_for_openems.py``.

Documentation and tutorials are **not** bundled into the EXE.  They are
separate downloads from the release page; when extracted next to the EXE,
:func:`doc_path` finds them there.  FFmpeg is likewise expected to be a system
installation (on ``PATH``, or pointed to by ``IMAGEIO_FFMPEG_EXE``); it is not
shipped inside the EXE.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

#: Repository / release page used by the Help menu.
REPO_URL = "https://github.com/istra711/VisualOpenEMS"
RELEASES_URL = f"{REPO_URL}/releases/latest"

#: FFmpeg download pages (the app never downloads or installs anything itself).
FFMPEG_DOWNLOAD_URL = "https://ffmpeg.org/download.html"
FFMPEG_WINDOWS_BUILD_URL = "https://www.gyan.dev/ffmpeg/builds/"


def is_frozen() -> bool:
    """True when running from a PyInstaller bundle."""
    return bool(getattr(sys, "frozen", False))


def install_dir() -> Path:
    """Directory that contains the EXE (frozen) or the repository root."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def app_root() -> Path:
    """Root that contains app/, third_party/ and examples/ on disk."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def docs_dir() -> Path:
    """Documentation folder next to the EXE (download) or in the repo."""
    for base in (install_dir(), app_root()):
        path = base / "docs"
        if path.is_dir():
            return path
    return install_dir() / "docs"


def doc_path(rel: str) -> Path | None:
    """Resolve a documentation file next to the EXE, then inside the bundle.

    ``rel`` is relative to the installation folder (e.g. ``docs/ANLEITUNG_DE.md``
    or ``README.md``).  Returns None when the separate docs download has not
    been extracted (the Help menu then falls back to the online copy).
    """
    rel_path = Path(rel)
    for base in (install_dir(), app_root()):
        path = base / rel_path
        if path.is_file():
            return path
    return None


def _common_ffmpeg_paths() -> list[Path]:
    """Typical Windows install locations for a system FFmpeg."""
    env = os.environ
    candidates = [Path(r"C:\ffmpeg\bin\ffmpeg.exe")]
    for var in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        root = env.get(var)
        if root:
            candidates.append(Path(root) / "ffmpeg" / "bin" / "ffmpeg.exe")
    local = env.get("LOCALAPPDATA")
    if local:
        candidates.extend(
            [
                Path(local) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe",
                Path(local) / "Programs" / "ffmpeg" / "bin" / "ffmpeg.exe",
            ]
        )
    program_data = env.get("ProgramData")
    if program_data:
        candidates.append(
            Path(program_data) / "chocolatey" / "bin" / "ffmpeg.exe"
        )
    profile = env.get("USERPROFILE")
    if profile:
        candidates.append(
            Path(profile) / "scoop" / "shims" / "ffmpeg.exe"
        )
    return candidates


def find_system_ffmpeg() -> Path | None:
    """Locate a system FFmpeg without using the imageio-ffmpeg package binary.

    Order: ``IMAGEIO_FFMPEG_EXE`` (explicit override), ``PATH`` and the usual
    Windows install folders.  Returns None when FFmpeg is not installed.
    """
    override = os.environ.get("IMAGEIO_FFMPEG_EXE", "").strip()
    if override:
        path = Path(override)
        if path.is_file():
            return path

    found = shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")
    if found:
        path = Path(found)
        if path.is_file():
            return path

    for path in _common_ffmpeg_paths():
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    return None


def configure_imageio_ffmpeg() -> Path | None:
    """Point imageio-ffmpeg at the system FFmpeg and return its path.

    ``imageio_ffmpeg`` normally uses its own packaged binary; setting
    ``IMAGEIO_FFMPEG_EXE`` makes :func:`imageio_ffmpeg.get_ffmpeg_exe` use the
    system installation instead.  Returns None when FFmpeg is missing, so the
    caller can show the install/download warning.
    """
    ffmpeg = find_system_ffmpeg()
    if ffmpeg is not None:
        os.environ["IMAGEIO_FFMPEG_EXE"] = str(ffmpeg)
    return ffmpeg


def ffmpeg_install_hint() -> str:
    """Plain-text hint (CLI/diagnostics) for a missing system FFmpeg."""
    if sys.platform.startswith("linux"):
        return (
            "MP4 export requires FFmpeg, but it was not found on this system.\n"
            "Install it with your package manager and make sure 'ffmpeg' is on\n"
            "PATH, or set IMAGEIO_FFMPEG_EXE to the ffmpeg path.\n\n"
            "Debian/Ubuntu: sudo apt install ffmpeg\n"
            "Fedora:        sudo dnf install ffmpeg\n"
            "Arch:          sudo pacman -S ffmpeg\n\n"
            f"Download: {FFMPEG_DOWNLOAD_URL}\n\n"
            "GIF export works without FFmpeg."
        )
    return (
        "MP4 export requires FFmpeg, but it was not found on this system.\n"
        "Install FFmpeg and make sure ffmpeg.exe is on PATH, or set\n"
        "IMAGEIO_FFMPEG_EXE to the ffmpeg.exe path.\n\n"
        f"Download:      {FFMPEG_DOWNLOAD_URL}\n"
        f"Windows build: {FFMPEG_WINDOWS_BUILD_URL}\n"
        "Quick install: winget install Gyan.FFmpeg\n\n"
        "GIF export works without FFmpeg."
    )


def default_work_dir() -> Path:
    """Default work directory beside the EXE (frozen) or in the repo (source)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent / "work"
    return app_root() / "work"


def default_scratch_dir() -> Path:
    """Default folder for throwaway GUI output (mesh preview PNG, AppCSXCAD hand-off XML).

    Kept out of the work directory so generated files don't clutter the user's projects.
    On Windows ``%LOCALAPPDATA%\\VisualOpenEMS\\scratch``, elsewhere
    ``~/.cache/visualopenems/scratch``.
    """
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local) / "VisualOpenEMS" / "scratch"
    return Path.home() / ".cache" / "visualopenems" / "scratch"


def settings_path() -> Path:
    """Location of app_settings.json (next to the EXE when frozen).

    When the running script is a test/smoke under ``<root>/tests`` a throwaway
    file in the temp dir is used instead, so tests never overwrite the user's
    real settings (loading + MainWindow.save() round-trips used to clobber it).
    """
    if is_frozen():
        return Path(sys.executable).resolve().parent / "app_settings.json"
    try:
        argv0 = Path(sys.argv[0]).resolve()
        is_test = argv0.parent.name == "tests" or "pytest" in str(argv0).lower()
        if is_test:
            return Path(tempfile.gettempdir()) / "openems_gui_test_settings.json"
    except Exception:  # noqa: BLE001
        pass
    return app_root() / "app_settings.json"
