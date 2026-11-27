import pytest

from src.generation.answer import _without_missing_value_lines


@pytest.mark.parametrize("field, value", [("무게", "6.5 kg"), ("속도", "21 ipm")])
def test_separate_quantity_question_keeps_only_cited_requested_field(field, value):
    question = f"기기의 {field}는 얼마이며, 우리 작업의 종료까지 몇 초 걸리나요?"
    fact = f"기기의 {field}는 {value}입니다. [BRO-TEST#p1#01]"
    decline = "작업 시간은 제공된 근거에서 확인할 수 없습니다."
    models = ["HL-L2464DW"]
    def clean(q, text):
        return _without_missing_value_lines(q, text + "\n" + decline, models)[0]
    assert clean(question, fact) == fact
    assert clean(question, "소비 전력은 12 W입니다. [BRO-TEST#p1#01]") is None
    assert clean(question, fact.split(" [")[0]) is None
    assert clean(question, f"{field}를 점검합니다. [BRO-TEST#p1#01]") is None
    assert clean("작업의 종료까지 몇 초 걸리나요?", fact) is None
