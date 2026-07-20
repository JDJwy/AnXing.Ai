import asyncio
from types import SimpleNamespace

from app.agents.base_agent import BaseAgent
from app.agents.state import AgentState
from core.ai_gateway.session_engine import LLMResponse


class _StubLLM:
    def __init__(self, response: LLMResponse):
        self._response = response

    def set_iteration(self, iteration: int | None) -> None:
        del iteration

    def set_log_delta_messages(self, messages) -> None:
        del messages

    def generate(self, history):
        del history
        return self._response


def _build_agent(response: LLMResponse) -> tuple[BaseAgent, dict[str, bool]]:
    agent = BaseAgent.__new__(BaseAgent)
    state = AgentState(agent_name="Root Agent", max_iterations=20)
    state.add_message("user", "task")

    executed = {"called": False}

    async def _fake_execute_actions(actions, tracer):
        del actions, tracer
        executed["called"] = True
        return False, False

    agent.state = state
    agent.llm = _StubLLM(response)
    agent.llm_config = SimpleNamespace(model_name="openai/gpt-5.2")
    agent.non_interactive = True
    agent._execute_actions = _fake_execute_actions  # type: ignore[method-assign]
    agent._log_new_message_summary = lambda: None  # type: ignore[method-assign]
    return agent, executed


def test_empty_content_with_actions_executes_tools() -> None:
    response = LLMResponse(
        content="",
        tool_invocations=[{"toolName": "wait_for_message", "args": {"timeout_seconds": 6}}],
    )
    agent, executed = _build_agent(response)

    asyncio.run(agent._process_iteration(None))

    assert executed["called"] is True
    assert len(agent.state.messages) == 1


def test_empty_content_without_actions_adds_corrective_message() -> None:
    response = LLMResponse(content="", tool_invocations=None)
    agent, executed = _build_agent(response)

    asyncio.run(agent._process_iteration(None))

    assert executed["called"] is False
    assert "You MUST NOT respond with empty messages." in agent.state.messages[-1]["content"]
    assert agent.state.context["empty_no_action_count"] == 1


def test_repeated_empty_content_without_actions_triggers_fast_fail(monkeypatch) -> None:
    # 强制空响应阈值为 3，与测试预期对齐
    monkeypatch.setattr(
        BaseAgent.__module__ + ".Config",
        type("Config", (), {"get": staticmethod(lambda name, default=None: "3" if name == "specter_empty_response_no_action_limit" else default)}),
    )
    response = LLMResponse(content="", tool_invocations=None)
    agent, _ = _build_agent(response)

    asyncio.run(agent._process_iteration(None))
    asyncio.run(agent._process_iteration(None))
    asyncio.run(agent._process_iteration(None))

    assert agent.state.completed is True
    assert agent.state.final_result is not None
    assert agent.state.final_result["success"] is False
