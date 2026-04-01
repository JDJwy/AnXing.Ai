from __future__ import annotations

from types import SimpleNamespace

from app.agents.base_agent import BaseAgent
from core.capability_hub.collab.agent_graph import graph_actions


def test_root_agent_initializes_rag_context_and_logs_health_check(monkeypatch) -> None:
    class FakeLLM:
        def __init__(self, config, agent_name=None) -> None:  # noqa: ANN001
            self.config = config
            self.agent_name = agent_name

        def set_agent_identity(self, agent_name, agent_id) -> None:  # noqa: ANN001
            self.agent_name = agent_name
            self.agent_id = agent_id

    class FakeTracer:
        def __init__(self) -> None:
            self.scan_config = {"scan_id": "scan-1", "rag_summary": {"enabled": False}}
            self.execution_log: list[tuple[str, dict]] = []
            self._seq = 0

        def log_agent_creation(self, **kwargs) -> None:  # noqa: ANN003
            self.execution_log.append(("agent_created", kwargs))

        def log_tool_execution_start(self, **kwargs) -> int:  # noqa: ANN003
            self._seq += 1
            self.execution_log.append(("tool_start", kwargs))
            return self._seq

        def update_tool_execution(self, **kwargs) -> None:  # noqa: ANN003
            self.execution_log.append(("tool_update", kwargs))

    tracer = FakeTracer()
    monkeypatch.setattr("app.agents.base_agent.LLM", FakeLLM)
    monkeypatch.setattr(
        "app.agents.base_agent.resolve_scan_rag_capability",
        lambda: {
            "rag_available": False,
            "rag_health_status": "disabled",
            "rag_disabled_reason": "build_mode_off",
        },
    )
    monkeypatch.setattr("core.ops_signal.scan_journal.get_global_tracer", lambda: tracer)

    original_root_agent_id = graph_actions._root_agent_id
    agent = BaseAgent({"llm_config": SimpleNamespace(skills=["root_agent"]), "max_iterations": 8})
    try:
        assert agent.state.context["rag_available"] is False
        assert agent.state.context["rag_health_status"] == "disabled"
        assert agent.state.context["rag_disabled_reason"] == "build_mode_off"
        tool_starts = [entry for entry in tracer.execution_log if entry[0] == "tool_start"]
        tool_names = [entry[1].get("tool_name") for entry in tool_starts]
        assert "rag_health_check" in tool_names
    finally:
        agent_id = agent.state.agent_id
        graph_actions._agent_instances.pop(agent_id, None)
        graph_actions._running_agents.pop(agent_id, None)
        graph_actions._agent_messages.pop(agent_id, None)
        graph_actions._agent_states.pop(agent_id, None)
        graph_actions._agent_graph["nodes"].pop(agent_id, None)
        graph_actions._root_agent_id = original_root_agent_id
