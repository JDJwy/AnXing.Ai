import logging

from app.agents.base_agent import BaseAgent
from app.agents.state import AgentState


def test_root_agent_iteration_log_contains_global_iteration(caplog) -> None:
    agent = BaseAgent.__new__(BaseAgent)
    agent.state = AgentState(agent_name="Root Agent", parent_id=None, max_iterations=10)
    agent.state.iteration = 25
    agent.state.update_context("global_iteration", 137)

    with caplog.at_level(logging.INFO):
        agent._log_iteration_start()

    record = caplog.records[-1]
    assert record.log_block_title == "Agent 新一轮迭代"
    assert record.log_block_sections == [
        ("运行状态", "Agent: 主 Agent\n当前轮次: 25\n累计总轮次: 137")
    ]


def test_sub_agent_iteration_log_contains_global_iteration(caplog) -> None:
    agent = BaseAgent.__new__(BaseAgent)
    agent.state = AgentState(agent_name="Sub Agent", parent_id="agent_parent", max_iterations=10)
    agent.state.iteration = 8
    agent.state.update_context("global_iteration", 41)

    with caplog.at_level(logging.INFO):
        agent._log_iteration_start()

    record = caplog.records[-1]
    assert record.log_block_title == "Agent 新一轮迭代"
    assert record.log_block_sections == [
        ("运行状态", "Agent: Sub Agent\n当前轮次: 8\n累计总轮次: 41")
    ]
