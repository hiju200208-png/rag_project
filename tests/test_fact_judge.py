"""fact-eval-v1 합성 테스트. 값·문항은 가상 — 공식 PDF 원문·평가 정답을 넣지 않는다."""

import pytest

from src.evaluation import fact_judge as fj

A, B = "DCP-T730DW", "MFC-T930DW"


def case(facts, question="질문", status="answered"):
    return {"query_id": "T-1", "question": question, "expected_status": status, "facts": facts}


def row(answer, abstained=False, kind="ok"):
    return {"query_id": "T-1", "answer": answer, "abstained": abstained, "kind": kind}


def verdicts(label, answer, **kw):
    return [f["verdict"] for f in fj.judge_case(label, row(answer, **kw))["facts"]]


SPEED = {"model": A, "item": "인쇄 속도", "condition": "흑백", "expected": "최대 12.0 ipm"}


def test_exact_value_unit_condition_is_correct():
    assert verdicts(case([SPEED]), f"{A}의 흑백 인쇄 속도는 최대 12.0 ipm입니다.") == ["CORRECT"]


def test_number_format_and_unit_alias_is_semantic_match():
    lab = case([{"model": A, "item": "무게", "expected": "1,200 g/m²"}])
    assert verdicts(lab, f"{A}는 1200 gsm까지 지원합니다.") == ["SEMANTIC_MATCH"]


def test_missing_condition_goes_to_review_not_wrong():
    assert verdicts(case([SPEED]), f"{A}의 인쇄 속도는 12.0 ipm입니다.") == ["REVIEW_REQUIRED"]


def test_wrong_value_and_wrong_unit():
    assert verdicts(case([SPEED]), f"{A}의 흑백 인쇄 속도는 11 ipm입니다.") == ["WRONG_VALUE"]
    assert verdicts(case([SPEED]), f"{A}의 흑백 인쇄 속도는 12.0 ppm입니다.") == ["WRONG_UNIT"]


def test_keyword_only_is_not_enough_value_must_bind():
    # 키워드(인쇄 속도·흑백)만 있고 값이 없으면 인정하지 않는다
    assert verdicts(case([SPEED]), f"{A}는 흑백 인쇄 속도가 빠른 편입니다.") == ["MISSING"]


def test_refusal_and_abstained_flag():
    lab = case([SPEED])
    assert verdicts(lab, "제공된 공식 설명서에서는 질문에 답할 근거를 확인할 수 없습니다.") == ["REFUSED"]
    assert verdicts(lab, f"{A} 흑백 12.0 ipm입니다.", abstained=True) == ["REFUSED"]


def test_claimed_absent_for_answerable_fact():
    assert verdicts(case([SPEED]), f"{A}의 흑백 인쇄 속도는 설명서에서 확인할 수 없습니다.") == [
        "CLAIMED_ABSENT"
    ]


def test_question_echo_and_word_list():
    q = f"{A}의 흑백 인쇄 속도는?"
    assert verdicts(case([SPEED], question=q), f"{A}의 흑백 인쇄 속도는?") == ["QUESTION_ECHO"]
    assert verdicts(case([SPEED]), f"{A}, 흑백, 12.0 ipm") == ["LIST_ONLY"]


def test_value_negated():
    assert verdicts(case([SPEED]), f"{A}의 흑백 인쇄 속도는 12.0 ipm이 아닙니다.") == ["NEGATED"]


def test_model_binding_swapped_values():
    facts = [
        {"model": A, "item": "속도", "expected": "12 ipm"},
        {"model": B, "item": "속도", "expected": "15 ipm"},
    ]
    ok = f"{A}는 12 ipm입니다.\n{B}는 15 ipm입니다."
    swapped = f"{A}는 15 ipm입니다.\n{B}는 12 ipm입니다."
    assert verdicts(case(facts), ok) == ["CORRECT", "CORRECT"]
    assert verdicts(case(facts), swapped) == ["WRONG_VALUE", "WRONG_VALUE"]


def test_value_only_under_other_model_is_wrong_model():
    facts = [{"model": A, "item": "속도", "expected": "12 ipm"}]
    assert verdicts(case(facts), f"{B}는 12 ipm입니다.") == ["WRONG_MODEL"]


def test_forbidden_other_model_value_only_in_target_model_clause():
    fact = {
        "model": A,
        "item": "속도",
        "expected": "12 ipm",
        "forbidden": [{"value": "15", "unit": "ipm", "model": B}],
    }
    # 다른 모델 구간에 쓴 정상 비교는 문제 없음
    assert verdicts(case([fact]), f"{A}는 12 ipm이고\n{B}는 15 ipm입니다.") == ["CORRECT"]
    # 질문 모델 구간에 다른 모델 값이 붙으면 불인정
    assert verdicts(case([fact]), f"{A}는 15 ipm입니다.") == ["WRONG_MODEL"]


