"""Driver tab hierarchy and poor-fixing hardware advice from the public PDF."""
import pytest

from src.common.schemas import Chunk
from src.generation.toner_fixing import certify, requested


MODEL = "DCP-L2640DW"
QUALITY = "문제 해결 > 인쇄 품질 개선 › \x14"
DRIVER = "인쇄 > 컴퓨터에서 인쇄(Windows) > 인쇄 설정(Windows) › 고급 탭"
QUESTION = f"{MODEL} 토너 정착 불량입니다. 기기 점검 절차와 Windows 드라이버 설정 경로를 알려주세요."
LEVERS = ("후면 커버 안에 있는 2개의 녹색 레버가 위로 향해있는지 확인합니다. "
          "2개의 녹색 레버를 멈출 때까지 위로 올립니다.")
MENU = "[고급] > [다른 인쇄 옵션] > [출력물의 품질향상]"


def chunk(page, index, body, section=QUALITY, kind="table_row"):
    doc = "MAN-LASER-CVL2508"
    return Chunk(document_id=doc, chunk_id=f"{doc}#p{page}#{index:02}", pdf_page=page,
                 applicable_models=[MODEL], title="흑백 레이저 설명서", source_url="https://example.invalid/manual",
                 text=body, section=section, version="KOR 버전 0", collected_at="2026-01-01", chunk_type=kind)


SAMPLE = "ABCDEFGHIJKLMNOPQRSTUVWXYZ. 0123456789. abcdefghijklmnopqrstuvwxyz."
HEAD = chunk(478, 7, ": 용지함의 용지 스택을 뒤집거나 용지함에서 용지를 180° 돌립니다.\n"
             "구겨짐 또는 접힌 자국: 후면 커버 안에 있는 2개의 녹색 레버가 위로 향해있")
MIDDLE = chunk(478, 8, f"{SAMPLE} {SAMPLE} 는지 확인합니다. 2개의 녹색 레버를 멈출 때까지 위 "
               f"{SAMPLE} {SAMPLE}", kind="text")
END = chunk(478, 9, "로 올립니다.")
REMEDIES = chunk(479, 1, "프린터 드라이버에서 토너 정착 향상 모드를 선택합니다.\n"
                 "봉투를 인쇄할 때 후면 커버 안의 2개의 녹색 레버가봉투 위치로 내려져 있는지 확인합니다.")
TAB = chunk(68, 2, "1. 비례축소 문서의 페이지 크기를 크게 하거나 작게 하려면 이 옵션을 선택합니다.", DRIVER, "procedure")
OPTION = chunk(69, 1, "9. 다른 인쇄 옵션 농도 조절 인쇄 농도를 지정합니다. 출력물의 품질향상 용지 말림 정도를 줄이고 "
               "토너 정착을 개선하려면 이 옵션을 선택합니다.", DRIVER, "procedure")
ENTRY = chunk(65, 1, "모든 Windows 응용 프로그램의 설정을 바꿉니다. 일반 탭을 클릭한 다음 인쇄 기본 설정 또는 기본설정을 "
              "클릭합니다.", "기본 인쇄 설정 변경(Windows)", "procedure")
SOURCES = [HEAD, MIDDLE, END, REMEDIES, TAB, OPTION, ENTRY]
MODE = f"토너 정착 향상 모드를 선택합니다. [{REMEDIES.chunk_id}]"


def test_reconstructs_only_the_physical_table_row_and_keeps_the_driver_entry_and_envelope_advice():
    assert requested(QUESTION, [MODEL])
    plan = certify(MODEL, [REMEDIES, ENTRY], reversed(SOURCES))
    assert plan.chunks[1].text == LEVERS and plan.chunks[1].chunk_id == HEAD.chunk_id
    assert plan.chunks[0].text == REMEDIES.text and plan.chunks[0].section == "문제 해결 > 인쇄 품질 개선"
    assert plan.chunks[2].text.startswith("고급 탭\n") and plan.chunks[-1] == ENTRY
    prefix = "Windows 인쇄 기본 설정 > "
    route = f"{prefix}다른 인쇄 옵션 > 출력물의 품질향상에서 설정합니다. [{ENTRY.chunk_id}] [{OPTION.chunk_id}]"
    envelope = f"봉투 인쇄 전에 레버를 봉투 위치로 내립니다. [{REMEDIES.chunk_id}]"
    media = f"사용 중인 용지 종류를 드라이버에 지정합니다. [{REMEDIES.chunk_id}]"
    result = plan.repair("\n".join((media, MODE, route, envelope)))
    assert result.splitlines()[0] == f"{LEVERS} [{HEAD.chunk_id}]"
    assert prefix + MENU in result and f"[{TAB.chunk_id}]" in result
    assert all(line in result.splitlines() for line in (media, MODE, envelope))
    assert plan.repair(result) == result


def test_certifies_a_clean_labeled_row_without_the_reviewed_edition():
    direct = chunk(478, 3, "정착 상태가 나쁨: " + LEVERS)
    rows = [c.model_copy(update={"version": "다음 판"}) for c in [REMEDIES, direct, TAB, OPTION]]
    plan = certify(MODEL, [rows[0]], rows)
    result = plan.repair(MODE)
    assert LEVERS in result and MENU in result
    assert plan.repair(result) == result
    assert certify(MODEL, [rows[0]], rows + [rows[1]]) is None


@pytest.mark.parametrize(("index", "edit"), [
    (0, {"applicable_models": ["DCP-T830DW"]}),
    (1, {"version": "다음 판"}),
    (1, {"text": MIDDLE.text.replace("멈출 때까지 위", "멈출 때까지 아래")}),
    (2, {"text": "로 내립니다."}),
    (2, {"source_url": "https://example.invalid/another-edition"}),
    (4, {"section": DRIVER.replace("고급", "기본")}),
    (5, {"section": DRIVER.replace("Windows", "macOS")}),
    (5, {"text": OPTION.text.replace("출력물의 품질향상", "\n10. 절약 출력물의 품질향상")}),
])
def test_rejects_mismatched_source_edition_direction_platform_or_tab(index, edit):
    rows = SOURCES.copy()
    rows[index] = rows[index].model_copy(update=edit)
    assert certify(MODEL, [REMEDIES, ENTRY], rows) is None


@pytest.mark.parametrize("question", [
    QUESTION.replace("Windows", "macOS"), QUESTION + " Mac에서도?", QUESTION.replace("토너", "봉투 토너"),
    QUESTION.replace("정착 불량", "줄무늬"), QUESTION.replace("정착 불량입니다", "정착 불량이 아닙니다"),
    QUESTION + " 스캔 속도도?", QUESTION.replace(MODEL, "DCP-T830DW"),
])
def test_other_platform_media_model_or_intent_uses_normal_retrieval(question):
    assert not requested(question, [MODEL])


@pytest.mark.parametrize("line", [
    "macOS에서 다른 인쇄 옵션 > 출력물의 품질향상을 찾습니다.",
    "기본 탭 > 다른 인쇄 옵션 > 출력물의 품질향상을 누릅니다.",
    "네트워크 관리 > 다른 인쇄 옵션 > 출력물의 품질향상을 누릅니다.",
    "다른 인쇄 옵션 > 출력물의 품질향상을 선택하지 않습니다.",
    "후면 커버의 두 녹색 레버를 아래로 내립니다.",
])
def test_does_not_augment_contradictory_drafts(line):
    plan = certify(MODEL, [REMEDIES], SOURCES)
    draft = MODE + f"\n{line} [{OPTION.chunk_id}]"
    assert plan.repair(draft) == draft
