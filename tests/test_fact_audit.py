"""Synthetic rows only: fictitious models, values and source IDs."""

from copy import deepcopy

import pytest

from src.evaluation.fact_audit import VERSION, evaluate

SOURCE = "MAN-SYN#p2#01"
MODEL = "MFC-X9100DW"


def fact(**overrides):
    record = {
        "id": "f",
        "model": MODEL,
        "subjects": ["대기 전력"],
        "quantity": {"values": ["3"], "units": ["W", "와트"]},
        "source_ids": [SOURCE],
    }
    record.update(overrides)
    return record


def score(text, facts=None, question=None, **overrides):
    item = {
        "answerable": True,
        "query_id": "a",
        "question": question or f"{MODEL}의 대기 전력은 얼마입니까?",
        "facts": facts or [fact()],
        "gold_evidence": [{"document_id": "MAN-SYN", "pdf_page": 2}],
    }
    row = {
        "query_id": "a",
        "kind": "ok",
        "answer": text,
        "abstained": False,
        "evidence": [{"document_id": "MAN-SYN", "pdf_page": 2}],
    }
    row.update(overrides)
    return evaluate({"version": VERSION, "items": [item]}, [row])


def first(result):
    return result["items"][0]["facts"][0]


@pytest.mark.parametrize(
    ("text", "state"),
    [
        ("대기 전력은 3.00와트입니다.", "CORRECT"),
        ("대기 전력: 3 W", "CORRECT"),
        ("대기 전력은 13 W입니다.", "WRONG_VALUE"),
        ("대기 전력은 0.3 W입니다.", "WRONG_VALUE"),
        ("대기 전력은 -3 W입니다.", "WRONG_VALUE"),
        ("대기 전력은 3 Wh입니다.", "WRONG_VALUE"),
        ("대기 전력은 3 W/m2입니다.", "WRONG_VALUE"),
        ("대기 전력은 3~5 W입니다.", "WRONG_VALUE"),
        ("대기 전력은 3 W ~ 5 V입니다.", "REVIEW_REQUIRED"),
        ("대기 전력은 3 W 미만입니다.", "REVIEW_REQUIRED"),
        ("대기 전력은 최대 3 W입니다.", "REVIEW_REQUIRED"),
        ("대기 전력은 3 W가 아닙니다.", "CONTRADICTED"),
        ("대기 전력은 3 W입니다. 대기 전력은 7 W입니다.", "CONTRADICTED"),
        ("대기 전력은 3 W입니다.\n대기 전력은 확인할 수 없습니다.", "CONTRADICTED"),
        ("MFC-X9300DW의 대기 전력은 3 W입니다.", "WRONG_MODEL"),
        ("MFC-X9100DW의 대기 전력은 얼마입니까?", "INVALID_RESPONSE"),
        ("대기 전력 / 3 W / 모드", "INVALID_RESPONSE"),
    ],
)
def test_value_scope_and_form(text, state):
    assert first(score(text))["state"] == state


def test_range_and_conditions_are_atomic():
    claim = fact(
        quantity={"values": ["-3", "5"], "units": ["°C"]}, subjects=["온도"], requires=[["보관", "저장"]]
    )
    assert first(score("보관 온도는 -3 °C ~ 5 °C입니다.", [claim]))["state"] == "CORRECT"
    assert first(score("보관 온도는 -3 °C입니다.", [claim]))["state"] == "WRONG_VALUE"
    assert first(score("온도는 -3~5 °C입니다.", [claim]))["state"] == "REVIEW_REQUIRED"


def test_compound_echo_removed_before_scoring_and_following_answer_kept():
    question = f"{MODEL}의 대기 전력은 3 W입니다. 측정 조건을 알려 주세요."
    assert first(score(question, question=question))["state"] == "INVALID_RESPONSE"
    assert first(score(f"질문: {question}\n답변: 대기 전력: 3 W", question=question))["state"] == "CORRECT"
    assert first(score(f"{question}\n대기 전력은 13 W입니다.", question=question))["state"] == "WRONG_VALUE"


def test_menu_nouns_with_predicate_like_endings_are_not_assertions():
    choice = {"id": "mode", "accept": ["알림음"]}
    assert first(score("알림음 / 초록 / 고속", [choice]))["state"] == "INVALID_RESPONSE"
    assert first(score("알림음 / 초록 모드를 사용합니다.", [choice]))["state"] == "CORRECT"


def test_legacy_rubric_is_still_readable_and_reports_current_scoring_version():
    rubric = {"version": "day5-facts-v1", "items": [{"query_id": "x", "question": "어떤가요?",
              "answerable": False, "facts": []}]}
    result = evaluate(rubric, [])
    assert result["version"] == VERSION and result["rubric_version"] == "day5-facts-v1"


def test_separately_reviewed_allowed_choices_are_distinct_facts():
    options = ["2", "4", "6"]
    facts = [
        fact(id=n, subjects=["타이머"], quantity={"values": [n], "units": ["초"], "allowed_choices": options})
        for n in options
    ]
    result = score("타이머 선택지는 2초 및 4초입니다.", facts)
    assert [f["state"] for f in result["items"][0]["facts"]] == ["CORRECT", "CORRECT", "WRONG_VALUE"]
    assert first(score("타이머는 2초 또는 4초입니다.", facts))["state"] == "CORRECT"
    assert first(score("타이머는 2초 또는 9초입니다.", facts))["state"] == "REVIEW_REQUIRED"


