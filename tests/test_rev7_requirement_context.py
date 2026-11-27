"""Synthetic Context regression cases; all text and document IDs are invented."""
import pytest

from src.common.config import GENERATION
from src.common.model_codes import extract
from src.common.schemas import Candidate, Chunk, RetrievalResult
from src.generation import answer
from src.retrieval import base, requirement_coverage as coverage, runtime, telemetry
from src.retrieval.bm25 import BM25Index
from src.retrieval.corpus import ChunkStore
from tests.chunk_index import patch_chunk_index

A, B = "DCP-T830DW", "MFC-T930DW"
QUESTION = f"{A}의 브로슈어에서 송풍 장치 배열은? {B}의 사용자 설명서에서 밀봉 레버 각도는?"


def row(n, text, *, doc="MAN-SYN", owners=(B,), section="모형 > 시험 구역 › 아래 열", kind="text"):
    return Chunk(chunk_id=f"{doc}#p1#{n:02d}", document_id=doc, applicable_models=list(owners),
                 source_url="https://example.invalid/synthetic", title="합성 자료", section=section,
                 pdf_page=1, version="synthetic", collected_at="2020-01-01", chunk_type=kind, text=text)


def rows():
    return [
        row(1, "송풍 장치 배열은 격자형입니다.", doc="BRO-SYN", owners=(A,)),
        row(2, "초기 모형 제작 과정의 역사와 재료에 관한 길고 오래된 이야기입니다." * 4),
        row(3, "밀봉 레버 각도는 직각입니다."),
        row(4, "밀봉 레버 각도는 예각입니다.", owners=(A,)),
        row(5, "밀봉 레버 각도는 둔각입니다.", doc="BRO-SYN"),
    ]


def pick(sources, baseline, *, question=QUESTION):
    store = ChunkStore(sources)
    index = BM25Index.build(sources)
    return coverage.select(coverage.requests(question, extract(question)), baseline, store=store,
                           bm25=index, render=answer._context)


def test_ambiguous_multi_model_and_simple_question_use_baseline():
    assert not coverage.requests(f"{A}와 {B}의 송풍 장치는? 밀봉 레버는?", [A, B])
    assert not coverage.requests(f"{A}의 밀봉 레버란?", [A])
    assert not coverage.requests(f"{A}의 송풍 장치는? 그 항목의 배치는?", [A])


def test_premise_and_per_model_document_roles_stay_separate():
    reqs = coverage.requests(QUESTION, [A, B])
    assert [(r.model, r.role) for r in reqs] == [(A, "BRO"), (B, "MAN")]
    premise = "단면 송신 상태입니다. 중간 속도로 유지합니다."
    scoped = coverage.requests(f"{premise} {B}의 송풍 장치는? 밀봉 레버는?", [B])
    assert len(scoped) == 2 and all(r.premise == premise for r in scoped)
    sources = rows()
    assert pick(sources, sources[:2]) == [sources[0], sources[2]]
    assert pick(sources, [sources[0], sources[2]]) is None


@pytest.mark.parametrize("old", [
    row(8, "이 덮개를 반드시 먼저 닫아야 합니다."), row(9, "설치 전 안내", kind="footnote"),
    row(10, "송풍 장치 배열의 대체 형태입니다."),
    row(11, "짧음"),
])
def test_existing_scope_and_byte_budget_protected(old):
    sources = rows() + [old]
    assert pick(sources, [sources[0], old]) is None


def test_conflicting_mode_is_not_recovered():
    sources = rows()
    sources[2] = row(3, "수신 밀봉 레버 각도는 직각입니다.")
    assert pick(sources, sources[:2], question=QUESTION.replace("밀봉", "송신 밀봉")) is None


def test_linked_steps_require_exact_section_and_adjacent_number():
    intro = row(6, "밀봉 레버 보정은 다음 단계를 따르십시오.")
    steps = row(7, "1. 고리를 누릅니다.", kind="procedure")
    filler = rows()[1]
    question = f"{B}의 밀봉 레버 보정 절차는? 장치에 표시된 식별 부호는?"
    sources = [intro, filler, steps]
    assert pick(sources, [intro, filler], question=question) == [intro, steps]
    for replacement in [row(7, steps.text, section="다른 표제", kind="procedure"),
                        row(8, steps.text, kind="procedure"), row(7, steps.text, owners=(A,), kind="procedure"),
                        row(7, "2. 고리를 누릅니다.", kind="procedure")]:
        assert pick([intro, filler, replacement], [intro, filler], question=question) is None


