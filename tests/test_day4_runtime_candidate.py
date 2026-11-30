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
from tests.chunk_index import patch_chunk_index

MODEL = "MFC-L2885DW"
Q = f"{MODEL} 중량은 얼마인가요?"


def chunk(n, text, *, page=1, kind="table_row"):
    return Chunk(chunk_id=f"MAN-SYNTHETIC#p{page}#{n:02}", document_id="MAN-SYNTHETIC",
                 applicable_models=[MODEL], source_url="https://example.test/manual", title="Synthetic",
                 version="test", collected_at="test", pdf_page=page, chunk_type=kind, text=text)


@pytest.fixture
def candidate(monkeypatch):
    # 합성 근거는 6번째 청크가 처음 컨텍스트(5개) 밖에 있다고 가정한다. 운영 기본값(FINAL 8)과 무관하게 5로 고정
    monkeypatch.setitem(config.GENERATION, "max_context_chunks", 5)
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
    patch_chunk_index(monkeypatch, chunks)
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


@pytest.fixture
def scalar_candidate(candidate, monkeypatch):
    monkeypatch.setitem(config.GENERATION, "day4_claim_recovery", True)


def scalar_chunk(n, text, *, models=None, section="부록 > 사양 › 일반 사양"):
    return chunk(n, text).model_copy(update={"section": section, "applicable_models": models or [MODEL]})


def test_scalar_recovery_preserves_verified_line_and_fills_missing_without_call(scalar_candidate, monkeypatch):
    weight = scalar_chunk(1, "중량: 12 kg")
    voltage = scalar_chunk(2, "전압: 220 V")
    original = f"중량: 12 kg [{weight.chunk_id}]"
    fake_retrieval(monkeypatch, [weight, voltage])
    sdk = MockSDK([original])
    monkeypatch.setattr(answer, "_client", lambda: sdk)
    with telemetry.capture() as trace:
        result = answer.answer(f"{MODEL}의 중량과 전압은 얼마인가요?")
        snap = trace.snapshot()
    assert result.status == Status.ANSWERED and len(sdk.calls) == 1
    assert result.answer.startswith(original + "\n") and "220 V" in result.answer
    assert [c.chunk_id for c in result.citations] == [weight.chunk_id, voltage.chunk_id]
    assert result.metrics.input_tokens == 10 and result.metrics.output_tokens == 5
    assert snap["claim_recovery"][1]["reason"] == "repaired"
    assert [r["state"] for r in snap["claim_recovery"][1]["candidate_items"]] == ["preserved", "source_added"]


def test_scalar_recovery_rescues_exact_refusal_only_with_full_coverage(scalar_candidate, monkeypatch):
    weight = scalar_chunk(1, "중량(비품 포함): 12 kg")
    fake_retrieval(monkeypatch, [weight])
    sdk = MockSDK(["INSUFFICIENT_EVIDENCE", "INSUFFICIENT_EVIDENCE"])
    monkeypatch.setattr(answer, "_client", lambda: sdk)
    result = answer.answer(Q)
    assert result.status == Status.ANSWERED and "비품 포함" in result.answer
    assert result.citations[0].chunk_id == weight.chunk_id
    result = answer.answer(f"{MODEL} 중량과 전압은 얼마인가요?")
    assert result.status == Status.INSUFFICIENT_EVIDENCE and len(sdk.calls) == 2


def test_scalar_recovery_corrects_wrong_direct_item_and_citation(scalar_candidate, monkeypatch):
    a = scalar_chunk(1, "중량: 12 kg")
    b = scalar_chunk(2, "전압: 220 V")
    fake_retrieval(monkeypatch, [a, b])
    sdk = MockSDK([f"중량: 220 kg [{b.chunk_id}]\n전압: 220 V [{b.chunk_id}]"])
    monkeypatch.setattr(answer, "_client", lambda: sdk)
    result = answer.answer(f"{MODEL}의 중량과 전압은 얼마인가요?")
    assert result.status == Status.ANSWERED and len(sdk.calls) == 1
    assert "중량: 12 kg" in result.answer and "220 kg" not in result.answer
    assert [c.chunk_id for c in result.citations] == [a.chunk_id, b.chunk_id]


