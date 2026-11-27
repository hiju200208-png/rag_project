"""계산형 답의 수치 검증 (Day-5 1차 제출 계산 5문항 진단). 합성 근거, 외부 API 없음.

근거 수치와 질문 수치의 사칙연산(분·초 환산 포함)으로 정확히 재계산되는 값만 통과하고,
계산이 틀리거나 계산을 요구하지 않는 질문에서 근거에 없는 값은 계속 거부되는지 본다.
"""
from src.common.schemas import Chunk
from src.generation import answer as module

T730, T930, L2805 = "DCP-T730DW", "MFC-T930DW", "MFC-L2805DW"


def chunk(cid: str, text: str, models) -> Chunk:
    page = int(cid.split("#p")[1].split("#")[0])
    return Chunk(chunk_id=cid, document_id=cid.split("#")[0], title="t", source_url="u", section="합성",
                 pdf_page=page, text=text, applicable_models=list(models), chunk_type="text",
                 version="test", collected_at="2026-11-27")


COPY_T730 = chunk("BRO-INKJET-T830#p6#15", "복사 속도 (ESAT/sESAT): 최대 11.0 ipm(흑백) 및 8.0 ipm(컬러)", [T730])
COPY_T930 = chunk("BRO-INKJET-T830#p7#14", "복사 속도(ESAT/sESAT): 최대 13.0 ipm(흑백) 및 10.5 ipm(컬러)", [T930])
TONER_STD = chunk("BRO-LASER-L2805#p5#42", "표준 토너: TN2560 1,200 페이지", [L2805])
TONER_XL = chunk("BRO-LASER-L2805#p5#43", "대용량 토너: TN2560XL 3,000 페이지", [L2805])
STACK = chunk("MAN-LASER-CVL2508#p626#13", "복사본 스택: 최대 99페이지 / 해상도: 최대 600 x 600 dpi", [L2805])
COPY_L = chunk("BRO-LASER-L2805#p5#06", "복사 속도 (A4/Letter): 최대 34/36 cpm", [L2805])

Q_COPY = (f"{T730}와 {T930}로 각각 10분 동안 흑백 복사를 쉬지 않고 한다면, "
          "브로셔의 복사 속도(ESAT) 기준으로 어느 쪽이 몇 매 더 복사할 수 있나요?")
Q_TONER = (f"{L2805}로 하루 평균 60페이지(A4)를 인쇄합니다. 표준 토너와 대용량 토너는 각각 며칠쯤 쓸 수 있고, "
           "대용량 토너가 며칠 더 오래 가나요?")
Q_STACK = f"{L2805}로 복사본 스택 최대치만큼 복사하면 A4 복사 속도로 대략 얼마나 걸리나요?"


def grounded(text: str, models, chunks, question: str) -> bool:
    return module._claims_are_grounded(text, models, chunks, question=question)


def copy_answer(t730: str, t930: str, diff: str) -> str:
    return (f"- {T730}: 흑백 복사 속도 최대 11.0 ipm × 10분 = 최대 {t730}매입니다. [{COPY_T730.chunk_id}]\n"
            f"- {T930}: 흑백 복사 속도 최대 13.0 ipm × 10분 = 최대 {t930}매입니다. [{COPY_T930.chunk_id}]\n"
            f"- {T930}가 {T730}보다 {diff}매 더 복사할 수 있습니다(130매 − 110매). "
            f"[{COPY_T730.chunk_id}] [{COPY_T930.chunk_id}]")


def test_rate_times_question_duration_and_chained_difference_pass():
    assert grounded(copy_answer("110", "130", "20"), [T730, T930], [COPY_T730, COPY_T930], Q_COPY)


def test_wrong_product_or_difference_is_rejected():
    assert not grounded(copy_answer("120", "130", "20"), [T730, T930], [COPY_T730, COPY_T930], Q_COPY)
    assert not grounded(copy_answer("110", "130", "25"), [T730, T930], [COPY_T730, COPY_T930], Q_COPY)


def test_lifetime_division_by_question_daily_volume_passes():
    text = (f"- 표준 토너(1,200페이지)는 하루 60페이지 기준 약 20일 사용합니다. [{TONER_STD.chunk_id}]\n"
            f"- 대용량 토너(3,000페이지)는 하루 60페이지 기준 약 50일 사용합니다. [{TONER_XL.chunk_id}]")
    assert grounded(text, [L2805], [TONER_STD, TONER_XL], Q_TONER)


def test_wrong_lifetime_pages_are_rejected():
    wrong = f"- 표준 토너는 하루 60페이지 기준 총 1,500페이지를 인쇄합니다. [{TONER_STD.chunk_id}]"
    assert not grounded(wrong, [L2805], [TONER_STD], Q_TONER)