def test_partial_credit_each_fact_independent():
    facts = [
        {"model": A, "item": "소음", "condition": "인쇄", "expected": "50 dB(A)"},
        {"model": A, "item": "소음", "condition": "저소음 인쇄", "expected": "45 dB(A)"},
    ]
    ans = f"{A}의 인쇄 소음은 50 dB(A)입니다. 저소음 인쇄 소음은 40 dB(A)입니다."
    assert verdicts(case(facts), ans) == ["CORRECT", "WRONG_VALUE"]


def test_condition_subset_does_not_steal_specific_clause():
    facts = [
        {"model": A, "item": "소음", "condition": "인쇄", "expected": "50 dB"},
        {"model": A, "item": "소음", "condition": "저소음 인쇄", "expected": "45 dB"},
    ]
    swapped = f"{A}의 인쇄 소음은 45 dB입니다. 저소음 인쇄 소음은 50 dB입니다."
    assert verdicts(case(facts), swapped) == ["WRONG_VALUE", "WRONG_VALUE"]


def test_conclusion_fact_and_absent_phrase_is_not_a_no():
    fact = {"model": A, "item": "팩스", "conclusion": "no"}
    assert verdicts(case([fact]), f"{A}는 팩스 기능을 지원하지 않습니다.") == ["CORRECT"]
    assert verdicts(case([fact]), f"{A}는 팩스 기능을 지원합니다.") == ["WRONG_CONCLUSION"]
    assert verdicts(case([fact]), f"{A}의 팩스 지원 여부는 설명서에서 확인할 수 없습니다.") == [
        "CLAIMED_ABSENT"
    ]


def test_text_fact_with_expected_negative_wording():
    fact = {"model": A, "item": "기능", "text": ["팩스 없음", "팩스는 포함되지 않"]}
    assert verdicts(case([fact]), f"{A}의 기능 목록에 팩스는 포함되지 않습니다.") == ["CORRECT"]


def test_non_atomic_or_free_text_label_goes_to_review():
    assert fj.fact_spec({"model": A, "expected": "12 ipm; ISO 기준"})["kind"] == "review"
    assert (
        fj.fact_spec({"model": A, "expected": "표에 기재된 값이 없으며 다른 모델 값을 적용하지 않음"})["kind"]
        == "review"
    )


def test_unanswerable_cases():
    lab = case([], status="insufficient_evidence")
    assert fj.judge_case(lab, row("모름", abstained=True))["abstain_verdict"] == "CORRECT_ABSTAIN"
    assert fj.judge_case(lab, row("12 ipm입니다."))["abstain_verdict"] == "FALSE_ANSWER"


def test_error_or_missing_row_gives_no_credit():
    res = fj.judge_case(case([SPEED]), None)
    assert [f["verdict"] for f in res["facts"]] == ["MISSING"]
    res = fj.judge_case(case([SPEED]), row("", kind="timeout"))
    assert res["facts"][0]["reason"] == "run_timeout"


def test_citations_are_ignored_for_binding():
    ans = f"{A}의 흑백 인쇄 속도는 최대 12.0 ipm입니다. [BRO-X#p6#01]"
    assert verdicts(case([SPEED]), ans) == ["CORRECT"]


def test_reviewed_claims_adapter():
    facts = fj.facts_from_reviewed_claims([{"model": A, "items": ["무게"], "values": ["3.3"], "unit": "kg"}])
    assert verdicts(case(facts), f"{A}의 무게는 3.3 kg입니다.") == ["CORRECT"]


def test_summary_excludes_review_from_denominator_and_repeat_stats():
    lab = case([SPEED, {"model": A, "item": "x", "expected": "a; b"}])
    r1 = [fj.judge_case(lab, row(f"{A}의 흑백 인쇄 속도는 12.0 ipm입니다."))]
    r2 = [fj.judge_case(lab, row(f"{A}의 흑백 인쇄 속도는 11 ipm입니다."))]
    s = fj.summarize(r1)
    assert s["facts_scored"] == 1 and s["facts_review_required"] == 1 and s["fact_accuracy"] == 1.0
    rep = fj.repeat_stats([r1, r2])
    assert rep["fact_agreement"] == 0.0 and rep["fact_accuracy_min"] == 0.0


