from __future__ import annotations

from types import SimpleNamespace

from app.agents.iteration_budget import SharedIterationBudget
from core.capability_hub.collab.agent_graph import graph_actions


def test_shared_iteration_budget_consumes_until_limit() -> None:
    budget = SharedIterationBudget(limit=3)

    first = budget.consume()
    second = budget.consume()
    third = budget.consume()
    exhausted = budget.consume()

    assert first.granted is True
    assert second.granted is True
    assert third.granted is True
    assert exhausted.granted is False
    assert exhausted.limit == 3
    assert exhausted.used == 3
    assert exhausted.remaining == 0


def test_create_agent_inherits_parent_shared_budget(monkeypatch) -> None:
    parent_id = "agent_parent"
    inherited_budget = SharedIterationBudget(limit=7)

    parent_agent = SimpleNamespace(
        shared_iteration_budget=inherited_budget,
        state=SimpleNamespace(max_iterations=200),
        llm_config=SimpleNamespace(timeout=30, scan_mode="deep"),
        non_interactive=True,
    )
    graph_actions._agent_instances[parent_id] = parent_agent

    captured: dict[str, object] = {}

    class FakeLLMConfig:
        def __init__(self, *, skills, timeout, scan_mode) -> None:  # noqa: ANN001
            self.skills = skills
            self.timeout = timeout
            self.scan_mode = scan_mode

    class FakeSpecterAgent:
        def __init__(self, config: dict) -> None:
            captured["config"] = config
            self.non_interactive = config.get("non_interactive", False)
            self.llm_config = SimpleNamespace(timeout=30, scan_mode="deep")

    class FakeThread:
        def __init__(self, *, target, args, daemon, name) -> None:  # noqa: ANN001
            captured["thread_name"] = name
            captured["thread_target"] = target
            captured["thread_args"] = args
            captured["daemon"] = daemon

        def start(self) -> None:
            captured["started"] = True

    monkeypatch.setattr("app.agents.SpecterAgent", FakeSpecterAgent)
    monkeypatch.setattr("core.ai_gateway.config.LLMConfig", FakeLLMConfig)
    monkeypatch.setattr("threading.Thread", FakeThread)

    agent_state = SimpleNamespace(agent_id=parent_id, get_conversation_history=lambda: [])
    result: dict[str, object] = {}

    try:
        result = graph_actions.create_agent(
            agent_state=agent_state,
            task="检查授权逻辑",
            name="Auth Agent",
            inherit_context=False,
        )

        assert result["success"] is True
        config = captured["config"]
        assert config["shared_iteration_budget"] is inherited_budget
        assert config["state"].max_iterations == 7
        assert config["non_interactive"] is True
        assert captured["started"] is True
    finally:
        graph_actions._agent_instances.pop(parent_id, None)
        created_agent_id = result.get("agent_id") if isinstance(result, dict) else None
        if created_agent_id:
            graph_actions._agent_instances.pop(created_agent_id, None)
            graph_actions._running_agents.pop(created_agent_id, None)
            graph_actions._agent_messages.pop(created_agent_id, None)
            graph_actions._agent_graph["nodes"].pop(created_agent_id, None)
            graph_actions._agent_graph["edges"] = [
                edge for edge in graph_actions._agent_graph["edges"] if edge.get("to") != created_agent_id
            ]
