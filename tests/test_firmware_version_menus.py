import pytest

from src.common.schemas import Status
from src.generation import firmware_version_menus as menus
from tests.test_generation_requested_source import chunk, run


MODELS = ["DCP-L2605DW", "MFC-L2885DW"]
Q = "와 ".join(MODELS) + "의 제어판에서 펌웨어 버전 확인 메뉴 경로를 알려주세요."


def row(page, model, kind, section, text):
    return chunk(f"MAN-LASER-CVL2508#p{page}#01", text, [model]).model_copy(
        update={"section": section, "chunk_type": kind})


LCD = row(10, MODELS[0], "procedure", "제품 정보 확인 › " + MODELS[0],
          "[기기 정보] 옵션을 선택합니다. [버전] 제품의 펌웨어 버전을 검사합니다.")
TOUCH = row(11, MODELS[1], "procedure", "제품 정보 확인 › " + MODELS[1],
            "[설정] > [기기 정보]를 누릅니다. [펌웨어 버전] 제품의 펌웨어 버전을 검사합니다.")
ENTRY = row(20, MODELS[0], "table_row", "설정 테이블 › [기기 정보]",
            "[버전] › [기본 버전]: 제품의 펌웨어 버전을 검사합니다.")


def test_recover_model_bound_version_paths_from_the_manual(monkeypatch):
    result = run(monkeypatch, Q, "INSUFFICIENT_EVIDENCE", [LCD, TOUCH, ENTRY], MODELS)
    assert result.status == Status.ANSWERED
    lcd, touchscreen = result.answer.splitlines()
    assert MODELS[0] in lcd and "[버전]" in lcd and "[기본 버전]" in lcd
    assert MODELS[1] in touchscreen and "[설정] > [기기 정보]" in touchscreen and "[펌웨어 버전]" in touchscreen
    assert {c.pdf_page for c in result.citations} == {10, 11, 20}


def test_keep_only_complete_cited_drafts_on_standard_path():
    proof = menus.certify(Q, MODELS, [LCD, TOUCH], [ENTRY])
    text, sources = proof
    assert menus.covers_draft(text, MODELS, sources)
    assert not menus.covers_draft(text.replace("[기본 버전]", ""), MODELS, sources)
    assert not menus.covers_draft(text.replace(ENTRY.chunk_id, TOUCH.chunk_id), MODELS, sources)
    assert not menus.covers_draft(text.replace("선택합니다", "선택하지 않습니다"), MODELS, sources)


@pytest.mark.parametrize("change", [
    {"section": "다른 표 › [초기 설정]"}, {"version": "다른 판"}, {"source_url": "다른 문서"},
    {"text": "[다른 버전] › [기본 버전]: 제품의 펌웨어 버전을 검사합니다."},
    {"applicable_models": [MODELS[1]]}, {"pdf_page": 99},
    {"text": ENTRY.text + "\n[버전] › [보안 버전]: 제품의 펌웨어 버전을 검사합니다."},
])
def test_lcd_does_not_take_an_unbound_or_ambiguous_child(change):
    assert menus.certify(Q, MODELS, [LCD, TOUCH], [ENTRY.model_copy(update=change)]) is None


@pytest.mark.parametrize("question", [
    Q + " 설치된 최신 버전 번호는 얼마인가요?", Q + " LCD 언어 변경 방법도 알려주세요.",
    Q.replace("버전 확인", "자동 업데이트"), Q.replace(MODELS[1], "MFC-L9990DW"),
    f"{MODELS[0]} 제어판에 있는 펌웨어 버전은?",
])
def test_version_numbers_and_other_actions_stay_with_normal_answer(question):
    assert not menus.requested(question, MODELS[:1] if MODELS[1] not in question else MODELS)
