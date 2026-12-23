"""Optional AI add-on discovery, activation and installation.

The base executable deliberately does not contain the OpenCode backend, the AI
dock/dialogs or the PDF datasheet reader.  Users who want the AI features put
the signed/hashed add-on ZIP next to the EXE and install it with
**Help -> Install AI add-on...**.  The add-on is stored in ``plugins/ai`` and
provides ``app/ai`` and the AI UI modules through package-path extension, so the
base application can stay completely AI-free.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from app import __version__
from app.paths import app_root, install_dir, is_frozen

ADDON_ID = "visualopenems.ai"
ADDON_FOLDER = Path("plugins") / "ai"
MANIFEST_NAME = "addon.json"
#: Files that make the add-on usable; all are relative to the add-on root.
_REQUIRED_MEMBERS = (
    "app/ai/__init__.py",
    "app/ai/backend.py",
    "app/ui/ai_panel.py",
    "app/ui/ai_settings_dialog.py",
    "app/ui/project_generator.py",
    "app/ui/project_patch_dialog.py",
)

#: Optional ODB++ layout add-on (not part of the base executable).
ODBPP_ADDON_ID = "visualopenems.odbpp"
ODBPP_ADDON_FOLDER = Path("plugins") / "odbpp"
_ODBPP_REQUIRED_MEMBERS = (
    "app/odbpp/__init__.py",
    "app/odbpp/features.py",
    "app/odbpp/product.py",
    "app/odbpp/symbols.py",
    "app/odbpp/render.py",
    "app/odbpp/importer.py",
    "app/odbpp/ports.py",
    "app/odbpp/dialog.py",
    "app/odbpp/plugin.py",
)


@dataclass(frozen=True)
class AddonInfo:
    path: Path
    version: str
    min_app_version: str
    source_tree: bool = False


@dataclass(frozen=True)
class AddonStatus:
    available: bool
    info: AddonInfo | None = None
    error: str = ""


def _version_tuple(text: str) -> tuple[int, ...]:
    parts = re.findall(r"\d+", str(text or ""))
    return tuple(int(part) for part in parts[:4]) or (0,)


def version_at_least(current: str, minimum: str) -> bool:
    """Compare dot versions without pulling in packaging."""
    a, b = _version_tuple(current), _version_tuple(minimum)
    length = max(len(a), len(b))
    return a + (0,) * (length - len(a)) >= b + (0,) * (length - len(b))


def _read_manifest(
    folder: Path, expected_id: str = ADDON_ID
) -> tuple[dict | None, str]:
    path = folder / MANIFEST_NAME
    if not path.is_file():
        return None, f"missing {MANIFEST_NAME}"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"cannot read {MANIFEST_NAME}: {exc}"
    if not isinstance(payload, dict):
        return None, f"{MANIFEST_NAME} is not a JSON object"
    if str(payload.get("id") or "") != expected_id:
        return None, f"{MANIFEST_NAME} has an unexpected id"
    if not str(payload.get("version") or "").strip():
        return None, f"{MANIFEST_NAME} has no version"
    return payload, ""


def _source_tree_status() -> AddonStatus:
    """Development/source runs keep the AI package in app/ai."""
    folder = app_root()
    if not (folder / "app" / "ai" / "__init__.py").is_file():
        return AddonStatus(False, error="AI add-on not installed")
    return AddonStatus(
        True,
        AddonInfo(
            path=folder,
            version=__version__,
            min_app_version=__version__,
            source_tree=True,
        ),
    )


def find_ai_addon(install_root: Path | None = None) -> AddonStatus:
    """Locate and validate the optional AI add-on.

    Frozen builds search ``plugins/ai`` next to the EXE.  Source runs use the
    in-tree ``app/ai`` package so development and tests keep working.
    """
    if not is_frozen() and install_root is None:
        source = _source_tree_status()
        if source.available:
            return source
        # A source checkout can also test the add-on path next to the repo.
        base = install_dir()
    else:
        base = Path(install_root) if install_root is not None else install_dir()
    folder = base / ADDON_FOLDER
    if not folder.is_dir():
        return AddonStatus(False, error="AI add-on not installed")
    manifest, error = _read_manifest(folder)
    if manifest is None:
        return AddonStatus(False, error=error)
    version = str(manifest.get("version") or "").strip()
    minimum = str(manifest.get("min_app_version") or version).strip()
    if not version_at_least(__version__, minimum):
        return AddonStatus(
            False,
            error=(
                f"AI add-on {version} needs VisualopenEMS {minimum} or newer "
                f"(this is {__version__})."
            ),
        )
    missing = [name for name in _REQUIRED_MEMBERS if not (folder / name).is_file()]
    if missing:
        return AddonStatus(
            False,
            error="AI add-on is incomplete: " + ", ".join(missing[:3]),
        )
    return AddonStatus(
        True,
        AddonInfo(path=folder, version=version, min_app_version=minimum),
    )


def activate_ai_addon(info: AddonInfo) -> tuple[bool, str]:
    """Make the add-on's packages importable without copying them into base."""
    if info.source_tree:
        return True, ""
    plugin_app = info.path / "app"
    plugin_ui = plugin_app / "ui"
    vendor = info.path / "vendor"
    if not (plugin_app / "ai" / "__init__.py").is_file():
        return False, "AI add-on has no app/ai package"
    try:
        import app as app_package
        import app.ui as ui_package

        if str(plugin_app) not in app_package.__path__:
            app_package.__path__.insert(0, str(plugin_app))
        if plugin_ui.is_dir() and str(plugin_ui) not in ui_package.__path__:
            ui_package.__path__.insert(0, str(plugin_ui))
        if vendor.is_dir() and str(vendor) not in sys.path:
            sys.path.insert(0, str(vendor))
    except Exception as exc:  # noqa: BLE001 - report, never crash startup
        return False, f"could not activate AI add-on: {exc}"
    return True, ""


