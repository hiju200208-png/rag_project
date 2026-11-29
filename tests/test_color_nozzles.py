import pytest

from src.common.config import metadata
from src.common.schemas import Candidate, RetrievalResult, Status
from src.generation import answer, color_nozzles
from src.retrieval import base
from tests.chunk_index import patch_chunk_index
from tests.test_generation_number_forms import chunk, scripted

GUIDE = next(d for d in metadata()["documents"] if d["document_id"] == "MAN-INKJET-CVT830")
A, B = "MFC-T930DW", "DCP-T730DW"
Q = f"{A}와 {B}의 컬러 프린트 헤드 노즐은 모델별로 세 색의 합계가 각각 몇 개인가요? 차이도 알려 주세요."
SETTINGS = f"피에조, 17 노즐 x 3 포함 ({A}/ DCP-T830DW) 피에조, 8 노즐 × 3 포함 ({B})"
ROW = chunk(GUIDE["document_id"] + "#p37#01", f"프린트 헤드 › 흑백: 피에조, 400 노즐 x 1 포함\n"
            f"프린트 헤드 › 컬러: {SETTINGS}", [A, B, "DCP-T830DW"]).model_copy(update={
                "section": "부록 > 사양 › 일반 사양", "chunk_type": "table_row", "version": GUIDE["version"],
                "source_url": GUIDE["source_url"]})


@pytest.mark.parametrize("draft", [
    "INSUFFICIENT_EVIDENCE",
    f"{A}와 {B}의 컬러 노즐 수는 각각 3개와 4개입니다. [{ROW.chunk_id}]",
    f"{A}의 컬러 노즐은 51개이고 {B}는 24개로, 두 모델의 차이는 27개입니다. [{ROW.chunk_id}]",
])
def test_draft_completes_with_both_operands_and_directed_difference(monkeypatch, draft):
    patch_chunk_index(monkeypatch, [ROW])
    monkeypatch.setattr(base, "retrieve", lambda *a, **kw: RetrievalResult(
        method="B_hybrid", query=Q, filter_models=[A, B],
        candidates=[Candidate(chunk_id=ROW.chunk_id, rank=1, score=1)]))
    monkeypatch.setattr(base, "get_chunks", lambda ids: [ROW] if ROW.chunk_id in ids else [])
    calls = scripted(monkeypatch, answer.LlmReply(draft, 14, 6))
    response = answer.answer(Q)
    assert response.status == Status.ANSWERED and response.metrics.retry_count == 0 and len(calls) == 1
    assert f"{A}의 컬러 노즐은 색당 17개 × 3색 = 총 51개" in response.answer
    assert f"{B}의 컬러 노즐은 색당 8개 × 3색 = 총 24개" in response.answer
    assert f"{A}의 컬러 노즐이 {B}보다 27개 더 많습니다." in response.answer
    assert all(line.endswith(f"[{ROW.chunk_id}]") for line in response.answer.splitlines())
    assert [(c.document_id, c.pdf_page) for c in response.citations] == [(ROW.document_id, ROW.pdf_page)]
    assert not answer._claims_are_grounded(response.answer.replace("27개 더", "28개 더"), [A, B], [ROW], question=Q)


def test_product_is_bound_to_named_model_for_reversed_and_equal_values():
    reverse = f"{B}와 {A} 두 모델의 컬러 노즐은 각각 몇 개이고 차이는 얼마인가요?"
    result = color_nozzles.certify(reverse, [B, A], [ROW])
    assert result.lines[0].startswith(B) and f"{A}의 컬러 노즐이 {B}보다 27개" in result.lines[-1]
    same = ROW.model_copy(update={"text": ROW.text.replace("17 노즐 x", "8 노즐 x")})
    assert "차이는 0개" in color_nozzles.certify(Q, [A, B], [same]).lines[-1]


@pytest.mark.parametrize("altered", [
    {"text": ROW.text.replace("컬러:", "흑백:")},
    {"text": ROW.text.replace("17 노즐", "17 매")},
    {"text": ROW.text.replace(f"({B})", "(DCP-T835DW)")},
    {"text": ROW.text.replace(f"({B})", f"({A}/{B})")},
    {"text": ROW.text.replace("3 포함", "2 포함")},
    {"source_url": "https://example.invalid/other.pdf"},
    {"pdf_page_end": 40},
    {"applicable_models": [B]},
])
def test_conflicting_or_unbound_rows_are_ineligible(altered):
    assert color_nozzles.certify(Q, [A, B], [ROW.model_copy(update=altered)]) is None


def test_ambiguous_question_other_unit_incomplete_and_conflicting_rows():
    for q in (Q.replace("컬러", "흑백"), Q.replace("세 색", "네 색"), Q + " 잉크 소모량도 알려 주세요.",
              Q.replace("모델별로 세 색의 합계가 각각", "두 모델의 합계가"),
              Q.replace("컬러", "흑백과 컬러"), Q.replace(B, "HL-L2464DW")):
        assert color_nozzles.certify(q, [A, B], [ROW]) is None
    assert color_nozzles.certify(Q, [A, B], []) is None
    assert color_nozzles.certify(Q, [A, B], [ROW, ROW.model_copy(update={"chunk_id": ROW.chunk_id + "1"})]) is None