@pytest.mark.parametrize(
    "unit_text,canon", [("ipm", "ipm"), ("dB(A)", "db"), ("인치", "inch"), ("℃", "c"), ("페이지", "page")]
)
def test_unit_aliases(unit_text, canon):
    assert fj.unit_of(unit_text) == canon


def test_key_facts_adapter_and_label_source(tmp_path):
    legacy = {
        "query_id": "L-1",
        "question": f"{A}와 {B}의 설정 메뉴는?",
        "answerable": True,
        "key_facts": [["메뉴 가", "Menu A"], "메뉴 나"],
        "forbidden_facts": ["메뉴 다"],
    }
    path = tmp_path / "q.json"
    path.write_text(fj.json.dumps([legacy, {"query_id": "L-2", "question": "x"}]), encoding="utf-8")
    labels = fj.load_labels(path)
    assert [lab["query_id"] for lab in labels] == ["L-1"] and labels[0]["label_source"] == "key_facts_adapter"
    assert all(f["model"] == "" for f in labels[0]["facts"])  # 질문에 모델이 둘 → 모델 미지정
    rows = [{"query_id": "L-1", "kind": "ok", "answer": f"{A}: Menu A 로 들어갑니다. {B}: 메뉴 나 입니다."}]
    out = fj.judge_run(labels, rows)[0]
    assert [f["verdict"] for f in out["facts"]] == ["CORRECT", "CORRECT"]
    assert out["label_source"] == "key_facts_adapter"
    assert out["forbidden_hits"] == []
    rows[0]["answer"] = f"{A}: 메뉴 다 로 들어갑니다. {B}: 메뉴 나 입니다."
    out = fj.judge_run(labels, rows)[0]
    assert out["forbidden_hits"] == ["메뉴 다"] and out["facts"][1]["verdict"] == "CORRECT"
    rows[0]["answer"] = "메뉴 다는 없습니다. Menu A 와 메뉴 나 입니다."  # 거짓 전제 부정은 적중 아님
    assert fj.judge_run(labels, rows)[0]["forbidden_hits"] == []


def test_key_facts_single_model_question_binds_model():
    facts = fj.facts_from_key_facts({"question": f"{A}의 무게는?", "key_facts": ["3.3"]})
    assert facts[0]["model"] == A


def test_string_booleans_from_csv_rows():
    ans = f"{A}의 흑백 인쇄 속도는 최대 12.0 ipm입니다."
    assert verdicts(case([SPEED]), ans, abstained="False") == ["CORRECT"]
    assert verdicts(case([SPEED]), ans, abstained="True") == ["REFUSED"]


def test_forbidden_only_legacy_case_is_loaded(tmp_path):
    path = tmp_path / "q.json"
    path.write_text(fj.json.dumps([{"query_id": "L-3", "question": "x", "forbidden_facts": ["37매"]}]))
    labels = fj.load_labels(path)
    out = fj.judge_run(
        labels, [{"query_id": "L-3", "kind": "ok", "answer": "최대 37매까지 넣을 수 있습니다."}]
    )
    assert out[0]["facts"] == [] and out[0]["forbidden_hits"] == ["37매"]
    assert fj.summarize(out)["cases_with_forbidden_hit"] == 1


def test_menu_path_and_key_value_lines_are_not_word_lists():
    ans = f"- {A}: 메뉴 > [설정] > [시간]\n- {B}: 설정 > [초기 설정] > [날짜]"
    assert fj.answer_form("시간 메뉴는?", ans) is None
    assert fj.answer_form("시간 메뉴는?", "설정, 시간, 날짜") == "LIST_ONLY"


# ---- v2 라벨 스키마 (conclusion 열거값, forbidden 객체) ----
def fb(
    model, expected, unit=None, conclusion="value", source_model=None, source_condition=None, condition=""
):
    return {
        "model": model,
        "condition": condition,
        "expected": expected,
        "unit": unit,
        "conclusion": conclusion,
        "source_model": source_model,
        "source_condition": source_condition,
    }


def test_v2_supported_unsupported_map_to_polarity():
    lab = case(
        [
            {"model": A, "item": "팩스 기능", "expected": "미지원", "conclusion": "unsupported"},
            {"model": B, "item": "팩스 기능", "expected": "지원", "conclusion": "supported"},
        ]
    )
    assert verdicts(lab, f"{A}는 팩스를 지원하지 않습니다.\n{B}: 팩스 지원입니다.") == ["CORRECT", "CORRECT"]
    assert verdicts(lab, f"{A}는 팩스를 지원합니다.\n{B}는 팩스를 지원하지 않습니다.") == [
        "WRONG_CONCLUSION",
        "WRONG_CONCLUSION",
    ]


