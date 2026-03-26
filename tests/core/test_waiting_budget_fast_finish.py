import asyncio

from app.agents.base_agent import BaseAgent
from app.agents.iteration_budget import SharedIterationBudget
from app.agents.state import AgentState


def _build_agent(*, non_interactive: bool, parent_id: str | None, limit: int, consumed: int):
    agent = BaseAgent.__new__(BaseAgent)
    state = AgentState(agent_name="Root Agent", parent_id=parent_id, max_iterations=limit)
    state.enter_waiting_state()

    budget = SharedIterationBudget(limit=limit)
    for _ in range(consumed):
        budget.consume()

    agent.non_interactive = non_interactive
    agent.state = state
    agent.shared_iteration_budget = budget
    agent._force_stop = False

    return agent, state


def test_waiting_fast_finish_for_root_when_budget_exhausted() -> None:
    agent, state = _build_agent(non_interactive=True, parent_id=None, limit=5, consumed=5)

    assert agent._try_fast_finish_waiting_when_budget_exhausted() is True
    assert state.waiting_for_input is False
    assert state.completed is True
    assert state.final_result is not None
    assert state.final_result["success"] is True
    assert state.final_result["max_iterations"] == 5


def test_waiting_fast_finish_ignored_when_budget_still_available() -> None:
    agent, state = _build_agent(non_interactive=True, parent_id=None, limit=5, consumed=3)

    assert agent._try_fast_finish_waiting_when_budget_exhausted() is False
    assert state.waiting_for_input is True
    assert state.completed is False


def test_wait_for_input_does_not_sleep_after_fast_finish(monkeypatch) -> None:
    agent, state = _build_agent(non_interactive=True, parent_id=None, limit=3, consumed=3)

    async def _should_not_sleep(_: float) -> None:
        raise AssertionError("fast finish branch should not reach sleep")

    monkeypatch.setattr("app.agents.base_agent.asyncio.sleep", _should_not_sleep)

    asyncio.run(agent._wait_for_input())

    assert state.waiting_for_input is False
    assert state.completed is True
