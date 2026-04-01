from __future__ import annotations

from types import SimpleNamespace

from app.agents.iteration_budget import SharedIterationBudget, SharedIterationCounter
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


def test_shared_iteration_counter_increments_monotonically() -> None:
    counter = SharedIterationCounter(initial=0)

    first = counter.consume()
    second = counter.consume()
    current = counter.snapshot()

    assert first.value == 1
    assert second.value == 2
    assert current.value == 2


def test_create_agent_inherits_parent_iteration_limit_and_counter(monkeypatch) -> None:
    parent_id = "agent_parent"
    inherited_counter = SharedIterationCounter(initial=3)

    parent_agent = SimpleNamespace(
        shared_iteration_counter=inherited_counter,
        state=SimpleNamespace(max_iterations=200, agent_name="Parent Agent"),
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
        assert "shared_iteration_budget" not in config
        assert config["shared_iteration_counter"] is inherited_counter
        assert config["state"].max_iterations == 200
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


def test_create_agent_rejects_root_agent_skill() -> None:
    parent_id = "agent_parent_forbidden_skill"
    agent_state = SimpleNamespace(agent_id=parent_id, get_conversation_history=lambda: [])

    result = graph_actions.create_agent(
        agent_state=agent_state,
        task="执行代码审计",
        name="Code Recon Agent",
        skills="root_agent,code_rag",
    )

    assert result["success"] is False
    assert "root_agent" in str(result["error"])
    assert result["agent_id"] is None


def test_create_agent_filters_code_rag_when_rag_unavailable(monkeypatch) -> None:
    parent_id = "agent_parent_rag_unavailable"
    inherited_counter = SharedIterationCounter(initial=1)
    parent_agent = SimpleNamespace(
        shared_iteration_counter=inherited_counter,
        state=SimpleNamespace(max_iterations=200, agent_name="Parent Agent"),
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
            captured["skills"] = list(skills)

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

    monkeypatch.setattr(
        "core.capability_hub.collab.agent_graph.graph_actions.resolve_scan_rag_capability",
        lambda: {
            "rag_available": False,
            "rag_health_status": "disabled",
            "rag_disabled_reason": "vector_or_smoke_failed",
        },
    )
    monkeypatch.setattr("app.agents.SpecterAgent", FakeSpecterAgent)
    monkeypatch.setattr("core.ai_gateway.config.LLMConfig", FakeLLMConfig)
    monkeypatch.setattr("threading.Thread", FakeThread)

    agent_state = SimpleNamespace(agent_id=parent_id, get_conversation_history=lambda: [])
    result: dict[str, object] = {}
    try:
        result = graph_actions.create_agent(
            agent_state=agent_state,
            task="检查SQL注入",
            name="SQL Recon Agent",
            inherit_context=False,
            skills="code_rag,owasp_a03",
        )

        assert result["success"] is True
        assert captured["skills"] == ["owasp_a03"]
        rag_gate = result.get("rag_gate") if isinstance(result, dict) else None
        assert isinstance(rag_gate, dict)
        assert rag_gate.get("rag_available") is False
        assert rag_gate.get("removed_skills") == ["code_rag"]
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
