"""Exercise the actual generation path using a synthetic local SDK and retrieval.

The fake retrieval module is request-local to the test and is restored by
monkeypatch. No official questions, API calls, real indexes or keys are needed.
"""
from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace

import pytest

from src.common import config, request_budget, usage_audit
from src.common.schemas import Candidate, Chunk, RetrievalResult, Status
from src.evaluation.dispatch_evidence import verify_dispatch_links
from src.evaluation.metrics import answer_score
from src.generation import answer, atomic_review, integration
from src.retrieval import telemetry
from src.retrieval.corpus import chunks_fingerprint, evidence_fingerprint
from src.retrieval.reviewed_structure import record_digest
from src.retrieval.verified_context import prepare_bundle

MODEL = "MFC-L2885DW"
Q = f"{MODEL} 중량은 얼마인가요?"


def chunk(n, text, *, page=1, kind="table_row"):
    return Chunk(chunk_id=f"MAN-SYNTHETIC#p{page}#{n:02}", document_id="MAN-SYNTHETIC",
                 applicable_models=[MODEL], source_url="https://example.test/manual", title="Synthetic",
                 version="test", collected_at="test", pdf_page=page, chunk_type=kind, text=text)


@pytest.fixture
def candidate(monkeypatch):
    monkeypatch.setitem(config.GENERATION, "day4_integration", True)
    for key in ("verified_context_records", "verified_context_review", "verified_context_fingerprint"):
        monkeypatch.setitem(config.GENERATION, key, "")
    monkeypatch.setattr(answer, "AGENT_RETRIEVAL_CONFIG", "B_hybrid")


class MockSDK:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.calls = []
        self.options = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def with_options(self, **kwargs):
        self.options.append(kwargs)
        return self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        text = next(self.replies)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=text), finish_reason="stop")],
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
            model="gpt-6-luna", _request_id=f"mock-{len(self.calls)}")


def fake_retrieval(monkeypatch, chunks):
    import src.retrieval as package
    fake = ModuleType("src.retrieval.base")
    fake.retrieve = lambda question, **kwargs: RetrievalResult(
        query=question, method="B_hybrid", candidates=[Candidate(chunk_id=c.chunk_id, rank=i, score=1 / i)
                                                       for i, c in enumerate(chunks, 1)])
    fake.retrieve_detailed = lambda *a, **k: pytest.fail("unexpected rerank or adaptive retrieval")
    fake.get_chunks = lambda ids: [{c.chunk_id: c for c in chunks}[cid] for cid in ids]
    monkeypatch.setitem(sys.modules, "src.retrieval.base", fake)
    monkeypatch.setattr(package, "base", fake, raising=False)


def test_actual_answer_dispatch_initial_and_empty_retry(candidate, monkeypatch, tmp_path):
    c = chunk(1, "중량: 12 kg")
    fake_retrieval(monkeypatch, [c])
    sdk = MockSDK(["", f"중량: 12 kg\n[{c.chunk_id}]"])
    monkeypatch.setattr(answer, "_client", lambda: sdk)
    events = []
    with (request_budget.capture(seconds=15), telemetry.capture() as trace,
          usage_audit.capture("request", path=tmp_path / "audit", store=events.extend) as audit):
        result = answer.answer(Q)
        audit.reconcile(result.metrics.input_tokens, result.metrics.output_tokens)
        invocation = audit.invocation_id
        snap = trace.snapshot()
    assert result.status == Status.ANSWERED and result.metrics.retry_count == 1
    assert result.metrics.input_tokens == 20 and result.metrics.output_tokens == 10
    assert len(sdk.calls) == 2 and all(0 < x["timeout"] < 15 for x in sdk.options)
    assert [a["phase"] for a in snap["context_attempts"]] == ["initial", "empty_retry"]
    assert verify_dispatch_links(snap, events, invocation)["state"] == "verified"
    assert snap["atomic_review"]["requirements"][0]["state"] == "supported"
    assert snap["generation_drafts"][0]["phase"] == "empty_retry"
    assert snap["generation_drafts"][0]["raw_reply_sha256"] != snap["generation_drafts"][0]["normalized_reply_sha256"]
    assert result.citations[0].chunk_id == c.chunk_id


def test_actual_answer_correction_dispatch(candidate, monkeypatch, tmp_path):
    c = chunk(1, "중량: 12 kg")
    fake_retrieval(monkeypatch, [c])
    sdk = MockSDK([f"중량: 999 kg [{c.chunk_id}]", f"중량: 12 kg [{c.chunk_id}]"])
    monkeypatch.setattr(answer, "_client", lambda: sdk)
    events = []
    with (request_budget.capture(seconds=15), telemetry.capture() as trace,
          usage_audit.capture("request", path=tmp_path / "audit", store=events.extend) as audit):
        result = answer.answer(Q)
        audit.reconcile(result.metrics.input_tokens, result.metrics.output_tokens)
        invocation = audit.invocation_id
        snap = trace.snapshot()
    assert result.status == Status.ANSWERED and "999" not in result.answer
    assert [a["phase"] for a in snap["context_attempts"]] == ["initial", "grounding_retry"]
    assert verify_dispatch_links(snap, events, invocation)["state"] == "verified"