def test_scalar_recovery_packs_ranked_source_before_generation(scalar_candidate, monkeypatch):
    from src.generation import claim_recovery
    other = [chunk(i, f"설치 관련 다른 설명 {i} " * 40, kind="text") for i in range(1, 6)]
    c = scalar_chunk(6, "중량: 12 kg")
    fake_retrieval(monkeypatch, [*other, c])
    sdk = MockSDK(["INSUFFICIENT_EVIDENCE"])
    monkeypatch.setattr(answer, "_client", lambda: sdk)
    with telemetry.capture() as trace:
        result = answer.answer(Q)
        snap = trace.snapshot()
    assert result.status == Status.ANSWERED and len(sdk.calls) == 1
    assert c.chunk_id in snap["context"]["chunk_ids"] and c.chunk_id in sdk.calls[0]["messages"][0]["content"]
    assert snap["context"]["top20"][-1] == c.chunk_id and snap["context"]["policy"] == "atomic_requirements"
    assert len(answer._context([c]).encode()) <= len(answer._context(other).encode())
    plan = claim_recovery.certify(Q, [MODEL], [*other, c], other)
    picked, _ = claim_recovery.select(plan, [*other, c], other, limit=5, render=answer._context)
    assert len(answer._context(picked).encode()) <= len(answer._context(other).encode())


def test_scalar_recovery_multi_model_preserves_scope_and_qualifier(scalar_candidate):
    from src.generation import claim_recovery
    m2 = "DCP-L2640DW"
    a = scalar_chunk(1, f"중량(비품 포함) ({MODEL}): 12 kg")
    b = scalar_chunk(2, f"중량(비품 포함) ({m2}): 11 kg", models=[m2])
    q = f"{MODEL}와 {m2}의 중량은 각각 얼마인가요?"
    plan = claim_recovery.certify(q, [MODEL, m2], [a, b], [a, b])
    original = f"{MODEL} 중량(비품 포함): 12 kg [{a.chunk_id}]"
    result = claim_recovery.recover(plan, original, [a, b], [MODEL, m2])
    assert result.reason == "candidate_repaired" and result.text.startswith(original + "\n")
    assert f"{m2} 중량(비품 포함): 11 kg [{b.chunk_id}]" in result.text
    assert answer._claims_are_grounded(result.text, [MODEL, m2], [a, b])


@pytest.mark.parametrize("text", ["중량: 12–13 kg", "중량: 약 12 kg 1", "중량 (보관 시): 12 kg",
                                 "중량: 12 kg\n조건에 따라 다름", "중량: 12 V"])
def test_scalar_recovery_never_infers_unparsed_source(scalar_candidate, text):
    from src.generation import claim_recovery
    c = scalar_chunk(1, text)
    plan = claim_recovery.certify(Q, [MODEL], [c], [c])
    assert not plan.complete
    assert claim_recovery.recover(plan, "INSUFFICIENT_EVIDENCE", [c], [MODEL]).text == "INSUFFICIENT_EVIDENCE"


@pytest.mark.parametrize("q", [f"{MODEL}의 저소음 인쇄 소비 전력은 얼마인가요?",
                               f"{MODEL} 중량과 설치 방법을 알려 주세요.",
                               f"{MODEL} 중량과 전압의 차이는 얼마인가요?",
                               f"{MODEL}은 중량 12 kg 이상인가요?",
                               f"{MODEL} 중량은 얼마인가요? 그리고 설치 방법은?"])
def test_scalar_recovery_requires_entire_question_to_be_resolved(scalar_candidate, q):
    from src.generation import claim_recovery
    c = scalar_chunk(1, "중량: 12 kg")
    assert not claim_recovery.certify(q, [MODEL], [c], [c]).complete


