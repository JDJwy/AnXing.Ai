from __future__ import annotations

import queue

from app.agents.state import AgentState
from app.specter_sourcecode_engine import interaction as interaction_module
from app.specter_sourcecode_engine.interaction import InteractionRuntime, clear_agent_runtime_state
from app.specter_sourcecode_engine.models import (
    CANONICAL_ENGINE_TYPE,
    TaskControlMessage,
    TaskScanMessage,
)


class RecordingEmitter:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def publish(self, *, event_type: str, payload: dict) -> None:
        self.events.append((event_type, payload))


def _build_control_message(
    *,
    command: str = "user_message",
    content: str = "请解释这个风险",
    target_agent_id: str | None = None,
) -> TaskControlMessage:
    payload = {
        "message_id": "msg-1",
        "command": command,
        "task_id": "task-1",
        "session_id": "session-1",
        "execution_id": "exec-1",
        "engine_type": CANONICAL_ENGINE_TYPE,
        "created_at": "2026-05-26T10:00:00Z",
    }
    if content:
        payload["content"] = content
    if target_agent_id:
        payload["target_agent_id"] = target_agent_id
    return TaskControlMessage.from_raw(payload)


def _build_task_message(*, execution_id: str) -> TaskScanMessage:
    return TaskScanMessage.from_raw(
        {
            "message_id": "scan-msg-1",
            "task_id": "task-1",
            "session_id": "session-1",
            "execution_id": execution_id,
            "engine_type": CANONICAL_ENGINE_TYPE,
            "input": {
                "download_url": "https://example.com/source.zip",
                "sha256": "",
            },
            "callback": {
                "exchange": "engine.event.exchange",
                "routing_key": "event.specter_sourcecode_agent_engine",
            },
            "artifacts": [],
            "engine_config": {
                "llm": {
                    "model_name": "openai/gpt-5",
                    "api_key": "secret",
                    "api_base": "https://example.com/v1",
                    "timeout_sec": 30,
                }
            },
        }
    )


def _register_agent(*, completed: bool = False) -> AgentState:
    from core.capability_hub.collab.agent_graph import graph_actions

    state = AgentState(agent_name="Root Agent", task="检查鉴权逻辑")
    state.completed = completed
    graph_actions._root_agent_id = state.agent_id
    graph_actions._agent_states[state.agent_id] = state
    graph_actions._agent_messages[state.agent_id] = []
    graph_actions._agent_graph["nodes"][state.agent_id] = {
        "id": state.agent_id,
        "name": state.agent_name,
        "task": state.task,
        "status": "completed" if completed else "running",
        "parent_id": None,
    }
    return state


def _build_runtime(
    *,
    emitter: RecordingEmitter | None = None,
    task_message: TaskScanMessage | None = None,
) -> InteractionRuntime:
    return InteractionRuntime(
        task_message=task_message or _build_task_message(execution_id="exec-1"),
        control_queue=queue.Queue(),
        status_queue=queue.Queue(),
        emitter=emitter or RecordingEmitter(),
        poll_interval_sec=0.1,
    )


def test_user_message_is_injected_into_running_root_agent() -> None:
    clear_agent_runtime_state()
    try:
        state = _register_agent(completed=False)
        runtime = _build_runtime()

        runtime._handle_control_message(
            _build_control_message(content="补充关注 token 刷新逻辑")
        )

        from core.capability_hub.collab.agent_graph import graph_actions

        queued_messages = graph_actions._agent_messages[state.agent_id]
        assert queued_messages[0]["content"] == "补充关注 token 刷新逻辑"
        assert queued_messages[0]["read"] is False
    finally:
        clear_agent_runtime_state()


def test_user_message_with_null_target_agent_id_routes_to_running_root_agent() -> None:
    clear_agent_runtime_state()
    try:
        state = _register_agent(completed=False)
        runtime = _build_runtime()

        runtime._handle_control_message(
            TaskControlMessage.from_raw(
                {
                    "message_id": "msg-1",
                    "command": "user_message",
                    "task_id": "task-1",
                    "session_id": "session-1",
                    "execution_id": "exec-1",
                    "engine_type": CANONICAL_ENGINE_TYPE,
                    "target_agent_id": None,
                    "content": "你是谁",
                    "created_at": "2026-05-26T10:00:00Z",
                }
            )
        )

        from core.capability_hub.collab.agent_graph import graph_actions

        queued_messages = graph_actions._agent_messages[state.agent_id]
        assert queued_messages[0]["to"] == state.agent_id
        assert queued_messages[0]["content"] == "你是谁"
    finally:
        clear_agent_runtime_state()


