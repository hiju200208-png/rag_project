"""FINAL(11/30) 생성 검증 보완: 측정 표준 각주와 장당 시간 × 매수 계산. 합성 근거, 외부 API 없음.

실제 1~5일차 240문항 2회 실행에서 정답 초안이 근거 검증에서만 떨어져 보류된 3문항을 일반 규칙으로 고친다.
- 답이 각주 "ISO/IEC 24734 기준"까지 옮겨 쓰면 표준 번호를 수치로 보고 항목명을 맞추다가 정답 전체가 탈락
- 각주 단어("부록 D 기준")로 근거의 각주 줄이 더 잘 맞아 본문 행의 정답 수치가 탈락
- "(4.38초 − 3.35초) × 20장 = 20.6초"처럼 장당 시간 × 질문 매수 계산이 허용 계산에 없어 탈락
틀린 수치·근거에 없는 표준 번호·식 없는 곱·질문에 없는 매수는 계속 거부되는지 함께 본다.
"""
from src.common.schemas import Chunk
from src.generation import answer as module

T730, T830, T930 = "DCP-T730DW", "DCP-T830DW", "MFC-T930DW"


def chunk(cid: str, text: str, models) -> Chunk:
    page = int(cid.split("#p")[1].split("#")[0])
    return Chunk(chunk_id=cid, document_id=cid.split("#")[0], title="t", source_url="u", section="합성",
                 pdf_page=page, text=text, applicable_models=list(models), chunk_type="text",
                 version="test", collected_at="2026-11-30")


PRINT_T730 = chunk("BRO-INKJET-T830#p6#34", "컬러 인쇄 기능 / 인쇄 속도\n(ESAT)(i)\n최대 16.0 ipm(흑백) 및 15.5 ipm(컬러)\n"
                   "[각주 i] ISO/IEC 24734 기준. 자세한 내용은 www.brother.com/rd/printspeed를 참조하세요.", [T730])
FCOT_T830 = chunk("BRO-INKJET-T830#p7#11", "컬러 복사 기능 / 복사 속도(FCOT)(v)\n최대 10.5초(흑백) 및 21.0초(컬러)\n"
                  "[각주 v] ISO/IEC 24735 부록 D 기준.", [T830])
FCOT_T730 = chunk("BRO-INKJET-T830#p6#06", "컬러 복사 기능 / 복사 속도\n(FCOT)(v)\n최대 13.0초(흑백) 및\n25.0초(컬러)\n"
                  "[각주 v] ISO/IEC 24735 부록 D 기준.", [T730])
SCAN_T930 = chunk("BRO-INKJET-T830#p7#26", "컬러 스캔 기능 / 스캔 속도(100 dpi 기준)\n평판 스캐너 : 3.35초 / 4.38초(흑백/컬러)", [T930])

# 합성 질문 (공식 문항 원문이 아님): 같은 조건(단일 모델 속도, 두 모델 FCOT 비교, 질문 매수 × 장당 시간)만 재현
Q_PRINT = f"브로셔에 적힌 {T730}의 흑백 인쇄 속도(ipm)는 최대 얼마예요?"
Q_FCOT = f"{T830}와 {T730}의 컬러 첫 복사 출력 시간(FCOT)을 비교하면 어느 모델이 몇 초 빠른가요?"
Q_SCAN = (f"{T930} 스캐너 유리에 A4 원고 20장을 100 dpi로 한 장씩 올려 스캔할 때, 브로셔 속도로 따지면 "
          "컬러가 흑백보다 모두 몇 초 더 걸리고 컬러 20장은 모두 몇 초 걸리나요?")


def grounded(text: str, models, chunks, question: str) -> bool:
    return module._claims_are_grounded(text, models, chunks, question=question)


