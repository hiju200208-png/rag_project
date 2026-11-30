import pytest

from src.common.schemas import Status
from src.generation import nup_layout_limits
from tests.test_generation_requested_source import chunk, run


MODEL = "DCP-T830DW"
Q = f"{MODEL}의 Windows 드라이버 멀티페이지 인쇄와 복사 레이아웃은 각각 최대 몇 페이지인가요?"
OVERVIEW = "복사 > 페이지 레이아웃 복사본 만들기(N in 1 또는 포스터)"


def evidence(n, section, text):
    return chunk(f"MAN-INKJET-CVT830#p{n}#01", text, [MODEL]).model_copy(update={"section": section})


DRIVER = evidence(11, "인쇄 > 컴퓨터에서 인쇄(Windows) > N in 1 인쇄",
                  "멀티페이지 드롭다운 목록을 클릭한 다음 2 in 1, 4 in 1 또는 12 in 1 옵션을 선택합니다.")
INTRO = evidence(23, OVERVIEW, "N in 1 복사 기능을 사용하면 두 페이지나 여섯 페이지를 하나의 페이지에 복사합니다.")
PANEL = evidence(24, f"{OVERVIEW} › {MODEL}", "옵션 설명 [2in1(P)] [6in1(L)] [포스터(9x9)]")


def test_print_and_copy_limits_use_independent_option_lists(monkeypatch):
    result = run(monkeypatch, Q, f"드라이버는 12 in 1을 지원합니다. [{DRIVER.chunk_id}]",
                 [DRIVER, INTRO, PANEL], [MODEL])
    assert result.status == Status.ANSWERED
    assert "최대 12페이지" in result.answer and "최대 여섯 페이지" in result.answer
    assert "6in1(L)" in result.answer
    assert {c.pdf_page for c in result.citations} == {11, 23, 24}


@pytest.mark.parametrize("change", [
    {"section": OVERVIEW + " › MFC-T930DW"}, {"version": "unrelated manual edition"},
    {"source_url": "other source"}, {"applicable_models": ["MFC-T930DW"]},
    {"text": "[2in1(P)] [Poster(6x6)]"}, {"text": "[6in1(P)] [8in1(L)]"},
])
def test_copy_options_must_support_the_same_model_edition_and_count(change):
    assert nup_layout_limits.certify(Q, [MODEL], [DRIVER, INTRO], [PANEL.model_copy(update=change)]) is None


@pytest.mark.parametrize("question", [
    Q + " LCD 표시 언어도 바꿀 수 있나요?", Q.rstrip("?") + " 그리고 용지함 용량은 얼마인가요?",
    Q.rstrip("?") + ", 복사 옵션 설정은 어떻게 하나요?", Q.replace("Windows", "macOS"),
    Q.replace("복사 레이아웃", "양면 복사 레이아웃"),
    Q.replace(MODEL, MODEL + "와 MFC-T930DW"),
])
def test_request_with_extra_conditions_or_tasks_is_left_to_normal_generation(question):
    assert not nup_layout_limits.requested(question, [MODEL])
