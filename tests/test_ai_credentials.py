"""Claude credentials: detection, saving the key, readable 'no key' error."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.ai.backend import ClaudeBackend, describe_error
from app.ai.credentials import (
    ENV_API_KEY,
    credential_source,
    forget_api_key,
    mask_key,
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


def test_save_key_sets_process_env_and_persists_without_settings_file():
    env: dict[str, str] = {}
    written: list[tuple[str, str | None]] = []
    message = save_api_key(KEY, environ=env, persist=lambda n, v: written.append((n, v)))
    assert env[ENV_API_KEY] == KEY
    assert written == [(ENV_API_KEY, KEY)]
    assert KEY not in message and mask_key(KEY) in message
    forget_api_key(environ=env, persist=lambda n, v: written.append((n, v)))
    assert ENV_API_KEY not in env and written[-1] == (ENV_API_KEY, None)


@pytest.mark.parametrize("bad", ["", "   ", "hello", "sk-proj-123"])
def test_save_key_rejects_non_anthropic_keys(bad: str):
    with pytest.raises(ValueError):
        save_api_key(bad, environ={}, persist=lambda n, v: None)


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
    reply = ClaudeBackend().run("Hi", timeout_s=10)
    assert reply.error.startswith("No Claude credentials found"), reply.error
