"""Package the optional AI add-on as a standalone ZIP.

The base VisualopenEMS.exe contains no AI modules.  This script collects the
AI backend/UI files from ``app/`` plus the PyMuPDF/pypdf runtime into
``dist/VisualopenEMS_AI_v<version>.zip``; the base app installs that ZIP into
``plugins/ai`` and extends its package paths at startup.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
BUILD = ROOT / "build" / "ai_addon"
VERSION = None
for line in (ROOT / "app" / "__init__.py").read_text(encoding="utf-8").splitlines():
    if line.startswith("__version__"):
        VERSION = line.split("=", 1)[1].strip().strip('"')
        break
if not VERSION:
    raise SystemExit("app/__init__.py has no __version__")

ADDON_ID = "visualopenems.ai"
APP_FILES = (
    "ai",
    "ui/ai_panel.py",
    "ui/ai_settings_dialog.py",
    "ui/project_generator.py",
    "ui/project_patch_dialog.py",
)
VENDOR_PACKAGES = ("pymupdf", "fitz", "pypdf")

README = f"""VisualopenEMS {VERSION} - AI add-on
=====================================

Installation
  Open VisualopenEMS and use AI -> Install AI add-on... and select this ZIP,
  or extract it into <VisualopenEMS.exe folder>/plugins/ai and restart.

The base VisualopenEMS executable contains no OpenCode backend, no AI dialogs
and no PDF datasheet reader. This add-on adds them. It can be removed by
closing VisualopenEMS and deleting the plugins/ai folder.

Security
  - Install only the ZIP from the official Releases page and verify its
    SHA-256 against SHA256SUMS.txt.
  - The add-on runs in the GUI process with the same Windows permissions as
    VisualopenEMS. It is not a sandbox.
  - OpenCode is started in a neutral temporary directory with a no-tools
    agent. AI changes/projects still require explicit preview and Apply/Create.
  - AI is disabled until enabled in AI -> AI settings...

Contents
  addon.json, app/ai/*, app/ui/ai_*.py, vendor/pymupdf, vendor/fitz, vendor/pypdf
"""


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _copy_package(source: Path, target: Path) -> None:
    shutil.copytree(
        source,
        target,
        ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", "mupdf-devel", "*.dist-info"
        ),
    )


def _write_member(archive: zipfile.ZipFile, name: str, text: str) -> None:
    info = zipfile.ZipInfo(name)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    archive.writestr(
        info,
        text.replace("\r\n", "\n").encode("utf-8"),
        compress_type=zipfile.ZIP_DEFLATED,
        compresslevel=9,
    )


def main() -> int:
    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir(parents=True)
    stage = BUILD / "stage"
    stage.mkdir()
    (stage / "app" / "ui").mkdir(parents=True)

    for relative in APP_FILES:
        source = ROOT / "app" / relative
        target = stage / "app" / relative
        if source.is_dir():
            shutil.copytree(
                source,
                target,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
        else:
            shutil.copy2(source, target)

    vendor = stage / "vendor"
    vendor.mkdir()
    for package in VENDOR_PACKAGES:
        spec = importlib.util.find_spec(package)
        if spec is None or not spec.origin:
            raise SystemExit(f"missing Python package: {package}")
        source = Path(spec.origin).parent
        _copy_package(source, vendor / package)

    manifest = {
        "id": ADDON_ID,
        "name": "VisualopenEMS AI Assistant",
        "version": VERSION,
        "min_app_version": VERSION,
        "description": (
            "OpenCode chat, run explanation and project generation from "
            "prompts, PDF datasheets or images."
        ),
    }
    (stage / "addon.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    (stage / "LIESMICH_AI_ADDON.txt").write_text(README, encoding="utf-8")

    DIST.mkdir(parents=True, exist_ok=True)
    target_zip = DIST / f"VisualopenEMS_AI_v{VERSION}.zip"
    if target_zip.exists():
        target_zip.unlink()
    with zipfile.ZipFile(target_zip, "w") as archive:
        for path in sorted(stage.rglob("*")):
            if path.is_file():
                archive.write(
                    path,
                    path.relative_to(stage).as_posix(),
                    compress_type=zipfile.ZIP_DEFLATED,
                    compresslevel=9,
                )
    print(f"BUILT {target_zip} ({target_zip.stat().st_size / 1e6:.1f} MB)")
    print("SHA-256", sha256(target_zip))
    shutil.rmtree(BUILD, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
