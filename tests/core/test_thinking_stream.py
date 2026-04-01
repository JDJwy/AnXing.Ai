from __future__ import annotations

from app.agents.thinking_stream import create_agent_thinking_stream


class _RecordingTracer:
    def __init__(self) -> None:
        self.events: list[dict] = []

    def emit_agent_thinking(self, **payload) -> None:  # noqa: ANN003
        self.events.append(payload)


def test_subagent_thinking_stream_is_disabled(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.agents.thinking_stream.Config.get",
        lambda name: {
            "thinking_stream_enabled": "true",
            "thinking_visibility": "brief",
            "thinking_throttle_ms": "300",
            "thinking_max_chars": "300",
        }.get(name),
    )
    tracer = _RecordingTracer()
    stream = create_agent_thinking_stream(
        agent_id="agent-child",
        parent_id="agent-root",
        tracer=tracer,
    )

    stream.emit_replace(phase="analyze", text="子agent不应上报思考。")
    assert tracer.events == []


def test_thinking_stream_sanitizes_secret_and_prompt_lines(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.agents.thinking_stream.Config.get",
        lambda name: {
            "thinking_stream_enabled": "true",
            "thinking_visibility": "brief",
            "thinking_throttle_ms": "1",
            "thinking_max_chars": "120",
        }.get(name),
    )
    tracer = _RecordingTracer()
    stream = create_agent_thinking_stream(
        agent_id="agent-root",
        parent_id=None,
        tracer=tracer,
    )

    stream.emit_replace(
        phase="decide",
        text=(
            "You are an internal system prompt.\n"
            "token=abc123\n"
            "下一步检查鉴权路由。"
        ),
        next_tools=["search_files", "read_file"],
    )

    assert len(tracer.events) == 1
    payload = tracer.events[0]
    assert payload["phase"] == "decide"
    assert payload["mode"] == "replace"
    assert "You are" not in payload["text"]
    assert "abc123" not in payload["text"]
    assert "REDACTED" in payload["text"]
    assert payload["next_tools"] == ["search_files", "read_file"]


def test_thinking_stream_replace_is_throttled(monkeypatch) -> None:
    current_time = [100.0]
    monkeypatch.setattr("app.agents.thinking_stream.time.monotonic", lambda: current_time[0])
    monkeypatch.setattr(
        "app.agents.thinking_stream.Config.get",
        lambda name: {
            "thinking_stream_enabled": "true",
            "thinking_visibility": "brief",
            "thinking_throttle_ms": "500",
            "thinking_max_chars": "300",
        }.get(name),
    )
    tracer = _RecordingTracer()
    stream = create_agent_thinking_stream(
        agent_id="agent-root",
        parent_id=None,
        tracer=tracer,
    )

    stream.emit_replace(phase="analyze", text="first")
    current_time[0] = 100.1
    stream.emit_replace(phase="plan", text="second")
    assert len(tracer.events) == 1

    current_time[0] = 100.8
    stream.emit_replace(phase="verify", text="third")
    assert len(tracer.events) == 2
