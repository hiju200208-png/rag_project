"""Request-scoped retrieval observations. No question, chunk text or secret is stored."""
from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
from typing import ParamSpec, TypeVar

P = ParamSpec("P")
T = TypeVar("T")
DIRECT_SOURCE_POLICIES = frozenset({
    "repeated_mark_procedure", "platen_cleaning", "packing_procedure", "fax_group_menus", "toner_fixing",
    "stored_fax_print", "label_feeding", "duplex_scan_cleaning",
    "typed_table", "typed_condition", "typed_derived", "source_scope", "composed_reasoning",
    "scoped_original", "requirement_bm25", "adf_copy", "duplex_scan", "paper_loading_face",
})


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
    rank_lists: list[dict] = field(default_factory=list)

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
    context_attempts: list[dict] = field(default_factory=list)
    exclusive_stages: dict[str, dict] = field(default_factory=dict)
    search_reuses: int = 0
    protected_evidence: dict | None = None
    atomic_review: dict | None = None
    generation_drafts: list[dict] = field(default_factory=list)
    claim_recovery: list[dict] = field(default_factory=list)
    prompt_budgets: list[dict] = field(default_factory=list)

    def snapshot(self) -> dict:
        result = {"version": 1, "searches": [s.snapshot() for s in self.searches]}
        if self.context is not None:
            result["context"] = self.context
        if self.context_attempts:
            result["context_attempts"] = self.context_attempts.copy()
        if self.exclusive_stages:
            result["exclusive_stages"] = self.exclusive_stages
        result["search_reuses"] = self.search_reuses
        if self.protected_evidence is not None:
            result["protected_evidence"] = self.protected_evidence
        if self.generation_drafts:
            result["generation_drafts"] = self.generation_drafts.copy()
        if self.claim_recovery:
            result["claim_recovery"] = self.claim_recovery.copy()
        if self.atomic_review is not None:
            result["atomic_review"] = self.atomic_review
        if self.prompt_budgets:
            result["prompt_budgets"] = self.prompt_budgets.copy()
        return result


_REQUEST: ContextVar[RequestTrace | None] = ContextVar("retrieval_request", default=None)
_ACTIVE: ContextVar[SearchTrace | None] = ContextVar("retrieval_search", default=None)
_FRAME: ContextVar[list | None] = ContextVar("request_timing_frame", default=None)
# Preserve actual SDK phases, not only their aggregate efficiency categories.
CONTEXT_PHASES = frozenset({"initial", "empty_retry", "grounding_retry", "correction",
                            "reconfirm", "abstain_recheck", "abstention_recheck"})


def record_context_attempt(*, phase: str, ordinal: int, chunk_ids, rendered_context: str,
                           rendered_prompt: str, policy: str, compressed: bool | None,
                           binding: dict | None = None) -> dict | None:
    """Integration hook at actual SDK dispatch. No text is persisted."""
    trace = _REQUEST.get()
    if trace is None:
        return
    if (phase not in CONTEXT_PHASES or type(ordinal) is not int or ordinal < 1 or not policy
            or trace.context_attempts and ordinal <= trace.context_attempts[-1]["ordinal"]):
        raise ValueError("invalid or unordered Context attempt")
    entry = {
        "phase": phase, "ordinal": ordinal, "chunk_ids": list(chunk_ids),
        "content_sha256": hashlib.sha256(rendered_context.encode("utf-8")).hexdigest(),
        "prompt_sha256": hashlib.sha256(rendered_prompt.encode("utf-8")).hexdigest(),
        "policy": policy, "compressed": compressed,
    }
    if binding is not None:
        if (set(binding) != {"invocation_id", "call_id"}
                or not all(isinstance(value, str) and value for value in binding.values())):
            raise ValueError("invalid SDK Context binding")
        entry.update(binding)
    trace.context_attempts.append(entry)
    return entry.copy()


def structural_context_valid(ranked_ids, selected_ids, *, policy: str, additions,
                             fingerprint: str | None) -> bool:
    """Validate observed direct-link provenance shape; PDF truth is checked at bundle preparation."""
    external = set(selected_ids) - set(ranked_ids)
    if not external:
        return not additions
    if (policy != "verified_conditional" or not isinstance(fingerprint, str)
            or not re.fullmatch(r"[0-9a-f]{64}", fingerprint) or not isinstance(additions, (tuple, list))
            or not additions):
        return False
    targets = set()
    fields = {"root_chunk_id", "target_chunk_id", "root_record_id", "target_record_id"}
    for link in additions:
        if (not isinstance(link, dict) or set(link) != fields
                or not all(isinstance(v, str) and v for v in link.values())
                or link["root_chunk_id"] not in ranked_ids or link["root_chunk_id"] not in selected_ids
                or link["target_chunk_id"] not in external or link["root_record_id"] == link["target_record_id"]):
            return False
        targets.add(link["target_chunk_id"])
    return targets == external


