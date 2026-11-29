"""LCD control confirmations and the touch-panel alternative in the public manuals."""
import pytest

from src.common.schemas import Chunk, Status
from src.generation import answer
from src.generation.panel_confirmations import repair
from tests.test_generation_number_forms import patch_search, scripted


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


LANGUAGE = procedure(LASER, "빠른 설정 가이드 > 언어를 선택합니다 › LCD 모델의 경우",
    "1. 메뉴 (Menu)를 누릅니다.\n2. ▼ 또는 ▲를 눌러 [기본 설정]을 표시한 다음 OK를 누릅니다.\n"
    "3. ▼ 또는 ▲를 눌러 [표시 언어]를 표시한 다음 OK를 누릅니다.\n"
    "4. ▼ 또는 ▲를 눌러 언어를 선택한 다음 OK를 누릅니다.\n5. 중지/나가기 (Stop/Exit)를 누릅니다.").model_copy(
        update={"document_id": "QSG-TEST", "chunk_id": "QSG-TEST#p8#01"})
LANG_QUERY = f"{LASER} LCD 표시 언어를 바꾸는 메뉴 경로는 무엇인가요?"
LANG_REF = f" [{LANGUAGE.chunk_id}]"
LANG_ROUTE = "메뉴(Menu) → [기본 설정] → [표시 언어]에서 원하는 언어를 선택하고 OK를 누른 뒤 중지/나가기를 누릅니다."


def test_lcd_language_restores_only_intermediate_oks_without_rewriting_the_route():
    for route, missing in ((LANG_ROUTE, "[기본 설정] 선택 후 OK, [표시 언어] 선택 후 OK"),
                           (LANG_ROUTE.replace("[기본 설정] →", "[기본 설정] → OK →"), "[표시 언어] 선택 후 OK"),
                           ("메뉴 > 기본 설정 > 표시 언어 > 원하는 언어 > OK > 중지/나가기", "[기본 설정] 선택 후 OK, [표시 언어] 선택 후 OK")):
        draft = route + LANG_REF
        complete = repair(draft, LANG_QUERY, [LASER], [LANGUAGE])
        assert complete == f"{draft}\n중간 메뉴에서는 {missing}를 누릅니다.{LANG_REF}"
        assert repair(complete, LANG_QUERY, [LASER], [LANGUAGE]) == complete


def test_lcd_language_preserves_full_or_contradictory_drafts_and_requires_applicable_source():
    full = ("메뉴를 누릅니다." + LANG_REF + "\n[기본 설정]을 선택한 후 OK를 누릅니다." + LANG_REF
            + "\n[표시 언어]를 선택한 후 OK를 누릅니다." + LANG_REF + "\n원하는 언어를 선택하고 OK를 누릅니다." + LANG_REF)
    for draft in (full, LANG_ROUTE, LANG_ROUTE + LANG_REF + " [MAN-OTHER#p4#01]",
                  LANG_ROUTE.replace("→", "→ [뒤로] →", 2) + LANG_REF,
                  "각 단계에서 OK를 누릅니다. " + LANG_ROUTE + LANG_REF,
                  "OK는 누르지 않습니다. " + LANG_ROUTE + LANG_REF):
        assert repair(draft, LANG_QUERY, [LASER], [LANGUAGE]) == draft
    before = LANG_ROUTE + LANG_REF
    for row in (LANGUAGE.model_copy(update={"section": "빠른 설정 가이드 > 언어 선택 › 터치스크린 모델의 경우"}),
                LANGUAGE.model_copy(update={"applicable_models": ["MFC-L2885DW"]}),
                LANGUAGE.model_copy(update={"text": LANGUAGE.text.replace("다음 OK를 누릅니다.", "다음 메뉴를 누릅니다.", 1)})):
        assert repair(before, LANG_QUERY, [LASER], [row]) == before
    assert repair(before, LANG_QUERY.replace("LCD", "터치스크린"), [LASER], [LANGUAGE]) == before


def test_cited_lcd_route_is_completed_without_requesting_another_draft(monkeypatch):
    patch_search(monkeypatch, LANGUAGE)
    calls = scripted(monkeypatch, answer.LlmReply(LANG_ROUTE + LANG_REF, 10, 2))
    result = answer.answer(LANG_QUERY)
    assert result.status == Status.ANSWERED and result.metrics.retry_count == 0 and len(calls) == 1
    assert result.answer.startswith(LANG_ROUTE + LANG_REF)
    assert "[기본 설정] 선택 후 OK, [표시 언어] 선택 후 OK" in result.answer
    assert [c.chunk_id for c in result.citations] == [LANGUAGE.chunk_id]


def test_arrow_language_route_confirms_choices_in_order_and_keeps_country_caveat():
    caveat = "일부 국가에서는 LCD 언어 변경 기능을 사용할 수 없습니다." + REF
    route = "메뉴 (Menu) > [기본 설정] > [표시 언어] > 원하는 언어를 선택하고 OK를 누른 뒤 중지/나가기를 누릅니다." + LANG_REF
    expected = route.replace("[기본 설정] >", "[기본 설정] > OK >").replace("[표시 언어] >", "[표시 언어] > OK >")
    qualifier = procedure(LASER, "LCD에서 언어 변경", caveat.removesuffix(REF))
    sources = [LANGUAGE, qualifier]
    for before in (route, route.replace("[표시 언어] >", "[표시 언어] > OK >"), expected):
        draft = before + "\r\n" + caveat
        assert repair(draft, LANG_QUERY, [LASER], sources) == expected + "\r\n" + caveat
    complete = route + "\n중간 메뉴에서는 [기본 설정] 선택 후 OK, [표시 언어] 선택 후 OK를 누릅니다." + LANG_REF
    assert repair(complete, LANG_QUERY, [LASER], sources) == complete
    for suffix in (" " + caveat, "\nOK를 누르지 마세요." + REF,
                   "\n" + caveat.replace(REF, " [MAN-UNKNOWN#p4#01]")):
        assert repair(route + suffix, LANG_QUERY, [LASER], sources) == route + suffix
    assert repair(route + "\n" + caveat, LANG_QUERY, [LASER], [LANGUAGE, RINGS]) == route + "\n" + caveat