def _safe_extract(archive: zipfile.ZipFile, target: Path) -> None:
    target = target.resolve()
    for member in archive.infolist():
        name = member.filename.replace("\\", "/")
        if name.startswith("/") or name.startswith("../") or "/../" in name:
            raise ValueError(f"unsafe archive member: {member.filename}")
        if (member.external_attr & 0o170000) == 0o120000:
            raise ValueError("symbolic links are not allowed in the AI add-on")
        destination = (target / name).resolve()
        if destination != target and target not in destination.parents:
            raise ValueError(f"unsafe archive member: {member.filename}")
    archive.extractall(target)


def install_ai_addon_zip(
    zip_path: Path | str, install_root: Path | None = None
) -> tuple[bool, str]:
    """Install a downloaded add-on ZIP below ``plugins/ai``.

    The caller must restart the application afterwards.  An existing add-on is
    never overwritten while it may be loaded; remove it first.
    """
    source = Path(zip_path).expanduser()
    if not source.is_file():
        return False, f"File not found: {source}"
    base = Path(install_root) if install_root is not None else install_dir()
    plugins = base / "plugins"
    target = plugins / "ai"
    if target.exists():
        return False, "An AI add-on is already installed. Remove plugins\\ai first."
    plugins.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="ai-addon-", dir=str(plugins)))
    try:
        with zipfile.ZipFile(source) as archive:
            _safe_extract(archive, tmp)
        manifest, error = _read_manifest(tmp)
        if manifest is None:
            return False, error
        version = str(manifest.get("version") or "").strip()
        minimum = str(manifest.get("min_app_version") or version).strip()
        if not version_at_least(__version__, minimum):
            return False, (
                f"AI add-on {version} needs VisualopenEMS {minimum} or newer "
                f"(this is {__version__})."
            )
        missing = [name for name in _REQUIRED_MEMBERS if not (tmp / name).is_file()]
        if missing:
            return False, "AI add-on is incomplete: " + ", ".join(missing[:3])
        tmp.rename(target)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        return False, f"Could not install AI add-on: {exc}"
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
    return True, str(target)


def remove_ai_addon(install_root: Path | None = None) -> tuple[bool, str]:
    """Remove plugins/ai.  The application must be restarted beforehand."""
    base = Path(install_root) if install_root is not None else install_dir()
    target = base / ADDON_FOLDER
    if not target.exists():
        return True, "AI add-on is not installed."
    try:
        shutil.rmtree(target)
    except OSError as exc:
        return False, f"Could not remove {target}: {exc}"
    return True, f"Removed {target}. Restart VisualopenEMS."


