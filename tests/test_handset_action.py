"""Receiving-status instructions must agree with the action at that step of the manual."""
import pytest

from src.common.schemas import Status
from src.generation import answer, handset_action
from tests.test_generation_number_forms import chunk, patch_search, scripted


MODEL = "MFC-T930DW"
QUESTION = f"{MODEL} LCD에 [수신 중]이 표시됐을 때 송수화기는 어떻게 하나요?"
SOURCE = chunk("MAN-INKJET-CVT830#p207#02", "*51을 누른 다음 LCD에 [수신 중]이 표시될 때까지 "
               "기다렸다가 송수화기를 내려놓으십시오. 팩스 감지를 사용할 수 있습니다.", [MODEL])
REF = f"[{SOURCE.chunk_id}]"
DOWN = "송수화기를 내려놓으십시오."


@pytest.mark.parametrize("direction", ["송수화기를 계속 들고 계십시오.", "수화기를 내려놓지 마세요.",
                                       "송수화기를 놓지 마세요.", "송수화기를 들지 마세요.",
                                       "송수화기를 계속 들고 계세요([수신 중]이 표시된 뒤에도)."])
def test_opposing_or_negated_handset_action_uses_only_the_documented_step(monkeypatch, direction):
    patch_search(monkeypatch, SOURCE)
    original = f"{direction} {REF}"
    assert not answer._claims_are_grounded(original, [MODEL], [SOURCE], question=QUESTION)
    prompts = scripted(monkeypatch, answer.LlmReply(original, 15, 5))
    result = answer.answer(QUESTION)
    assert result.status == Status.ANSWERED
    assert result.answer == f"{DOWN} {REF}"
    assert len(prompts) == 1
    assert result.metrics.retry_count == 0


def test_keeps_other_facts_and_their_citations_on_a_single_line():
    other = chunk("MAN-INKJET-CVT830#p207#01", "외선 전화를 사용할 수 있습니다.", [MODEL])
    first = f"외선 전화를 사용할 수 있습니다. [{other.chunk_id}]"
    last = f"팩스 감지를 사용할 수 있습니다. {REF}"
    mixed = f"{first} 송수화기를 계속 들고 계십시오. {REF} {last}"
    assert handset_action.filter_reply(mixed, QUESTION, [MODEL], [SOURCE, other]).splitlines() == [
        first, f"{DOWN} {REF}", last]
    assert handset_action.filter_reply(f"팩스 감지를 사용할 수 있습니다. 수화기를 계속 들고 계십시오. {REF}",
                                       QUESTION, [MODEL], [SOURCE]).splitlines() == [last, f"{DOWN} {REF}"]


def test_same_page_and_mismatched_owner_cannot_supply_a_different_step():
    other = chunk("MAN-INKJET-CVT830#p207#01", "F/T 벨소리 중에는 송수화기를 들고 기다립니다.", [MODEL])
    mixed = SOURCE.model_copy(update={"text": other.text + " " + SOURCE.text})
    wrong = f"수화기를 계속 들고 계십시오. {REF}"
    assert handset_action.filter_reply(wrong, QUESTION, [MODEL], [mixed]) == f"{DOWN} {REF}"
    unrelated = f"송수화기를 계속 들고 계십시오. [{other.chunk_id}]"
    assert handset_action.filter_reply(unrelated, QUESTION, [MODEL], [SOURCE, other]) == ""
    assert handset_action.filter_reply(wrong, QUESTION, [MODEL],
                                       [SOURCE.model_copy(update={"applicable_models": ["MFC-L2805DW"]})]) == ""
    assert handset_action.filter_reply(unrelated, "F/T 벨소리가 날 때 어떻게 받나요?", [MODEL], [other]) == unrelated
    assert handset_action.filter_reply(wrong, "LCD에 [수신 중]이 표시되기 전까지는?", [MODEL], [SOURCE]) == wrong
    assert handset_action.filter_reply(f"{DOWN} {REF}", QUESTION, [MODEL], [SOURCE]) == f"{DOWN} {REF}"