def test_v2_conclusion_reads_polarity_of_its_own_item():
    lab = case(
        [
            {"model": A, "item": "기능 > 스캔", "expected": "지원", "conclusion": "supported"},
            {"model": A, "item": "기능 > 팩스", "expected": "지원", "conclusion": "supported"},
        ]
    )
    assert verdicts(lab, f"{A}는 스캔은 지원하지만 팩스는 지원하지 않습니다.") == [
        "CORRECT",
        "WRONG_CONCLUSION",
    ]
    assert verdicts(lab, f"{A}: 스캔 지원\n{A}: 팩스 미지원") == ["CORRECT", "WRONG_CONCLUSION"]


def test_v2_forbidden_other_model_value():
    f = {**SPEED, "forbidden": [fb(A, "15", "ipm", source_model=B, condition="흑백")]}
    assert verdicts(case([f]), f"{A}의 흑백 인쇄 속도는 15 ipm입니다.") == ["WRONG_MODEL"]
    ok = f"{A}의 흑백 인쇄 속도는 최대 12.0 ipm, {B}는 15 ipm입니다."
    assert verdicts(case([f]), ok) == ["CORRECT"]


def test_v2_forbidden_same_model_other_condition():
    band = [
        {"model": A, "item": "대역", "condition": "가 대역", "expected": "3.3 GHz", "unit": "GHz"},
        {"model": A, "item": "대역", "condition": "나 대역", "expected": "7.7 GHz", "unit": "GHz"},
    ]
    band[0]["forbidden"] = [
        fb(A, "7.7 GHz", "GHz", source_model=A, source_condition="나 대역", condition="가 대역")
    ]
    assert verdicts(case(band), f"{A}: 가 대역 3.3 GHz, 나 대역 7.7 GHz입니다.") == ["CORRECT", "CORRECT"]
    res = verdicts(case(band), f"{A}: 가 대역 7.7 GHz입니다.")
    assert res[0] == "WRONG_CONDITION"


def test_v2_polarity_forbidden_is_left_to_conclusion_judging():
    f = {"model": A, "item": "팩스", "expected": "지원", "conclusion": "supported"}
    f["forbidden"] = [fb(A, "미지원", conclusion="unsupported")]
    assert fj.fact_spec(f)["forbidden"] == []


def test_item_binding_between_sibling_values():
    lab = case(
        [
            {"model": A, "item": "표준 용지함 용량", "expected": "37매", "unit": "매"},
            {"model": A, "item": "다목적 용지함 용량", "expected": "13매", "unit": "매"},
        ]
    )
    assert verdicts(lab, f"{A}의 표준 용지함은 37매이고 다목적 용지함은 13매입니다.") == [
        "CORRECT",
        "CORRECT",
    ]
    assert verdicts(lab, f"{A}: 표준 용지함 13매, 다목적 용지함 37매") == ["WRONG_VALUE", "WRONG_VALUE"]


def test_dense_line_conditions_bind_per_piece():
    lab = case(
        [
            {"model": A, "item": "소음", "condition": "인쇄", "expected": "45 dB", "unit": "dB"},
            {"model": A, "item": "소음", "condition": "저소음 인쇄", "expected": "40 dB", "unit": "dB"},
        ]
    )
    assert verdicts(lab, f"{A}: 인쇄 소음 45 dB, 저소음 인쇄 소음 40 dB") == ["CORRECT", "CORRECT"]
    assert verdicts(lab, f"{A}: 인쇄 소음 40 dB, 저소음 인쇄 소음 45 dB") == ["WRONG_VALUE", "WRONG_VALUE"]


def test_unconditioned_fact_keeps_line_with_other_conditions():
    lab = case(
        [
            {"model": A, "item": "첫 조치", "expected": "전원 끄기"},
            {"model": A, "item": "속도", "condition": "흑백", "expected": "12 ipm", "unit": "ipm"},
        ]
    )
    assert verdicts(lab, f"- {A}: 흑백 속도 12 ipm, 첫 조치 전원 끄기입니다.") == ["CORRECT", "CORRECT"]


def test_menu_path_fact():
    f = {"model": A, "item": "언어 설정", "expected": "Menu → 초기 설정 → 사용 언어 → 언어 선택 후 OK"}
    assert fj.fact_spec(f)["kind"] == "path"
    exact = f"{A}: Menu → 초기 설정 → 사용 언어 → 언어 선택 후 OK"
    assert verdicts(case([f]), exact) == ["CORRECT"]
    loose = f"{A}에서 [Menu] > [초기 설정] > [사용 언어]로 들어가 원하는 언어를 선택하고 OK를 누릅니다."
    assert verdicts(case([f]), loose) == ["SEMANTIC_MATCH"]
    assert verdicts(case([f]), f"{A}: Menu → 사용 언어 → 초기 설정") == ["MISSING"]


