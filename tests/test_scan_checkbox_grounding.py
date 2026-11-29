"""Check an extracted scan-table measurement and its requested threshold together."""
import pytest

from src.common.schemas import Chunk
from src.generation.answer import _claims_are_grounded
from src.generation.scan_time_evidence import checked_measurement


MODEL = "DCP-T830DW"
QUESTION = f"{MODEL}의 200 dpi 평판에서 한 장당 시간이 6.75초 미만인 모드를 체크해 주세요."
ROW = Chunk(chunk_id="BRO-TEST#p5#01", document_id="BRO-TEST", pdf_page=5, title="예시 브로슈어",
            source_url="test", chunk_type="table_row", version="test", collected_at="2026-01-01",
            applicable_models=[MODEL], section="스캔 사양", text="스캔 시간 (200 dpi): 평판: 6.75초 / 2.50초 (컬러/흑백)")


def grounded(claim, question=QUESTION, row=ROW, model=MODEL):
    return _claims_are_grounded(f"- {claim} [{row.chunk_id}]", [model], [row], question=question)


@pytest.mark.parametrize(("relation", "decision"), [
    ("미만", "체크하지 않음"), ("이하", "체크함"),
    ("초과", "체크 안 함"), ("이상", "체크"),
])
def test_threshold_equality_uses_the_requested_operator(relation, decision):
    assert grounded(f"컬러: 평판 스캔 속도(200 dpi 기준) 6.75초 — {decision}", QUESTION.replace("미만", relation))
    assert not grounded(f"컬러: 6.75초 — {('체크 안 함' if decision in ('체크', '체크함') else '체크')}",
                        QUESTION.replace("미만", relation))


@pytest.mark.parametrize("claim", [
    "흑백: 6.75초 — 체크 안 함",
    "컬러: 6.75분 — 체크 안 함",
    "컬러: 6.75 ipm — 체크 안 함",
    "컬러: -6.75초 — 체크 안 함",
    "컬러: ADF 6.75초 — 체크 안 함",
    "컬러: 평판(600 dpi) 6.75초 — 체크 안 함",
    "컬러: 6.75초, 7초 미만 — 체크 안 함",
    "컬러: 6.75초 — 체크 안 함, 복사도 됩니다.",
    "MFC-L2805DW 컬러: 6.75초 — 체크 안 함",
])
def test_checkbox_rejects_wrong_measurement_scope_or_extra_claims(claim):
    assert not grounded(claim)


def test_source_model_resolution_and_measurement_columns_must_match():
    assert grounded("흑백: 2.5초 — 체크")
    assert not grounded("흑백: 2.5초 — 체크", row=ROW.model_copy(update={"applicable_models": ["MFC-L2805DW"]}))
    assert not grounded("흑백: 2.5초 — 체크", QUESTION.replace("200 dpi", "600 dpi"))
    assert not grounded("흑백: 2.5초 — 체크", QUESTION.replace("체크해", "체크하지 말아"))
    assert not grounded("흑백: 2.5초 — 체크", QUESTION.replace("평판", "ADF 및 평판"))
    assert not grounded("흑백: 2.5초 — 체크", QUESTION.replace("한 장당", "두 장의 합계"))
    assert not grounded("흑백: 2.5초 — 체크", QUESTION.replace("모드를", "모드 또는 10초 이상인 모드를"))
    assert not grounded("흑백: 2.5초 — 체크", row=ROW.model_copy(update={"text": ROW.text.replace("컬러/흑백", "흑백/컬러")}))


def test_unrelated_numeric_claims_stay_with_the_generic_verifier():
    assert checked_measurement("컬러는 분당 12장입니다.", "복사 속도는?", [MODEL], [ROW]) is None