def test_grounding_retry_cannot_return_reverse_instruction(monkeypatch):
    patch_search(monkeypatch, SOURCE)
    prompts = scripted(monkeypatch, answer.LlmReply("999페이지로 이동하십시오.", 15, 5),
                       answer.LlmReply(f"송수화기를 계속 들고 계십시오. {REF}", 14, 4))
    result = answer.answer(QUESTION)
    assert result.status == Status.ANSWERED and result.answer == f"{DOWN} {REF}"
    assert len(prompts) == 2 and result.metrics.retry_count == 1


BUTTON_MODEL = "MFC-L2805DW"
COMPOUND = (f"{BUTTON_MODEL}에서 팩스 감지가 On인 상태로 [수신 중]이 표시되면 송수화기는 어떻게 하나요? "
            "내선의 원격 코드는 몇 자리로 바꾸며 메뉴 경로는 무엇인가요?")


def _fax_manual():
    def row(page, text, section, kind="text"):
        return chunk(f"MAN-TEST#p{page}#01", text, [BUTTON_MODEL]).model_copy(
            update={"section": section, "chunk_type": kind})

    signal = row(7, "팩스 감지가 On인 경우: LCD에 [수신 중]이(가) 표시되거나, 전화선에서 신호음이 들릴 경우 "
                 "송수화기를 다시 내려 놓습니다. 팩스 감지가 Off인 경우: 외부 버튼을 사용합니다.",
                 "팩스 > 팩스 감지 설정")
    title = "팩스 > 원격 코드 사용 > 원격 코드 변경"
    width = row(11, "숫자 0-9, * 또는 #을 사용하여 네 자리 원격 코드로 변경해 보십시오.", title)
    steps = ["(팩스)을 누릅니다.", "메뉴을 누릅니다.",
             *(f"a 또는 b를 눌러 [{value}] 옵션을 표시한 다음 OK를 누릅니다."
               for value in ("팩스", "수신 설정", "원격 코드", "설정")),
             "새 원격 활성화 코드를 입력한 다음 OK를 누릅니다.", "새 원격 비활성화 코드를 입력한 다음 OK를 누릅니다.",
             "중지/나가기을 누릅니다."]
    menu = row(12, "\n".join(f"{n}. {step}" for n, step in enumerate(steps, 1)),
               title + " › " + BUTTON_MODEL, "procedure")
    return signal, width, menu


def test_handset_and_remote_setup_uses_the_ranked_manual_width_and_model_panel():
    rows = _fax_manual()
    reply, evidence = handset_action.reception_with_remote_codes(COMPOUND, [BUTTON_MODEL], rows)
    assert evidence == rows and answer._claims_are_grounded(reply, [BUTTON_MODEL], rows, question=COMPOUND)
    assert "송수화기를 다시 내려 놓습니다." in reply and "네 자리" in reply
    assert "팩스 버튼 → 메뉴 → [팩스] → [수신 설정] → [원격 코드] → [설정]" in reply
    assert "각각 OK" in reply and all(f"[{row.chunk_id}]" in reply for row in rows)


def test_incomplete_or_different_model_procedure_cannot_complete_the_compound_request():
    signal, width, menu = _fax_manual()
    touch = menu.model_copy(update={"section": menu.section.replace(BUTTON_MODEL, "MFC-L2885DW")})
    other_edition = width.model_copy(update={"version": "another edition"})
    missing_ok = menu.model_copy(update={"text": menu.text.replace("활성화 코드를 입력한 다음 OK를 누릅니다.",
                                                                  "활성화 코드를 입력합니다.")})
    for rows in [(signal, width), (width, menu), (signal, width, touch),
                 (signal, other_edition, menu), (signal, width, missing_ok)]:
        assert handset_action.reception_with_remote_codes(COMPOUND, [BUTTON_MODEL], rows) is None
    for question in (COMPOUND.replace("On인", "Off인"), COMPOUND.replace("표시되면", "표시되기 전에"),
                     COMPOUND + " 추가로 메모리 용량은 얼마인가요?"):
        assert handset_action.reception_with_remote_codes(question, [BUTTON_MODEL], (signal, width, menu)) is None