def test_scalar_recovery_conflicting_rows_model_scope_and_non_spec_sections(scalar_candidate):
    from src.generation import claim_recovery
    a = scalar_chunk(1, "중량: 12 kg")
    b = scalar_chunk(2, "중량: 13 kg")
    assert not claim_recovery.certify(Q, [MODEL], [a, b], [a]).complete
    bad = scalar_chunk(3, "중량 (DCP-L2640DW): 12 kg")
    assert not claim_recovery.certify(Q, [MODEL], [bad], [bad]).complete
    accessory = scalar_chunk(4, "중량: 12 kg", section="소모품 사양")
    assert not claim_recovery.certify(Q, [MODEL], [accessory], [accessory]).complete
    wrong_page = a.model_copy(update={"pdf_page_end": 2})
    assert not claim_recovery.certify(Q, [MODEL], [wrong_page], [wrong_page]).complete


def test_scalar_recovery_keeps_unknown_drafts_and_protects_approximation(scalar_candidate):
    from src.generation import claim_recovery
    a = scalar_chunk(1, "중량: 약 12 kg")
    plan = claim_recovery.certify(Q, [MODEL], [a], [a])
    for text in (f"중량: 12 kg [{a.chunk_id}]\n설치 절차는 다음과 같습니다.",
                 f"중량: 12 kg [MAN-SYNTHETIC#p1#99]",
                 f"중량(비품 포함): 12 kg [{a.chunk_id}]",
                 f"중량: 12 kg [{a.chunk_id}]\n중량: 13 kg [{a.chunk_id}]"):
        assert claim_recovery.recover(plan, text, [a], [MODEL]).text == text
    result = claim_recovery.recover(plan, f"중량: 12 kg [{a.chunk_id}]", [a], [MODEL])
    assert "약 12 kg" in result.text and result.replaced == 1
    changed = a.model_copy(update={"text": "중량: 13 kg"})
    assert claim_recovery.recover(plan, "INSUFFICIENT_EVIDENCE", [changed], [MODEL]).reason == "selected_source_changed"


def test_scalar_recovery_disabled_by_default(candidate, monkeypatch):
    monkeypatch.setitem(config.GENERATION, "day4_claim_recovery", False)
    a = scalar_chunk(1, "중량: 12 kg")
    fake_retrieval(monkeypatch, [a])
    sdk = MockSDK(["INSUFFICIENT_EVIDENCE"])
    monkeypatch.setattr(answer, "_client", lambda: sdk)
    with telemetry.capture() as trace:
        result = answer.answer(Q)
        assert "claim_recovery" not in trace.snapshot()
    assert result.status == Status.INSUFFICIENT_EVIDENCE and len(sdk.calls) == 1


def test_scalar_recovery_correct_draft_unchanged_and_audited(scalar_candidate, monkeypatch, tmp_path):
    a = scalar_chunk(1, "중량: 12 kg")
    original = f"중량: 12 kg [{a.chunk_id}]"
    fake_retrieval(monkeypatch, [a])
    sdk = MockSDK([original])
    monkeypatch.setattr(answer, "_client", lambda: sdk)
    events = []
    with (request_budget.capture(seconds=15), telemetry.capture() as trace,
          usage_audit.capture("request", path=tmp_path / "audit", store=events.extend) as audit):
        result = answer.answer(Q)
        audit.reconcile(result.metrics.input_tokens, result.metrics.output_tokens)
        invocation = audit.invocation_id
        snap = trace.snapshot()
    assert result.answer == original and len(sdk.calls) == 1
    assert snap["claim_recovery"][1]["reason"] == "already_complete"
    assert verify_dispatch_links(snap, events, invocation)["state"] == "verified"


def test_scalar_recovery_budget_or_missing_context_keeps_baseline(scalar_candidate):
    from src.generation import claim_recovery
    a = scalar_chunk(1, "중량: 12 kg")
    filler = chunk(2, "x", kind="text")
    plan = claim_recovery.certify(Q, [MODEL], [filler, a], [filler])
    selected, reason = claim_recovery.select(plan, [filler, a], [filler], limit=1, render=answer._context)
    assert selected == (filler,) and reason == "context_budget"
    assert claim_recovery.recover(plan, "INSUFFICIENT_EVIDENCE", selected, [MODEL]).reason == "source_outside_context"