def test_completed_agent_user_message_uses_readonly_followup(monkeypatch) -> None:
    clear_agent_runtime_state()
    try:
        state = _register_agent(completed=True)
        emitter = RecordingEmitter()
        runtime = _build_runtime(emitter=emitter)

        def fake_generate_readonly_response(
            *,
            state,
            user_question,
            llm_env_overrides=None,
        ) -> str:
            assert state is not None
            assert llm_env_overrides["SPECTER_LLM"] == "openai/gpt-5"
            return f"只读回答:{user_question}"

        monkeypatch.setattr(
            interaction_module,
            "_generate_readonly_response",
            fake_generate_readonly_response,
        )

        runtime._handle_control_message(_build_control_message(target_agent_id=state.agent_id))

        assert emitter.events == [
            (
                "agent_message",
                {
                    "agent_id": state.agent_id,
                    "agent_name": "Root Agent",
                    "role": "assistant",
                    "content": "只读回答:请解释这个风险",
                    "mode": "readonly_followup",
                    "source_user_message_id": "msg-1",
                },
            )
        ]
        assert state.messages[-1]["content"] == "只读回答:请解释这个风险"
    finally:
        clear_agent_runtime_state()


def test_readonly_completion_args_do_not_include_tools(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_config_get(name: str) -> str | None:
        values = {
            "specter_llm": "openai/test-model",
            "llm_timeout": "30",
        }
        return values.get(name)

    class FakeMessage:
        content = "这是只读回答"
        refusal = None

    class FakeChoice:
        message = FakeMessage()

    class FakeResponse:
        def __init__(self) -> None:
            self.choices = [FakeChoice()]

    def fake_call_llm_completion(completion_args: dict):
        captured["completion_args"] = completion_args
        return FakeResponse()

    def fake_supports_reasoning(*, model_name: str) -> bool:
        assert model_name == "openai/test-model"
        return False

    monkeypatch.setattr(interaction_module.Config, "get", fake_config_get)
    monkeypatch.setattr(interaction_module, "_supports_reasoning", fake_supports_reasoning)
    monkeypatch.setattr(interaction_module, "call_llm_completion", fake_call_llm_completion)

    state = AgentState(agent_name="Root Agent", task="检查鉴权逻辑")
    state.add_message("assistant", "已发现一个鉴权风险")

    response = interaction_module._generate_readonly_response(
        state=state,
        user_question="为什么这是风险？",
    )

    completion_args = captured["completion_args"]
    assert response == "这是只读回答"
    assert "tools" not in completion_args
    assert "functions" not in completion_args
    assert completion_args["messages"][0]["content"].startswith(
        "You are in read-only follow-up mode"
    )


def test_readonly_followup_reuses_task_llm_config_after_scan_env_is_restored(
    monkeypatch,
) -> None:
    clear_agent_runtime_state()
    try:
        state = _register_agent(completed=True)
        emitter = RecordingEmitter()
        task_message = _build_task_message(execution_id="exec-1")
        runtime = _build_runtime(emitter=emitter, task_message=task_message)
        captured: dict[str, object] = {}

        class FakeMessage:
            content = "这是等待态回答"
            refusal = None

        class FakeChoice:
            message = FakeMessage()

        class FakeResponse:
            def __init__(self) -> None:
                self.choices = [FakeChoice()]

        def fake_call_llm_completion(completion_args: dict):
            captured["completion_args"] = completion_args
            captured["specter_llm_during_call"] = interaction_module.os.getenv("SPECTER_LLM")
            return FakeResponse()

        monkeypatch.delenv("SPECTER_LLM", raising=False)
        monkeypatch.delenv("LLM_API_KEY", raising=False)
        monkeypatch.delenv("LLM_API_BASE", raising=False)
        monkeypatch.delenv("LLM_TIMEOUT", raising=False)

        def fake_supports_reasoning(*, model_name: str) -> bool:
            assert model_name == "openai/gpt-5"
            return False

        monkeypatch.setattr(interaction_module, "_supports_reasoning", fake_supports_reasoning)
        monkeypatch.setattr(interaction_module, "call_llm_completion", fake_call_llm_completion)

        runtime._handle_control_message(_build_control_message(target_agent_id=state.agent_id))

        completion_args = captured["completion_args"]
        assert completion_args["model"] == "openai/gpt-5"
        assert completion_args["api_key"] == "secret"
        assert completion_args["api_base"] == "https://example.com/v1"
        assert completion_args["timeout"] == 30
        assert captured["specter_llm_during_call"] == "openai/gpt-5"
        assert interaction_module.os.getenv("SPECTER_LLM") is None
        assert emitter.events[0][1]["content"] == "这是等待态回答"
    finally:
        clear_agent_runtime_state()