def test_value_with_cited_standard_footnote_passes():
    text = f"{T730}의 흑백 인쇄 속도는 최대 16.0 ipm입니다(ISO/IEC 24734 기준). [{PRINT_T730.chunk_id}]"
    assert grounded(text, [T730], [PRINT_T730], Q_PRINT)


def test_wrong_value_or_uncited_standard_number_is_still_rejected():
    wrong = f"{T730}의 흑백 인쇄 속도는 최대 18.0 ipm입니다(ISO/IEC 24734 기준). [{PRINT_T730.chunk_id}]"
    assert not grounded(wrong, [T730], [PRINT_T730], Q_PRINT)
    other_standard = f"{T730}의 흑백 인쇄 속도는 최대 16.0 ipm입니다(ISO/IEC 24711 기준). [{PRINT_T730.chunk_id}]"
    assert not grounded(other_standard, [T730], [PRINT_T730], Q_PRINT)


def test_standard_footnote_does_not_change_the_verdict():
    """각주를 덧붙여도 각주 없는 같은 답과 판정이 같아야 한다 (각주가 정답·오답을 가르지 않는다)."""
    for value in ("16.0", "18.0", "15.5"):
        plain = f"{T730}의 흑백 인쇄 속도는 최대 {value} ipm입니다. [{PRINT_T730.chunk_id}]"
        footnoted = f"{T730}의 흑백 인쇄 속도는 최대 {value} ipm입니다(ISO/IEC 24734 기준). [{PRINT_T730.chunk_id}]"
        assert grounded(plain, [T730], [PRINT_T730], Q_PRINT) == grounded(footnoted, [T730], [PRINT_T730], Q_PRINT)


def test_comparison_with_standard_footnote_words_passes():
    text = (f"컬러 복사 속도(FCOT, ISO/IEC 24735 부록 D 기준)는 {T830}가 최대 21.0초, {T730}가 최대 25.0초로, "
            f"{T830}가 4.0초 빠릅니다. [{FCOT_T830.chunk_id}] [{FCOT_T730.chunk_id}]")
    assert grounded(text, [T730, T830], [FCOT_T830, FCOT_T730], Q_FCOT)


def test_comparison_with_swapped_model_values_is_rejected():
    swapped = (f"컬러 복사 속도(FCOT, ISO/IEC 24735 부록 D 기준)는 {T830}가 최대 25.0초, {T730}가 최대 21.0초입니다. "
               f"[{FCOT_T830.chunk_id}] [{FCOT_T730.chunk_id}]")
    assert not grounded(swapped, [T730, T830], [FCOT_T830, FCOT_T730], Q_FCOT)


def scan_answer(diff: str, total: str, count: str = "20") -> str:
    return (f"- 흑백보다 컬러로 스캔할 때 {count}장 합계 {diff}초 더 걸립니다: (4.38초 − 3.35초) × {count}장 = {diff}초. "
            f"[{SCAN_T930.chunk_id}]\n"
            f"- 컬러 {count}장의 스캔 시간 합계는 {total}초입니다: 4.38초 × {count}장 = {total}초. [{SCAN_T930.chunk_id}]")


def test_per_item_time_times_question_count_passes():
    assert grounded(scan_answer("20.6", "87.6"), [T930], [SCAN_T930], Q_SCAN)


def test_wrong_product_or_count_not_in_question_is_rejected():
    assert not grounded(scan_answer("20.6", "88.6"), [T930], [SCAN_T930], Q_SCAN)
    assert not grounded(scan_answer("21.6", "87.6"), [T930], [SCAN_T930], Q_SCAN)
    # 질문은 20장인데 30장으로 계산
    assert not grounded(scan_answer("30.9", "131.4", count="30"), [T930], [SCAN_T930], Q_SCAN)


def test_product_without_multiplication_expression_is_rejected():
    text = f"컬러 20장의 스캔 시간 합계는 87.6초입니다. [{SCAN_T930.chunk_id}]"
    assert not grounded(text, [T930], [SCAN_T930], Q_SCAN)
