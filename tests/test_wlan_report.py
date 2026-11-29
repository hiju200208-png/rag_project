import pytest

from src.common.schemas import Chunk
from src.generation import answer, wlan_report

MODEL = "HL-L2464DW"
OTHER = "MFC-L2885DW"
QUESTION = (f"{MODEL}에서 무선 설정이 실패하면 어떻게 다시 시도하나요? "
            "WLAN 보고서 인쇄 메뉴 경로와 인쇄되지 않을 때의 조치는 무엇인가요?")
HEADING = "네트워크 > WLAN 보고서 인쇄 › "


def row(doc, page, part, section, text, model, kind):
    return Chunk(chunk_id=f"{doc}#p{page}#{part:02}", document_id=doc, pdf_page=page,
                 title="테스트 문서", source_url=doc, version="1", collected_at="2026-11-26",
                 applicable_models=[model], section=section, text=text, chunk_type=kind)


GUIDE = row("QSG-TEST", 5, 1, "수동 무선 설정", "설정에 실패한 경우 Brother 제품과 무선 액세스 포인트 또는 "
            "라우터를 재시작하고 설정을 반복합니다.", MODEL, "text")
PANEL = row("MAN-TEST", 8, 1, HEADING + MODEL,
            "1. 메뉴를 누릅니다.\n2. a 또는 b를 눌러 [보고서 인쇄] 옵션을 표시한 다음 OK를 누릅니다.\n"
            "3. a 또는 b를 눌러 [WLAN 보고서] 옵션을 선택한 다음 OK를 누릅니다.\n"
            "4. 시작을 누릅니다. 제품에서 WLAN 보고서를 인쇄합니다.", MODEL, "procedure")
OTHER_PANEL = row("MAN-TEST", 8, 2, HEADING + OTHER, "WLAN 보고서가 인쇄되지 않으면 제품 오류를 확인하십시오. "
                  "오류가 없으면 1분 기다립니다.", OTHER, "procedure")


def test_wlan_answer_uses_the_requested_panel_and_keeps_its_scope():
    sources = [GUIDE, PANEL, OTHER_PANEL]
    text, evidence = wlan_report.certify(QUESTION, [MODEL], sources[:2], sources)
    assert evidence == (GUIDE, PANEL) and answer._claims_are_grounded(text, [MODEL], evidence, question=QUESTION)
    assert "재시작한 뒤 무선 설정을 다시 시도" in text and "[WLAN 보고서]" in text and "시작을 눌러" in text
    assert MODEL + "용" in text and OTHER not in text and "1분" not in text and "오류를 확인" not in text


def test_scope_note_requires_a_complete_target_section_and_separate_model_heading():
    more = OTHER_PANEL.model_copy(update={"applicable_models": [MODEL], "section": HEADING + MODEL})
    assert wlan_report.certify(QUESTION, [MODEL], [GUIDE, PANEL], [GUIDE, PANEL, more]) is None
    prior_edition = OTHER_PANEL.model_copy(update={"version": "0"})
    assert wlan_report.certify(QUESTION, [MODEL], [GUIDE, PANEL], [GUIDE, PANEL, prior_edition]) is None
    assert wlan_report.certify(QUESTION, [MODEL], [GUIDE, OTHER_PANEL], [GUIDE, PANEL, OTHER_PANEL]) is None


@pytest.mark.parametrize("extra", [" 그리고 토너의 무게는 얼마인가요?", " TS-01 오류 코드 의미는?", f" {OTHER}와 비교하세요."])
def test_unrelated_requests_and_other_models_do_not_receive_just_the_two_steps(extra):
    assert not wlan_report.requested(QUESTION + extra, [MODEL])
