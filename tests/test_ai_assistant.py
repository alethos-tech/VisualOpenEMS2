"""Unit tests for the deterministic AI error assistant (no network)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from app.ai.backend import (
    DEFAULT_CLAUDE_MODEL,
    ClaudeBackend,
    forget_session,
    make_backend,
    resolve_model,
)
from app.settings import AppSettings
from app.ai.context import build_prompt, build_run_context, redact_text
from app.ai.diagnosis import diagnose_run
from app.ai.fixes import FixChange, apply_fix
from app.models.project import PortDef, Project
from app.simulation.report import EngineFacts, Finding, RunReport


def _project() -> Project:
    project = Project.new_default("ai-test")
    project.sim.max_timesteps = 100_000
    project.ports = [
        PortDef(
            name="p1",
            start=[0.0, 0.0, 0.0],
            stop=[0.0, 0.0, 1.0],
            excite_port=False,
        )
    ]
    return project


def _report() -> RunReport:
    return RunReport(
        verdict="warning",
        headline="not converged (max timesteps)",
        trust="use with care",
        exit_code=0,
        converged=False,
        facts=EngineFacts(
            steps=100_000,
            nr_ts=100_000,
            max_ts_reached=True,
            energy_db=-12.0,
        ),
        findings=[
            Finding("warning", "max_ts_reached", "max timesteps reached"),
            Finding("warning", "energy_vs_criteria", "energy did not decay"),
        ],
    )


def test_diagnosis_and_safe_timestep_fix():
    project = _project()
    diagnosis = diagnose_run(project, _report())

    codes = {issue.code for issue in diagnosis.issues}
    assert "max_ts_reached" in codes
    assert "no_excited_port" in codes

    fix = next(f for f in diagnosis.all_fixes() if f.id == "max_timesteps_2x")
    assert fix.changes[0].path == "sim.max_timesteps"
    assert fix.changes[0].new > project.sim.max_timesteps

    changed, errors = apply_fix(project, fix)
    assert not errors
    assert changed.sim.max_timesteps == fix.changes[0].new
    # the source object is untouched by a non-inplace apply
    assert project.sim.max_timesteps == 100_000


def test_max_ts_fact_without_log_finding_still_offers_fix():
    report = RunReport(
        verdict="warning",
        headline="not converged",
        exit_code=0,
        converged=False,
        facts=EngineFacts(
            steps=100_000,
            nr_ts=100_000,
            max_ts_reached=True,
        ),
        findings=[],
    )
    diagnosis = diagnose_run(_project(), report)
    assert any(issue.code == "max_ts_reached" for issue in diagnosis.issues)
    assert any(fix.id == "max_timesteps_2x" for fix in diagnosis.all_fixes())


def test_excite_port_fix_is_offered_and_applied_in_place():
    project = _project()
    diagnosis = diagnose_run(project, _report())
    fix = next(f for f in diagnosis.all_fixes() if f.id == "excite_port_0")

    changed, errors = apply_fix(project, fix, inplace=True)
    assert not errors
    assert changed is project
    assert project.ports[0].excite_port is True


def test_fix_whitelist_rejects_geometry_and_bad_values():
    project = _project()
    bad = FixChange(
        path="mesh.start_frequency",
        label="Sweep start",
        old=project.mesh.start_frequency,
        new=1.0,
    )
    _changed, errors = apply_fix(
        project,
        type(
            "Fix",
            (),
            {"changes": [bad]},
        )(),
    )
    assert errors and "not allowed" in errors[0]

    bad_value = FixChange(
        path="sim.max_timesteps",
        label="max timesteps",
        old=project.sim.max_timesteps,
        new=-1,
    )
    _changed, errors = apply_fix(
        project,
        type(
            "Fix",
            (),
            {"changes": [bad_value]},
        )(),
    )
    assert errors


def test_context_redacts_user_paths_and_tokens():
    text = (
        r"log at C:\Users\Alice\work\proj\sim_log.txt "
        "token=sk-abcdefghijklmnop and ghp_abcdefghijklmnopqrstuvwxyz"
    )
    clean = redact_text(text)
    assert "Alice" not in clean
    assert "sk-abcdefghijklmnop" not in clean
    assert "ghp_" not in clean


def test_prompt_contains_question_report_and_project():
    project = _project()
    diagnosis = diagnose_run(project, _report())
    context = build_run_context(project, project.primitives or [], _report(), diagnosis)
    prompt = build_prompt(
        "Why did S11 fail?",
        context,
        language="de",
        max_chars=26000,
    )
    assert "Why did S11 fail?" in prompt
    assert "max_ts_reached" in prompt
    assert "ai-test" in prompt
    assert "Antworte auf Deutsch." in prompt


class _FakeStream:
    """Stands in for the SDK's MessageStream (no network)."""

    def __init__(self, chunks, stop_reason="end_turn"):
        self._chunks = list(chunks)
        self.closed = False
        self._final = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="".join(chunks))],
            stop_reason=stop_reason,
            stop_details=None,
            model="claude-opus-5-5",
            usage=SimpleNamespace(input_tokens=12, output_tokens=3),
        )

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @property
    def text_stream(self):
        yield from self._chunks

    def get_final_message(self):
        return self._final

    def close(self):
        self.closed = True


