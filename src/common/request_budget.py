"""Cooperative monotonic budget for one server attempt."""
from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from src.common.config import TIMEOUT_SECONDS


@dataclass(frozen=True)
class RequestBudget:
    deadline: float
    clock: Callable[[], float] = time.monotonic

    def remaining(self) -> float:
        return max(0.0, self.deadline - self.clock())

    def timeout_for(self, limit_s: float, *, reserve_s: float = 0.0, minimum_s: float = 0.0) -> float | None:
        if limit_s <= 0 or reserve_s < 0 or minimum_s < 0:
            raise ValueError("invalid call budget")
        allowed = min(limit_s, self.remaining() - reserve_s)
        return allowed if allowed > 0 and allowed >= minimum_s else None


_ACTIVE: ContextVar[RequestBudget | None] = ContextVar("request_budget", default=None)


def current() -> RequestBudget | None:
    return _ACTIVE.get()


@contextmanager
def capture(*, seconds: float = TIMEOUT_SECONDS, clock: Callable[[], float] = time.monotonic) -> Iterator[RequestBudget]:
    if seconds <= 0:
        raise ValueError("request budget must be positive")
    budget = RequestBudget(clock() + seconds, clock)
    token = _ACTIVE.set(budget)
    try:
        yield budget
    finally:
        _ACTIVE.reset(token)
