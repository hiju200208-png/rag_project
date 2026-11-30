import pytest

from src.common.config import metadata
from src.common.schemas import Candidate, RetrievalResult, Status
from src.generation import answer, copy_batches
from src.retrieval import base
from tests.chunk_index import patch_chunk_index
from tests.test_generation_number_forms import chunk, scripted


MODEL = "MFC-T930DW"
GUIDE = next(d for d in metadata()["documents"] if MODEL in d["target_models"] and d["document_id"].startswith("MAN-"))
ROW = chunk(GUIDE["document_id"] + "#p57#01", "다중 복사: 최대 12매 스택/정렬", [MODEL]).model_copy(update={
    "section": "부록 > 사양 › 복사 사양", "chunk_type": "table_row",
    "version": GUIDE["version"], "source_url": GUIDE["source_url"]})


def request(total):
    return (f"{MODEL}에서 원본 한 장을 총 {total}부 복사합니다. 매번 다중 복사 한도까지 먼저 설정하면 "
            "최소 몇 회 복사를 시작해야 하고 마지막에는 몇 부를 입력하나요?")


@pytest.mark.parametrize(("total", "runs", "last", "allocation"), [
    (5, 1, 5, "5부"), (12, 1, 12, "12부"), (24, 2, 12, "12부 + 12부"),
    (28, 3, 4, "12부 + 12부 + 4부"), (1201, 101, 1, "12부 × 100회 + 1부"),
])
def test_partition_maximum_first(total, runs, last, allocation):
    limit, split = copy_batches.certify(request(total), [MODEL], [ROW]).lines
    assert "최대 12부" in limit and f"{allocation}로 배분" in split
    assert f"최소 {runs}회" in split and f"마지막에는 {last}부" in split
    assert all(line.endswith(f"[{ROW.chunk_id}]") for line in (limit, split))


def test_reordered_requests_and_exact_multiple_for_another_model():
    model = "DCP-T730DW"
    q = (f"마지막 회차의 설정할 부수와 최소 복사 작업 횟수를 알려 주세요. "
         f"매회 최대 부수만큼 복사하며 {model}에서 총 1,200부를 복사합니다.")
    row = ROW.model_copy(update={"applicable_models": [model], "text": "다중 복사: 최대 40매 스택/정렬"})
    proof = copy_batches.certify(q, [model], [row])
    assert "40부 × 29회 + 40부" in proof.lines[-1]
    assert "최소 30회" in proof.lines[-1] and "마지막에는 40부" in proof.lines[-1]


@pytest.mark.parametrize("change", [
    {"text": ROW.text.replace("매", "초")}, {"text": ROW.text + " (다른 모델만)"},
    {"text": ROW.text + "\n다중 복사: 최대 7매 스택/정렬"}, {"source_url": "http://example.invalid/other"},
    {"pdf_page_end": 58}, {"applicable_models": ["DCP-T835DW"]}, {"section": "인쇄 사양"},
])
def test_unbound_limit_does_not_override_a_draft(change):
    assert copy_batches.certify(request(28), [MODEL], [ROW.model_copy(update=change)]) is None


def test_requests_with_extra_facts_and_ambiguous_quantities_follow_normal_generation():
    q = request(28)
    for modified in (q + " 복사 시간도 계산하세요.", q.replace("28부", "최소 28부"), q.replace("28부", "28초"),
                     q.replace("28부", "28.5부"), q.replace("28부", "-28부"), q.replace("한 장", "두 장"),
                     q.replace("한도까지", "한도의 절반까지"), q.replace(MODEL, f"{MODEL} 또는 DCP-T835DW")):
        assert copy_batches.certify(modified, [MODEL], [ROW]) is None
    assert copy_batches.certify(q, [MODEL], [ROW, ROW.model_copy(update={"text": ROW.text.replace("12매", "13매")})]) is None


def test_partial_draft_uses_cited_allocation_without_a_retry(monkeypatch):
    q = request(28)
    patch_chunk_index(monkeypatch, [ROW])
    monkeypatch.setattr(base, "retrieve", lambda *a, **kw: RetrievalResult(
        method="B_hybrid", query=q, filter_models=[MODEL], candidates=[Candidate(chunk_id=ROW.chunk_id, rank=1, score=1)]))
    monkeypatch.setattr(base, "get_chunks", lambda ids: [ROW] if ROW.chunk_id in ids else [])
    calls = scripted(monkeypatch, answer.LlmReply(f"최소 3회입니다. [{ROW.chunk_id}]", 14, 6))
    result = answer.answer(q)
    assert result.status == Status.ANSWERED and len(calls) == 1 and result.metrics.retry_count == 0
    assert "12부 + 12부 + 4부" in result.answer
    assert [(c.document_id, c.pdf_page) for c in result.citations] == [(ROW.document_id, ROW.pdf_page)]
    assert not answer._claims_are_grounded(result.answer.replace("4부", "5부"), [MODEL], [ROW], question=q)
