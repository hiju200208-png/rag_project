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
