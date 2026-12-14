"""Optional AI add-on discovery, versioning and safe installation."""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.addons import (  # noqa: E402
    ADDON_ID,
    _REQUIRED_MEMBERS,
    find_ai_addon,
    install_ai_addon_zip,
    version_at_least,
)


def _manifest(version: str = "0.16.0", minimum: str = "0.16.0") -> dict:
    return {
        "id": ADDON_ID,
        "name": "VisualopenEMS AI Assistant",
        "version": version,
        "min_app_version": minimum,
    }


def _write_addon_zip(path: Path, manifest: dict, *, traversal: bool = False) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("addon.json", json.dumps(manifest))
        for name in _REQUIRED_MEMBERS:
            archive.writestr(name, "# add-on stub\n")
        if traversal:
            archive.writestr("../../outside.txt", "bad")
    return path


def test_version_comparison():
    assert version_at_least("0.16.0", "0.16.0")
    assert version_at_least("0.16.1", "0.16.0")
    assert not version_at_least("0.15.9", "0.16.0")
    assert version_at_least("1.0.0", "0.99.99")


def test_source_tree_is_the_development_addon():
    status = find_ai_addon()
    assert status.available
    assert status.info is not None and status.info.source_tree


def test_missing_install_root_reports_not_installed(tmp_path):
    status = find_ai_addon(tmp_path)
    assert not status.available
    assert "not installed" in status.error.lower()


def test_install_valid_addon_zip(tmp_path):
    zip_path = _write_addon_zip(tmp_path / "ai.zip", _manifest())
    ok, message = install_ai_addon_zip(zip_path, tmp_path)
    assert ok, message
    target = tmp_path / "plugins" / "ai"
    assert (target / "addon.json").is_file()
    assert find_ai_addon(tmp_path).available
    # A second install must not overwrite the loaded add-on.
    ok, _message = install_ai_addon_zip(zip_path, tmp_path)
    assert not ok


def test_rejects_path_traversal(tmp_path):
    zip_path = _write_addon_zip(
        tmp_path / "bad.zip", _manifest(), traversal=True
    )
    ok, message = install_ai_addon_zip(zip_path, tmp_path)
    assert not ok
    assert "unsafe" in message.lower()
    assert not (tmp_path / "outside.txt").exists()


def test_rejects_incompatible_addon(tmp_path):
    zip_path = _write_addon_zip(
        tmp_path / "old.zip", _manifest("0.15.0", "99.0.0")
    )
    ok, message = install_ai_addon_zip(zip_path, tmp_path)
    assert not ok
    assert "99.0.0" in message


def test_remove_addon(tmp_path):
    from app.addons import remove_ai_addon

    zip_path = _write_addon_zip(tmp_path / "ai.zip", _manifest())
    ok, message = install_ai_addon_zip(zip_path, tmp_path)
    assert ok, message
    ok, message = remove_ai_addon(tmp_path)
    assert ok, message
    assert not find_ai_addon(tmp_path).available
