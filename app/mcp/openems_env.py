"""Make openEMS/CSXCAD DLLs available to a server started with a reduced env.

MCP clients often spawn servers with a small environment.  On Windows the
CSXCAD/openEMS extension modules then fail with ``DLL load failed`` even though
``C:\\openEMS`` is on the interactive shell's PATH.  Adding the installation
directory through ``os.add_dll_directory`` fixes the current process; the
environment variables also help child processes.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _candidate_roots() -> list[Path]:
    roots: list[Path] = []
    for name in ("OPENEMS_INSTALL_PATH", "OPENEMS_ROOT"):
        value = os.environ.get(name)
        if value:
            roots.append(Path(value))
    try:
        from app.platform_tools import default_openems_root

        roots.append(default_openems_root())
    except Exception:  # noqa: BLE001 - optional convenience only
        pass
    if sys.platform == "win32":
        roots.extend(
            [
                Path(r"C:\openEMS"),
                Path(r"C:\Program Files\openEMS"),
                Path(r"C:\Program Files (x86)\openEMS"),
            ]
        )
    else:
        roots.extend([Path("/usr"), Path("/usr/local"), Path("/opt/openEMS")])
    return roots


def configure_openems_dlls() -> list[str]:
    """Register the openEMS DLL directories and return the ones that worked."""
    if not hasattr(os, "add_dll_directory"):
        return []

    added: list[str] = []
    seen: set[str] = set()
    first_root: Path | None = None
    for root in _candidate_roots():
        try:
            root = root.expanduser().resolve()
        except OSError:
            continue
        if not root.is_dir():
            continue
        if first_root is None:
            first_root = root
        for candidate in (root, root / "bin", root / "lib", root / "lib64"):
            if not candidate.is_dir():
                continue
            key = str(candidate).casefold()
            if key in seen:
                continue
            seen.add(key)
            try:
                os.add_dll_directory(str(candidate))
                added.append(str(candidate))
            except OSError:
                continue

    if first_root is not None:
        os.environ.setdefault("OPENEMS_INSTALL_PATH", str(first_root))
        path = os.environ.get("PATH", "")
        parts = [part for part in path.split(os.pathsep) if part]
        if str(first_root).casefold() not in {part.casefold() for part in parts}:
            os.environ["PATH"] = str(first_root) + os.pathsep + path
    return added
