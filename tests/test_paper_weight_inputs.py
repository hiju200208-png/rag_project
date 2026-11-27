import pytest

from src.common.schemas import Status
from src.generation import answer, paper_weight_inputs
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
    assert result.status == Status.ANSWERED
    expected = paper_weight_inputs.certify(QUESTION, [A, B], [first, second])
    assert result.answer == "\n".join(proof.line for proof in expected)
    assert "65–200" in expected[0].line and "범위 안" in expected[0].line
    assert "85–150" in expected[1].line and "범위 밖" in expected[1].line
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


@pytest.mark.parametrize("change,certified", [
    ("", True), ("with_size", True), ("punched", True), ("missing_medium", False),
    ("range_only", True), ("source_excludes_medium", False), ("over_limit", True),
])
def test_feed_draft_can_only_prove_weight_and_cannot_claim_other_conditions(change, certified):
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
    assert not answer._claims_are_grounded(line, [A], [c], question=q)
    proofs = paper_weight_inputs.certify(q, [A], [c])
    result = paper_weight_inputs.repair(proofs, line)
    if certified:
        assert result == proofs[0].line and "넣을 수 있습니다" not in result
        assert ("범위 밖" if change == "over_limit" else "범위 안") in result
        assert answer._claims_are_grounded(result, [A], [c], question=q)
    else:
        assert result == line


@pytest.mark.parametrize("medium,excluded", [("재생 용지", False), ("재생 용지 (사용하지 않음)", True)])
def test_reordered_decimal_boundary_and_separate_type_row(medium, excluded):
    model = "HL-Z7310"
    q = f"설명서의 재생 용지 평량을 보면 수동 급지 슬롯에서 109.5g/m²는 어떻습니까? 기종은 {model}입니다."
    c = source(model, "수동 급지 슬롯", "70.5-109.5")
    c.document_id = "MAN-FIXTURE"
    c.text = (f"용지 입력 › 수동 급지 슬롯 › 용지 유형: {medium}\n"
              "용지 입력 › 수동 급지 슬롯 › 용지 무게: 70.5-109.5 g/m2")
    line = (f"재생 용지 109.5g/m²는 {model} 수동 급지 슬롯의 기재 평량 "
            f"70.5–109.5 g/m²와 대조하면 끝값과 같습니다. [{c.chunk_id}]")
    other = "용지 인쇄면에 대한 별도의 근거가 필요합니다."
    proofs = paper_weight_inputs.certify(q, [model], [c])
    raw = line + "\n" + other
    repaired = paper_weight_inputs.repair(proofs, raw)
    if excluded:
        assert not proofs and repaired == raw
    else:
        assert repaired == proofs[0].line + "\n" + other
        assert "질문의 109.5 g/m²" in repaired and "범위 안" in repaired
        assert not answer._claims_are_grounded(repaired, [model], [c], question=q)


def test_ambiguous_conflicting_rows_and_unbounded_input_cannot_produce_a_certificate():
    q = QUESTION.replace(f"와 {B}", "")
    c = source(A, "수동 급지대", "65-200")
    other = c.model_copy(update={"chunk_id": "BRO-FIXTURE#p1#02", "text": c.text.replace("200", "199")})
    assert not paper_weight_inputs.certify(q, [A], [c, other])
    assert not paper_weight_inputs.certify(q.replace("180g/m²", "180g/m² 이상"), [A], [c])