def test_compact_scope_round_trips_metadata_and_body(monkeypatch):
    sources = [row(7, "고유 행 하나", owners=(A, B)), row(8, "조건과 예외 둘", owners=(A, B)),
               row(9, "세 번째 설명", owners=(A, B)), rows()[3]]
    monkeypatch.setitem(GENERATION, "rev7_shared_model_scope", False)
    full = answer._context(sources)
    monkeypatch.setitem(GENERATION, "rev7_shared_model_scope", True)
    short = answer._context(sources)
    assert len(short.encode()) < len(full.encode())
    legend, blocks = short.split("\n\n", 1)
    assert legend == f"모델 범위\nM1: {A}, {B}"
    assert blocks.replace("적용 모델: M1\n", f"적용 모델: {A}, {B}\n") == full
    assert "모델 범위" not in answer._context(sources[-1:])


def test_runner_changes_sdk_input_only_with_flag_and_preserves_hybrid_rank(monkeypatch):
    # Compare the Rev7 selector on its own; Rev6 independently finds this same row.
    monkeypatch.setitem(GENERATION, "rev6_coverage_context", False)
    sources = rows()
    ranked = [c.chunk_id for c in sources[:2]]
    store, idx = ChunkStore(sources), BM25Index.build(sources)
    result = RetrievalResult(method="B_hybrid", query=QUESTION,
                             candidates=[Candidate(chunk_id=cid, rank=i, score=1) for i, cid in enumerate(ranked, 1)])
    monkeypatch.setattr(base, "retrieve", lambda *a, **k: result)
    monkeypatch.setattr(base, "get_chunks", store.get_many)
    monkeypatch.setattr(runtime, "store", lambda: store)
    monkeypatch.setattr(runtime, "bm25", lambda: idx)
    prompts = []
    def fake_sdk(prompt):
        prompts.append(prompt)
        return answer.LlmReply(f"송풍 장치 배열은 격자형입니다. [{ranked[0]}]", 20, 10)
    monkeypatch.setattr(answer, "_call_llm", fake_sdk)
    monkeypatch.setitem(GENERATION, "day4_integration", False)
    for enabled in (False, True):
        monkeypatch.setitem(GENERATION, "rev7_requirement_coverage", enabled)
        prompts.clear()
        with telemetry.capture() as trace:
            response = answer.answer(QUESTION, config="B_hybrid")
        assert response.retrieved_chunk_ids == ranked
        assert trace.context["top5"] == ranked
        assert sources[0].text in prompts[0]
        assert (sources[2].text in prompts[0]) == enabled
        assert sources[3].text not in prompts[0] and sources[4].text not in prompts[0]
        if enabled:
            assert [s["chunk_id"] for s in trace.context["direct_sources"]] == [sources[2].chunk_id]


@pytest.mark.parametrize("competing", [False, True])
def test_runner_respects_existing_scalar_plan_even_when_packing_returns_unchanged(monkeypatch, competing):
    source = row(12, "중량: 7 kg", kind="table_row", section="일반 사양")
    memory = row(13, "메모리 용량: 6 MB", kind="table_row", section="일반 사양")
    chunks = [source, memory]
    if competing:
        chunks.append(row(14, "중량: 8 kg", kind="table_row", section="일반 사양"))
    ids = [c.chunk_id for c in chunks]
    question = f"{B} 중량과 메모리 용량은 각각 얼마인가요?"
    lookup = RetrievalResult(method="B_hybrid", query=question,
                             candidates=[Candidate(chunk_id=cid, rank=i, score=1) for i,cid in enumerate(ids, 1)])
    assert coverage.requests(question, [B])
    monkeypatch.setattr(base, "retrieve", lambda *a, **k: lookup)
    patch_chunk_index(monkeypatch, chunks)
    monkeypatch.setattr(coverage, "requests", lambda *a: pytest.fail("existing scalar plan owns these sources"))
    monkeypatch.setitem(GENERATION, "day4_integration", True)
    monkeypatch.setitem(GENERATION, "day4_claim_recovery", True)
    monkeypatch.setitem(GENERATION, "rev7_requirement_coverage", True)
    observed = []
    def reply(prompt):
        observed.append(prompt)
        return answer.LlmReply("INSUFFICIENT_EVIDENCE", 7, 2)
    monkeypatch.setattr(answer, "_call_llm", reply)
    with telemetry.capture() as trace:
        result = answer.answer(question, config="B_hybrid")
    plan = next(event for event in trace.claim_recovery if event["phase"] == "planning")
    assert plan["packing"] == "unchanged"
    assert plan["reason"] == ("source_missing_or_conflicting" if competing else "certified")
    assert trace.context["chunk_ids"] == ids and all(c.text in observed[0] for c in chunks)
    if not competing:
        assert {c.chunk_id for c in result.citations} == set(ids)