def test_bound_semantics_and_partial_credit():
    a = {"id": "a", "subjects": ["메뉴"], "accept": ["자동 선택", "자동 지정"], "reject": ["수동 선택"]}
    b = {"id": "b", "subjects": ["정렬"], "accept": ["지원합니다"], "reject": ["지원하지 않습니다"]}
    x = score("메뉴는 자동 지정입니다. 정렬은 지원하지 않습니다.", [a, b])
    assert [f["state"] for f in x["items"][0]["facts"]] == ["SEMANTIC_MATCH", "CONTRADICTED"]
    assert x["fact_accuracy"]["decided_only"] == 0.5


def test_review_bands_and_missing_event_in_denominator():
    rubric = {
        "version": VERSION,
        "items": [
            {
                "query_id": k,
                "question": "설정값은?",
                "answerable": True,
                "facts": [{"id": "f", "accept": ["빠르게"]}],
            }
            for k in ("1", "2", "3")
        ],
    }
    rubric["items"][-1]["facts"] = [{"id": "f", "review_reason": "두 개정판 간 원문 불일치"}]
    good = {"query_id": "1", "kind": "ok", "abstained": False, "answer": "빠르게 설정합니다.", "evidence": []}
    ambiguous = dict(good, query_id="3")
    r = evaluate(rubric, [good, ambiguous])
    assert r["questions"] == 3 and r["responses"] == 2
    assert r["fact_accuracy"] == {
        "accepted": 1,
        "total": 3,
        "review_required": 1,
        "decided": 2,
        "decided_only": 0.5,
        "lower": 1 / 3,
        "upper": 2 / 3,
    }
    for response in [[], [dict(ambiguous, abstained=True, answer="근거가 없습니다.")]]:
        incomplete = evaluate(rubric, [good, *response])
        assert incomplete["fact_accuracy"]["upper"] == 1 / 3
        assert incomplete["fact_accuracy"]["review_required"] == 0
    with pytest.raises(ValueError):
        evaluate(rubric, [good, good])
    duplicate = deepcopy(rubric)
    duplicate["items"].append(rubric["items"][0])
    with pytest.raises(ValueError):
        evaluate(duplicate, [])


@pytest.mark.parametrize(
    ("source", "citation"),
    [(SOURCE, "MATCHED_REVIEWED_ROWS"), ("MAN-SYN#p2#02", "WRONG_OR_MISSING_ROW"), ("", "REVIEW_REQUIRED")],
)
def test_row_and_public_page_required_for_citation(source, citation):
    answer = "대기 전력은 3 W입니다." + (f" [{source}]" if source else "")
    x = score(answer)
    assert first(x)["state"] == "CORRECT" and first(x)["citation"] == citation
    assert first(score(answer, evidence=[]))["citation"] == "MISSING_PAGE"


def test_sources_are_attributed_only_to_their_own_sentence():
    response = f"대기 전력은 3 W입니다. [{SOURCE}] 다른 설정은 지원합니다. [MAN-SYN#p2#03]"
    assert first(score(response))["citation"] == "MATCHED_REVIEWED_ROWS"
    swapped = f"다른 설정은 지원합니다. [{SOURCE}] 대기 전력은 3 W입니다. [MAN-SYN#p2#03]"
    assert first(score(swapped))["citation"] == "WRONG_OR_MISSING_ROW"


def test_labeled_measurement_with_bound_qualifier_is_not_a_word_list():
    f = {"id": "calibration", "accept": ["시험규격 레드"]}
    assert first(score("배출 속도: 약 2초(시험규격 레드, 고해상도)", [f]))["state"] == "CORRECT"


def test_two_models_must_not_inherit_each_others_claim():
    claim = fact()
    q = f"{MODEL}와 MFC-X9300DW의 대기 전력은?"
    assert first(score("대기 전력은 3 W입니다.", [claim], q))["state"] == "REVIEW_REQUIRED"
    good = f"{MODEL}의 대기 전력은 3 W입니다. MFC-X9300DW의 대기 전력은 7 W입니다."
    assert first(score(good, [claim], q))["state"] == "CORRECT"


def test_wrongful_refusal_zero_evidence_and_normal_refusal_separated():
    q = [
        {
            "query_id": k,
            "answerable": True,
            "question": "대기 전력은?",
            "facts": [fact(model=MODEL)],
            "gold_evidence": [{"document_id": "MAN-SYN", "pdf_page": 2}],
        }
        for k in ("a", "b")
    ]
    q.append({"query_id": "c", "answerable": False, "question": "개인 계약 금액은?"})
    a = {
        "query_id": "a",
        "kind": "ok",
        "answer": f"{MODEL}의 대기 전력은 3 W입니다. [{SOURCE}]",
        "abstained": False,
        "evidence": [{"document_id": "MAN-SYN", "pdf_page": 2}],
    }
    refusal = {"kind": "ok", "abstained": True, "answer": "확인할 수 없습니다.", "evidence": []}
    result = evaluate(
        {"version": VERSION, "items": q}, [a, dict(refusal, query_id="b"), dict(refusal, query_id="c")]
    )
    assert result["page_evidence_accuracy"] == 0.5 and result["page_evidence_n"] == 2
    assert result["fact_accuracy"]["decided_only"] == 0.5
    assert result["proper_abstentions"] == result["unjust_refusals"] == 1
