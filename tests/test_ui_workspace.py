"""S7 판단 로직: 날짜별 검증, 담당자 연결, 문항별 원인 판정, 로그 미수집."""
import json

from src.ui import workspace as W

META = {"documents": [
    {"document_id": "MAN-INKJET-CVT830", "target_models": ["DCP-T530DW", "DCP-T730DW", "DCP-T830DW", "DCP-T835DW",
                                                           "MFC-T930DW"], "out_of_scope_models": ["DCP-T535DW"]},
    {"document_id": "MAN-LASER-CVL2508", "target_models": ["HL-L2464DW", "DCP-L2605DW", "DCP-L2640DW", "MFC-L2805DW",
                                                           "MFC-L2885DW"], "out_of_scope_models": ["HL-L2480DW"]},
]}
MANIFEST = {"by_document": {"MAN-INKJET-CVT830": 1, "MAN-LASER-CVL2508": 1}}


def test_profiles_change_the_rules_not_just_the_label():
    d1, d2 = W.profile_for("2026-11-23"), W.profile_for("2026-11-24")
    assert not d1.cache_hit_required and d2.cache_hit_required
    assert [c.state for c in W.check_documents(d1, META, MANIFEST)] == ["PASS", "PASS"]
    states = [c.state for c in W.check_documents(d2, META, MANIFEST)]
    assert states.count("FAIL") == 2  # QSG 2종 없음


def test_unconfirmed_date_never_passes():
    p = W.profile_for("2026-11-26")
    ok = [W.Check("x", "PASS", "")]
    assert W.overall(p, ok).startswith("확인 필요")
    assert W.overall(W.profile_for("2026-11-23"), ok) == "PASS"
    assert W.overall(W.profile_for("2026-11-23"), ok + [W.Check("y", "미확인", "")]).startswith("확인 필요")


def test_cache_hit_check_by_date():
    body = {"answer": "a", "evidence": [{"document_id": "MAN-LASER-CVL2508", "pdf_page": 622}],
            "usage": {"model": "gpt-6-luna"}}
    d2 = [c for c in W.check_invoke_body(W.profile_for("2026-11-24"), body, []) if "cache_hit" in c.name]
    assert d2 and d2[0].state == "FAIL"
    body["usage"]["cache_hit"] = False
    d2 = [c for c in W.check_invoke_body(W.profile_for("2026-11-24"), body, []) if "cache_hit" in c.name]
    assert d2[0].state == "PASS"
    assert not [c for c in W.check_invoke_body(W.profile_for("2026-11-23"), body, []) if "cache_hit" in c.name]
    assert W.check_invoke_body(W.profile_for("2026-11-24"), None, [])[0].state == "미확인"


def test_models_check():
    assert W.check_models(META).state == "PASS"


def test_related_keeps_other_people_both_directions():
    rel = W.related("나경")
    assert any(o.owner == "희주" for _, o in rel["선행"])  # H2 → N2
    assert any(o.owner == "지나" for _, o in rel["후속"])  # N2 → J3, N4 → J5
    # 다른 사람이 나경 작업을 가리키는 링크도 반대 관계로 보인다 (J5 선행 N4 → 나경 입장에서 후속)
    assert any(o.id == "J5" for _, o in rel["후속"])
    assert all(o.owner != "나경" for v in rel.values() for _, o in v)
    # 같은 (내 업무, 상대 업무) 쌍이 두 관계에 동시에 나오지 않는다 (링크 방향 충돌 방지)
    pairs = [(m.id, o.id) for v in rel.values() for m, o in v]
    assert len(pairs) == len(set(pairs))
    for person in W.PEOPLE:
        ps = [(m.id, o.id) for v in W.related(person).values() for m, o in v]
        assert len(ps) == len(set(ps)), person


def _row(**kw):
    base = {"query_id": "Q", "kind": "ok", "http_status": 200, "answerable": True, "abstained": False,
            "contract_fail": False, "scores": {"answer": 1.0, "evidence": 1.0, "hit5": True}}
    base.update(kw)
    return base


def test_classify_three_levels_and_owners():
    f = W.classify(_row(abstained=True, scores={"hit5": False}))
    assert (f.outcome, f.verdict, f.primary, f.related) == ("부당 거부", "확인됨", "나경", ["희주"])
    f = W.classify(_row(abstained=True, scores={"hit5": True}))
    assert (f.verdict, f.primary) == ("원인 후보", "지나")
    f = W.classify(_row(abstained=True, scores={"answer": 0.0}))
    assert f.verdict == "판정 불가"
    f = W.classify(_row(scores={"answer": 1.0, "evidence": 0.0, "hit5": False}))
    assert f.primary == "강"
    f = W.classify(_row(kind="http_error", http_status=500, error="boom"))
    assert f.outcome == "기술 오류"
    assert W.classify(_row(answerable=False, abstained=True)).outcome == "거부 OK"
    assert W.classify(_row(answerable=False)).outcome == "근거 없는 단정"
    assert W.classify(_row()).verdict == "-"


def test_compare_and_previous_same_set():
    runs = [{"run_id": "2", "questions": ["A"]}, {"run_id": "1", "questions": ["A"]}, {"run_id": "0", "questions": ["B"]}]
    assert W.previous_same_set(runs, runs[0])["run_id"] == "1"
    assert W.previous_same_set(runs, runs[1]) is None
    prev = [_row(query_id="A", abstained=True, scores={"answer": 0}), _row(query_id="B")]
    now = [_row(query_id="A"), _row(query_id="B", scores={"answer": 0.5})]
    assert W.compare(prev, now) == {"개선": ["A"], "악화": ["B"]}


def test_missing_request_log_is_not_zero_errors(tmp_path):
    s = W.request_log_summary(W.ROOT / "logs" / "__none__.jsonl")
    assert s["collected"] is False and "미수집" in s["reason"]


def test_team_status_roundtrip(tmp_path):
    p = tmp_path / "s.json"
    st = W.load_team_status(p)
    assert all(not v for row in st.values() for v in row.values())
    st["N1"]["작업 완료"] = True
    W.save_team_status(st, p)
    assert W.load_team_status(p)["N1"] == {"작업 완료": True, "PR 병합": False, "테스트 통과": False, "서버 반영": False}
    assert json.loads(p.read_text(encoding="utf-8"))


def test_report_says_not_official():
    run = {"run_id": "r", "questions": ["DEV-01"], "summary": {"answer_accuracy": 1.0, "evidence_accuracy": 1.0}}
    md = W.report_markdown(run, [W.classify(_row(query_id="DEV-01"))], None, None)
    assert "공식 점수가 아님" in md and "100.0" in md