def test_insufficient_marker_and_layout_do_not_launder_unknown_citations(candidate):
    c = chunk(1, "중량: 12 kg")
    assert answer._is_insufficient("근거 없음\nINSUFFICIENT_EVIDENCE")
    assert not answer._is_insufficient("[INSUFFICIENT_EVIDENCE]")
    text = "중량: 12 kg\n[MAN-SYNTHETIC#p1#99]"
    assert answer._normalize_citation_layout(text, [c], [MODEL]) == text
    text = f"중량: 12 kg\n\n[{c.chunk_id}]"
    assert answer._normalize_citation_layout(text, [c], [MODEL]) == text


def test_shadow_review_resolves_only_explicit_atomic_rows(candidate):
    c = chunk(1, "중량: 12 kg")
    q = f"{MODEL}의 중량과 전압은 얼마인가요?"
    report = atomic_review.review(q, f"중량: 12 kg [{c.chunk_id}]", [c], [MODEL])
    assert [r["state"] for r in report["requirements"]] == ["supported", "unmeasured"]
    report = atomic_review.review(Q, f"중량: 13 kg [{c.chunk_id}]", [c], [MODEL])
    assert report["requirements"][0]["state"] == "unsupported"
    conditional = c.model_copy(update={"text": "중량: 12 kg\n조건에 따라 다름"})
    assert atomic_review.review(Q, f"중량: 12 kg [{c.chunk_id}]", [conditional], [MODEL])["state"] == "unmeasured"
    common = c.model_copy(update={"applicable_models": [MODEL, "MFC-L2805DW"]})
    assert atomic_review.review(Q, f"중량: 12 kg [{c.chunk_id}]", [common], [MODEL])["state"] == "unmeasured"


def test_runtime_packing_keeps_external_evidence_separate(candidate, monkeypatch):
    row = chunk(1, "소비 전력: 인쇄 (저소음 모드): 270 W")
    other = chunk(2, "다른 내용 " * 30)
    note = chunk(1, "측정 조건: 25°C", page=2, kind="footnote")
    chunks = [row, other, note]
    root = {"record_id": "row", "parent_chunk_id": row.chunk_id, "document_id": row.document_id,
            "content_type": "table_row", "applicable_models": [MODEL], "item_path": ["소비 전력", "인쇄 (저소음 모드)"],
            "source_pages": [1], "scope_id": "table", "linked_record_ids": ["note"], "verified": False,
            "audit": {"problems": ["next_page_not_continuation"]}}
    target = {**root, "record_id": "note", "parent_chunk_id": note.chunk_id, "content_type": "footnote",
              "source_pages": [2], "linked_record_ids": [], "verified": True}
    structure = {"chunks_fingerprint": chunks_fingerprint(chunks), "records": [root, target]}
    hashes = {row.document_id: "a" * 64}
    review = {"version": 1, "corpus_fingerprint": structure["chunks_fingerprint"], "relations": [
        {"root": "row", "pdf_sha256": hashes[row.document_id],
         "records": {"row": record_digest(root), "note": record_digest(target)}}]}
    pinned = evidence_fingerprint(chunks, hashes, structure={"structure": structure, "review": review})
    bundle = prepare_bundle(chunks, structure, review, hashes, expected_fingerprint=pinned)
    monkeypatch.setitem(config.GENERATION, "verified_context_fingerprint", pinned)
    monkeypatch.setattr(integration, "load_bundle", lambda: bundle)
    q = f"{MODEL} 저소음 인쇄 소비 전력은 얼마인가요?"
    chosen = integration.select(q, [row, other], [row, other], limit=2, render=answer._context, models=[MODEL])
    assert chosen.policy == "verified_conditional"
    assert [c.chunk_id for c in chosen.chunks] == [row.chunk_id, note.chunk_id]
    assert chosen.additions[0]["target_chunk_id"] == note.chunk_id
    with telemetry.capture() as trace:
        telemetry.record_context([row.chunk_id, other.chunk_id], chosen.chunks, answer._context(chosen.chunks),
                                 method="B_hybrid", limit=2, policy=chosen.policy,
                                 structural_additions=chosen.additions, structure_evidence_fingerprint=pinned)
        telemetry.record_protected_evidence(chosen.protected_ids, [row.chunk_id])
        snap = trace.snapshot()
    assert snap["context"]["top20"] == [row.chunk_id, other.chunk_id]
    assert snap["protected_evidence"]["missing_cited_ids"] == [note.chunk_id]
    with pytest.raises(ValueError, match="ranked chunk differs"):
        integration.select(q, [row.model_copy(update={"text": "changed"}), other], [row, other],
                           limit=2, render=answer._context, models=[MODEL])


def test_grader_citation_digits_not_facts_and_thousands_equivalent():
    assert answer_score("모르겠습니다. [MAN-LASER-CVL2508#p622#02]", ["622"]) == 0
    assert answer_score("2,400 dpi입니다.", ["2400 dpi"]) == 1
    assert answer_score("[설정]을 누릅니다.", ["[설정]"]) == 1
