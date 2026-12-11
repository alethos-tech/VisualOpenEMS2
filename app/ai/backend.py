"""Backends for the AI assistant.

The language-model backend talks to Claude through the official Anthropic
Python SDK (``pip install anthropic``).  It only exchanges text: the model is
given no tools, so it cannot read files, run commands or reach the network on
this machine.  Everything it receives is the prompt the user can inspect in
"What the AI sees…".

Credentials are resolved by the SDK, never stored in the VisualopenEMS
settings: ``ANTHROPIC_API_KEY`` / ``ANTHROPIC_AUTH_TOKEN`` in the environment,
or a profile created with ``ant auth login``.

A small protocol keeps the UI independent of the provider; ``make_backend``
returns ``None`` in offline mode, in which case nothing is ever sent.
"""

from __future__ import annotations

import importlib.util
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

#: Model used when the settings leave the model empty.
DEFAULT_CLAUDE_MODEL = "claude-opus-5-5"

#: Models that accept the server-side refusal fallback (``fallbacks="default"``).
_FALLBACK_MODELS = {
    "claude-opus-5-5",
    "claude-opus-5",
    "claude-sonnet-5-5",
    "claude-fable-5-2",
    "claude-fable-5-1",
}
_FALLBACK_BETA = "server-side-fallback-2026-07-01"

_MAX_TOKENS = 32000

_SYSTEM_PROMPT = (
    "You are the AI assistant inside VisualopenEMS, a desktop GUI for openEMS "
    "FDTD electromagnetic simulations. You have no tools: answer only from the "
    "project context, logs and documentation excerpts in the user's message. "
    "When the message asks for a specific output format (for example JSON), "
    "follow it exactly."
)

#: Conversation history per session, kept in this process only (never saved
#: to disk).  Each entry is the ``messages`` list sent to the API.
_SESSIONS: dict[str, list[Any]] = {}
_SESSIONS_LOCK = threading.Lock()


@dataclass
class AiReply:
    text: str = ""
    session_id: str = ""
    meta: dict = field(default_factory=dict)
    error: str = ""


