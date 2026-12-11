"""Claude credentials: detection, saving the key, readable 'no key' error."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.ai.backend import ClaudeBackend, describe_error, make_backend
from app.ai.credentials import (
    ENV_API_KEY,
    KEY_FILE_NAME,
    credential_source,
    forget_api_key,
    key_file_path,
    mask_key,
    read_key_file,
    save_api_key,
)

KEY = "sk-ant-api03-" + "x" * 40


def test_no_credentials_is_reported_as_empty(tmp_path: Path):
    env = {"ANTHROPIC_CONFIG_DIR": str(tmp_path / "none")}
    assert credential_source(env) == ""


def test_api_key_and_profile_are_detected(tmp_path: Path):
    assert "ANTHROPIC_API_KEY" in credential_source({ENV_API_KEY: KEY})
    profiles = tmp_path / "Anthropic"
    profiles.mkdir()
    (profiles / "active_config").write_text("default", encoding="utf-8")
    assert "ant auth login" in credential_source({"ANTHROPIC_CONFIG_DIR": str(profiles)})


def test_save_key_writes_only_the_key_file(monkeypatch, tmp_path: Path):
    monkeypatch.delenv(ENV_API_KEY, raising=False)
    key_file = tmp_path / "secrets" / "claude.txt"
    message = save_api_key(KEY, key_file=key_file)
    assert read_key_file(key_file) == KEY
    assert KEY not in message and mask_key(KEY) in message
    # Never placed in the environment, where subprocesses would inherit it.
    import os

    assert ENV_API_KEY not in os.environ
    assert "key file" in credential_source({}, key_file=key_file)
    written: list[tuple[str, str | None]] = []
    env: dict[str, str] = {ENV_API_KEY: KEY}
    forget_api_key(key_file=key_file, environ=env, persist=lambda n, v: written.append((n, v)))
    assert not key_file.exists()
    assert ENV_API_KEY not in env and written[-1] == (ENV_API_KEY, None)


def test_key_file_accepts_a_folder_and_ignores_comments(tmp_path: Path):
    (tmp_path / KEY_FILE_NAME).write_text(f"# Claude\n\nANTHROPIC_API_KEY={KEY}\n", "utf-8")
    assert key_file_path(tmp_path) == tmp_path / KEY_FILE_NAME
    assert read_key_file(tmp_path) == KEY
    (tmp_path / "junk.txt").write_text("not a key\n", "utf-8")
    assert read_key_file(tmp_path / "junk.txt") == ""
    assert read_key_file(tmp_path / "missing.txt") == ""


def test_key_is_not_written_to_the_settings_file(tmp_path: Path):
    from app.settings import AppSettings

    key_file = tmp_path / "outside" / KEY_FILE_NAME
    save_api_key(KEY, key_file=key_file)
    settings = AppSettings()
    settings.ai_api_key_file = str(key_file)
    saved = settings.save(tmp_path / "app_settings.json")
    text = saved.read_text(encoding="utf-8")
    assert KEY not in text and "outside" in text


def test_backend_passes_the_key_file_to_the_sdk(monkeypatch, tmp_path: Path):
    anthropic = pytest.importorskip("anthropic")
    monkeypatch.delenv(ENV_API_KEY, raising=False)
    key_file = tmp_path / KEY_FILE_NAME
    save_api_key(KEY, key_file=key_file)
    backend = make_backend(SimpleNamespace(ai_provider="claude", ai_api_key_file=str(key_file)))
    client = backend._make_client(10)  # type: ignore[union-attr]
    assert isinstance(client, anthropic.Anthropic) and client.api_key == KEY


@pytest.mark.parametrize("bad", ["", "   ", "hello", "sk-proj-123"])
def test_save_key_rejects_non_anthropic_keys(bad: str, tmp_path: Path):
    with pytest.raises(ValueError):
        save_api_key(bad, key_file=tmp_path / KEY_FILE_NAME)
    assert not (tmp_path / KEY_FILE_NAME).exists()


def test_missing_credentials_error_is_readable():
    exc = TypeError(
        '"Could not resolve authentication method. Expected one of api_key, '
        'auth_token, or credentials to be set."'
    )
    text = describe_error(exc)
    assert text.startswith("No Claude credentials found")
    assert "Save key" in text


def test_backend_without_credentials_returns_the_hint(monkeypatch, tmp_path: Path):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("ANTHROPIC_CONFIG_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    reply = ClaudeBackend().run("Hi", timeout_s=10)
    assert reply.error.startswith("No Claude credentials found"), reply.error


def test_backend_with_empty_config_dir_returns_the_hint(monkeypatch, tmp_path: Path):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path / "empty"))
    reply = ClaudeBackend(key_file=str(tmp_path / "no-key.txt")).run("Hi", timeout_s=10)
    assert reply.error.startswith("No Claude credentials found"), reply.error
