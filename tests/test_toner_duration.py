import pytest

from src.common.schemas import Chunk
from src.generation.toner_duration import certify

MODEL = "MFC-L2885DW"
OTHER = "MFC-L2805DW"
QUESTION = f"{MODEL}에서 매일 18쪽씩 출력하면 표준 토너와 대용량 토너의 사용 기간 차이는 며칠인가요?"


def row(doc, page, suffix, section, text):
    return Chunk(document_id=doc, chunk_id=f"{doc}#p{page}#{suffix}", pdf_page=page,
                 applicable_models=[MODEL], chunk_type="table_row", section=section, text=text,
                 version="V1", title="테스트 사양", source_url="https://example.invalid/spec",
                 collected_at="2026-01-01")


STANDARD = row("BRO-TEST", 3, "01", "사양표 > 소모품 › 표준 토너", "표준 토너: TN900 330 페이지")
LARGE = row("BRO-TEST", 6, "02", "사양표 > 소모품 › 대용량 토너", "대용량 토너: TN901 906 페이지")
MANUAL = row("MAN-TEST", 29, "03", "부록 > 비품", "\n".join((
    f"기타 국가의 경우 › 표준 토너: › 약 330페이지 1 2: {MODEL}/{OTHER}",
    "기타 국가의 경우 › TN800 (인도의 경우) TN900 (기타 국가의 경우): 다른 모델",
    f"기타 국가의 경우 › 대용량 토너: TN901 (기타 국가의 경우) › 약 906페이지 1 2: {MODEL}/{OTHER}",
    f"기타 국가의 경우 › 인박스 토너: (제품과 함께 제공됨) › 약 3,000페이지: {MODEL}",
)))


def test_paired_cartridge_yields_and_difference_use_the_daily_page_rate():
    result = certify(QUESTION, [MODEL], [LARGE, MANUAL, STANDARD])
    standard, large, difference = result.splitlines()
    assert "TN900" in standard and "330페이지" in standard and "18.33일" in standard
    assert STANDARD.chunk_id in standard and MANUAL.chunk_id in standard
    assert "TN901" in large and "906페이지" in large and "50.33일" in large
    assert LARGE.chunk_id in large and MANUAL.chunk_id in large
    assert "32일 더" in difference and STANDARD.chunk_id in difference and LARGE.chunk_id in difference
    assert "3,000" not in result


@pytest.mark.parametrize("question", [
    QUESTION.replace("18쪽", "18장"), QUESTION.replace("매일", "매달"),
    QUESTION.replace("18쪽", "0쪽"), QUESTION.replace("18쪽", "18~25쪽"),
    QUESTION.replace("18쪽", "9" * 4500 + "쪽"),
    QUESTION.replace("대용량", "초대용량"), QUESTION.replace("18쪽", "주중에만 18쪽"),
    QUESTION + " 가격과 교체 방법도 알려 주세요.", QUESTION + " 드럼의 수명도 알려 주세요.",
    QUESTION + f" {OTHER}도 함께 알려 주세요.",
])
def test_different_units_extra_requests_and_unsupported_assumptions_fall_back(question):
    assert certify(question, [MODEL], [STANDARD, LARGE]) is None


@pytest.mark.parametrize("change", [
    {"applicable_models": [OTHER]}, {"section": "소모품 › 인박스 토너"},
    {"text": "대용량 토너: TN901 906매"}, {"text": "표준 토너: TN901 906 페이지"},
    {"text": "대용량 토너: TN900 906 페이지"}, {"text": "대용량 토너: TN901 100 페이지"},
    {"text": LARGE.text + "\n양면 인쇄만 해당"}, {"version": "다른 판"},
    {"source_url": "https://example.invalid/another"},
])
def test_only_unambiguous_yields_of_the_two_replacement_grades_are_used(change):
    modified = LARGE.model_copy(update=change)
    assert certify(QUESTION, [MODEL], [STANDARD, modified]) is None


def test_ambiguous_brochure_rows_and_missing_operands_fall_back():
    assert certify(QUESTION, [MODEL], [LARGE, MANUAL]) is None
    assert certify(QUESTION, [MODEL], [STANDARD, LARGE, LARGE]) is None


@pytest.mark.parametrize("manual_text", [
    MANUAL.text.replace("TN900 (기타 국가의 경우)", "TN900 (인도의 경우)"),
    MANUAL.text.replace(f"330페이지 1 2: {MODEL}", "330페이지 1 2: HL-L2464DW"),
    MANUAL.text.replace("906페이지", "1,500페이지"),
])
def test_a_different_regional_cartridge_or_model_does_not_corroborate_the_yields(manual_text):
    result = certify(QUESTION, [MODEL], [STANDARD, LARGE, MANUAL.model_copy(update={"text": manual_text})])
    assert result == certify(QUESTION, [MODEL], [STANDARD, LARGE])
    assert MANUAL.chunk_id not in result


def test_a_conflicting_second_manual_table_cannot_corroborate_an_agreeing_table():
    other = MANUAL.model_copy(update={"text": MANUAL.text.replace("330페이지", "390페이지")})
    assert MANUAL.chunk_id not in certify(QUESTION, [MODEL], [STANDARD, LARGE, MANUAL, other])