# --------------------------------------------------------------------------- #
# Optional ODB++ layout add-on
# --------------------------------------------------------------------------- #
def find_odbpp_addon(install_root: Path | None = None) -> AddonStatus:
    """Locate and validate the optional ODB++ add-on.

    Frozen builds and explicit ``install_root`` look in ``plugins/odbpp`` next
    to the EXE.  Source runs prefer an installed ``plugins/odbpp`` and fall
    back to the in-tree add-on source ``addons/odbpp`` so development works
    without copying files.  The base application contains no ODB++ parser.
    """
    source_candidates: list[tuple[Path, bool]] = []
    if install_root is not None:
        source_candidates.append((Path(install_root) / ODBPP_ADDON_FOLDER, False))
    else:
        base = install_dir()
        source_candidates.append((base / ODBPP_ADDON_FOLDER, False))
        if not is_frozen():
            source_candidates.append(
                (base / "addons" / "odbpp", True)
            )
    folder: Path | None = None
    source_tree = False
    for candidate, flag in source_candidates:
        if candidate.is_dir():
            folder = candidate
            source_tree = flag
            break
    if folder is None:
        return AddonStatus(False, error="ODB++ add-on not installed")
    manifest, error = _read_manifest(folder, ODBPP_ADDON_ID)
    if manifest is None:
        return AddonStatus(False, error=error)
    version = str(manifest.get("version") or "").strip()
    minimum = str(manifest.get("min_app_version") or version).strip()
    if not version_at_least(__version__, minimum):
        return AddonStatus(
            False,
            error=(
                f"ODB++ add-on {version} needs VisualopenEMS {minimum} or "
                f"newer (this is {__version__})."
            ),
        )
    missing = [
        name for name in _ODBPP_REQUIRED_MEMBERS if not (folder / name).is_file()
    ]
    if missing:
        return AddonStatus(
            False,
            error="ODB++ add-on is incomplete: " + ", ".join(missing[:3]),
        )
    return AddonStatus(
        True,
        AddonInfo(
            path=folder,
            version=version,
            min_app_version=minimum,
            source_tree=source_tree,
        ),
    )


def activate_odbpp_addon(info: AddonInfo) -> tuple[bool, str]:
    """Make the ODB++ add-on's ``app.odbpp`` package importable."""
    plugin_app = info.path / "app"
    if not (plugin_app / "odbpp" / "__init__.py").is_file():
        return False, "ODB++ add-on has no app/odbpp package"
    try:
        import app as app_package

        if str(plugin_app) not in app_package.__path__:
            app_package.__path__.insert(0, str(plugin_app))
        vendor = info.path / "vendor"
        if vendor.is_dir() and str(vendor) not in sys.path:
            sys.path.insert(0, str(vendor))
    except Exception as exc:  # noqa: BLE001 - report, never crash startup
        return False, f"could not activate ODB++ add-on: {exc}"
    return True, ""


def install_odbpp_addon_zip(
    zip_path: Path | str, install_root: Path | None = None
) -> tuple[bool, str]:
    """Install an ODB++ add-on ZIP below ``plugins/odbpp``."""
    source = Path(zip_path).expanduser()
    if not source.is_file():
        return False, f"File not found: {source}"
    base = Path(install_root) if install_root is not None else install_dir()
    plugins = base / "plugins"
    target = plugins / "odbpp"
    if target.exists():
        return False, "An ODB++ add-on is already installed. Remove plugins\\odbpp first."
    plugins.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="odbpp-addon-", dir=str(plugins)))
    try:
        with zipfile.ZipFile(source) as archive:
            _safe_extract(archive, tmp)
        manifest, error = _read_manifest(tmp, ODBPP_ADDON_ID)
        if manifest is None:
            return False, error
        version = str(manifest.get("version") or "").strip()
        minimum = str(manifest.get("min_app_version") or version).strip()
        if not version_at_least(__version__, minimum):
            return False, (
                f"ODB++ add-on {version} needs VisualopenEMS {minimum} or "
                f"newer (this is {__version__})."
            )
        missing = [
            name
            for name in _ODBPP_REQUIRED_MEMBERS
            if not (tmp / name).is_file()
        ]
        if missing:
            return False, "ODB++ add-on is incomplete: " + ", ".join(missing[:3])
        tmp.rename(target)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        return False, f"Could not install ODB++ add-on: {exc}"
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
    return True, str(target)


def remove_odbpp_addon(install_root: Path | None = None) -> tuple[bool, str]:
    """Remove plugins/odbpp.  The application must be restarted beforehand."""
    base = Path(install_root) if install_root is not None else install_dir()
    target = base / ODBPP_ADDON_FOLDER
    if not target.exists():
        return True, "ODB++ add-on is not installed."
    try:
        shutil.rmtree(target)
    except OSError as exc:
        return False, f"Could not remove {target}: {exc}"
    return True, f"Removed {target}. Restart VisualopenEMS."
