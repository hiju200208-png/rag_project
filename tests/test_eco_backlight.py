import pytest

from src.common.schemas import Chunk
from src.generation.eco_backlight import certify


MODEL = "MFC-L2885DW"
QUESTION = f"{MODEL} 에코 모드를 켰을 때 절전 시간과 백라이트 유지 시간은? 조명타이머에서 따로 고를 수 있는 값은?"


def source(page, kind, section, text):
    return Chunk(chunk_id=f"MAN-SAMPLE#p{page}#01", document_id="MAN-SAMPLE", source_url="manual",
                 title="설명서", section=section, pdf_page=page, applicable_models=[MODEL],
                 version="A", collected_at="2026-01-01", chunk_type=kind, text=text)


TABLE = source(4, "table_row", "설정표 › [모든 설정] > [일반 설정]",
               "[환경보호] › [에코 모드] -: 다음 제품 설정을 동시에 켭니다.\n"
               "[환경보호] › [에코 모드] -: [절전 시간:5 분]\n"
               "[환경보호] › [에코 모드] -: [조명타이머:15초]")
MENU = source(8, "procedure", "일반 설정 > LCD 백라이트 On 유지 시간 변경",
              "1. [일반 설정] > [LCD 설정] > [조명타이머]를 누릅니다.\n"
              "2. [15초] , [25초] 또는 [1분] 옵션을 누릅니다.\n3. 를 누릅니다.")


def test_read_preset_and_independent_selection_from_their_sources():
    body, evidence = certify(QUESTION, [MODEL], [TABLE], [TABLE, MENU])
    assert "절전 시간은 5분" in body and "조명 타이머는 15초" in body
    assert "15초, 25초, 1분" in body and "[일반 설정] > [LCD 설정] > [조명타이머]" in body
    assert evidence == [TABLE, MENU]


@pytest.mark.parametrize("menu", [
    MENU.model_copy(update={"applicable_models": ["MFC-T930DW"]}),
    MENU.model_copy(update={"version": "B"}),
    MENU.model_copy(update={"text": MENU.text.replace("15초", "45초")}),
    MENU.model_copy(update={"text": MENU.text.replace("[조명타이머]", "[조명]")}),
    MENU.model_copy(update={"text": MENU.text.replace("또는 [1분]", "이외")}),
])
def test_reject_other_model_edition_menu_and_unverified_choices(menu):
    assert certify(QUESTION, [MODEL], [TABLE], [TABLE, menu]) is None


def test_other_modes_and_unsupported_compound_requests_fall_through():
    table = TABLE.model_copy(update={"text": TABLE.text.replace("[에코 모드] -: [절전 시간:", "[절전 모드] -: [절전 시간:")})
    assert certify(QUESTION, [MODEL], [table], [table, MENU]) is None
    assert certify(QUESTION + " 토너 절약 설정도 알려줘.", [MODEL], [TABLE], [TABLE, MENU]) is None


@pytest.mark.parametrize("addition", ["그리고 LCD 언어 바꾸는 방법도 설명해 줘.", "기본 용지함 용량도 알고 싶어요.",
                                      "열린 작업 목록도 확인할 수 있을까요?"])
def test_unrelated_followup_is_preserved_for_normal_generation(addition):
    assert certify(QUESTION + " " + addition, [MODEL], [TABLE], [TABLE, MENU]) is None