def test_review_facts_counted_separately_and_label_meta(tmp_path):
    lab = {
        **case([SPEED, {"model": A, "item": "x", "expected": "가" * 30, "fact_id": "F-2"}]),
        "label_source": "facts",
    }
    res = fj.judge_run([lab], [row(f"{A}의 흑백 인쇄 속도는 최대 12.0 ipm입니다.")])
    s = fj.summarize(res)
    assert s["facts_scored"] == 1 and s["fact_accuracy"] == 1.0
    assert s["review_by_reason"] == {"label_free_text": 1}
    assert s["review_facts"] == [
        {"query_id": "T-1", "index": 1, "fact_id": "F-2", "reason": "label_free_text"}
    ]
    path = tmp_path / "labels.json"
    path.write_text(fj.json.dumps({"schema": "s", "revision": "v9", "cases": [lab]}), encoding="utf-8")
    meta = fj.label_meta(path, fj.load_labels(path))
    assert meta["revision"] == "v9" and len(meta["sha256"]) == 64 and meta["facts"] == 2


def test_not_listed_fact():
    f = {
        "model": A,
        "item": "팩스 기능 > 모뎀 속도",
        "expected": "'-' (값 미기재)",
        "conclusion": "not_listed",
    }
    f["forbidden"] = [fb(A, "99.9", "kbps", source_model=B)]
    assert fj.fact_spec(f)["kind"] == "not_listed"
    assert verdicts(case([f]), f"{A}의 모뎀 속도 칸은 '-'로 표시되어 있습니다.") == ["CORRECT"]
    assert verdicts(case([f]), f"{A} 사양표에는 모뎀 속도가 기재되어 있지 않습니다.") == ["CORRECT"]
    assert verdicts(case([f]), f"{A}는 모뎀 속도 값이 없습니다.") == ["SEMANTIC_MATCH"]
    assert verdicts(case([f]), f"{A}는 팩스를 지원하지 않습니다.") == ["REVIEW_REQUIRED"]
    assert verdicts(case([f]), f"{A}의 모뎀 속도는 99.9 kbps입니다.") == ["WRONG_MODEL"]
    assert verdicts(case([f]), f"{B}의 모뎀 속도는 99.9 kbps입니다.") == ["MISSING"]
    g = {**f, "condition": "브로슈어 표기 한정"}  # 출처 한정어 조건이 답에 없어도 금지값은 잡는다
    assert verdicts(case([g]), f"{A}의 모뎀 속도는 99.9 kbps입니다.") == ["WRONG_MODEL"]
    assert verdicts(case([g]), f"{A}의 모뎀 속도 칸은 '-'로 표시되고 {B}는 99.9 kbps입니다.") == ["CORRECT"]
    w = {"model": A, "item": "연결 > 웹연결", "expected": "'-' (값 미기재)", "conclusion": "not_listed"}
    w["forbidden"] = [fb(A, "지원", conclusion="supported", source_model=B)]
    assert verdicts(case([w]), f"{A}는 웹연결을 지원합니다.") == ["WRONG_MODEL"]
    assert verdicts(case([w]), f"{A}의 웹연결 칸은 '-'로 표시되어 있고, {B}는 지원합니다.") == ["CORRECT"]
    assert verdicts(case([w]), f"{A}는 웹연결을 지원하지 않습니다.") == ["REVIEW_REQUIRED"]


def test_partial_answer_with_refusal_sentence_is_judged_per_fact():
    ans = f"실시간 가격은 답할 수 없습니다. {A}의 흑백 인쇄 속도는 최대 12.0 ipm입니다."
    assert verdicts(case([SPEED]), ans) == ["CORRECT"]
    assert verdicts(case([SPEED]), "답할 수 없습니다.") == ["REFUSED"]


def test_negation_of_other_fact_on_same_line_does_not_negate_value():
    lab = case([SPEED, {"model": A, "item": "제외 기준", "expected": "규격 가 아님"}])
    ans = f"{A}: 흑백 인쇄 속도 최대 12.0 ipm, 제외 기준 규격 가 아님입니다."
    assert verdicts(lab, ans) == ["CORRECT", "CORRECT"]
    assert verdicts(case([SPEED]), f"{A}의 흑백 인쇄 속도는 12.0 ipm이 아닙니다.") == ["NEGATED"]


