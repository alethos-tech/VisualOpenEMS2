"""Where the Claude credentials come from, and how to save an API key.

The API key lives in a **key file outside the application and project
folders**, by default ``%APPDATA%\\VisualOpenEMS\\anthropic_api_key.txt`` on
Windows (``~/.config/visualopenems/anthropic_api_key.txt`` elsewhere); another
location can be chosen in AI settings.  The file is read for each request and
the key is handed to the SDK directly (``Anthropic(api_key=...)``).  It is never
written to the VisualopenEMS settings file, to a project, or to the environment,
so exporting or sharing a project, the settings or the application folder does
not carry the key along, and the simulation subprocesses do not inherit it.

Without a key file the Anthropic SDK resolves credentials itself:
``ANTHROPIC_API_KEY``, ``ANTHROPIC_AUTH_TOKEN``, then a profile written by
``ant auth login`` (``%APPDATA%\\Anthropic`` on Windows, ``~/.config/anthropic``
elsewhere, or ``ANTHROPIC_CONFIG_DIR``).  When none is present the SDK raises a
bare ``TypeError`` ("Could not resolve authentication method").

Earlier versions stored the key in the Windows user environment
(``HKCU\\Environment``); ``forget_api_key`` also removes that legacy copy.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Callable, MutableMapping

ENV_API_KEY = "ANTHROPIC_API_KEY"
ENV_AUTH_TOKEN = "ANTHROPIC_AUTH_TOKEN"
ENV_PROFILE = "ANTHROPIC_PROFILE"
ENV_CONFIG_DIR = "ANTHROPIC_CONFIG_DIR"

KEY_FILE_NAME = "anthropic_api_key.txt"

#: Writes (value) or deletes (None) the persistent per-user variable.
PersistFn = Callable[[str, "str | None"], None]


def profile_dir(environ: MutableMapping[str, str] | None = None) -> Path:
    """Directory in which ``ant auth login`` stores its profiles."""
    env = os.environ if environ is None else environ
    override = str(env.get(ENV_CONFIG_DIR, "") or "").strip()
    if override:
        return Path(override)
    if sys.platform == "win32":
        appdata = str(env.get("APPDATA", "") or "").strip()
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        return base / "Anthropic"
    return Path.home() / ".config" / "anthropic"


def default_key_file(environ: MutableMapping[str, str] | None = None) -> Path:
    """Per-user key file, outside the application and project folders."""
    env = os.environ if environ is None else environ
    if sys.platform == "win32":
        appdata = str(env.get("APPDATA", "") or "").strip()
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        return base / "VisualOpenEMS" / KEY_FILE_NAME
    return Path.home() / ".config" / "visualopenems" / KEY_FILE_NAME


def key_file_path(
    key_file: Path | str | None = None,
    environ: MutableMapping[str, str] | None = None,
) -> Path:
    """The configured key file, or the default one when none is configured.

    A folder is accepted as well: the key file is then ``KEY_FILE_NAME`` in it.
    """
    text = str(key_file or "").strip().strip('"')
    if not text:
        return default_key_file(environ)
    path = Path(os.path.expandvars(os.path.expanduser(text)))
    if path.is_dir():
        path = path / KEY_FILE_NAME
    return path


def _check_key(key: str) -> str:
    value = str(key or "").strip()
    if not value:
        raise ValueError("The API key is empty.")
    if not value.startswith("sk-ant-"):
        raise ValueError(
            "This does not look like an Anthropic API key (it should start "
            "with 'sk-ant-'). Create one at platform.claude.com → API keys."
        )
    return value


def read_key_file(key_file: Path | str | None = None) -> str:
    """Return the key stored in the key file, or ``""`` if there is none."""
    path = key_file_path(key_file)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
    # First non-empty, non-comment line; tolerate a 'KEY=value' form.
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line and not line.startswith("sk-ant-"):
            line = line.split("=", 1)[1].strip().strip('"').strip("'")
        return line if line.startswith("sk-ant-") else ""
    return ""


def credential_source(
    environ: MutableMapping[str, str] | None = None,
    key_file: Path | str | None = None,
) -> str:
    """Name the credential that will be used, or ``""`` when there is none."""
    env = os.environ if environ is None else environ
    path = key_file_path(key_file, env)
    if read_key_file(path):
        return f"key file ({path})"
    if str(env.get(ENV_API_KEY, "") or "").strip():
        return "API key (ANTHROPIC_API_KEY environment variable)"
    if str(env.get(ENV_AUTH_TOKEN, "") or "").strip():
        return "token (ANTHROPIC_AUTH_TOKEN)"
    folder = profile_dir(env)
    try:
        has_profile = folder.is_dir() and any(folder.iterdir())
    except OSError:
        has_profile = False
    if has_profile:
        name = str(env.get(ENV_PROFILE, "") or "").strip()
        return f"'ant auth login' profile{f' {name!r}' if name else ''} ({folder})"
    return ""


def mask_key(key: str) -> str:
    """Show only the start and the last four characters of a key."""
    value = str(key or "").strip()
    if len(value) <= 12:
        return "…" if value else ""
    return f"{value[:7]}…{value[-4:]}"


def _write_private(path: Path, text: str) -> None:
    """Write *text* to *path* readable by the current user only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    # 0o600 on POSIX; on Windows the per-user %APPDATA% ACL applies.
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(tmp, path)


def save_api_key(key: str, *, key_file: Path | str | None = None) -> str:
    """Store *key* in the key file; return a short status message.

    Raises ``ValueError`` for an empty key or one that is plainly not an
    Anthropic API key (they start with ``sk-ant-``), and ``OSError`` when the
    file cannot be written.
    """
    value = _check_key(key)
    path = key_file_path(key_file)
    _write_private(path, value + "\n")
    return f"Key {mask_key(value)} saved to the key file:\n{path}"


def _persist_windows_user_env(name: str, value: str | None) -> None:
    """Set or delete a per-user environment variable and notify Windows."""
    import ctypes
    import winreg

    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE
    ) as key:
        if value is None:
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass
        else:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
    # Tell Explorer, so that programs started from now on see the change.
    hwnd_broadcast, wm_settingchange, smto_abortifhung = 0xFFFF, 0x001A, 0x0002
    result = ctypes.c_ulong()
    ctypes.windll.user32.SendMessageTimeoutW(  # type: ignore[attr-defined]
        hwnd_broadcast, wm_settingchange, 0, "Environment",
        smto_abortifhung, 5000, ctypes.byref(result),
    )


def _default_persist() -> PersistFn | None:
    return _persist_windows_user_env if sys.platform == "win32" else None


def forget_api_key(
    *,
    key_file: Path | str | None = None,
    environ: MutableMapping[str, str] | None = None,
    persist: PersistFn | None = None,
) -> str:
    """Delete the key file and any legacy ``ANTHROPIC_API_KEY`` copy."""
    path = key_file_path(key_file, environ)
    removed: list[str] = []
    try:
        path.unlink()
        removed.append(f"key file {path}")
    except FileNotFoundError:
        pass
    env = os.environ if environ is None else environ
    if env.pop(ENV_API_KEY, None) is not None:
        removed.append(f"{ENV_API_KEY} (this session)")
    writer = persist if persist is not None else _default_persist()
    if writer is not None:
        writer(ENV_API_KEY, None)
    if not removed:
        return "No stored key was found."
    return "Removed: " + ", ".join(removed) + "."
