"""Synthetic, offline integration contracts. No official evaluation labels or calls."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from src.common import request_budget, usage_audit
from src.common.schemas import Chunk
from src.evaluation.dispatch_evidence import verify_dispatch_links
from src.evaluation import readiness
from src.generation.dispatch import GenerationBudgetExhausted, dispatch_chat
from src.retrieval import telemetry
from src.retrieval.context_packing import PackRequirement
from src.retrieval.corpus import chunks_fingerprint, evidence_fingerprint
from src.retrieval.reviewed_structure import record_digest
from src.retrieval.verified_context import prepare_bundle, pack_verified_conditional


class FakeClient:
    def __init__(self, calls):
        self.calls = calls
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def with_options(self, **options):
        self.calls.append(("options", options))
        return self

    def create(self, **kwargs):
        self.calls.append(("create", kwargs))
        return SimpleNamespace(usage={"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
                               model="gpt-6-luna", _request_id="provider-id")


def test_dispatch_binds_actual_sdk_payload_and_limits_timeout(tmp_path):
    events, calls = [], []
    client = FakeClient(calls)
    clock = [10.0]
    with (request_budget.capture(seconds=20, clock=lambda: clock[0]), telemetry.capture() as trace,
          usage_audit.capture("r:q", path=tmp_path / "unused", store=events.extend) as audit):
        # SDK ordinal counts embedding too, not just generation.
        usage_audit.call("embedding", lambda: SimpleNamespace(
            usage={"prompt_tokens": 2, "total_tokens": 2}, _request_id="embed-id"))
        clock[0] += 6
        for phase in ("initial", "empty_retry", "grounding_retry", "abstain_recheck"):
            dispatch_chat(client, phase=phase, chunk_ids=["row", "note"],
                          rendered_context="synthetic context", rendered_prompt=f"private prompt {phase}\nsynthetic context",
                          policy="verified_conditional", compressed=False,
                          reserve_s=2, minimum_s=1, model="gpt-6-luna")
        audit.reconcile(40, 8)
        invocation = audit.invocation_id
        snap = trace.snapshot()
    assert calls[0] == ("options", {"timeout": 12, "max_retries": 0})
    assert calls[1][1]["messages"] == [{"role": "user", "content": "private prompt initial\nsynthetic context"}]
    assert [a["ordinal"] for a in snap["context_attempts"]] == [2, 3, 4, 5]
    assert verify_dispatch_links(snap, events, invocation) == {
        "state": "verified", "reason": "all_generation_dispatches_linked", "linked_calls": 4}
    assert "private prompt" not in str(events) and "synthetic context" not in str(snap)
    # Request-specific IDs are not part of cross-run semantic equality.
    clean = readiness.context_attempts(snap["context_attempts"])
    assert clean is not None and all("call_id" not in a and "invocation_id" not in a for a in clean)
    for key in ("prompt_sha256", "call_id", "invocation_id", "ordinal"):
        tampered = deepcopy(snap)
        tampered["context_attempts"][0][key] = "bad"
        assert verify_dispatch_links(tampered, events, invocation)["state"] == "mismatch"
    assert verify_dispatch_links(snap, events[:-2], invocation)["state"] == "mismatch"
    bad = deepcopy(events)
    next(e for e in bad if e.get("stage") == "generation" and e["event"] == "call_finished")[
        "provider_request_id"] = None
    assert verify_dispatch_links(snap, bad, invocation)["state"] == "unmeasured"


def test_exhausted_budget_does_not_dispatch_or_invent_usage(tmp_path):
    calls, events = [], []
    with (request_budget.capture(seconds=1), telemetry.capture() as trace,
          usage_audit.capture("r:q", path=tmp_path / "unused", store=events.extend) as audit):
        with pytest.raises(GenerationBudgetExhausted):
            dispatch_chat(FakeClient(calls), phase="reconfirm", chunk_ids=["row"],
                          rendered_context="context", rendered_prompt="prompt\ncontext", policy="baseline",
                          compressed=None, reserve_s=1, minimum_s=1, model="gpt-6-luna")
        audit.reconcile(0, 0)
        assert "context_attempts" not in trace.snapshot()
    assert calls == [] and not any(e["event"].startswith("call_") for e in events)


def test_dispatch_rejects_context_not_present_in_actual_prompt():
    calls = []
    with pytest.raises(ValueError, match="not in the actual rendered prompt"):
        dispatch_chat(FakeClient(calls), phase="initial", chunk_ids=["row"], rendered_context="context",
                      rendered_prompt="different prompt", policy="baseline", compressed=False,
                      reserve_s=1, minimum_s=1, model="gpt-6-luna")
    assert calls == []


def test_failed_dispatch_keeps_exact_identity(tmp_path):
    events = []
    def fail(**_kwargs):
        raise TimeoutError("synthetic")
    with telemetry.capture() as trace, usage_audit.capture("r:q", path=tmp_path / "unused",
                                                         store=events.extend) as audit:
        with pytest.raises(TimeoutError):
            usage_audit.generation_call(fail, rendered_context="context", rendered_prompt="prompt\ncontext",
                                        chunk_ids=["row"], policy="baseline", compressed=None,
                                        phase_name="initial", model="gpt-6-luna")
        invocation = audit.invocation_id
    assert verify_dispatch_links(trace.snapshot(), events, invocation)["state"] == "verified"
    assert next(e for e in events if e["event"] == "call_finished")["sdk_outcome"] == "failure"


def synthetic_bundle():
    def chunk(cid, page, kind):
        return Chunk(chunk_id=cid, document_id="doc", applicable_models=["A"], source_url="https://example.test",
                     title="Synthetic", version="test", collected_at="test", pdf_page=page, chunk_type=kind,
                     text=f"synthetic {cid}")
    chunks = [chunk("row", 1, "table_row"), chunk("other", 1, "text"), chunk("note", 2, "footnote")]
    row = {"record_id": "r", "parent_chunk_id": "row", "document_id": "doc", "content_type": "table_row",
           "applicable_models": ["A"], "item_path": ["전력", "인쇄 (저소음 모드)"], "source_pages": [1],
           "scope_id": "table", "linked_record_ids": ["f"], "verified": False,
           "audit": {"problems": ["next_page_not_continuation"]}}
    note = {**row, "record_id": "f", "parent_chunk_id": "note", "content_type": "footnote", "source_pages": [2],
            "linked_record_ids": [], "verified": True}
    fp = chunks_fingerprint(chunks)
    structure = {"chunks_fingerprint": fp, "records": [row, note]}
    hashes = {"doc": "a" * 64}
    review = {"version": 1, "corpus_fingerprint": fp, "relations": [
        {"root": "r", "pdf_sha256": hashes["doc"], "records": {"r": record_digest(row), "f": record_digest(note)}}]}
    pinned = evidence_fingerprint(chunks, hashes, structure={"structure": structure, "review": review})
    return chunks, structure, review, hashes, pinned


def test_external_footnote_protected_only_with_pinned_source_and_explicit_budget():
    chunks, structure, review, hashes, pinned = synthetic_bundle()
    bundle = prepare_bundle(chunks, structure, review, hashes, expected_fingerprint=pinned)
    options = dict(requirements=[PackRequirement("A", "전력", ("저소음", "인쇄"))], limit=2,
                   token_budget=40, estimate_tokens=lambda ids: len(ids) * 10)
    ranked = ["row", "other"]
    base = ranked[:]
    old = pack_verified_conditional(bundle, ranked, base, **options)
    assert old.pack.state == "fallback" and old.pack.chunk_ids == tuple(base)
    new = pack_verified_conditional(bundle, ranked, base, **options, max_external_chunks=1)
    assert new.pack.state == "packed" and new.pack.chunk_ids == ("row", "note")
    assert new.structural_additions[0]["target_chunk_id"] == "note"
    assert ranked == ["row", "other"]  # No fabricated retrieval hit.
    for change, reason in [({"token_budget": 19}, "required_over_token_budget"),
                           ({"citation_limit": 1}, "required_citation_budget"),
                           ({"requirements": [PackRequirement("B", "전력", ("저소음", "인쇄"))]},
                            "condition_or_item_unverified")]:
        bad = pack_verified_conditional(bundle, ranked, base, **(options | change), max_external_chunks=1)
        assert bad.pack.state == "fallback" and bad.pack.reason == reason and not bad.structural_additions
    stale = chunks[:]
    stale[2] = stale[2].model_copy(update={"pdf_page_end": 3})
    with pytest.raises(ValueError, match="reviewed evidence fingerprint"):
        prepare_bundle(stale, structure, review, hashes, expected_fingerprint=pinned)
    with pytest.raises(ValueError, match="reviewed evidence fingerprint"):
        prepare_bundle(chunks, structure, review, {"doc": "b" * 64}, expected_fingerprint=pinned)
    bundle.lookup["note"].text = "modified after preparation"
    invalid = pack_verified_conditional(bundle, ranked, base, **options, max_external_chunks=1)
    assert invalid.pack.reason == "prepared_chunk_changed" and invalid.pack.state == "fallback"


def test_external_context_join_requires_complete_observed_link():
    chunks, structure, review, hashes, pinned = synthetic_bundle()
    bundle = prepare_bundle(chunks, structure, review, hashes, expected_fingerprint=pinned)
    ranked = ["row", "other"]
    out = pack_verified_conditional(bundle, ranked, ranked,
                                    requirements=[PackRequirement("A", "전력", ("저소음", "인쇄"))],
                                    limit=2, token_budget=40, estimate_tokens=lambda ids: len(ids) * 10,
                                    max_external_chunks=1)
    with telemetry.capture() as trace:
        telemetry.record_context(ranked, [bundle.lookup[c] for c in out.pack.chunk_ids], "synthetic",
                                 method="B_hybrid", limit=2, policy="verified_conditional",
                                 structural_additions=out.structural_additions,
                                 structure_evidence_fingerprint=out.structure_evidence_fingerprint)
    row = {"run_id": "r", "query_id": "q", "question": "synthetic", "http_status": 200, "attempts": 1,
           "retrieved_chunk_ids": ranked}
    log = {"request_id": "r:q", "commit": "1234567", "question_sha": readiness.question_fingerprint("synthetic"),
           "retrieval_trace": trace.snapshot(), "http_status": 200, "retrieved_chunk_ids": ranked}
    assert readiness.join_context([row], [log], "1234567") == [row]
    assert readiness.join_context([row], [log], "1234567", trusted_structure_fingerprint="0" * 64) == [row]
    joined, = readiness.join_context([row], [log], "1234567", trusted_structure_fingerprint=pinned)
    assert joined["context_chunk_ids"] == ["row", "note"]
    assert joined["context_structural_additions"] == list(out.structural_additions)
    for key in ("structural_additions", "structure_evidence_fingerprint", "policy"):
        invalid = deepcopy(log)
        del invalid["retrieval_trace"]["context"][key]
        assert readiness.join_context([row], [invalid], "1234567", trusted_structure_fingerprint=pinned) == [row]
    invalid = deepcopy(log)
    invalid["retrieval_trace"]["context"]["structural_additions"][0]["root_chunk_id"] = "other"
    assert readiness.join_context([row], [invalid], "1234567", trusted_structure_fingerprint=pinned) == [row]
