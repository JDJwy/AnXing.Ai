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

    assert "事件=agent_loop 说明=主agent进入第25轮迭代 字段=累计总轮次=137" in caplog.text


def test_sub_agent_iteration_log_contains_global_iteration(caplog) -> None:
    agent = BaseAgent.__new__(BaseAgent)
    agent.state = AgentState(agent_name="Sub Agent", parent_id="agent_parent", max_iterations=10)
    agent.state.iteration = 8
    agent.state.update_context("global_iteration", 41)

    with caplog.at_level(logging.INFO):
        agent._log_iteration_start()

    assert (
        "事件=agent_loop 说明=子agent进入第8轮迭代 字段=agent_name=Sub Agent,累计总轮次=41"
        in caplog.text
    )
