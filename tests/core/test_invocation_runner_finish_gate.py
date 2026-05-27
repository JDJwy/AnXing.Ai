from __future__ import annotations

import pytest

from core.capability_hub import invocation_runner


@pytest.mark.asyncio
async def test_process_tool_invocations_stops_after_finish_tool(monkeypatch) -> None:
    executed_tools: list[str] = []

    async def fake_execute_single_tool(tool_inv, agent_state, tracer, agent_id):
        tool_name = tool_inv["toolName"]
        executed_tools.append(tool_name)
        return f"<tool_result>{tool_name}</tool_result>", [], tool_name == "finish_scan"

    monkeypatch.setattr(
        invocation_runner,
        "_execute_single_tool",
        fake_execute_single_tool,
    )
    monkeypatch.setattr(
        invocation_runner,
        "_get_tracer_and_agent_id",
        lambda _agent_state: (None, "root"),
    )

    conversation_history: list[dict] = []
    should_finish = await invocation_runner.process_tool_invocations(
        [
            {"toolName": "finish_scan", "args": {}},
            {"toolName": "str_replace_editor", "args": {"command": "view"}},
        ],
        conversation_history,
        agent_state=None,
    )

    assert should_finish is True
    assert executed_tools == ["finish_scan"]
    assert "finish_scan" in conversation_history[0]["content"]
    assert "str_replace_editor" not in conversation_history[0]["content"]
