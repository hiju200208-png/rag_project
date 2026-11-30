import pytest

from src.common.schemas import Candidate, RetrievalResult, Status
from src.generation import answer, timing_comparison
from src.retrieval import base
from tests.chunk_index import patch_chunk_index
from tests.test_generation_number_forms import chunk, scripted

MODEL = "DCP-L2640DW"
QUESTION = f"{MODEL} 첫 복사본과 첫 페이지 인쇄 시간이 같은가요? 설명서 기준의 공통 측정 조건을 알려 주세요."


def spec(page, ordinal, heading, text, kind):
    return chunk(f"MAN-LASER-TEST#p{page}#{ordinal:02}", text, [MODEL]).model_copy(
        update={"section": "부록 > 사양 › " + heading, "chunk_type": kind})


PRINT = spec(11, 1, "프린터 사양", "첫장 인쇄 시간 7: 24 °C 에서 7.5초 미만", "table_row")
PRINT_NOTE = spec(11, 2, "프린터 사양", "1 속도는 설정에 따라 다릅니다. 7 대기 모드 및 표준 용지함에서.", "text")
COPY = spec(15, 1, "복사 사양", "첫 복사본 출력 시간 2: 24 °C 에서 9초 미만", "table_row")
COPY_NOTE = spec(15, 2, "복사 사양", "2 대기 모드 및 표준 용지함에서.", "text")
ROWS = (PRINT, PRINT_NOTE, COPY, COPY_NOTE)
CONDITION = f"측정 조건은 24 °C, 대기 모드 및 표준 용지함입니다. [{PRINT_NOTE.chunk_id}] [{COPY_NOTE.chunk_id}]"


def test_grounded_first_output_recovery_uses_both_bounds_and_common_notes(monkeypatch):
    patch_chunk_index(monkeypatch, ROWS)
    monkeypatch.setattr(base, "retrieve", lambda *a, **kw: RetrievalResult(
        method="B_hybrid", query=QUESTION, filter_models=[MODEL],
        candidates=[Candidate(chunk_id=c.chunk_id, rank=i, score=1/i) for i,c in enumerate(ROWS,1)]))
    monkeypatch.setattr(base, "get_chunks", lambda ids: [c for c in ROWS if c.chunk_id in ids])
    calls = scripted(monkeypatch, answer.LlmReply(CONDITION, 12, 3))
    result = answer.answer(QUESTION)
    assert result.status == Status.ANSWERED
    assert "첫 장 인쇄 시간은 7.5초 미만" in result.answer and "첫 복사본 출력 시간은 9초 미만" in result.answer
    assert "상한은 다릅니다" in result.answer and "24 °C, 대기 모드 및 표준 용지함" in result.answer
    assert {c.pdf_page for c in result.citations} == {11,15} and len(calls)==1 and result.metrics.retry_count==0


@pytest.mark.parametrize(("position","updates"), [
    (0, {"text":"첫장 인쇄 시간 7: 24 °C 에서 7.5분 미만"}),
    (1, {"text":"8 대기 모드 및 표준 용지함에서."}),
    (1, {"version":"other"}),
    (2, {"applicable_models":["MFC-L2805DW"]}),
    (2, {"text":"첫 복사본 출력 시간 2: 25 °C 에서 9초 미만"}),
    (3, {"section":"부록 > 사양 › 프린터 사양"}),
])
def test_first_output_rejects_incompatible_rows_or_notes(position, updates):
    rows=list(ROWS)
    rows[position]=rows[position].model_copy(update=updates)
    assert timing_comparison.repair(QUESTION, [MODEL], CONDITION, rows) is None


def test_first_output_does_not_answer_extra_items_or_treat_quoted_refusals_as_whole():
    for extra in (" 전력 소비량은?", " A3 용지 조건은?", " 절전 모드에서도 같나요?"):
        assert timing_comparison.repair(QUESTION+extra,[MODEL],CONDITION,ROWS) is None
    assert timing_comparison.repair(QUESTION,[MODEL],CONDITION+"\n[보류]",ROWS) is None
    assert timing_comparison.repair(QUESTION.replace(MODEL,"HL-L2464DW"),["HL-L2464DW"],CONDITION,ROWS) is None


def test_equal_upper_bounds_are_not_claimed_to_be_equal_actual_times():
    rows=[PRINT,PRINT_NOTE,COPY.model_copy(update={"text":COPY.text.replace("9초","7.5초")}),COPY_NOTE]
    result=timing_comparison.repair(QUESTION,[MODEL],CONDITION,rows)
    assert "시간 상한은 같습니다" in result and "실제" not in result
