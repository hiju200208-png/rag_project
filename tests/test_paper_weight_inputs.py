import pytest

from src.common.schemas import Status
from src.generation import answer
from tests.test_generation_answer import chunk, patch_retrieval


A, B = "DCP-L2605DW", "MFC-L2885DW"
QUESTION = f"{A}와 {B}에서 보조 급지 장치로 180g/m² 광택지를 쓸 때 브로슈어 평량 범위에 들어가나요?"


def source(model, tray, limits):
    c = chunk("BRO-FIXTURE#p1#01" if model == A else "BRO-FIXTURE#p2#02")
    c.document_id = "BRO-FIXTURE"
    c.applicable_models = [model]
    c.chunk_type = "table_row"
    c.text = f"사용 가능 용지 종류 ({tray}): 일반, Glossy (용지 무게 {limits}g/m²)"
    return c


def comparison(c, tray, limits, verdict="범위에 들어갑니다", weight=180):
    return (f"{c.applicable_models[0]}: {tray}의 평량은 {limits}g/m²이며, "
            f"{weight}g/m² 광택지는 {verdict}. [{c.chunk_id}]")


def test_comparison_uses_each_applicable_tray_without_a_second_call(monkeypatch):
    first = source(A, "수동 급지대", "65-200")
    second = source(B, "다목적 용지함", "85-150")
    lines = [comparison(first, "수동 급지대", "65~200"),
             comparison(second, "다목적 용지함", "85~150", "범위를 벗어납니다")]
    patch_retrieval(monkeypatch, [first.chunk_id, second.chunk_id], [first, second])
    calls = []

    def reply(prompt):
        calls.append(prompt)
        return answer.LlmReply("\n".join(lines), 20, 8)

    monkeypatch.setattr(answer, "_call_llm", reply)
    result = answer.answer(QUESTION, config="B_hybrid")
    assert result.status == Status.ANSWERED and result.answer == "\n".join(lines)
    assert result.metrics.retry_count == 0 and len(calls) == 1


@pytest.mark.parametrize("mismatch", ["polarity", "input", "range", "model", "tray", "source_type", "material",
                                      "wrong_source", "row_owner", "conflict", "under_as_above", "other_number"])
def test_unproven_or_contradictory_ranges_do_not_pass(mismatch):
    c = source(A, "수동 급지대", "65-200")
    q = QUESTION
    limits, tray, verdict, weight = "65-200", "수동 급지대", "범위 내입니다", 180
    others = []
    if mismatch == "polarity":
        verdict = "범위 밖입니다"
    elif mismatch == "input":
        weight = 179
    elif mismatch == "range":
        limits = "65-201"
    elif mismatch == "model":
        c.applicable_models = [B]
    elif mismatch == "tray":
        tray = "다목적 용지함"
    elif mismatch == "source_type":
        c.chunk_type = "text"
    elif mismatch == "material":
        c.text = c.text.replace("Glossy", "재생지")
    elif mismatch == "wrong_source":
        c.document_id = "MAN-FIXTURE"
    elif mismatch == "row_owner":
        c.text = c.text.replace("Glossy", B + " Glossy")
    elif mismatch == "conflict":
        others = [c.model_copy(update={"chunk_id": "BRO-FIXTURE#p3#01", "text": c.text.replace("200", "175")})]
    elif mismatch == "under_as_above":
        q, weight, verdict = QUESTION.replace("180", "40"), 40, "범위를 초과합니다"
    claim = comparison(c, tray, limits, verdict, weight).replace(B, A)
    if mismatch == "other_number":
        claim = claim.replace("평량은", "999 mm 제품에서 평량은")
    claim += "".join(f" [{item.chunk_id}]" for item in others)
    assert not answer._claims_are_grounded(claim, [A], [c, *others], question=q)


@pytest.mark.parametrize("extra,location", [
    ("사용할 수 없지만", "prefix"), ("쓸 수 없지만", "prefix"), ("급지가 안 되지만", "prefix"),
    ("부적합합니다,", "prefix"), ("실제 상한", "bridge"), ("최소 허용 평량은", "bridge"),
    ("쓸 수 없지만", "bridge"),
])
def test_extra_assertions_do_not_inherit_range_evidence(extra, location):
    c = source(A, "수동 급지대", "65-200")
    line = comparison(c, "수동 급지대", "65-200")
    anchor = "평량은" if location == "prefix" else "180g"
    line = line.replace(anchor, f"{extra} {anchor}")
    assert not answer._claims_are_grounded(line, [A], [c], question=QUESTION)


@pytest.mark.parametrize("change,expected", [
    ("", True), ("with_size", False), ("punched", False), ("missing_medium", False),
    ("range_only", False), ("source_excludes_medium", False), ("over_limit", False),
])
def test_positive_feeding_requires_expressly_permitted_material_and_pure_weight_question(change, expected):
    c = source(A, "수동 급지대", "65-200")
    q = f"{A}에서 180g/m² 광택지를 수동 급지대에 넣을 수 있나요? 브로슈어의 평량 범위와 판단을 알려 주세요."
    line = (f"{A}: 수동 급지대는 광택지 사용 가능, 평량 65–200g/m²이므로 "
            f"180g/m² 광택지를 넣을 수 있습니다. [{c.chunk_id}]")
    if change == "with_size":
        q = q.replace("광택지", "25mm 광택지")
    elif change == "punched":
        q = q.replace("광택지", "구멍 난 광택지")
    elif change == "missing_medium":
        q = q.replace("광택지", "용지")
    elif change == "range_only":
        line = line.replace("광택지 사용 가능,", "")
    elif change == "source_excludes_medium":
        c.text += " (광택지는 사용할 수 없음)"
    elif change == "over_limit":
        q, line = q.replace("180", "210"), line.replace("180", "210")
    assert answer._claims_are_grounded(line, [A], [c], question=q) is expected
