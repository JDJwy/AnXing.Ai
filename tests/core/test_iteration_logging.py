from __future__ import annotations

import logging

from app.agents.base_agent import BaseAgent
from app.agents.iteration_budget import IterationBudgetSnapshot, SharedIterationBudget
from app.agents.state import AgentState


def _build_agent(*, parent_id: str | None, agent_name: str, limit: int) -> BaseAgent:
    agent = BaseAgent.__new__(BaseAgent)
    agent.state = AgentState(agent_name=agent_name, parent_id=parent_id, max_iterations=limit)
    agent.shared_iteration_budget = SharedIterationBudget(limit=limit)
    agent.non_interactive = True
    agent._force_stop = False
    return agent


def test_root_iteration_log_contains_global_iteration_fields(caplog) -> None:
    agent = _build_agent(parent_id=None, agent_name="Root Agent", limit=300)
    agent.state.iteration = 8
    snapshot = IterationBudgetSnapshot(granted=True, limit=300, used=21, remaining=279)

    with caplog.at_level(logging.INFO):
        agent._log_iteration_entry(snapshot=snapshot)

    assert "说明=主agent进入第8轮迭代" in caplog.text
    assert "global_iteration=21" in caplog.text
    assert "global_iteration_limit=300" in caplog.text
    assert "global_iteration_remaining=279" in caplog.text


def test_child_iteration_log_contains_global_iteration_fields(caplog) -> None:
    agent = _build_agent(parent_id="agent_parent", agent_name="Sub Agent", limit=300)
    agent.state.iteration = 8
    snapshot = IterationBudgetSnapshot(granted=True, limit=300, used=21, remaining=279)

    with caplog.at_level(logging.INFO):
        agent._log_iteration_entry(snapshot=snapshot)

    assert "说明=子agent进入第8轮迭代" in caplog.text
    assert "agent_name=Sub Agent" in caplog.text
    assert "global_iteration=21" in caplog.text
    assert "global_iteration_limit=300" in caplog.text
    assert "global_iteration_remaining=279" in caplog.text


def test_budget_exhausted_log_contains_used_and_remaining(caplog) -> None:
    agent = _build_agent(parent_id=None, agent_name="Root Agent", limit=3)
    for _ in range(3):
        agent.shared_iteration_budget.consume()

    with caplog.at_level(logging.INFO):
        snapshot = agent._consume_shared_iteration_budget(tracer=None)

    assert snapshot.granted is False
    assert "事件=agent_iteration_budget_exhausted" in caplog.text
    assert "limit=3" in caplog.text
    assert "used=3" in caplog.text
    assert "remaining=0" in caplog.text


def test_waiting_budget_exhausted_log_contains_used_and_remaining(caplog) -> None:
    agent = _build_agent(parent_id=None, agent_name="Root Agent", limit=5)
    agent.state.enter_waiting_state()
    for _ in range(5):
        agent.shared_iteration_budget.consume()

    with caplog.at_level(logging.INFO):
        assert agent._try_fast_finish_waiting_when_budget_exhausted() is True

    assert "事件=agent_waiting_budget_exhausted" in caplog.text
    assert "limit=5" in caplog.text
    assert "used=5" in caplog.text
    assert "remaining=0" in caplog.text
