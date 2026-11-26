"""Verify Context-to-SDK provenance separately from semantic reproducibility.

Request-specific call IDs must not participate in cross-run equality. This checks
same-invocation evidence, including failed dispatches, without treating a missing
provider request ID or old uninstrumented logs as verified.
"""
from __future__ import annotations

import re
from collections import Counter

from src.retrieval.telemetry import CONTEXT_PHASES


def verify_dispatch_links(trace: dict, events: list[dict], invocation_id: str | None) -> dict:
    def result(state, reason, count=0):
        return {"state": state, "reason": reason, "linked_calls": count}

    if not invocation_id:
        return result("unmeasured", "invocation_id_missing")
    attempts = trace.get("context_attempts") if isinstance(trace, dict) else None
    generation = [e for e in events if e.get("stage") == "generation"
                  and e.get("invocation_id") == invocation_id]
    starts = [e for e in generation if e.get("event") == "call_started"]
    ends = [e for e in generation if e.get("event") == "call_finished"]
    if not attempts:
        # The caller must separately reconcile the request journal before treating
        # this result as evidence of a valid early abstention.
        if not generation and any(e.get("invocation_id") == invocation_id
                                  and e.get("event") == "request_finished"
                                  and e.get("audit_complete") is True and e.get("llm_calls") == 0
                                  for e in events):
            return result("not_applicable", "no_generation_dispatched")
        return result("unmeasured", "dispatch_trace_missing")
    if not isinstance(attempts, list) or not all(isinstance(a, dict) for a in attempts):
        return result("mismatch", "invalid_dispatch_trace")
    if any(not a.get("call_id") or not a.get("invocation_id") for a in attempts):
        return result("unmeasured", "dispatch_binding_missing")
    if any(a.get("invocation_id") != invocation_id for a in attempts):
        return result("mismatch", "invocation_mismatch")
    ids = [a["call_id"] for a in attempts]
    if not all(isinstance(cid, str) for cid in ids):
        return result("mismatch", "invalid_call_id")
    counts = Counter(ids)
    if any(not isinstance(e.get("call_id"), str) or not e["call_id"] for e in (*starts, *ends)):
        return result("mismatch", "invalid_journal_call_id")
    if (any(n != 1 for n in counts.values()) or counts != Counter(e.get("call_id") for e in starts)
            or counts != Counter(e.get("call_id") for e in ends)):
        return result("mismatch", "generation_call_set_mismatch")
    start_by_id = {e["call_id"]: e for e in starts}
    end_by_id = {e["call_id"]: e for e in ends}
    previous = 0
    for a in attempts:
        start, end = start_by_id[a["call_id"]], end_by_id[a["call_id"]]
        ordinal = a.get("ordinal")
        if (type(ordinal) is not int or ordinal <= previous or not isinstance(a.get("phase"), str)
                or a["phase"] not in CONTEXT_PHASES
                or any(not isinstance(a.get(key), str) or not re.fullmatch(r"[0-9a-f]{64}", a[key])
                       for key in ("content_sha256", "prompt_sha256"))
                or any(e.get("phase") != a["phase"] or e.get("sdk_ordinal") != ordinal
                       or e.get("context_dispatch") != a for e in (start, end))):
            return result("mismatch", "dispatch_payload_mismatch")
        previous = ordinal
        if end.get("sdk_outcome") == "success" and not end.get("provider_request_id"):
            return result("unmeasured", "provider_id_missing")
        if end.get("sdk_outcome") not in {"success", "failure"}:
            return result("unmeasured", "sdk_outcome_missing")
    return result("verified", "all_generation_dispatches_linked", len(attempts))
