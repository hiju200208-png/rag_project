import pytest

from src.common.schemas import Chunk
from src.generation.answer import _declines_only_requested_measure
from src.generation.lock_settings import repair

MODEL = "MFC-L2805DW"
OTHER = "MFC-L2885DW"
QUESTION = f"{MODEL}에서 설정 잠금 암호를 등록하는 메뉴 경로는?"
SECTION = f"보안 > 설정 잠금 암호 설정 › {MODEL}"


def chunk(index, text):
    return Chunk(document_id="MAN-EXAMPLE", chunk_id=f"MAN-EXAMPLE#p77#{index:02}", source_url="https://example.invalid",
                 pdf_page=77, title="매뉴얼", applicable_models=[MODEL], section=SECTION, chunk_type="procedure",
                 version="v1", collected_at="2026-01-01", text=text)


START = chunk(1, "1. 메뉴을 누릅니다.\n2. a 또는 b를 눌러 [기본 설정] 옵션을 표시한 다음 OK를 누릅니다.")
SUBMENU = chunk(2, f"3. ({MODEL}) a 또는 b를 눌러 [접근 제어] 옵션을 표시한 다음 OK를 누릅니다.")
END = chunk(3, "4. a 또는 b를 눌러 [설정 잠금] 옵션을 표시한 다음 OK를 누릅니다.")
DRAFT = (f"등록 경로는 [메뉴] → [기본 설정] → [설정 잠금]입니다. [{START.chunk_id}] [{END.chunk_id}]\n"
         f"a 또는 b로 [설정 잠금]을 표시하고 OK를 누릅니다. [{END.chunk_id}]")


def test_inserts_the_model_specific_lcd_submenu_without_disturbing_remainder():
    chunks = [END, START, SUBMENU]
    result, same = repair(QUESTION, [MODEL], DRAFT, chunks)
    assert "[메뉴] → [기본 설정] → [접근 제어] → [설정 잠금]" in result
    assert "a 또는 b로 [접근 제어] 옵션을 선택해 OK를 누른 다음 a 또는 b로 [설정 잠금]" in result
    assert result.count(f"[{SUBMENU.chunk_id}]") == 2 and same is chunks
    assert repair(QUESTION, [MODEL], result, chunks) is None


@pytest.mark.parametrize("source", [
    SUBMENU.model_copy(update={"text": SUBMENU.text.replace(MODEL, OTHER)}),
    SUBMENU.model_copy(update={"applicable_models": [OTHER]}),
    SUBMENU.model_copy(update={"text": SUBMENU.text.replace("3.", "4.")}),
    SUBMENU.model_copy(update={"text": SUBMENU.text.replace(f"({MODEL}) ", "")}),
    SUBMENU.model_copy(update={"version": "different"}),
    SUBMENU.model_copy(update={"section": SECTION.replace("암호 설정", "암호 변경")}),
])
def test_omissions_are_only_repaired_using_a_contiguous_matching_edition_and_model(source):
    assert repair(QUESTION, [MODEL], DRAFT, [START, END, source]) is None


def test_ambiguous_or_negative_routes_are_preserved():
    assert repair(QUESTION, [MODEL], DRAFT, [START, END, SUBMENU, SUBMENU]) is None
    assert repair(QUESTION, [MODEL], "잘못된 경로: " + DRAFT, [START, END, SUBMENU]) is None


def test_only_an_unanswered_page_count_is_an_abstention():
    missing = "추가 인쇄 가능 페이지 수는 설명서에 명시되어 있지 않습니다."
    question = "알림 후 몇 페이지를 더 출력할 수 있나요?"
    assert _declines_only_requested_measure(question, missing)
    assert _declines_only_requested_measure("추가로 몇 쪽 인쇄할 수 있나요?", missing)
    assert not _declines_only_requested_measure(question, "남은 수량은 60페이지입니다.")
    assert not _declines_only_requested_measure("경고는 어떤 뜻이고 몇 페이지 남았나요?", missing)
    assert not _declines_only_requested_measure("작업은 몇 시간 걸리나요?", missing)
