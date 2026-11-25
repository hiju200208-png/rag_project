"""Request-scoped retrieval observations. No question, chunk text or secret is stored."""
from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
from typing import ParamSpec, TypeVar

P = ParamSpec("P")
T = TypeVar("T")


@dataclass
class SearchTrace:
    method: str
    base: str | None = None
    status: str = "running"
    latency_ms: float = 0.0
    stages: dict[str, dict] = field(default_factory=dict)
    embedding_reuses: int = 0
    embedding_tokens: int = 0
    embedding_usage_reports: int = 0
    rerank_status: str = "not_attempted"
    rerank_reason: str | None = None
    rerank_latency_ms: float | None = None
    rerank_tokens: dict | None = None
    recovery_reason: str | None = None
    recovery_searches: int | None = None
    context_k: int | None = None
    candidate_count: int | None = None

    def snapshot(self) -> dict:
        from dataclasses import asdict

        d = asdict(self)
        d["latency_ms"] = round(self.latency_ms, 3)
        d["stages"] = {k: {**v, "ms": round(v["ms"], 3)} for k, v in self.stages.items()}
        # No provider usage report is different from zero tokens.
        d["embedding_tokens"] = self.embedding_tokens if self.embedding_usage_reports else None
        return d


@dataclass
class RequestTrace:
    searches: list[SearchTrace] = field(default_factory=list)
    context: dict | None = None

    def snapshot(self) -> dict:
        result = {"version": 1, "searches": [s.snapshot() for s in self.searches]}
        if self.context is not None:
            result["context"] = self.context
        return result


_REQUEST: ContextVar[RequestTrace | None] = ContextVar("retrieval_request", default=None)
_ACTIVE: ContextVar[SearchTrace | None] = ContextVar("retrieval_search", default=None)


def record_context(ranked_ids, chunks, rendered: str, *, method: str, limit: int) -> None:
    """Record the initial context actually passed to the prompt formatter."""
    trace = _REQUEST.get()
    if trace is not None:
        from src.common.config import EMBEDDING, GENERATION, RETRIEVAL, VECTOR_STORE

        base = RETRIEVAL.get(method, {}).get("base", method)
        config = RETRIEVAL.get(base, {})
        settings = {key: config[key] for key in (
            "query_decomposition", "adaptive_retrieval", "family_comparison_scope",
            "procedure_first_step", "procedure_next_step",
        ) if key in config}
        trace.context = {
            "policy": "baseline",
            "method": method,
            "chunk_limit": limit,
            "top5": list(ranked_ids[:5]),
            "top20": list(ranked_ids[:20]),
            "chunk_ids": [chunk.chunk_id for chunk in chunks],
            "content_sha256": hashlib.sha256(rendered.encode("utf-8")).hexdigest(),
            "fallback_reason": None,
            "settings": {"retrieval_base": base, "retrieval_options": settings,
                         "index_backend": VECTOR_STORE["backend"], "model": GENERATION["model"],
                         "embedding_model": EMBEDDING["model"], "prompt_version": GENERATION["prompt_version"]},
        }


@contextmanager
def capture() -> Iterator[RequestTrace]:
    """Isolate requests, including concurrent worker threads and nested captures."""
    trace = RequestTrace()
    token = _REQUEST.set(trace)
    active = _ACTIVE.set(None)
    try:
        yield trace
    finally:
        _ACTIVE.reset(active)
        _REQUEST.reset(token)


def observe[**P, T](stage: str, fn: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    """Measure a call without changing its result, arguments or exception."""
    trace = _ACTIVE.get()
    if trace is None:
        return fn(*args, **kwargs)
    stat = trace.stages.setdefault(stage, {"calls": 0, "errors": 0, "ms": 0.0})
    stat["calls"] += 1
    start = time.perf_counter()
    try:
        return fn(*args, **kwargs)
    except BaseException:
        stat["errors"] += 1
        raise
    finally:
        stat["ms"] += (time.perf_counter() - start) * 1000


def base_method(method: str) -> None:
    trace = _ACTIVE.get()
    if trace is not None:
        trace.base = method


def embedding_reuse() -> None:
    trace = _ACTIVE.get()
    if trace is not None:
        trace.embedding_reuses += 1


def embedding_usage(response) -> None:
    trace = _ACTIVE.get()
    if trace is None:
        return
    tokens = getattr(getattr(response, "usage", None), "total_tokens", None)
    if type(tokens) is int and tokens >= 0:
        trace.embedding_tokens += tokens
        trace.embedding_usage_reports += 1


def _finish(trace: SearchTrace, outcome) -> None:
    trace.candidate_count = len(outcome.result.candidates)
    info = outcome.rerank or {}
    if info.get("skipped"):
        trace.rerank_status, trace.rerank_reason = "skipped", info["skipped"]
    elif info.get("fallback"):
        trace.rerank_status, trace.rerank_reason = "fallback", info["fallback"]
    elif info:
        trace.rerank_status = "success"
    if info:
        trace.rerank_latency_ms = info.get("latency_ms")
    trace.rerank_tokens = outcome.llm_usage.as_dict()
    recovery = getattr(outcome, "recovery", None)
    if recovery is not None:
        trace.recovery_reason, trace.recovery_searches = recovery.reason, recovery.searched
    context = getattr(outcome, "context_decision", None)
    if context is not None:
        trace.context_k = context.context_k


def trace_search[**P, T](fn: Callable[P, T]) -> Callable[P, T]:
    """Observe search_with (method is keyword-only); do not change ranking."""
    @wraps(fn)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> T:
        request = _REQUEST.get()
        if request is None:
            return fn(*args, **kwargs)
        trace = SearchTrace(method=str(kwargs.get("method", "unknown")))
        request.searches.append(trace)
        token = _ACTIVE.set(trace)
        start = time.perf_counter()
        try:
            result = fn(*args, **kwargs)
            trace.status = "ok"
            _finish(trace, result)
            return result
        except BaseException:
            trace.status = "error"
            raise
        finally:
            trace.latency_ms = (time.perf_counter() - start) * 1000
            _ACTIVE.reset(token)
    return wrapped