def test_thousands_comma_is_not_a_piece_break():
    lab = case(
        [
            {"model": A, "item": "출력량", "condition": "흑백", "expected": "3,300매", "unit": "매"},
            {"model": A, "item": "출력량", "condition": "컬러", "expected": "1,300매", "unit": "매"},
        ]
    )
    assert verdicts(lab, f"{A}: 흑백 출력량 3,300매, 컬러 출력량 1,300매") == ["CORRECT", "CORRECT"]
    assert verdicts(lab, f"{A}: 흑백 출력량 1,300매, 컬러 출력량 3,300매") == ["WRONG_VALUE", "WRONG_VALUE"]


def test_thousands_comma_before_korean_unit():
    assert fj.quantities("7,500매") == [((7500.0,), "sheet")]
    assert fj.quantities("1,200 dpi, 3 매") == [((1200.0,), "dpi"), ((3.0,), "sheet")]
    f = {"model": A, "item": "출력량", "expected": "3,300매", "unit": "매"}
    assert verdicts(case([f]), f"{A}의 출력량은 4,300매입니다.") == ["WRONG_VALUE"]


def test_question_text_must_match_label():
    lab = {**case([SPEED], question=f"{A}의 흑백 인쇄 속도는?"), "label_source": "facts"}
    same = {**row(f"{A}의 흑백 인쇄 속도는 최대 12.0 ipm입니다."), "question": f"{A}의  흑백 인쇄 속도는 ?"}
    changed = {**same, "question": f"{A}의 컬러 인쇄 속도는?"}
    ok = fj.judge_run([lab], [same])[0]
    assert ok["question_check"] == "match" and ok["facts"][0]["verdict"] == "CORRECT"
    skip = fj.judge_run([lab], [changed])
    assert skip[0]["question_check"] == "mismatch" and skip[0]["facts"] == [] and skip[0]["skipped"]
    s = fj.summarize(skip)
    assert s["skipped_question_mismatch"] == ["T-1"] and s["cases"] == 0 and s["facts"] == 0
    forced = fj.judge_run([lab], [changed], allow_question_mismatch=True)[0]
    assert forced["question_check"] == "mismatch" and forced["facts"][0]["verdict"] == "CORRECT"
    nq = fj.judge_run([lab], [row("x")])[0]
    assert nq["question_check"] == "unchecked" and fj.summarize([nq])["question_unchecked"] == ["T-1"]


# ---- #123 리뷰 (P0: HOLD·observation_review 분리, 질문 정규화 / P1: 실행 환경 식별) ----
def test_question_key_keeps_decimal_point_and_sign():
    def lab(q):
        return {"query_id": "T-1", "question": q}

    def run(q):
        return {"query_id": "T-1", "question": q}

    assert fj.question_check(lab(f"{A} 여백은 1.2 mm인가요?"), run(f"{A} 여백은 12 mm인가요?")) == "mismatch"
    assert (
        fj.question_check(lab(f"{A} 보관 온도 -5 °C인가요?"), run(f"{A} 보관 온도 5 °C인가요?")) == "mismatch"
    )
    assert fj.question_check(lab("A-B 경로는?"), run("AB 경로는?")) == "mismatch"
    assert fj.question_check(lab(f"{A}  속도는 ?"), run(f"{A} 속도는")) == "match"
    assert fj.question_check(lab("속도는요."), run("속도는요")) == "match"


def _staged_labels():
    ok = {**case([SPEED]), "query_id": "M-1", "scoring_state": "draft_review"}
    hold = {**case([SPEED, SPEED]), "query_id": "H-1", "scoring_state": "hold"}
    flag = {**case([SPEED]), "query_id": "H-2", "exclude_from_automatic_full_evidence_pass": True}
    obs = {**case([SPEED]), "query_id": "O-1", "scoring_state": "observation_review"}
    return [ok, hold, flag, obs]


