"""FINAL(11/30): 물음표 없이 한 문장으로 여러 항목을 묻는 질문의 부분 답 유지. 합성 질문, 외부 API 없음.

실제 1~5일차 240문항 D5S1-06에서 "조치는 무엇이고, …메뉴 경로와, …알려주세요"를 단일 항목 질문으로 판정해
근거 있는 첫 항목까지 버리고 통째 보류했다. 단일 항목 질문의 '값 없음 → 보류' 규칙은 그대로 유지되는지 함께 본다.
"""
from src.generation import answer as module

T930 = "MFC-T930DW"
CITE = "[MAN-INKJET-CVT830#p350#02]"

# 합성 질문 (공식 문항 원문이 아님)
Q_ENUMERATED = (f"{T930}로 받은 팩스가 두 장으로 나뉘어 인쇄됩니다. 표에서 권하는 조치는 무엇이고, 그 기능을 켜는 "
                "메뉴 경로와, 켜졌을 때 무엇을 기준으로 얼마나 줄여 인쇄하는지 알려 주세요.")
Q_SINGLE = f"{T930}로 받은 팩스를 줄여 인쇄할 때 축소율은 몇 %인가요?"

DRAFT = (f"- 조치: 자동 축소를 설정합니다. {CITE}\n"
         f"- 메뉴 경로: 제공된 근거에는 이 기능을 켜는 메뉴 경로가 나와 있지 않습니다. {CITE}\n"
         f"- 축소 기준: 축소율을 정하는 기준은 제공된 근거에서 확인되지 않습니다. {CITE}")


def test_enumerated_request_without_question_marks_is_compound():
    assert module._is_compound_question(Q_ENUMERATED)
    assert not module._is_compound_question(Q_SINGLE)
    assert module._is_compound_question("A는 몇 개인가요? B는 몇 개인가요?")


def test_enumerated_question_keeps_the_supported_item():
    cleaned, models = module._without_missing_value_lines(Q_ENUMERATED, DRAFT, [T930])
    assert cleaned == f"- 조치: 자동 축소를 설정합니다. {CITE}"
    assert models == [T930]  # 남은 줄에 모델명이 없으면 질문의 모델로 근거를 검증한다


def test_single_value_question_still_abstains_when_value_is_missing():
    draft = (f"- 자동 축소를 설정할 수 있습니다. {CITE}\n"
             f"- 축소율 수치는 제공된 근거에서 확인되지 않습니다. {CITE}")
    cleaned, _ = module._without_missing_value_lines(Q_SINGLE, draft, [T930])
    assert cleaned is None
