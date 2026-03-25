from __future__ import annotations

import time
from dataclasses import dataclass
from threading import RLock


@dataclass
class RagBuildState:
    consecutive_failures: int = 0
    cooldown_until: float = 0.0
    last_reason: str | None = None
    updated_at: float = 0.0


_LOCK = RLock()
_STATE: dict[str, RagBuildState] = {}


def get_state(project_key: str) -> RagBuildState:
    with _LOCK:
        state = _STATE.get(project_key)
        if state is None:
            state = RagBuildState()
            _STATE[project_key] = state
        return state


def record_failure(
    project_key: str,
    reason: str,
    *,
    threshold: int,
    cooldown_seconds: int,
) -> RagBuildState:
    now = time.time()
    with _LOCK:
        state = get_state(project_key)
        state.consecutive_failures += 1
        state.last_reason = reason
        state.updated_at = now
        if state.consecutive_failures >= threshold and cooldown_seconds > 0:
            state.cooldown_until = now + cooldown_seconds
        _STATE[project_key] = state
        return state


def reset_failure(project_key: str) -> None:
    with _LOCK:
        state = get_state(project_key)
        state.consecutive_failures = 0
        state.cooldown_until = 0.0
        state.last_reason = None
        state.updated_at = time.time()
        _STATE[project_key] = state