def record_context(ranked_ids, chunks, rendered: str, *, method: str, limit: int,
                   policy: str = "baseline", fallback_reason: str | None = None,
                   structural_additions=(), structure_evidence_fingerprint: str | None = None,
                   direct_sources=()) -> None:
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
        selected = [chunk.chunk_id for chunk in chunks]
        if direct_sources:
            outside = {c.chunk_id: c for c in chunks if c.chunk_id not in ranked_ids[:20]}
            if (policy not in DIRECT_SOURCE_POLICIES or structural_additions
                    or (policy == "scoped_original" and not structure_evidence_fingerprint)
                    or len(direct_sources) != len(outside)
                    or {v.get("chunk_id") for v in direct_sources} != set(outside)
                    or any(v != {"chunk_id": cid, "document_id": outside[cid].document_id,
                                 "pdf_page": outside[cid].pdf_page,
                                 "sha256": hashlib.sha256(outside[cid].model_dump_json().encode()).hexdigest()}
                           for v in direct_sources for cid in (v["chunk_id"],))):
                raise ValueError("invalid direct source provenance")
        elif ((policy != "baseline" or structural_additions)
                and not structural_context_valid(ranked_ids[:20], selected, policy=policy,
                                                 additions=structural_additions,
                                                 fingerprint=structure_evidence_fingerprint)):
            raise ValueError("invalid structural Context provenance")
        trace.context = {
            "policy": policy,
            "method": method,
            "chunk_limit": limit,
            "top5": list(ranked_ids[:5]),
            "top20": list(ranked_ids[:20]),
            "chunk_ids": selected,
            "content_sha256": hashlib.sha256(rendered.encode("utf-8")).hexdigest(),
            "fallback_reason": fallback_reason,
            "settings": {"retrieval_base": base, "retrieval_options": settings,
                         "index_backend": VECTOR_STORE["backend"], "model": GENERATION["model"],
                         "embedding_model": EMBEDDING["model"], "prompt_version": GENERATION["prompt_version"]},
        }
        if direct_sources:
            trace.context["direct_sources"] = [dict(x) for x in direct_sources]
        if policy == "scoped_original":
            trace.context["structure_evidence_fingerprint"] = structure_evidence_fingerprint
        if structural_additions:
            trace.context["structural_additions"] = [dict(link) for link in structural_additions]
            trace.context["structure_evidence_fingerprint"] = structure_evidence_fingerprint



def record_prompt_budget(result: dict) -> None:
    trace = _REQUEST.get()
    if trace is not None:
        trace.prompt_budgets.append(dict(result))


def record_protected_evidence(protected_ids, cited_ids) -> None:
    """Selection is not citation coverage. Never add an unclaimed citation."""
    trace = _REQUEST.get()
    if trace is not None:
        required = tuple(dict.fromkeys(protected_ids))
        actual = set(cited_ids)
        trace.protected_evidence = {"required_ids": list(required),
                                    "missing_cited_ids": [cid for cid in required if cid not in actual]}

def record_generation_draft(phase: str, raw: str, normalized: str, *, insufficient: bool) -> None:
    trace = _REQUEST.get()
    if trace is not None:
        trace.generation_drafts.append({"phase": phase,
            "raw_reply_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
            "normalized_reply_sha256": hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
            "insufficient_marker": insufficient})


def record_claim_recovery(result: dict) -> None:
    trace = _REQUEST.get()
    if trace is not None:
        trace.claim_recovery.append(dict(result))


def record_atomic_review(result: dict) -> None:
    trace = _REQUEST.get()
    if trace is not None:
        trace.atomic_review = result


@contextmanager
def capture() -> Iterator[RequestTrace]:
    """Isolate requests, including concurrent worker threads and nested captures."""
    trace = RequestTrace()
    token = _REQUEST.set(trace)
    active = _ACTIVE.set(None)
    frame = _FRAME.set(None)
    try:
        yield trace
    finally:
        _FRAME.reset(frame)
        _ACTIVE.reset(active)
        _REQUEST.reset(token)


@contextmanager
def span(stage: str) -> Iterator[None]:
    request = _REQUEST.get()
    if request is None:
        yield
        return
    parent = _FRAME.get()
    child_time = [0.0]
    token = _FRAME.set(child_time)
    start = time.perf_counter()
    stat = request.exclusive_stages.setdefault(stage, {"calls": 0, "errors": 0, "ms": 0.0})
    stat["calls"] += 1
    try:
        yield
    except BaseException:
        stat["errors"] += 1
        raise
    finally:
        elapsed = time.perf_counter() - start
        stat["ms"] += max(0.0, elapsed - child_time[0]) * 1000
        if parent is not None:
            parent[0] += elapsed
        _FRAME.reset(token)


def search_reuse() -> None:
    if (trace := _REQUEST.get()) is not None:
        trace.search_reuses += 1


def _rank_list(stage, args, kwargs, result) -> dict:
    row = {"stage": stage, "top20": [cid for cid, _ in result[:20]], "k": kwargs.get("k")}
    if stage in {"bm25", "bm25_spec"}:
        row["query_sha256"] = hashlib.sha256(args[0].encode()).hexdigest()
        allowed = kwargs.get("allowed")
        row["scope_count"] = len(allowed) if allowed is not None else None
        row["scope_sha256"] = hashlib.sha256("\n".join(sorted(allowed)).encode()).hexdigest() if allowed else None
    if stage == "vector":
        row["models"] = kwargs.get("models")
    return row


def observe[**P, T](stage: str, fn: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    """Measure a call without changing its result, arguments or exception."""
    trace = _ACTIVE.get()
    if trace is None:
        with span(stage):
            return fn(*args, **kwargs)
    stat = trace.stages.setdefault(stage, {"calls": 0, "errors": 0, "ms": 0.0})
    stat["calls"] += 1
    start = time.perf_counter()
    try:
        with span(stage):
            result = fn(*args, **kwargs)
        if (stage in {"bm25", "bm25_spec", "vector", "rrf"} and isinstance(result, list)
                and all(isinstance(hit, (list, tuple)) and len(hit) == 2 for hit in result)
                and (stage not in {"bm25", "bm25_spec"} or args and isinstance(args[0], str))):
            trace.rank_lists.append(_rank_list(stage, args, kwargs, result))
        return result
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
