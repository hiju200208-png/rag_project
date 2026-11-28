"""LCD control confirmations and the touch-panel alternative in the public manuals."""
import pytest

from src.common.schemas import Chunk
from src.generation.panel_confirmations import repair


def procedure(model, section, text):
    return Chunk(document_id="MAN-EXAMPLE", chunk_id="MAN-EXAMPLE#p8#01", pdf_page=8,
                 applicable_models=[model], title="Brother 설명서", section=section,
                 source_url="https://example.invalid/manual", version="KOR 버전 0",
                 collected_at="2026-01-01", text=text, chunk_type="procedure")


INK = "MFC-T930DW"
LASER = "DCP-L2640DW"
RINGS = procedure(INK, "제품이 응답하기 전 벨울림 횟수 설정(벨울림 지연)",
    "1. 설정을 누릅니다.\n2. a 또는 b을 눌러 다음을 선택합니다. "
    "a. [팩스]을 선택합니다. OK를 누릅니다. b. [수신 설정]를 선택합니다. OK를 누릅니다. "
    "c. [벨소리 지연]를 선택합니다. OK를 누릅니다. "
    "d. 응답하기 전에 벨소리를 울릴 횟수를 누릅니다. OK를 누릅니다.\n3. 중지/나가기을 누릅니다.")
TONER = procedure(LASER, f"일반 설정 > 계속 모드 설정 › {LASER}/HL-L2464DW",
    "1. 메뉴을 누릅니다.\n2. a 또는 b를 눌러 [일반 설정] 옵션을 표시한 다음 OK를 누릅니다.\n"
    "3. a 또는 b를 눌러 [토너 교체] 옵션을 표시한 다음 OK를 누릅니다.\n"
    "4. a 또는 b를 눌러 [계속] 또는 [중지] 옵션을 표시한 다음 OK를 누릅니다.\n5. 중지/나가기을 누릅니다.")
REF = " [MAN-EXAMPLE#p8#01]"
RING_QUERY = f"{INK} 벨울림 지연 경로를 알려주세요."
TONER_QUERY = f"{LASER} 토너 계속 모드를 켜는 방법은?"
RING_ROUTE = "[설정] > [팩스] > [수신 설정] > [벨소리 지연] > 횟수 선택 > [중지/나가기]"
TONER_ROUTE = "[메뉴] → [일반 설정] → [토너 교체] → [계속]을 선택하고 [중지/나가기]를 누릅니다."


def test_only_adds_the_missing_confirmations_after_cited_menu_choices():
    before = "메뉴에서 " + RING_ROUTE.replace("[팩스] >", "[팩스] > OK >") + REF + "\r\n다른 설정은 유지됩니다."
    expected = before.replace("[수신 설정] >", "[수신 설정] > OK >").replace(
        "[벨소리 지연] >", "[벨소리 지연] > OK >").replace("횟수 선택 >", "횟수 선택 > OK >")
    assert repair(before, RING_QUERY, [INK], [RINGS]) == expected
    assert repair(expected, RING_QUERY, [INK], [RINGS]) == expected


def test_preserves_the_action_verb_exit_button_and_separate_warning():
    before = "다시 활성화하려면 " + TONER_ROUTE + " 오류가 표시되면 모드를 변경할 수 없습니다." + REF
    expected = before.replace("[일반 설정] →", "[일반 설정] → OK →").replace("[토너 교체] →", "[토너 교체] → OK →")
    expected = expected.replace("선택하고 [중지/나가기]", "선택하고 OK를 누른 뒤 [중지/나가기]")
    assert repair(before, TONER_QUERY, [LASER], [TONER]) == expected
    assert repair(expected, TONER_QUERY, [LASER], [TONER]) == expected


@pytest.mark.parametrize("draft", [
    TONER_ROUTE, TONER_ROUTE.replace("일반 설정", "용지 설정") + REF,
    TONER_ROUTE.replace("[일반 설정] →", "[일반 설정] → [뒤로] →") + REF,
    TONER_ROUTE.replace("[계속]", "[중지]") + REF,
    TONER_ROUTE.replace("[메뉴] →", "[메뉴] → OK →") + REF,
    TONER_ROUTE.replace("[메뉴]", "[설정] → [메뉴]") + REF,
    TONER_ROUTE.replace("[일반 설정] →", "[일반 설정] → OK → OK →") + REF,
    TONER_ROUTE.replace("누릅니다.", "누르지 마십시오.") + REF,
    TONER_ROUTE + REF + " [MAN-OTHER#p12#01]",
    "MFC-L2885DW에서는 " + TONER_ROUTE + REF,
    "각 단계에서 OK를 누릅니다. " + TONER_ROUTE + REF,
])
def test_leaves_contradictory_or_already_qualified_instructions_untouched(draft):
    assert repair(draft, TONER_QUERY, [LASER], [TONER]) == draft


@pytest.mark.parametrize("updated", [
    {"applicable_models": ["MFC-L2885DW"]},
    {"section": "일반 설정 > 계속 모드 설정 › MFC-L2885DW"},
    {"chunk_type":"text"},
    {"text":TONER.text.replace("[토너 교체] 옵션을 표시한 다음 OK", "[토너 교체] 옵션을 표시한 다음 메뉴")},
    {"text":"1. [설정] > [모든 설정] > [일반 설정] > [토너 교체]을 누릅니다.\n2. [계속] 또는 [중지]을 누릅니다."},
])
def test_requires_the_matching_physical_lcd_procedure(updated):
    before = TONER_ROUTE + REF
    assert repair(before, TONER_QUERY, [LASER], [TONER.model_copy(update=updated)]) == before


def test_ring_count_itself_needs_a_cited_ok():
    before = RING_ROUTE + REF
    changed = RINGS.model_copy(update={"text":RINGS.text.replace("횟수를 누릅니다. OK를 누릅니다.", "횟수를 누릅니다.")})
    assert repair(before, RING_QUERY, [INK], [changed]) == before
