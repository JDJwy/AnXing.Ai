"""跨任务、Agent 和调用链传播的日志关联上下文。"""

from __future__ import annotations

import contextvars
from contextlib import contextmanager
from typing import Iterator


_ENGINE_TYPE = contextvars.ContextVar("specter_engine_type", default="-")
_EXECUTION_ID = contextvars.ContextVar("specter_execution_id", default="-")
_SESSION_ID = contextvars.ContextVar("specter_session_id", default="-")
_AGENT_ID = contextvars.ContextVar("specter_agent_id", default="-")
_AGENT_NAME = contextvars.ContextVar("specter_agent_name", default="-")
_PARENT_AGENT_ID = contextvars.ContextVar("specter_parent_agent_id", default="-")
_ITERATION = contextvars.ContextVar("specter_agent_iteration", default="-")
_GLOBAL_ITERATION = contextvars.ContextVar("specter_global_iteration", default="-")


@contextmanager
def task_logging_context(
    *,
    engine_type: str,
    execution_id: str = "-",
    session_id: str = "-",
) -> Iterator[None]:
    """绑定一次扫描任务的日志身份。"""
    tokens = (
        _ENGINE_TYPE.set(engine_type or "-"),
        _EXECUTION_ID.set(execution_id or "-"),
        _SESSION_ID.set(session_id or "-"),
    )
    try:
        yield
    finally:
        _SESSION_ID.reset(tokens[2])
        _EXECUTION_ID.reset(tokens[1])
        _ENGINE_TYPE.reset(tokens[0])


@contextmanager
def agent_logging_context(
    *,
    agent_id: str,
    agent_name: str,
    parent_agent_id: str | None,
) -> Iterator[None]:
    """绑定当前 Agent 身份，覆盖其 LLM 与工具调用日志。"""
    tokens = (
        _AGENT_ID.set(agent_id or "-"),
        _AGENT_NAME.set(agent_name or "-"),
        _PARENT_AGENT_ID.set(parent_agent_id or "-"),
        _ITERATION.set("-"),
        _GLOBAL_ITERATION.set("-"),
    )
    try:
        yield
    finally:
        _ITERATION.reset(tokens[3])
        _GLOBAL_ITERATION.reset(tokens[4])
        _PARENT_AGENT_ID.reset(tokens[2])
        _AGENT_NAME.reset(tokens[1])
        _AGENT_ID.reset(tokens[0])


def set_agent_logging_iteration(iteration: int | str | None) -> None:
    """更新当前 Agent 的轮次，供本轮派生协程和工具调用继承。"""
    _ITERATION.set(str(iteration) if iteration is not None else "-")


def set_global_logging_iteration(iteration: int | str | None) -> None:
    """更新跨父子 Agent 的累计总轮次。"""
    _GLOBAL_ITERATION.set(str(iteration) if iteration is not None else "-")


def get_logging_context() -> dict[str, str]:
    """取得当前上下文，供日志 Filter 和跨线程包装使用。"""
    return {
        "engine_type": _ENGINE_TYPE.get(),
        "execution_id": _EXECUTION_ID.get(),
        "session_id": _SESSION_ID.get(),
        "agent_id": _AGENT_ID.get(),
        "agent_name": _AGENT_NAME.get(),
        "parent_agent_id": _PARENT_AGENT_ID.get(),
        "iteration": _ITERATION.get(),
        "global_iteration": _GLOBAL_ITERATION.get(),
    }
