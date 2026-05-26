from pathlib import Path
from types import SimpleNamespace

from core.capability_hub.collab.agent_graph import graph_actions


def test_create_agent_schema_guides_chinese_agent_names_and_tasks() -> None:
    schema_path = Path("core/capability_hub/collab/agent_graph/graph_actions_schema.xml")

    schema = schema_path.read_text(encoding="utf-8")

    assert "write the new agent's human-readable name" in schema
    assert "natural-language task description in Simplified Chinese" in schema
    assert "Use a concise Simplified Chinese label by default" in schema
    assert "use `智能体` instead of `代理`" in schema
    assert "Prefer `智能体` over `代理`" in schema


def test_system_prompt_guides_subagent_names_to_use_zh_intelligent_body() -> None:
    prompt_path = Path("app/prompts/system_prompt.jinja")

    prompt = prompt_path.read_text(encoding="utf-8")

    assert "When creating subagents" in prompt
    assert "use `智能体` instead of `代理`" in prompt


def test_subagent_delegation_includes_language_preference() -> None:
    state = SimpleNamespace(
        agent_name="Auth Agent",
        agent_id="agent_child",
        parent_id="agent_parent",
        task="Review authorization checks",
    )

    delegation_xml = graph_actions._build_agent_delegation_xml(
        state,
        "Root Agent",
        "started with a fresh context",
    )

    assert "<language_preference>" in delegation_xml
    assert "Prefer Simplified Chinese" in delegation_xml
    assert "Review authorization checks" in delegation_xml