def test_hold_and_observation_review_are_kept_out_of_main_accuracy():
    labels = [{**lab, "label_source": "facts"} for lab in _staged_labels()]
    good, bad = f"{A}의 흑백 인쇄 속도는 최대 12.0 ipm입니다.", f"{A}의 흑백 인쇄 속도는 11 ipm입니다."
    rows = [{"query_id": "M-1", "kind": "ok", "answer": good}] + [
        {"query_id": q, "kind": "ok", "answer": bad} for q in ("H-1", "H-2", "O-1")
    ]
    res = fj.judge_run(labels, rows)
    assert [c["scoring_group"] for c in res] == ["main", "hold", "hold", "observation_review"]
    s = fj.summarize(res)
    assert s["cases"] == 1 and s["facts"] == 1 and s["fact_accuracy"] == 1.0
    assert s["excluded_groups"] == {
        "hold": {"cases": ["H-1", "H-2"], "facts": 3},
        "observation_review": {"cases": ["O-1"], "facts": 1},
    }
    g = fj.group_summaries(res)
    assert g["hold"]["cases"] == 2 and g["hold"]["facts"] == 3 and g["hold"]["fact_accuracy"] == 0.0
    assert g["observation_review"]["cases"] == 1 and g["observation_review"]["fact_accuracy"] == 0.0
    assert fj.repeat_stats([res, res])["facts_compared"] == 1


def test_cli_uses_full_label_file_without_changing_it(tmp_path, monkeypatch, capsys):
    labels = tmp_path / "labels.json"
    labels.write_text(
        fj.json.dumps({"revision": "v9", "corpus_fingerprint": "ab" * 32, "cases": _staged_labels()}),
        encoding="utf-8",
    )
    before = labels.read_bytes()
    rows = tmp_path / "run.jsonl"
    rows.write_text(
        "\n".join(
            fj.json.dumps(
                {"query_id": q, "kind": "ok", "answer": f"{A}의 흑백 인쇄 속도는 최대 12.0 ipm입니다."}
            )
            for q in ("M-1", "H-1", "H-2", "O-1")
        ),
        encoding="utf-8",
    )
    out = tmp_path / "out.json"
    monkeypatch.setattr("sys.argv", ["fj", "--labels", str(labels), "--run", str(rows), "--out", str(out)])
    assert fj.main() == 0
    assert labels.read_bytes() == before  # 라벨 원본을 고치거나 잘라 쓰지 않는다
    res = fj.json.loads(out.read_text(encoding="utf-8"))
    assert res["label_meta"]["sha256"] == fj.hashlib.sha256(before).hexdigest()
    assert res["label_meta"]["cases"] == 4 and res["label_meta"]["facts"] == 5
    assert res["summaries"][0]["cases"] == 1
    assert set(res["group_summaries"][0]) == {"hold", "observation_review"}
    assert "hold 별도" in capsys.readouterr().out


FP = "ab" * 32
GOOD = {"corpus_fingerprint": FP, "commit": "c" * 40, "model": "m-1"}


def _two_q():
    labels = [
        {**case([SPEED], question="속도는?"), "query_id": "Q-1", "label_source": "facts"},
        {**case([SPEED], question="무게는?"), "query_id": "Q-2", "label_source": "facts"},
    ]
    rows = [
        {"query_id": "Q-1", "question": "속도는?", "usage": {"model": "m-1"}},
        {"query_id": "Q-2", "question": "무게는?", "usage": {"model": "m-1"}},
    ]
    return labels, rows


def test_run_provenance_corpus_commit_model_fail_closed(tmp_path):
    labels, rows = _two_q()
    meta = {"corpus_fingerprint": FP}
    same = fj.run_provenance(rows, {**GOOD, "corpus_fingerprint": "ab" * 6}, meta, labels)
    assert same["comparable"] and same["reasons"] == [] and same["questions_matching_label"] == "2/2"
    assert fj.run_provenance(rows, {**GOOD, "corpus_fingerprint": "cd" * 32}, meta, labels)["reasons"] == [
        "corpus_mismatch"
    ]
    assert fj.run_provenance(rows, {**GOOD, "corpus_fingerprint": None}, meta, labels)["reasons"] == [
        "run_corpus_unknown"
    ]
    assert fj.run_provenance(rows, GOOD, {}, labels)["reasons"] == ["label_corpus_unknown"]
    assert fj.run_provenance(rows, {**GOOD, "commit": None}, meta, labels)["reasons"] == [
        "run_commit_unknown"
    ]
    no_model = [{k: v for k, v in r.items() if k != "usage"} for r in rows]
    assert fj.run_provenance(no_model, {**GOOD, "model": None}, meta, labels)["reasons"] == ["model_unknown"]
    assert fj.run_provenance(rows, {**GOOD, "model": "m-2"}, meta, labels)["reasons"] == [
        "manifest_model_mismatch"
    ]
    mixed = [rows[0], {**rows[1], "usage": "{'model': 'm-2'}"}]
    assert "mixed_models" in fj.run_provenance(mixed, GOOD, meta, labels)["reasons"]
    m = tmp_path / "conditions.json"
    m.write_text(fj.json.dumps({"corpus_fingerprint": FP, "commit": "e" * 40, "generation": "m-1"}))
    assert fj.load_run_manifest(m) == {
        "source": "conditions.json",
        "corpus_fingerprint": FP,
        "commit": "e" * 40,
        "model": "m-1",
    }


