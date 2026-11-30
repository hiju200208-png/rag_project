import pytest

from src.common.schemas import Status
from src.generation import wlan_key_edit
from tests.test_generation_requested_source import chunk, run


MODEL = "DCP-T835DW"
QUERY = f"{MODEL}에서 WLAN 활성화 메시지가 뜨면 무엇을 선택하고 암호 입력 중 오타는 어떻게 수정하나요?"
TITLE = "Brother 제품에서 텍스트 입력"


def source(cid, heading, text):
    return chunk(cid, text, [MODEL]).model_copy(update={"section": heading + " › " + MODEL})


GUIDE = source("QSG-SAMPLE#p2#01", "빠른 설정 가이드 > 수동 무선 설정",
               "[WLAN Enable? (WLAN 활성화?)] 메시지가 LCD에 나타납니다.\n3. 을 눌러 [On (설정)]을 선택합니다.\n"
               f"네트워크 키 입력 방법은 온라인 사용자 설명서의 {TITLE}을 참조하십시오.")
WIZARD = source("MAN-SAMPLE#p8#01", "네트워크 > 제품의 제어판 설정 마법사를 사용하여 제품의 무선 네트워크 구성",
                "[WLAN Enable? (WLAN 활성화?)] 메시지가 나타나면 a를 눌러 [On (설정)]을 선택합니다.")
EDIT = source("MAN-SAMPLE#p3#01", f"제품 소개 > {TITLE}",
              "잘못 입력한 숫자 또는 문자를 변경하려면 확대/축소 또는 복사 / 스캔 옵션을 여러 번 눌러 잘못된 문자로 "
              "강조 표시를 이동합니다. 그런 다음 a 또는 b를 반복적으로 눌러 올바른 문자를 다시 입력합니다.")


def test_entry_point_completes_both_steps_after_one_draft(monkeypatch):
    result = run(monkeypatch, QUERY, f"On을 선택합니다. [{GUIDE.chunk_id}]", [GUIDE, WIZARD, EDIT], [MODEL])
    assert result.status == Status.ANSWERED
    assert "a를 눌러 [On (설정)]" in result.answer
    assert "확대/축소 또는 복사/스캔 옵션" in result.answer and "커서" in result.answer
    assert "a 또는 b를 반복적으로 눌러" in result.answer
    assert {c.chunk_id for c in result.citations} == {GUIDE.chunk_id, WIZARD.chunk_id, EDIT.chunk_id}


def test_guide_can_find_linked_edit_outside_initial_ranking():
    body, sources = wlan_key_edit.certify(QUERY, [MODEL], [GUIDE, WIZARD], [EDIT])
    assert all(f"[{c.chunk_id}]" in body for c in sources)


@pytest.mark.parametrize("edit", [
    EDIT.model_copy(update={"version": "different edition"}),
    EDIT.model_copy(update={"source_url": "different manual"}),
    EDIT.model_copy(update={"section": f"제품 소개 > {TITLE} › MFC-T930DW"}),
    EDIT.model_copy(update={"applicable_models": ["MFC-T930DW"]}),
    EDIT.model_copy(update={"text": EDIT.text.partition("그런 다음")[0]}),
])
def test_edit_must_be_complete_and_bound_to_manual_and_model(edit):
    assert wlan_key_edit.certify(QUERY, [MODEL], [GUIDE, WIZARD], [edit]) is None


@pytest.mark.parametrize("guide,wizard", [
    (GUIDE.model_copy(update={"text": GUIDE.text.replace(TITLE, "문자표")}), WIZARD),
    (GUIDE.model_copy(update={"text": GUIDE.text.replace("3. 을", "3. b를")}), WIZARD),
    (GUIDE, WIZARD.model_copy(update={"section": f"네트워크 > WPS 원푸시 방법 › {MODEL}"})),
    (GUIDE, WIZARD.model_copy(update={"text": WIZARD.text.replace("[On (설정)]", "[Off (해제)]")})),
])
def test_conflicting_or_unrelated_wlan_procedure_is_not_certified(guide, wizard):
    assert wlan_key_edit.certify(QUERY, [MODEL], [guide, wizard], [EDIT]) is None


@pytest.mark.parametrize("question", [
    QUERY + " WLAN 보고서는 어디서 인쇄하나요?",
    QUERY.replace("수정하나요", "수정하고 LCD 언어를 바꾸나요"),
    QUERY.replace("오타", "오류 코드"),
    QUERY.replace("활성화", "비활성화"),
    QUERY.replace(MODEL, MODEL + "와 MFC-T930DW"),
])
def test_other_ask_or_panel_is_left_to_normal_generation(question):
    assert not wlan_key_edit.requested(question, [MODEL])
