import pytest

from src.common.schemas import Status
from src.generation import driver_duplex_finish
from tests.test_generation_requested_source import chunk, run


MODEL = "HL-L2464DW"
QUESTION = f"{MODEL}의 Windows 드라이버에서 자동 양면 인쇄와 수동 양면 인쇄는 어떻게 동작하나요?"
SECTION = "인쇄 > 컴퓨터에서 인쇄(Windows) > 용지 양면에 인쇄(Windows)"


def procedure(page, text):
    return chunk(f"MAN-SAMPLE#p{page}#01", text, [MODEL]).model_copy(update={"section": SECTION, "chunk_type": "procedure"})


INTRO = procedure(15, "양면인쇄 또는 양면인쇄(수동) 옵션을 선택합니다. 양면인쇄 용지 양면에 자동으로 인쇄합니다. "
                  "양면인쇄(수동) 제품이 용지의 한쪽 면에 모든 짝수 번호 페이지를 먼저 인쇄합니다. "
                  "그런 다음 프린터 드라이버는 용지를 다시 넣으라고 지시합니다.")
FINISH = procedure(17, "12. 다음 중 하나를 수행합니다.\n"
                   "• 자동 양면 인쇄의 경우 확인을 다시 클릭한 다음 인쇄 작업을 완료합니다.\n"
                   "• 수동 양면 인쇄의 경우 확인을 다시 클릭하고 화면 지침을 따릅니다.")
DRAFT = ("자동 양면 인쇄는 용지 양면에 자동으로 인쇄합니다. "
         f"수동 양면 인쇄는 짝수 페이지를 먼저 인쇄하고 용지를 다시 넣습니다. [{INTRO.chunk_id}]")


def test_finish_appends_to_the_existing_supported_print_answer(monkeypatch):
    result = run(monkeypatch, QUESTION, DRAFT, [INTRO, FINISH], [MODEL])
    assert result.status == Status.ANSWERED
    assert result.answer.startswith(DRAFT) and "확인을 다시 클릭하고 화면 지침을 따릅니다" in result.answer
    assert {c.pdf_page for c in result.citations} == {15, 17}


def test_restore_inline_finish_citation_without_rewriting_the_answer():
    draft = DRAFT + f" 수동 인쇄에서는 화면 지침을 따릅니다. [{FINISH.chunk_id}]"
    assert driver_duplex_finish.repair(QUESTION, [MODEL], draft, [INTRO], [FINISH]) == (draft, [INTRO, FINISH])
    assert driver_duplex_finish.repair(QUESTION, [MODEL], draft, [INTRO, FINISH], [FINISH]) is None


def test_reuse_existing_confirmation_sentence_without_appending_another_one():
    draft = DRAFT + " 수동 양면 인쇄에서는 확인을 다시 클릭하고 화면 지침을 따릅니다."
    body, _ = driver_duplex_finish.repair(QUESTION, [MODEL], draft, [INTRO], [FINISH])
    assert body == f"{draft} [{FINISH.chunk_id}]"


@pytest.mark.parametrize("change", [
    {"version": "different revision"}, {"source_url": "different manual"},
    {"applicable_models": ["DCP-T830DW"]}, {"section": "복사 > 수동 양면 복사"},
    {"text": FINISH.text.partition("• 수동")[0]},
])
def test_cannot_extend_with_an_unrelated_or_incomplete_procedure(change):
    candidate = FINISH.model_copy(update=change)
    assert driver_duplex_finish.repair(QUESTION, [MODEL], DRAFT, [INTRO], [candidate]) is None


def test_orphan_citation_on_other_claim_is_not_revived():
    draft = DRAFT + f"\n용지함 용량도 확인하세요. [{FINISH.chunk_id}]"
    assert driver_duplex_finish.repair(QUESTION, [MODEL], draft, [INTRO], [FINISH]) is None


def test_completion_does_not_evict_a_previously_attached_source():
    extra = [procedure(n, "기존 근거") for n in (19, 20, 21, 22)]
    draft = DRAFT + "\n" + " ".join(f"[{c.chunk_id}]" for c in extra)
    assert driver_duplex_finish.repair(QUESTION, [MODEL], draft, [INTRO, *extra], [FINISH]) is None