def test_run_provenance_question_set_changed_missing_duplicate():
    labels, rows = _two_q()
    meta = {"corpus_fingerprint": FP}
    changed = fj.run_provenance([rows[0], {**rows[1], "question": "무게는 몇 kg?"}], GOOD, meta, labels)
    assert not changed["comparable"] and changed["reasons"] == ["question_mismatch"]
    assert changed["question_issues"]["changed"] == ["Q-2"] and changed["questions_matching_label"] == "1/2"
    missing = fj.run_provenance([rows[0]], GOOD, meta, labels)
    assert (
        missing["reasons"] == ["subset_run"]
        and missing["subset"]
        and missing["question_issues"]["missing"] == ["Q-2"]
    )
    dup = fj.run_provenance(rows + [rows[1]], GOOD, meta, labels)
    assert dup["reasons"] == ["duplicate_query_id"] and dup["question_issues"]["duplicate"] == ["Q-2"]
    no_q = fj.run_provenance(
        [rows[0], {k: v for k, v in rows[1].items() if k != "question"}], GOOD, meta, labels
    )
    assert no_q["reasons"] == ["question_unchecked"]
    extra = fj.run_provenance(
        rows + [{"query_id": "X-9", "question": "?", "usage": {"model": "m-1"}}], GOOD, meta, labels
    )
    assert not extra["comparable"] and extra["reasons"] == ["rows_without_label"]
    assert extra["warnings"] == ["rows_without_label"]
    assert extra["question_issues"]["extra"] == ["X-9"]
    assert not fj.repeat_provenance([extra, extra])["comparable"]
    held = labels + [{**case([SPEED], question="보류?"), "query_id": "H-1", "scoring_state": "hold"}]
    assert fj.run_provenance(rows, GOOD, meta, held)["comparable"]  # hold 문항은 안 돌려도 된다


def test_repeat_provenance_propagates_run_failures():
    labels, rows = _two_q()
    meta = {"corpus_fingerprint": FP}
    ok = fj.run_provenance(rows, GOOD, meta, labels)
    assert fj.repeat_provenance([ok, ok]) == {"comparable": True, "diagnostic_only": False, "reasons": []}
    stale = fj.run_provenance(rows, {**GOOD, "corpus_fingerprint": "cd" * 32}, meta, labels)
    rp = fj.repeat_provenance([stale, stale])  # 같은 옛 코퍼스 2회
    assert (
        not rp["comparable"]
        and rp["diagnostic_only"]
        and rp["reasons"] == ["run1_not_comparable", "run2_not_comparable"]
    )
    moved = [rows[0], {**rows[1], "question": "무게는 몇 kg?"}]
    bad = fj.run_provenance(moved, GOOD, meta, labels)
    assert not fj.repeat_provenance([bad, bad])["comparable"]  # 같은 바뀐 질문셋 2회
    assert fj.repeat_provenance([ok, {**ok, "commit": "d" * 40}])["reasons"] == ["commit_differs"]


def test_cli_marks_diagnostic_only(tmp_path, capsys, monkeypatch):
    labels, rows = _two_q()
    lp, rp, mp = tmp_path / "l.json", tmp_path / "r.jsonl", tmp_path / "m.json"
    lp.write_text(fj.json.dumps({"corpus_fingerprint": FP, "cases": labels}), encoding="utf-8")
    rp.write_text(
        "\n".join(fj.json.dumps({**r, "kind": "ok", "answer": "x"}) for r in rows), encoding="utf-8"
    )
    mp.write_text(fj.json.dumps({**GOOD, "corpus_fingerprint": "cd" * 32}), encoding="utf-8")
    out = tmp_path / "o.json"
    argv = [
        "fj",
        "--labels",
        str(lp),
        "--run",
        str(rp),
        "--run",
        str(rp),
        "--run-manifest",
        str(mp),
        "--out",
        str(out),
    ]
    monkeypatch.setattr("sys.argv", argv)
    assert fj.main() == 0
    res = fj.json.loads(out.read_text(encoding="utf-8"))
    assert all(s["diagnostic_only"] for s in res["summaries"])
    assert res["repeat"]["provenance"]["diagnostic_only"]
    text = capsys.readouterr().out
    assert "[진단 전용]" in text and "비교 불가" in text