def test_compound_minutes_seconds_from_division_pass():
    text = (f"- 지정할 매수: 최대 99장입니다. [{STACK.chunk_id}]\n"
            f"- 출력 시간: 99장 ÷ 34 cpm ≈ 2분 55초입니다. [{STACK.chunk_id}] [{COPY_L.chunk_id}]")
    assert grounded(text, [L2805], [STACK, COPY_L], Q_STACK)


def test_compound_time_far_from_calculation_is_rejected():
    text = f"- 출력 시간: 99장 ÷ 34 cpm ≈ 4분 10초입니다. [{STACK.chunk_id}] [{COPY_L.chunk_id}]"
    assert not grounded(text, [L2805], [STACK, COPY_L], Q_STACK)


def test_non_calculation_question_still_needs_source_value():
    question = f"{L2805}의 표준 토너는 몇 페이지 인쇄할 수 있나요?"
    text = f"- 표준 토너는 약 2,400페이지 인쇄할 수 있습니다. [{TONER_STD.chunk_id}]"
    assert not grounded(text, [L2805], [TONER_STD], question)


COPY_T830 = chunk("BRO-INKJET-T830#p7#14", "복사 속도(ESAT/sESAT): 최대 13.0 ipm(흑백) 및 10.5 ipm(컬러)", ["DCP-T830DW"])
SCAN_L = chunk("BRO-LASER-L2805#p5#11", "스캔 속도 ( 흑백 / 컬러 ): [A4] 22.5 / 7.5 ipm", [L2805])
Q_COLOR = "DCP-T830DW로 A4 원고 14장을 컬러로 연속 복사하면 브로셔의 컬러 복사 속도(ESAT) 기준으로 대략 얼마나 걸리나요?"
Q_SCAN = f"{L2805}로 40면을 흑백으로 스캔하면 브로셔의 흑백 스캔 속도로 대략 얼마나 걸리나요?"


# --- 지나 님 #129 리뷰 반례 4종: 단위 · 흑백/컬러 · 사용 일수 · 질문 가정값 ----------------------------
def test_unit_mismatch_in_calculation_is_rejected():
    # 분당 속도 × 초를 그대로 곱하면 단위가 맞지 않는다 (13.0 ipm × 10초 ≠ 130매)
    question = f"{T930}로 10초 동안 흑백 복사를 쉬지 않고 하면 몇 매 더 복사되나요?"
    text = f"- {T930}: 최대 13.0 ipm × 10초 = 130매입니다. [{COPY_T930.chunk_id}]"
    assert not grounded(text, [T930], [COPY_T930], question)


def test_black_and_color_values_are_not_mixed():
    ok = f"- 컬러 복사 속도 최대 10.5 ipm 기준, 14장 ÷ 10.5 ipm ≈ 1분 20초입니다. [{COPY_T830.chunk_id}]"
    mixed = f"- 컬러 복사 속도 기준, 14장 ÷ 13.0 ipm ≈ 1분 5초입니다. [{COPY_T830.chunk_id}]"
    assert grounded(ok, ["DCP-T830DW"], [COPY_T830], Q_COLOR)
    assert not grounded(mixed, ["DCP-T830DW"], [COPY_T830], Q_COLOR)


def test_black_and_color_slash_row_is_not_mixed():
    ok = f"- 흑백 스캔 속도 22.5 ipm 기준, 40면 ÷ 22.5 ipm ≈ 1분 47초입니다. [{SCAN_L.chunk_id}]"
    mixed = f"- 흑백 스캔 기준, 40면 ÷ 7.5 ipm ≈ 5분 20초입니다. [{SCAN_L.chunk_id}]"
    assert grounded(ok, [L2805], [SCAN_L], Q_SCAN)
    assert not grounded(mixed, [L2805], [SCAN_L], Q_SCAN)


def test_wrong_usage_days_are_rejected_in_calculation_question():
    wrong = f"- 표준 토너(1,200페이지)는 하루 60페이지 기준 약 25일 사용합니다. [{TONER_STD.chunk_id}]"
    assert not grounded(wrong, [L2805], [TONER_STD], Q_TONER)


def test_question_assumption_stated_as_spec_is_rejected():
    # 질문의 "하루 60페이지"는 가정값이지 토너 사양이 아니다
    text = f"- {L2805} 표준 토너는 60페이지를 인쇄할 수 있습니다. [{TONER_STD.chunk_id}]"
    assert not grounded(text, [L2805], [TONER_STD], Q_TONER)


def test_question_premise_value_is_not_accepted_without_calculation_request():
    question = f"{L2805} 표준 토너로 3,000페이지 인쇄할 수 있나요?"
    text = f"- 네, 표준 토너로 3,000페이지 인쇄할 수 있습니다. [{TONER_STD.chunk_id}]"
    assert not grounded(text, [L2805], [TONER_STD], question)
