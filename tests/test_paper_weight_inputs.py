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
