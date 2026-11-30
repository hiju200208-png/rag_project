"""Exercise public manual procedures and independent fax symptom paraphrases."""
import pytest

from src.common.schemas import Chunk
from src.generation.fax_reduction import recover


MODEL = "MFC-T930DW"
DOC = "MAN-INKJET-CVT830"
HEADING = "수신 팩스가 너무 클 경우 페이지 크기 축소"
QUESTION = (f"{MODEL}에서 수신 팩스가 분할됩니다. 용지 크기 설정이 올바름을 확인했습니다. "
            "메뉴와 축소율의 기준은 무엇입니까?")


def chunk(page, kind, heading, text):
    return Chunk(chunk_id=f"{DOC}#p{page}#01", document_id=DOC, pdf_page=page, document_type="pdf",
                 applicable_models=[MODEL], chunk_type=kind, text=text, section=heading, title="공개 설명서",
                 source_url="https://example.invalid/manual", version="1", collected_at="2026-01-01")


SYMPTOM = chunk(350, "table_row", "수신 팩스 인쇄",
                "수신 팩스가 나뉘어 두 페이지에 인쇄되거나 빈 페이지가 추가로 수신된 경우 "
                "용지 크기 설정이 올바르지 않을 수 있습니다. 자동 축소를 설정합니다. → 관련 정보: " + HEADING)
STEPS = chunk(181, "procedure", "팩스 > 팩스 수신 > " + HEADING,
              "[자동 축소] 기능이 [설정]인 경우 Brother 제품은 해당 용지에 맞추어 크기를 초과한 수신 팩스 페이지를 줄입니다. "
              "제품은 팩스의 페이지 크기와 용지 크기 설정을 사용하여 축소율을 계산합니다.\n"
              "1. 설정을 누릅니다.\n"
              "2. a 또는 b을 눌러 다음을 선택합니다. a. [팩스]을 선택합니다. OK를 누릅니다. "
              "b. [수신 설정]을 선택합니다. OK를 누릅니다. c. [자동 축소]를 선택합니다. OK를 누릅니다. "
              "d. [설정](또는 [해제])를 선택합니다. OK를 누릅니다.\n3. 중지/나가기을 누릅니다.")


def attempt(*chunks, question=QUESTION, models=(MODEL,), rendered=None):
    rendered = "\n".join(c.text for c in chunks) if rendered is None else rendered
    return recover(question, models, chunks, rendered)


def test_recover_uses_linked_pages_enabled_choice_and_original_rule():
    body = attempt(STEPS, SYMPTOM)
    assert f"자동 축소를 설정합니다. [{SYMPTOM.chunk_id}]" in body
    assert "[설정] > [팩스] > [수신 설정] > [자동 축소] > [설정]" in body and "[해제]" not in body
    assert "각 항목에서 OK" in body and "[중지/나가기]" in body
    assert STEPS.text.splitlines()[0] + f" [{STEPS.chunk_id}]" in body


@pytest.mark.parametrize("changes", [
    {"applicable_models": ["DCP-T830DW"]}, {"document_type": "html"},
    {"pdf_page_end": 182}, {"section": "팩스 > 송신 설정"},
    {"text": STEPS.text.replace("용지 크기 설정을", "원고의 매수를")},
    {"text": STEPS.text.replace("OK를 누릅니다.", "", 1)},
    {"text": STEPS.text.replace("[설정]인 경우", "[해제]인 경우")},
    {"text": STEPS.text.replace("c. [자동 축소]", "c. [다른 설정]")},
])
def test_ambiguous_or_incomplete_manual_cannot_recover(changes):
    assert attempt(SYMPTOM, STEPS.model_copy(update=changes)) is None


def test_requires_both_visible_unique_linked_sources():
    assert attempt(SYMPTOM) is None and attempt(STEPS) is None
    assert attempt(SYMPTOM, STEPS, rendered=STEPS.text) is None
    assert attempt(SYMPTOM, STEPS, rendered=SYMPTOM.text + STEPS.text[:-18]) is None
    assert attempt(SYMPTOM, STEPS, STEPS.model_copy(update={"chunk_id":f"{DOC}#p181#02"})) is None
    incoming = SYMPTOM.model_copy(update={"text":SYMPTOM.text.replace("자동 축소를 설정", "용지 크기를 설정")})
    assert attempt(incoming, STEPS) is None


@pytest.mark.parametrize("question", [
    QUESTION.replace("수신 팩스", "송신 팩스"), QUESTION.replace("올바름", "맞지 않음"),
    QUESTION + " 그리고 수동으로 지정할 수 있는 퍼센트도 알려주세요.",
    QUESTION.replace("축소율의 기준", "잉크 사용량"), QUESTION + " DCP-T830DW도 같은가요?",
])
def test_other_symptoms_models_and_requests_keep_normal_decision(question):
    assert attempt(SYMPTOM, STEPS, question=question) is None
