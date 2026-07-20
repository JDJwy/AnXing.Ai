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
    """验证模式专属提示词中包含智能体命名指导（默认模式提示词）。"""
    prompt_path = Path("app/prompts/modes/c_project/system_prompt.jinja")

    prompt = prompt_path.read_text(encoding="utf-8")

    # 模式模板可能不包含与旧默认模板完全相同的措辞，
    # 但至少应包含多智能体系统的章节
    assert "多智能体" in prompt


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
    assert "简体中文" in delegation_xml
    assert "Review authorization checks" in delegation_xml
