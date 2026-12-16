"""Package the optional ODB++ add-on as a standalone ZIP.

The base VisualopenEMS.exe contains no ODB++ parser or dialog code.  This
script packages the tracked source ``addons/odbpp`` (manifest, app/odbpp
package and readme) into ``dist/VisualopenEMS_ODBPP_v<version>.zip``; the base
app installs that ZIP into ``plugins/odbpp`` and extends its package paths at
startup.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
SOURCE = ROOT / "addons" / "odbpp"
VERSION = None
for line in (ROOT / "app" / "__init__.py").read_text(encoding="utf-8").splitlines():
    if line.startswith("__version__"):
        VERSION = line.split("=", 1)[1].strip().strip('"')
        break
if not VERSION:
    raise SystemExit("app/__init__.py has no __version__")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def main() -> int:
    if not (SOURCE / "addon.json").is_file():
        raise SystemExit(f"missing ODB++ add-on source folder: {SOURCE}")
    manifest = json.loads((SOURCE / "addon.json").read_text(encoding="utf-8"))
    manifest["version"] = VERSION
    manifest["min_app_version"] = VERSION
    DIST.mkdir(parents=True, exist_ok=True)
    target_zip = DIST / f"VisualopenEMS_ODBPP_v{VERSION}.zip"
    if target_zip.exists():
        target_zip.unlink()
    with zipfile.ZipFile(target_zip, "w") as archive:
        for path in sorted(SOURCE.rglob("*")):
            if not path.is_file():
                continue
            if "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            relative = path.relative_to(SOURCE).as_posix()
            if relative == "addon.json":
                text = json.dumps(manifest, indent=2) + "\n"
                info = zipfile.ZipInfo("addon.json")
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                archive.writestr(
                    info,
                    text.replace("\r\n", "\n").encode("utf-8"),
                    compress_type=zipfile.ZIP_DEFLATED,
                    compresslevel=9,
                )
            else:
                archive.write(
                    path,
                    relative,
                    compress_type=zipfile.ZIP_DEFLATED,
                    compresslevel=9,
                )
    print(f"BUILT {target_zip} ({target_zip.stat().st_size / 1e6:.1f} MB)")
    print("SHA-256", sha256(target_zip))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
