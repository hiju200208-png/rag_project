from types import SimpleNamespace

import pytest

from src.generation import answer as module

MODEL = "DCP-L2605DW"
QUESTION = f"{MODEL} 설치팀이 1.5 m USB 2.0 유형 A/B 케이블을 준비했습니다. 구매 규격을 승인할 수 있나요?"


def source(text=None):
    return SimpleNamespace(
        chunk_id="QSG-LASER-CVL2480#p1#02", applicable_models=[MODEL],
        text=text or "USB 케이블 2m 이하의 USB 2.0 케이블(유형 A/B)을 사용하는 것이 좋습니다.",
    )


@pytest.mark.parametrize("gap", ["", " "])
def test_meter_unit_is_always_extracted_and_question_length_is_checked(gap):
    value = f"1.5{gap}m"
    matches = list(module.NUMBER_RE.finditer(value))
    assert len(matches) == 1
    assert matches[0].group("unit").lower() == "m"
    c = source()
    text = f"{MODEL}: 준비한 {value} USB 2.0 유형 A/B 케이블은 2m 이하이므로 승인할 수 있습니다. [{c.chunk_id}]"
    assert module._claims_are_grounded(text, [MODEL], [c], question=QUESTION)
    assert not module._claims_are_grounded(text, [MODEL], [c])


@pytest.mark.parametrize("wrong", ["2.5m", "2.5 m"])
def test_overlong_cable_approval_is_blocked(wrong):
    c = source()
    q = QUESTION.replace("1.5 m", wrong)
    text = f"준비한 {wrong} USB 2.0 케이블은 2m 이하 조건을 충족하므로 승인합니다. [{c.chunk_id}]"
    assert not module._claims_are_grounded(text, [MODEL], [c], question=q)


@pytest.mark.parametrize("change", ["model", "unrelated", "wrong_input", "changed_limit", "input_as_limit"])
def test_question_input_does_not_bypass_source_scope_or_limit(change):
    c = source()
    text = f"준비한 1.5m USB 2.0 케이블은 2m 이하이므로 승인할 수 있습니다. [{c.chunk_id}]"
    if change == "model":
        c.applicable_models = ["MFC-L2885DW"]
    elif change == "unrelated":
        c.text = "네트워크 케이블은 2m 이하입니다."
    elif change == "wrong_input":
        text = text.replace("1.5m", "1.6m")
    elif change == "changed_limit":
        text = text.replace("2m 이하", "3m 이하")
    else:
        text = text.replace("2m 이하", "1.5m 이하")
    assert not module._claims_are_grounded(text, [MODEL], [c], question=QUESTION)


def test_conflicting_cited_limits_do_not_certify_approval():
    a, b = source(), source("USB 케이블은 1m 이하입니다.")
    b.chunk_id = "MAN-LASER-CVL2508#p627#14"
    text = f"1.5m USB 케이블을 승인합니다. [{a.chunk_id}] [{b.chunk_id}]"
    assert not module._claims_are_grounded(text, [MODEL], [a, b], question=QUESTION)
