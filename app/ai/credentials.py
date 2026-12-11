"""Where the Claude credentials come from, and how to save an API key.

The Anthropic SDK resolves credentials in this order: ``ANTHROPIC_API_KEY``,
``ANTHROPIC_AUTH_TOKEN``, then a profile written by ``ant auth login``
(``%APPDATA%\\Anthropic`` on Windows, ``~/.config/anthropic`` elsewhere, or
``ANTHROPIC_CONFIG_DIR``).  When none is present the SDK raises a bare
``TypeError`` ("Could not resolve authentication method") as soon as a client
is built, which is what made the assistant look 'not connected'.

The key is never written to the VisualopenEMS settings file.  ``save_api_key``
puts it where the SDK already looks: the ``ANTHROPIC_API_KEY`` variable of the
running process (takes effect at once, no restart) and, on Windows, the
per-user environment (``HKCU\\Environment``) so it survives a restart.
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


def credential_source(environ: MutableMapping[str, str] | None = None) -> str:
    """Name the credential the SDK will use, or ``""`` when there is none."""
    env = os.environ if environ is None else environ
    if str(env.get(ENV_API_KEY, "") or "").strip():
        return "API key (ANTHROPIC_API_KEY)"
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


def save_api_key(
    key: str,
    *,
    environ: MutableMapping[str, str] | None = None,
    persist: PersistFn | None = None,
    remember: bool = True,
) -> str:
    """Make *key* the API key the SDK uses; return a short status message.

    Raises ``ValueError`` for an empty key or one that is plainly not an
    Anthropic API key (they start with ``sk-ant-``).
    """
    value = str(key or "").strip()
    if not value:
        raise ValueError("The API key is empty.")
    if not value.startswith("sk-ant-"):
        raise ValueError(
            "This does not look like an Anthropic API key (it should start "
            "with 'sk-ant-'). Create one at console.anthropic.com → API keys."
        )
    env = os.environ if environ is None else environ
    env[ENV_API_KEY] = value
    if not remember:
        return f"Key {mask_key(value)} is used until VisualopenEMS closes."
    writer = persist if persist is not None else _default_persist()
    if writer is None:
        return (
            f"Key {mask_key(value)} is used until VisualopenEMS closes. "
            f"Export {ENV_API_KEY} in your shell profile to keep it."
        )
    writer(ENV_API_KEY, value)
    return (
        f"Key {mask_key(value)} saved to your Windows user environment "
        f"({ENV_API_KEY}); it is used now and after a restart."
    )


def forget_api_key(
    *,
    environ: MutableMapping[str, str] | None = None,
    persist: PersistFn | None = None,
) -> str:
    """Remove the API key from this process and the per-user environment."""
    env = os.environ if environ is None else environ
    env.pop(ENV_API_KEY, None)
    writer = persist if persist is not None else _default_persist()
    if writer is not None:
        writer(ENV_API_KEY, None)
    return f"{ENV_API_KEY} removed."