@pytest.mark.parametrize("second, expected", [("correct", Status.ANSWERED), ("wrong", Status.INSUFFICIENT_EVIDENCE), ("refusal", Status.INSUFFICIENT_EVIDENCE)])
def test_fast_recheck_is_bounded_and_grounded(candidate, monkeypatch, tmp_path, second, expected):
    monkeypatch.setitem(config.GENERATION, "day4_fast_recovery", True)
    monkeypatch.setitem(config.GENERATION, "day4_claim_recovery", False)
    distractors = [chunk(i, "설치 방법 " + str(i)) for i in range(1, 6)]
    c = chunk(6, "중량: 12 kg")
    fake_retrieval(monkeypatch, distractors + [c])
    response = {"correct": f"중량: 12 kg [{c.chunk_id}]", "wrong": f"중량: 999 kg [{c.chunk_id}]", "refusal": "INSUFFICIENT_EVIDENCE"}[second]
    sdk = MockSDK(["INSUFFICIENT_EVIDENCE", response])
    monkeypatch.setattr(answer, "_client", lambda: sdk)
    events = []
    with (request_budget.capture(seconds=15), telemetry.capture() as trace,
          usage_audit.capture("request", path=tmp_path / "audit", store=events.extend) as audit):
        result = answer.answer(Q)
        audit.reconcile(result.metrics.input_tokens, result.metrics.output_tokens)
        invocation = audit.invocation_id
        snap = trace.snapshot()
    assert result.status == expected
    assert len(sdk.calls) == 2 and result.metrics.retry_count == 1
    assert result.metrics.input_tokens == 20 and result.metrics.output_tokens == 10
    assert [a["phase"] for a in snap["context_attempts"]] == ["initial", "abstain_recheck"]
    assert c.chunk_id not in snap["context_attempts"][0]["chunk_ids"]
    assert c.chunk_id in snap["context_attempts"][1]["chunk_ids"]
    assert verify_dispatch_links(snap, events, invocation)["state"] == "verified"
    assert result.retrieved_chunk_ids == [x.chunk_id for x in distractors + [c]]


def test_fast_recheck_off_preserves_single_call(candidate, monkeypatch):
    monkeypatch.setitem(config.GENERATION, "day4_fast_recovery", False)
    monkeypatch.setitem(config.GENERATION, "day4_claim_recovery", False)
    fake_retrieval(monkeypatch, [chunk(1, "중량: 12 kg")])
    sdk = MockSDK(["INSUFFICIENT_EVIDENCE"])
    monkeypatch.setattr(answer, "_client", lambda: sdk)
    assert answer.answer(Q).status == Status.INSUFFICIENT_EVIDENCE
    assert len(sdk.calls) == 1


@pytest.mark.parametrize(
    ("provider_error", "expected_status", "failed_stage"),
    [
        (RuntimeError("simulated provider 429"), Status.GENERATION_ERROR, "generation"),
        (TimeoutError("simulated provider timeout"), Status.TIMEOUT, "timeout"),
    ],
)
def test_fast_recheck_provider_failure_remains_error(
    candidate, monkeypatch, provider_error, expected_status, failed_stage
):
    monkeypatch.setitem(config.GENERATION, "day4_fast_recovery", True)
    monkeypatch.setitem(config.GENERATION, "day4_claim_recovery", False)
    fake_retrieval(monkeypatch, [chunk(1, "중량: 12 kg")])
    sdk = MockSDK(["INSUFFICIENT_EVIDENCE"])
    first_call = sdk.chat.completions.create
    attempts = 0

    def call(**kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 2:
            raise provider_error
        return first_call(**kwargs)

    sdk.chat.completions.create = call
    monkeypatch.setattr(answer, "_client", lambda: sdk)
    with request_budget.capture(seconds=15), telemetry.capture():
        result = answer.answer(Q)

    assert attempts == 2
    assert result.status == expected_status
    assert result.failed_stage == failed_stage
    assert not answer.is_abstainable_failure(result)
    assert result.metrics.input_tokens == 10
    assert result.metrics.output_tokens == 5