class _FakeMessages:
    def __init__(self, chunks, stop_reason="end_turn"):
        self.calls: list[dict] = []
        self._chunks = chunks
        self._stop_reason = stop_reason

    def stream(self, **kwargs):
        # copy the list: the backend appends to its own history later
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        return _FakeStream(self._chunks, self._stop_reason)


class _FakeClient:
    def __init__(self, chunks=("Hel", "lo"), stop_reason="end_turn"):
        self.messages = _FakeMessages(chunks, stop_reason)
        self.beta = SimpleNamespace(messages=_FakeMessages(chunks, stop_reason))


def test_make_backend_is_offline_unless_claude_is_chosen():
    assert make_backend(SimpleNamespace(ai_provider="offline")) is None
    assert make_backend(SimpleNamespace(ai_provider="opencode")) is None
    assert isinstance(make_backend(SimpleNamespace(ai_provider="claude")), ClaudeBackend)


def test_resolve_model_defaults_to_claude():
    assert resolve_model("") == DEFAULT_CLAUDE_MODEL
    assert resolve_model("opencode-go/deepseek-v4.1-flash") == DEFAULT_CLAUDE_MODEL
    assert resolve_model("claude-sonnet-5-5") == "claude-sonnet-5-5"


def test_old_opencode_settings_load_as_offline(tmp_path: Path):
    target = tmp_path / "app_settings.json"
    target.write_text(
        json.dumps(
            {
                "ai_provider": "opencode",
                "ai_opencode_cmd": "opencode",
                "ai_model": "opencode-go/deepseek-v4.1-flash",
            }
        ),
        encoding="utf-8",
    )
    settings = AppSettings.load(target)
    assert settings.ai_provider == "offline"
    assert settings.ai_model == ""
    assert not hasattr(settings, "ai_opencode_cmd")


def test_claude_backend_streams_text_and_keeps_the_conversation():
    client = _FakeClient()
    backend = ClaudeBackend(client=client)
    chunks: list[str] = []
    reply = backend.run("First question", on_text=chunks.append)
    assert reply.error == ""
    assert reply.text == "Hello"
    assert chunks == ["Hel", "lo"]
    assert reply.session_id.startswith("claude-")
    assert reply.meta["tokens"] == {"input": 12, "output": 3}

    # Default model: beta endpoint with the server-side refusal fallback.
    first = client.beta.messages.calls[0]
    assert first["model"] == DEFAULT_CLAUDE_MODEL
    assert first["fallbacks"] == "default"
    assert "tools" not in first  # text only: Claude gets no tools
    assert first["messages"] == [{"role": "user", "content": "First question"}]

    backend.run("Follow-up", session_id=reply.session_id)
    second = client.beta.messages.calls[1]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant", "user"]
    assert second[-1]["content"] == "Follow-up"

    forget_session(reply.session_id)
    backend.run("Fresh", session_id=reply.session_id)
    assert len(client.beta.messages.calls[2]["messages"]) == 1


def test_claude_backend_without_fallback_support_uses_plain_endpoint():
    client = _FakeClient()
    reply = ClaudeBackend(client=client).run("Hi", model="claude-haiku-5-5")
    assert reply.text == "Hello"
    call = client.messages.calls[0]
    assert call["model"] == "claude-haiku-5-5"
    assert "fallbacks" not in call and "betas" not in call
    assert client.beta.messages.calls == []


def test_claude_backend_reports_refusal_as_error():
    client = _FakeClient(chunks=(), stop_reason="refusal")
    reply = ClaudeBackend(client=client).run("Hi")
    assert "declined" in reply.error


def test_claude_backend_stops_when_cancelled():
    client = _FakeClient(chunks=("a", "b", "c"))
    reply = ClaudeBackend(client=client).run("Hi", should_stop=lambda: True)
    assert reply.error == "Request cancelled."