class AiBackend:
    """Minimal interface used by the Qt worker."""

    name = "backend"

    def is_available(self) -> bool:
        return False

    def run(
        self,
        prompt: str,
        *,
        title: str = "VisualopenEMS AI",
        session_id: str = "",
        model: str = "",
        timeout_s: int = 180,
        cwd: Path | str | None = None,
        on_text: Callable[[str], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> AiReply:
        raise NotImplementedError

    def cancel(self) -> None:
        pass


def anthropic_sdk_installed() -> bool:
    """True when the ``anthropic`` package can be imported."""
    try:
        return importlib.util.find_spec("anthropic") is not None
    except (ImportError, ValueError):
        return False


def resolve_model(model: str) -> str:
    """Return a Claude model ID; empty or non-Claude values use the default."""
    value = str(model or "").strip()
    if not value or not value.startswith("claude-"):
        return DEFAULT_CLAUDE_MODEL
    return value


def forget_session(session_id: str) -> None:
    """Drop the in-memory history of one conversation."""
    with _SESSIONS_LOCK:
        _SESSIONS.pop(str(session_id or ""), None)


_SIGN_IN_HINT = (
    "Paste an API key in AI → Settings → 'Claude API key' and click Save key "
    "(used at once, no restart), or sign in with 'ant auth login' "
    "(Anthropic Console account)."
)


def describe_error(exc: BaseException) -> str:
    """Readable message for SDK errors, most specific first."""
    try:
        import anthropic
    except ImportError:  # pragma: no cover - checked before any request
        return str(exc)
    # With no credentials at all the SDK raises a plain TypeError when the
    # client is built ("Could not resolve authentication method ..."); with an
    # ANTHROPIC_CONFIG_DIR / ANTHROPIC_PROFILE that holds no profile it says
    # "Config file not found ...".  Neither is an anthropic.APIError.
    if not isinstance(exc, anthropic.APIError):
        lowered = str(exc).lower()
        if "authentication method" in lowered:
            return "No Claude credentials found. " + _SIGN_IN_HINT
        if "config file not found" in lowered:
            return (
                "No Claude credentials found: the 'ant auth login' profile "
                f"is missing ({exc}). " + _SIGN_IN_HINT
            )
    if isinstance(exc, anthropic.AuthenticationError):
        return "Claude rejected the credentials. " + _SIGN_IN_HINT
    if isinstance(exc, anthropic.PermissionDeniedError):
        return f"Claude denied access for this account or model: {exc.message}"
    if isinstance(exc, anthropic.NotFoundError):
        return f"Unknown Claude model or endpoint: {exc.message}"
    if isinstance(exc, anthropic.RateLimitError):
        return "Claude is rate limited for this account. Try again later."
    if isinstance(exc, anthropic.BadRequestError):
        return f"Claude rejected the request: {exc.message}"
    if isinstance(exc, anthropic.APITimeoutError):
        return "Claude did not answer in time."
    if isinstance(exc, anthropic.APIStatusError):
        return f"Claude API error ({exc.status_code}): {exc.message}"
    if isinstance(exc, anthropic.APIConnectionError):
        return "Could not reach the Claude API. Check the network connection."
    if isinstance(exc, anthropic.AnthropicError):
        text = str(exc)
        lowered = text.lower()
        if "api_key" in lowered or "auth" in lowered or "credential" in lowered:
            return "No Claude credentials found. " + _SIGN_IN_HINT
        return text
    return str(exc)


class ClaudeBackend(AiBackend):
    """Text-only requests to Claude through the Anthropic Messages API."""

    name = "Claude"

    def __init__(self, client: Any = None, key_file: str = "") -> None:
        #: injected client (tests); otherwise created per request
        self._client = client
        #: key file from the settings; empty = the default per-user file
        self._key_file = str(key_file or "")
        self._stream: Any = None
        self._lock = threading.Lock()
        self._cancelled = False
        self._timed_out = False

    def is_available(self) -> bool:
        return self._client is not None or anthropic_sdk_installed()

    def _make_client(self, timeout: int) -> Any:
        if self._client is not None:
            return self._client
        import anthropic

        from app.ai.credentials import read_key_file

        # The key file wins and is passed directly, never via the environment;
        # without one the SDK falls back to the environment or an
        # `ant auth login` profile.
        key = read_key_file(self._key_file)
        if key:
            return anthropic.Anthropic(api_key=key, timeout=float(timeout), max_retries=2)
        return anthropic.Anthropic(timeout=float(timeout), max_retries=2)

    def cancel(self) -> None:
        self._cancelled = True
        self._close_stream()

    def _on_timeout(self) -> None:
        self._timed_out = True
        self._close_stream()

    def _close_stream(self) -> None:
        with self._lock:
            stream = self._stream
        if stream is not None:
            try:
                stream.close()
            except Exception:  # noqa: BLE001 - closing must never raise
                pass

    def run(
        self,
        prompt: str,
        *,
        title: str = "VisualopenEMS AI",
        session_id: str = "",
        model: str = "",
        timeout_s: int = 180,
        cwd: Path | str | None = None,
        on_text: Callable[[str], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> AiReply:
        self._cancelled = False
        self._timed_out = False
        if not self.is_available():
            return AiReply(
                error=(
                    "The Anthropic Python SDK is not installed. Run "
                    "'pip install anthropic' in the VisualopenEMS Python "
                    "environment, or switch to offline mode."
                )
            )

        model_id = resolve_model(model)
        session = str(session_id or "")
        with _SESSIONS_LOCK:
            history = list(_SESSIONS.get(session, [])) if session else []
        if not session:
            session = f"claude-{uuid.uuid4().hex}"
        messages = history + [{"role": "user", "content": str(prompt or "")}]

        request: dict[str, Any] = dict(
            model=model_id,
            max_tokens=_MAX_TOKENS,
            system=_SYSTEM_PROMPT,
            messages=messages,
        )
        if model_id in _FALLBACK_MODELS:
            # On a safety refusal the API retries on a suitable fallback model.
            request["betas"] = [_FALLBACK_BETA]
            request["fallbacks"] = "default"

        timeout = max(10, int(timeout_s or 180))
        timer = threading.Timer(timeout, self._on_timeout)
        timer.daemon = True

        text_parts: list[str] = []
        final: Any = None
        error_text = ""
        try:
            client = self._make_client(timeout)
            messages_api = (
                client.beta.messages if "betas" in request else client.messages
            )
            timer.start()
            with messages_api.stream(**request) as stream:
                with self._lock:
                    self._stream = stream
                for chunk in stream.text_stream:
                    if should_stop is not None and should_stop():
                        self._cancelled = True
                        break
                    if not chunk:
                        continue
                    text_parts.append(chunk)
                    if on_text is not None:
                        try:
                            on_text(chunk)
                        except Exception:  # noqa: BLE001
                            pass
                if not (self._cancelled or self._timed_out):
                    final = stream.get_final_message()
        except Exception as exc:  # noqa: BLE001 - surface a readable error
            if not (self._cancelled or self._timed_out):
                error_text = describe_error(exc)
        finally:
            timer.cancel()
            with self._lock:
                self._stream = None

        answer = "".join(text_parts).strip()
        meta: dict = {"model": model_id}
        if final is not None:
            usage = getattr(final, "usage", None)
            if usage is not None:
                meta["tokens"] = {
                    "input": getattr(usage, "input_tokens", None),
                    "output": getattr(usage, "output_tokens", None),
                }
            meta["reason"] = getattr(final, "stop_reason", "")
            served_by = getattr(final, "model", "")
            if served_by:
                meta["model"] = served_by

        if self._cancelled:
            return AiReply(
                text=answer, session_id=session, meta=meta,
                error="Request cancelled.",
            )
        if self._timed_out:
            return AiReply(
                text=answer, session_id=session, meta=meta,
                error=f"Claude did not answer within {timeout} seconds.",
            )
        if error_text:
            return AiReply(text=answer, session_id=session, meta=meta, error=error_text)
        if final is not None and getattr(final, "stop_reason", "") == "refusal":
            details = getattr(final, "stop_details", None)
            explanation = getattr(details, "explanation", "") if details else ""
            return AiReply(
                text=answer, session_id=session, meta=meta,
                error="Claude declined this request."
                + (f" {explanation}" if explanation else ""),
            )
        if not answer:
            return AiReply(
                session_id=session, meta=meta,
                error="Claude returned no text.",
            )
        if final is not None and getattr(final, "stop_reason", "") == "max_tokens":
            answer += "\n\n[Answer cut off at the output limit.]"

        # Remember the exchange (assistant content unchanged) for follow-ups.
        with _SESSIONS_LOCK:
            _SESSIONS[session] = messages + [
                {"role": "assistant", "content": final.content}
            ]
        return AiReply(text=answer, session_id=session, meta=meta)


def make_backend(settings: Any) -> AiBackend | None:
    """Backend for the current settings; ``None`` means offline mode."""
    provider = str(getattr(settings, "ai_provider", "offline") or "offline")
    if provider != "claude":
        return None
    return ClaudeBackend(key_file=str(getattr(settings, "ai_api_key_file", "") or ""))


class MockBackend(AiBackend):
    """Deterministic backend used by tests and UI smoke checks."""

    name = "Mock"

    def __init__(self, answer: str = "Mock AI answer.") -> None:
        self.answer = answer

    def is_available(self) -> bool:
        return True

    def run(self, prompt: str, **kwargs) -> AiReply:
        on_text = kwargs.get("on_text")
        if on_text is not None:
            on_text(self.answer)
        return AiReply(text=self.answer, session_id="mock-session", meta={"mock": True})
