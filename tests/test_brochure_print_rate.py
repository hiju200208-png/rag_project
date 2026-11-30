import pytest

from src.common.schemas import Status
from src.generation.rate_statements import brochure_print_rate
from tests.test_generation_requested_source import chunk, run


MODEL = "MFC-T930DW"
OTHER = "DCP-T730DW"
REQUEST = f"{MODEL} 브로슈어 기준 A4 컬러 인쇄 속도는 얼마인가요?"
ROW = chunk("BRO-INKJET-T830#p7#24", "인쇄 속도 (ESAT): 최대 18.3 ipm(흑백) 및 13.7 ipm(컬러)", [MODEL])


def test_declined_initial_answer_uses_the_cited_cell_without_retry(monkeypatch):
    result = run(monkeypatch, REQUEST, "INSUFFICIENT_EVIDENCE", [ROW], [MODEL])
    assert result.status == Status.ANSWERED
    assert "최대 13.7 ipm" in result.answer
    assert [c.chunk_id for c in result.citations] == [ROW.chunk_id]


def test_certifies_requested_print_cell_only():
    other_model = ROW.model_copy(update={"applicable_models": [OTHER], "text": ROW.text.replace("13.7", "7.3")})
    copy_rate = ROW.model_copy(update={"text": ROW.text.replace("인쇄 속도", "복사 속도")})
    eco_rate = ROW.model_copy(update={"text": ROW.text.replace("ESAT", "에코 모드").replace("ipm", "ppm")})
    for mode, rate in (("흑백", "18.3"), ("컬러", "13.7")):
        query = REQUEST.replace("컬러", mode)
        text, sources = brochure_print_rate(query, [MODEL], [other_model, copy_rate, eco_rate, ROW])
        assert f"{mode} 인쇄 속도는 ESAT 기준 최대 {rate} ipm" in text
        assert sources == (ROW,) and f"[{ROW.chunk_id}]" in text


@pytest.mark.parametrize("condition", ["양면", "에코 모드", "A3", "실제 출력한 장수와", "복사 및", "5분간"])
def test_other_conditions_cannot_inherit_nominal_rate(condition):
    assert brochure_print_rate(REQUEST.replace("A4", condition), [MODEL], [ROW]) is None


def test_ambiguous_wrong_unit_wrong_model_and_other_footnotes_fail_closed():
    assert brochure_print_rate(REQUEST, [MODEL], [ROW, ROW.model_copy(update={"text": ROW.text.replace("13.7", "14.1")})]) is None
    for modified in (
        {"text": ROW.text.replace("ipm", "ppm")}, {"text": ROW.text.replace("컬러", "흑백")},
        {"applicable_models": [OTHER]}, {"pdf_page": 8},
        {"text": ROW.text + "\n별도로 지정된 모드에서만 해당합니다."},
    ):
        assert brochure_print_rate(REQUEST, [MODEL], [ROW.model_copy(update=modified)]) is None
