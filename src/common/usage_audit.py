"""Request-scoped SDK usage journal for official invoke; no prompt or answer logging."""
from __future__ import annotations

import json
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import count
from pathlib import Path
from uuid import uuid4

_LOCK = threading.Lock()
_ACTIVE: ContextVar[Audit | None] = ContextVar("usage_audit", default=None)
_PHASE: ContextVar[str | None] = ContextVar("usage_phase", default=None)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _string(value) -> str | None:
    return value if isinstance(value, str) and value else None


def _count(value) -> bool:
    return type(value) is int and value >= 0


def _raw_usage(response) -> tuple[dict | None, str | None]:
    usage = getattr(response, "usage", None)
    if usage is None:
        return None, "provider_usage_missing"
    try:
        if callable(getattr(usage, "model_dump", None)):
            raw = usage.model_dump(mode="json", exclude_unset=True)
        elif isinstance(usage, dict):
            raw = usage
        else:
            raw = vars(usage)
        # Preserve all provided usage fields, not a reconstructed token summary.
        raw = json.loads(json.dumps(raw, allow_nan=False))
        if not isinstance(raw, dict):
            return None, "usage_not_object"
        return raw, None
    except (TypeError, ValueError, AttributeError):
        return None, "usage_serialization_failed"


def _usage_reason(stage: str, raw: dict | None) -> str | None:
    if raw is None:
        return "provider_usage_missing"
    fields = ("prompt_tokens", "total_tokens") if stage == "embedding" else (
        "prompt_tokens", "completion_tokens", "total_tokens"
    )
    if not all(_count(raw.get(k)) for k in fields):
        return "invalid_or_missing_token_fields"
    if stage == "embedding":
        if raw["total_tokens"] < raw["prompt_tokens"]:
            return "invalid_provider_total"
    elif raw["prompt_tokens"] + raw["completion_tokens"] != raw["total_tokens"]:
        return "invalid_provider_total"
    return None


@dataclass
class Audit:
    path: Path
    request_id: str | None
    store: Callable[[list[dict]], None] | None = None  # 있으면 파일 대신 모아 두었다가 끝에 한 번 넘긴다
    pending: list[dict] = field(default_factory=list)
    invocation_id: str = field(default_factory=lambda: uuid4().hex)
    calls: list[dict] = field(default_factory=list)
    ordinals: Iterator[int] = field(default_factory=lambda: count(1))
    write_errors: int = 0
    reported: tuple[int, int] | None = None
    outcome: str = "request_interrupted"

    def emit(self, event: str, **payload) -> None:
        from src.retrieval.telemetry import span

        row = {"version": 1, "event": event, "ts": _now(),
               "invocation_id": self.invocation_id, "request_id": self.request_id, **payload}
        try:
            with span("usage_audit_io"):
                line = json.dumps(row, ensure_ascii=False, allow_nan=False)
                if self.store is not None:
                    self.pending.append(json.loads(line))
                    return
                with _LOCK:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    with self.path.open("a", encoding="utf-8") as f:
                        f.write(line + "\n")
        except (OSError, TypeError, ValueError) as exc:
            self.write_errors += 1
            print(f"[usage_audit] write failed: {type(exc).__name__}", file=sys.stderr)

    def flush(self) -> None:
        """store 모드: 모아 둔 이벤트를 한 번에 넘긴다. 실패해도 예외를 내지 않는다 (응답이 우선)."""
        if self.store is None or not self.pending:
            return
        rows, self.pending = self.pending, []
        try:
            from src.retrieval.telemetry import span

            with span("usage_audit_io"):
                self.store(rows)
        except Exception as exc:  # noqa: BLE001 - 기록 실패가 Runner 응답을 막으면 안 된다
            self.write_errors += 1
            print(f"[usage_audit] store failed: {type(exc).__name__}", file=sys.stderr)

    def reconcile(self, input_tokens: int, output_tokens: int) -> None:
        self.reported = (input_tokens, output_tokens)
        self.outcome = "pipeline_returned"

    def summary(self) -> dict:
        llm = [c for c in self.calls if c["stage"] != "embedding"]
        embedding = [c for c in self.calls if c["stage"] == "embedding"]
        known = [c["raw_usage"] for c in llm if c["missing_reason"] is None]
        embed_known = [c["raw_usage"] for c in embedding if c["missing_reason"] is None]
        llm_complete = len(known) == len(llm)
        embedding_complete = len(embed_known) == len(embedding)
        sums = (sum(u["prompt_tokens"] for u in known), sum(u["completion_tokens"] for u in known))
        reasoning = [details["reasoning_tokens"] for u in known
                     if isinstance(details := u.get("completion_tokens_details"), dict)
                     and _count(details.get("reasoning_tokens"))
                     and details["reasoning_tokens"] <= u["completion_tokens"]]
        match = sums == self.reported if llm_complete and self.reported is not None else None
        complete = (llm_complete and embedding_complete and match is True and not self.write_errors
                    and self.outcome == "pipeline_returned")
        return {
            "outcome": self.outcome,
            "audit_complete": complete,
            "llm_calls": len(llm), "embedding_calls": len(embedding),
            "llm_missing": len(llm) - len(known), "embedding_missing": len(embedding) - len(embed_known),
            "known_llm_input_tokens": sums[0], "known_llm_output_tokens": sums[1],
            # This is a subset of completion_tokens. Missing provider detail stays unknown.
            "llm_reasoning_tokens": sum(reasoning) if len(reasoning) == len(llm) else None,
            "llm_total_tokens": sum(sums) if llm_complete else None,
            "embedding_total_tokens": sum(u["total_tokens"] for u in embed_known) if embedding_complete else None,
            "reported_input_tokens": self.reported[0] if self.reported is not None else None,
            "reported_output_tokens": self.reported[1] if self.reported is not None else None,
            "llm_totals_match": match, "journal_write_errors": self.write_errors,
        }


