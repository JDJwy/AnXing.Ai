from __future__ import annotations

from types import SimpleNamespace

from core.capability_hub.collab.agent_graph import graph_actions
from core.capability_hub.knowledge.skills import skill_actions


def test_load_skill_blocks_code_rag_when_rag_unavailable(monkeypatch) -> None:
    monkeypatch.setattr(
        "core.capability_hub.knowledge.skills.skill_actions.resolve_scan_rag_capability",
        lambda: {
            "rag_available": False,
            "rag_health_status": "disabled",
            "rag_disabled_reason": "vector_or_smoke_failed",
        },
    )
    agent_state = SimpleNamespace(agent_id="agent_x", context={}, update_context=lambda key, value: None)

    result = skill_actions.load_skill(agent_state=agent_state, skills="code_rag")

    assert result["success"] is False
    assert result["blocked_skills"] == ["code_rag"]
    assert "RAG 相关技能已被阻止" in str(result["error"])


def test_load_skill_filters_code_rag_and_loads_other_skills(monkeypatch) -> None:
    monkeypatch.setattr(
        "core.capability_hub.knowledge.skills.skill_actions.resolve_scan_rag_capability",
        lambda: {
            "rag_available": False,
            "rag_health_status": "disabled",
            "rag_disabled_reason": "vector_or_smoke_failed",
        },
    )

    class DummyLLM:
        def __init__(self) -> None:
            self._loaded: list[str] = []

        def add_skills(self, skill_names: list[str]) -> list[str]:
            added: list[str] = []
            for skill_name in skill_names:
                if skill_name in self._loaded:
                    continue
                self._loaded.append(skill_name)
                added.append(skill_name)
            return added

    class DummyAgentState:
        def __init__(self, agent_id: str) -> None:
            self.agent_id = agent_id
            self.context: dict[str, object] = {}

        def update_context(self, key: str, value: object) -> None:
            self.context[key] = value

    agent_id = "agent_skill_loader"
    graph_actions._agent_instances[agent_id] = SimpleNamespace(llm=DummyLLM())
    agent_state = DummyAgentState(agent_id=agent_id)
    try:
        result = skill_actions.load_skill(agent_state=agent_state, skills="code_rag,owasp_a03")
    finally:
        graph_actions._agent_instances.pop(agent_id, None)

    assert result["success"] is True
    assert result["requested_skills"] == ["owasp_a03"]
    assert result["blocked_skills"] == ["code_rag"]
    assert result["loaded_skills"] == ["owasp_a03"]
    assert "loaded_skills" in agent_state.context
