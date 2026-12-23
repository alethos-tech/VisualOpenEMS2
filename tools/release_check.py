#!/usr/bin/env python
"""Release gate for VisualopenEMS.

Runs the checks that have caught (or would have caught) the regressions of the
last releases:

* the full pytest suite,
* the critical GUI smokes (Mesh Viewer incl. simulated DPR 1.25, MainWindow /
  log splitter, tree selection -> slice focus),
* icon sizes / non-empty frames,
* version and changelog consistency,
* optionally the built EXE: embedded sources must match the working tree and
  its SHA-256 must match the sidecar/docs.

Typical use before publishing:

    python tools/release_check.py
    python tools/release_check.py --release

`--release` additionally requires the EXE, the help/tutorial archives and
verifies every entry in ``dist/SHA256SUMS.txt``.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
WORK = ROOT / "work" / "release_check"
ICON = ROOT / "assets" / "app_icon.ico"
ICON_PNG = ROOT / "assets" / "app_icon.png"
EXPECTED_ICON_SIZES = {
    (16, 16),
    (24, 24),
    (32, 32),
    (48, 48),
    (64, 64),
    (128, 128),
    (256, 256),
}

CRITICAL_SMOKES = (
    ("mesh_viewer_smoke.py", "Mesh Viewer / Fill / HiDPI DPR 1.25"),
    ("mainwindow_sparam_smoke.py", "MainWindow layout / log splitter"),
    ("tree_focus_smoke.py", "tree selection focuses the slice"),
    ("sparam_q_smoke.py", "S-parameter resonances / loaded Q table"),
    ("ai_addon_gate_smoke.py", "base GUI without the optional AI add-on"),
)

#: Deliberately not in the gate until its port-placement expectations are
#: updated to the current dialog/signal flow.
LEGACY_SMOKES = {
    "mesh_port_place_smoke.py": "legacy port-placement smoke (dialog refactor)",
}

#: Optional AI add-on files; the base EXE must not contain them.
AI_APP_PATHS = {
    "app/ai",
    "app/ui/ai_panel.py",
    "app/ui/ai_settings_dialog.py",
    "app/ui/project_generator.py",
    "app/ui/project_patch_dialog.py",
}


def is_ai_path(relative: str) -> bool:
    normalized = relative.replace("\\", "/")
    return (
        normalized in AI_APP_PATHS
        or normalized.startswith("app/ai/")
    )


class GateError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def read_version() -> str:
    text = (ROOT / "app" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.M)
    if not match:
        raise GateError("app/__init__.py has no __version__")
    return match.group(1)


def _env_for_tests() -> dict[str, str]:
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + existing if existing else "")
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _run(
    name: str,
    cmd: list[str],
    log_dir: Path,
    *,
    env: dict[str, str],
    failures: list[str],
) -> bool:
    log_path = log_dir / (name.lower().replace(" ", "_").replace("/", "_") + ".log")
    print(f"[....] {name}")
    started = time.monotonic()
    with log_path.open("w", encoding="utf-8") as fh:
        proc = subprocess.run(
            cmd,
            cwd=ROOT,
            env=env,
            stdout=fh,
            stderr=subprocess.STDOUT,
        )
    duration = time.monotonic() - started
    if proc.returncode == 0:
        print(f"[PASS] {name} ({duration:.1f}s)  {log_path.relative_to(ROOT)}")
        return True
    print(f"[FAIL] {name} (exit {proc.returncode}, {duration:.1f}s)")
    try:
        tail = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        for line in tail[-15:]:
            print(f"       {line}")
    except OSError:
        pass
    failures.append(f"{name}: exit {proc.returncode} (see {log_path})")
    return False


def static_checks(failures: list[str], warnings: list[str], *, strict: bool) -> str:
    version = read_version()
    print(f"[....] static checks (version {version}, icon sizes)")

    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    if f"## [{version}]" not in changelog:
        failures.append(f"CHANGELOG.md has no section for {version}")

    docs = ROOT / "docs" / "OPENEMS_037.md"
    if docs.is_file():
        text = docs.read_text(encoding="utf-8")
        if version not in text:
            warnings.append(f"docs/OPENEMS_037.md does not mention {version}")
    elif strict:
        failures.append("docs/OPENEMS_037.md is missing")

    if not ICON.is_file():
        failures.append("assets/app_icon.ico is missing")
    else:
        try:
            from PIL import Image

            ico = Image.open(ICON)
            sizes = set(ico.ico.sizes())
            missing = EXPECTED_ICON_SIZES - sizes
            if missing:
                failures.append(f"app_icon.ico misses sizes {sorted(missing)}")
            for size in sorted(EXPECTED_ICON_SIZES & sizes):
                frame = ico.ico.getimage(size).convert("RGBA")
                if frame.getchannel("A").getbbox() is None:
                    failures.append(f"app_icon.ico frame {size} is empty")
        except Exception as exc:  # noqa: BLE001
            failures.append(f"app_icon.ico unreadable: {exc}")

    if not ICON_PNG.is_file():
        failures.append("assets/app_icon.png is missing")
    else:
        try:
            from PIL import Image

            if Image.open(ICON_PNG).size != (256, 256):
                failures.append("assets/app_icon.png is not 256x256")
        except Exception as exc:  # noqa: BLE001
            failures.append(f"app_icon.png unreadable: {exc}")

    if not failures:
        print("[PASS] static checks")
    return version


def exe_checks(
    version: str,
    failures: list[str],
    warnings: list[str],
    *,
    require: bool,
    require_docs: bool,
) -> None:
    exe = DIST / "VisualopenEMS.exe"
    if not exe.is_file():
        message = "dist/VisualopenEMS.exe not found"
        if require:
            failures.append(message)
        else:
            warnings.append(message + " (source gate only)")
        return

    print("[....] built EXE: embedded sources and SHA-256")
    digest = sha256(exe)

    sidecar = DIST / "VisualopenEMS.exe.sha256"
    if sidecar.is_file():
        first = sidecar.read_text(encoding="ascii", errors="replace").split()
        if not first or first[0].upper() != digest:
            failures.append("dist/VisualopenEMS.exe.sha256 is stale")
    elif require:
        failures.append("dist/VisualopenEMS.exe.sha256 is missing")
    else:
        warnings.append("dist/VisualopenEMS.exe.sha256 is missing")

    if require_docs:
        docs_text = (ROOT / "docs" / "OPENEMS_037.md").read_text(encoding="utf-8")
        if digest not in docs_text:
            failures.append("docs/OPENEMS_037.md SHA-256 does not match the EXE")
        if version not in docs_text:
            failures.append(f"docs/OPENEMS_037.md does not mention {version}")

    try:
        from PyInstaller.archive.readers import CArchiveReader

        archive = CArchiveReader(str(exe))
        entries = {name.replace("\\", "/"): name for name in archive.toc}
        leaked = sorted(name for name in entries if is_ai_path(name))
        if leaked:
            failures.append(
                "base EXE contains AI add-on modules: " + ", ".join(leaked[:6])
            )
        expected = [
            path
            for path in (ROOT / "app").rglob("*.py")
            if "__pycache__" not in path.parts
            and not is_ai_path(path.relative_to(ROOT).as_posix())
        ]
        expected += [
            ROOT / "assets" / "app_icon.ico",
            ROOT / "assets" / "app_icon.png",
            ROOT / "assets" / "openems_logo.png",
        ]
        for path in expected:
            rel = path.relative_to(ROOT).as_posix()
            key = entries.get(rel)
            if key is None:
                failures.append(f"EXE does not contain {rel}")
                continue
            embedded = archive.extract(key)
            current = path.read_bytes()
            if embedded != current:
                failures.append(f"EXE is stale: {rel} differs from the working tree")
    except Exception as exc:  # noqa: BLE001
        message = f"could not inspect the EXE: {exc}"
        if require:
            failures.append(message)
        else:
            warnings.append(message)

    if not failures:
        print(f"[PASS] built EXE ({digest[:8]}…)")


def asset_checks(version: str, failures: list[str]) -> None:
    print("[....] release assets and SHA256SUMS.txt")
    expected = [
        DIST / "VisualopenEMS.exe",
        DIST / "VisualopenEMS.exe.sha256",
        DIST / f"VisualopenEMS_Help_v{version}.zip",
        DIST / f"VisualopenEMS_Tutorials_v{version}.zip",
        DIST / f"VisualopenEMS_AI_v{version}.zip",
        DIST / f"VisualopenEMS_ODBPP_v{version}.zip",
        DIST / "SHA256SUMS.txt",
    ]
    for path in expected:
        if not path.is_file():
            failures.append(f"missing release asset: {path.name}")

    sums = DIST / "SHA256SUMS.txt"
    if sums.is_file():
        for line in sums.read_text(encoding="ascii", errors="replace").splitlines():
            match = re.match(r"^([0-9A-Fa-f]{64})\s+(.+?)\s*$", line)
            if not match:
                if line.strip():
                    failures.append(f"unparseable SHA256SUMS line: {line!r}")
                continue
            expected_hash, name = match.group(1).upper(), match.group(2)
            path = DIST / name
            if not path.is_file():
                failures.append(f"SHA256SUMS lists missing file: {name}")
            elif sha256(path) != expected_hash:
                failures.append(f"SHA256 mismatch: {name}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-pytest", action="store_true")
    parser.add_argument("--skip-smokes", action="store_true")
    parser.add_argument("--skip-exe", action="store_true")
    parser.add_argument(
        "--release",
        action="store_true",
        help="require the EXE + docs + help/tutorial assets and verify all hashes",
    )
    args = parser.parse_args()
    if args.release and args.skip_exe:
        parser.error("--release and --skip-exe are mutually exclusive")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    log_dir = WORK / stamp
    log_dir.mkdir(parents=True, exist_ok=True)
    failures: list[str] = []
    warnings: list[str] = []
    passed = 0

    print(f"VisualopenEMS release check — logs: {log_dir}")
    version = static_checks(failures, warnings, strict=args.release)
    if not failures:
        passed += 1

    env = _env_for_tests()
    if not args.skip_pytest:
        if _run(
            "pytest",
            [sys.executable, "-m", "pytest", "tests", "-q"],
            log_dir,
            env=env,
            failures=failures,
        ):
            passed += 1
    else:
        warnings.append("pytest skipped by request")

    if not args.skip_smokes:
        smoke_env = env.copy()
        smoke_env["QT_QPA_PLATFORM"] = "offscreen"
        for script, description in CRITICAL_SMOKES:
            if _run(
                f"smoke {script}",
                [sys.executable, str(ROOT / "tests" / script)],
                log_dir,
                env=smoke_env,
                failures=failures,
            ):
                passed += 1
        for script, reason in LEGACY_SMOKES.items():
            print(f"[SKIP] {script}: {reason}")
    else:
        warnings.append("smokes skipped by request")

    if not args.skip_exe:
        before = len(failures)
        exe_checks(
            version,
            failures,
            warnings,
            require=args.release,
            require_docs=args.release,
        )
        if len(failures) == before:
            passed += 1
    else:
        warnings.append("EXE checks skipped by request")

    if args.release:
        before = len(failures)
        asset_checks(version, failures)
        if len(failures) == before:
            passed += 1
        for path in (
            DIST / f"VisualopenEMS_Help_v{version}.zip",
            DIST / f"VisualopenEMS_Tutorials_v{version}.zip",
        ):
            if path.is_file():
                print(f"[INFO] {path.name}: {path.stat().st_size / 1e6:.1f} MB")

    print("\nRelease check summary")
    for warning in warnings:
        print(f"  WARN: {warning}")
    for failure in failures:
        print(f"  FAIL: {failure}")
    print(f"  {passed} checks passed, {len(failures)} failed, {len(warnings)} warnings")
    print(f"  logs: {log_dir}")
    if failures:
        print("\nRELEASE CHECK FAILED")
        return 1
    print("\nRELEASE CHECK OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