@contextmanager
def capture(request_id: str | None, *, path: Path,
            store: Callable[[list[dict]], None] | None = None) -> Iterator[Audit]:
    """store가 없으면 이벤트마다 path(JSONL)에 한 줄씩 (PC·VM 기본).
    store가 있으면 파일을 쓰지 않고 요청이 끝날 때 이벤트 전부를 store(rows)로 한 번 넘긴다 (Vercel → Supabase)."""
    audit = Audit(path, request_id, store)
    token = _ACTIVE.set(audit)
    phase_token = _PHASE.set(None)
    try:
        audit.emit("request_started")
        yield audit
    finally:
        try:
            audit.emit("request_finished", **audit.summary())
            audit.flush()
        finally:
            _PHASE.reset(phase_token)
            _ACTIVE.reset(token)


def current_phase() -> str | None:
    return _PHASE.get()


@contextmanager
def phase(name: str, *, default: bool = False) -> Iterator[None]:
    token = _PHASE.set((_PHASE.get() or name) if default else name)
    try:
        yield
    finally:
        _PHASE.reset(token)


def call[**P, T](stage: str, fn: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> T:
    """Observe an SDK create call without changing arguments, result or exception."""
    return _call(stage, fn, args, kwargs)


def generation_call(fn, *, rendered_context: str, rendered_prompt: str, chunk_ids,
                    policy: str, compressed: bool | None, phase_name: str, **kwargs):
    """Explicit integration hook; one actual prompt and one SDK dispatch share an ID.

    Does not log the raw prompt, context or answer. Existing call() users are unchanged.
    """
    from src.retrieval.telemetry import CONTEXT_PHASES

    if (not isinstance(phase_name, str) or phase_name not in CONTEXT_PHASES
            or not isinstance(policy, str) or not policy):
        raise ValueError("invalid generation phase or policy")
    if compressed is not None and type(compressed) is not bool:
        raise ValueError("invalid compression flag")
    if isinstance(chunk_ids, (str, bytes)):
        raise ValueError("invalid generation Context IDs")
    ids = list(chunk_ids)
    if not all(isinstance(cid, str) and cid for cid in ids) or len(set(ids)) != len(ids):
        raise ValueError("invalid generation Context IDs")
    if (not isinstance(rendered_context, str) or not isinstance(rendered_prompt, str)
            or not rendered_prompt or (ids and not rendered_context)
            or rendered_context not in rendered_prompt):
        raise ValueError("observed Context is not in the actual rendered prompt")
    if "messages" in kwargs:
        raise ValueError("messages must come from the observed rendered prompt")
    context = {"rendered_context": rendered_context, "rendered_prompt": rendered_prompt,
               "chunk_ids": ids, "policy": policy, "compressed": compressed}
    with phase(phase_name):
        return _call("generation", fn, (), {**kwargs, "messages": [
            {"role": "user", "content": rendered_prompt}]}, context=context)


def _call(stage, fn, args, kwargs, *, context=None):
    audit = _ACTIVE.get()
    if audit is None:
        return fn(*args, **kwargs)
    call_id = uuid4().hex
    common = {"call_id": call_id, "stage": stage, "phase": _PHASE.get(),
              "sdk_ordinal": next(audit.ordinals),
              "requested_model": _string(kwargs.get("model")), "started_at": _now()}
    if stage == "generation":
        common["generation_options"] = {key: kwargs[key] for key in
                                        ("max_completion_tokens", "reasoning_effort", "temperature")
                                        if key in kwargs}
    if context is not None:
        from src.retrieval.telemetry import record_context_attempt

        observed = record_context_attempt(phase=_PHASE.get(), ordinal=common["sdk_ordinal"],
                                          binding={"invocation_id": audit.invocation_id,
                                                   "call_id": call_id}, **context)
        if observed is not None:
            common["context_dispatch"] = observed
    audit.emit("call_started", **common)
    started = time.monotonic_ns()
    response = None
    error = None
    try:
        from src.retrieval.telemetry import span

        with span(f"sdk:{_PHASE.get() or stage}"):
            response = fn(*args, **kwargs)
        return response
    except BaseException as exc:
        error = exc
        raise
    finally:
        latency = (time.monotonic_ns() - started) / 1_000_000
        if error is None:
            raw, reason = _raw_usage(response)
            reason = reason or _usage_reason(stage, raw)
            provider_id = _string(getattr(response, "_request_id", None)) or _string(
                getattr(response, "request_id", None))
        else:
            raw, reason = None, f"sdk_exception:{type(error).__name__}"
            provider_id = _string(getattr(error, "request_id", None))
        record = {**common, "finished_at": _now(), "latency_ms": round(latency, 3),
                  "sdk_outcome": "success" if error is None else "failure",
                  "sdk_internal_retries": None,
                  "service_tier": _string(getattr(response, "service_tier", None)),
                  "provider_request_id": provider_id,
                  "request_id_source": "provider" if provider_id else "internal_call_id",
                  "response_id": _string(getattr(response, "id", None)),
                  "response_model": _string(getattr(response, "model", None)),
                  "raw_usage": raw, "missing_reason": reason}
        audit.calls.append(record)
        audit.emit("call_finished", **record)
