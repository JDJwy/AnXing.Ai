from __future__ import annotations

from dataclasses import dataclass
from threading import Lock


@dataclass(frozen=True)
class IterationBudgetSnapshot:
    granted: bool
    limit: int
    used: int
    remaining: int


class SharedIterationBudget:
    def __init__(self, *, limit: int) -> None:
        normalized_limit = int(limit)
        if normalized_limit <= 0:
            normalized_limit = 1
        self._limit = normalized_limit
        self._used = 0
        self._lock = Lock()

    @property
    def limit(self) -> int:
        return self._limit

    def consume(self) -> IterationBudgetSnapshot:
        with self._lock:
            if self._used >= self._limit:
                return IterationBudgetSnapshot(
                    granted=False,
                    limit=self._limit,
                    used=self._used,
                    remaining=0,
                )
            self._used += 1
            return IterationBudgetSnapshot(
                granted=True,
                limit=self._limit,
                used=self._used,
                remaining=self._limit - self._used,
            )

    def snapshot(self) -> IterationBudgetSnapshot:
        with self._lock:
            return IterationBudgetSnapshot(
                granted=self._used < self._limit,
                limit=self._limit,
                used=self._used,
                remaining=max(self._limit - self._used, 0),
            )


@dataclass(frozen=True)
class IterationCounterSnapshot:
    value: int


class SharedIterationCounter:
    """跨父子 agent 的累计迭代计数器，仅用于日志观测。"""

    def __init__(self, *, initial: int = 0) -> None:
        normalized_initial = int(initial)
        if normalized_initial < 0:
            normalized_initial = 0
        self._value = normalized_initial
        self._lock = Lock()

    def consume(self) -> IterationCounterSnapshot:
        with self._lock:
            self._value += 1
            return IterationCounterSnapshot(value=self._value)

    def snapshot(self) -> IterationCounterSnapshot:
        with self._lock:
            return IterationCounterSnapshot(value=self._value)
