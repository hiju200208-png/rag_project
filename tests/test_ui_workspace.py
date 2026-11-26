"""S7 판단 로직: 날짜별 검증, 담당자 연결, 문항별 원인 판정, 로그 미수집."""
import json

from src.ui import workspace as W

META = {"documents": [
    {"document_id": "MAN-INKJET-CVT830", "target_models": ["DCP-T530DW", "DCP-T730DW", "DCP-T830DW", "DCP-T835DW",
                                                           "MFC-T930DW"], "out_of_scope_models": ["DCP-T535DW"]},
    {"document_id": "MAN-LASER-CVL2508", "target_models": ["HL-L2464DW", "DCP-L2605DW", "DCP-L2640DW", "MFC-L2805DW",
                                                           "MFC-L2885DW"], "out_of_scope_models": ["HL-L2480DW"]},
]}
for _d in META["documents"]:  # metadata에는 공지 해시·쪽수가 적혀 있어야 PASS
    _d.update({k: W.OFFICIAL_SOURCES[_d["document_id"]][k] for k in ("sha256", "pages")})
MANIFEST = {"by_document": {"MAN-INKJET-CVT830": 1, "MAN-LASER-CVL2508": 1}}


def test_profiles_change_the_rules_not_just_the_label():
    d1, d2 = W.profile_for("2026-11-23"), W.profile_for("2026-11-24")
    assert not d1.cache_hit_required and d2.cache_hit_required
    assert [c.state for c in W.check_documents(d1, META, MANIFEST)] == ["PASS", "PASS"]
    checks = W.check_documents(d2, META, MANIFEST)
    assert [c.name for c in checks if c.state == "FAIL"] == ["문서 QSG-INKJET-CVT830", "문서 QSG-LASER-CVL2480"]
    # metadata에 적힌 해시가 공지 값과 다르면 FAIL
    bad = {"documents": [{**META["documents"][0], "sha256": "x", "pages": 466}, META["documents"][1]]}
    assert "SHA 불일치" in W.check_documents(d1, bad, MANIFEST)[0].detail


def test_raw_files_checked_against_notice_values(tmp_path):
    d2 = W.profile_for("2026-11-24")
    (tmp_path / "QSG-LASER-CVL2480.pdf").write_bytes(b"not the official file")
    res = {c.name: c for c in W.check_raw_files(d2, tmp_path, {"documents": []})}
    assert res["원본 QSG-LASER-CVL2480"].state == "FAIL" and "불일치" in res["원본 QSG-LASER-CVL2480"].detail
    assert res["원본 QSG-INKJET-CVT830"].state == "FAIL" and "파일 없음" in res["원본 QSG-INKJET-CVT830"].detail
    assert len(res) == 4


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


def test_classify_uses_chunk_labels_over_page_hit():
    # 쪽(462)은 Top5에 있지만 정답 LAN 행은 18위 → 쪽 기준이면 '과차단 후보(지나)', 청크 기준이면 '검색 누락(나경)'
    row = _row(abstained=True, scores={"hit5": True}, retrieved_chunk_ids=["X#p462#13", "X#p240#01"])
    assert W.classify(row).primary == "지나"
    f = W.classify(row, {"gold_chunk_ids": ["X#p462#04"]})
    assert (f.verdict, f.primary) == ("확인됨", "나경") and "정답 청크가" in f.cause
    # 라벨러가 '정답 행이 청크에 없음'을 남긴 문항 → 데이터 담당
    f = W.classify(_row(abstained=True, scores={"hit5": True}), {"gold_chunk_ids": [], "gold_chunk_note": "행 누락"})
    assert f.primary == "희주" and "청크 누락" in f.cause


def test_compare_and_previous_same_set():
    runs = [{"run_id": "2", "questions": ["A"]}, {"run_id": "1", "questions": ["A"]}, {"run_id": "0", "questions": ["B"]}]
    assert W.previous_same_set(runs, runs[0])["run_id"] == "1"
    assert W.previous_same_set(runs, runs[1]) is None
    prev = [_row(query_id="A", abstained=True, scores={"answer": 0}), _row(query_id="B")]
    now = [_row(query_id="A"), _row(query_id="B", scores={"answer": 0.5})]
    assert W.compare(prev, now) == {"개선": ["A"], "악화": ["B"]}


def test_comparison_notes_and_sidecar(tmp_path):
    a = {"run_id": "r1", "commit": "aaa", "config": "B_hybrid", "llm": "gpt-6-luna"}
    b = {"run_id": "r2", "commit": "bbb", "config": "B_hybrid", "llm": "gpt-6-luna"}
    notes = W.comparison_notes(a, b, tmp_path)
    assert "작업 폴더 커밋 다름: aaa → bbb" in notes and any("서버 커밋 미기록" in n for n in notes)
    assert any("색인 fingerprint 미기록" in n for n in notes)  # 기록 없으면 같다고 가정하지 않음
    W.write_sidecar("r1", {"server_commit": "s1", "index_fingerprint": "f1", "questions_sha256": "q1"}, tmp_path)
    W.write_sidecar("r2", {"server_commit": "s1", "index_fingerprint": "f2", "questions_sha256": "q1"}, tmp_path)
    notes = W.comparison_notes(a, b, tmp_path)
    assert "색인 fingerprint 다름: f1 → f2" in notes and not any("문제은행" in n for n in notes)


def test_request_log_for_matches_request_id(tmp_path):
    p = tmp_path / "agent.jsonl"
    p.write_text('{"request_id": "run1:DEV-01", "http_status": 500, "failed_stage": "generation"}\n'
                 'not json\n{"request_id": "run1:DEV-02", "http_status": 200}\n', encoding="utf-8")
    assert [r["http_status"] for r in W.request_log_for("run1:DEV-01", p)] == [500]
    assert W.request_log_for("x", tmp_path / "none.jsonl") == []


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


# ------------------------------------------------------------------ 공지 파일 · 공식 방식 지표
def test_rules_come_from_notice_files(tmp_path):
    (tmp_path / "2026-11-24.json").write_text(json.dumps({
        "date": "2026-11-24", "label": "Day-2", "dataset": "V2",
        "documents": {"A": {"pages": 1, "sha256": "x"}, "B": {"pages": 2, "sha256": "y"}},
        "usage_required": True, "usage_fields": ["cache_hit"]}), encoding="utf-8")
    profs = {p.date: p for p in W.profiles(tmp_path)}
    assert "2026-11-23" not in profs  # 첫 공지 전 날짜는 만들지 않음
    d2, d3 = profs["2026-11-24"], profs["2026-11-25"]
    assert d2.confirmed and d2.required_docs == ("A", "B") and d2.cache_hit_required
    assert not d3.confirmed and d3.required_docs == ("A", "B") and "공지 미확인" in d3.note
    assert W.overall(d3, [W.Check("x", "PASS", "")]).startswith("확인 필요")
    # 새 공지 파일을 넣으면 그 날짜가 확인됨으로 바뀜 (코드 수정 없음)
    (tmp_path / "2026-11-25.json").write_text(json.dumps({"dataset": "V3", "documents": {"A": {}},
                                                          "usage_required": False}), encoding="utf-8")
    d3 = W.profile_for("2026-11-25", W.profiles(tmp_path))
    assert d3.confirmed and d3.dataset == "V3" and d3.required_docs == ("A",) and not d3.cache_hit_required
    assert d3.label == "Day-3"


def test_broken_notice_is_not_silently_skipped(tmp_path):
    (tmp_path / "2026-11-24.json").write_text(json.dumps({"dataset": "V2", "documents": {"A": {}}}), encoding="utf-8")
    (tmp_path / "2026-11-25.json").write_text("{깨짐", encoding="utf-8")
    d3 = W.profile_for("2026-11-25", W.profiles(tmp_path))
    assert not d3.confirmed and "읽지 못함" in d3.note


def test_repo_notices_match_day2_announcement():
    d2 = W.profile_for("2026-11-24")
    assert d2.confirmed and d2.dataset == "BROTHER10-PUBLIC-v2" and len(d2.required_docs) == 4
    assert d2.sources["QSG-INKJET-CVT830"]["bytes"] == 8_463_180


def _orow(qid, answerable, kind="ok", abstained=False):
    return {"query_id": qid, "answerable": answerable, "kind": kind, "abstained": abstained,
            "scores": {"completed": kind == "ok", "abstained": abstained if kind == "ok" else False}}


def test_official_style_reproduces_day1_official_numbers():
    # Day-1 공식: 30문항 = 정답형 26 + 정보 부족형 4, 답변 17 · 보류 7(정보 부족형 4 포함) · 오류 6 → Abstention 90.0% · FA 0%
    rows = ([_orow(f"a{i}", True) for i in range(17)] + [_orow(f"r{i}", True, abstained=True) for i in range(3)]
            + [_orow(f"e{i}", True, kind="error") for i in range(6)] + [_orow(f"u{i}", False, abstained=True) for i in range(4)])
    o = W.official_style(rows)
    assert round(o["abstention"], 3) == 0.9 and o["false_answer"] == 0.0
    rows[-1] = _orow("u3", False)  # 정보 부족형에 답하면 False Answer
    assert W.official_style(rows)["false_answer"] == 0.25


def test_rescore_uses_current_evaluator_and_labels():
    q = {"query_id": "Q1", "answerable": True, "key_facts": ["30"],
         "gold_evidence": [{"document_id": "D", "pdf_page": 3}]}
    row = {"query_id": "Q1", "kind": "ok", "abstained": False, "answer": "30 ppm",
           "evidence": [{"document_id": "D", "pdf_page": 3}], "retrieved_chunk_ids": ["D#p3#01"],
           "latency_ms": 100, "scores": {"answer": 0.0, "evidence": 0.0, "completed": True, "abstained": False,
                                                 "hit5": False, "hit5_chunk": None, "abstain_ok": True,
                                                 "unjust_refusal": False}}  # 옛 평가기 점수
    rows, s, missing = W.rescore([row, {**row, "query_id": "Q9"}], {"Q1": q})
    assert rows[0]["scores"]["answer"] == 1.0 and missing == 1
    assert rows[1]["scores"]["answer"] == 0.0  # 라벨 없는 문항은 당시 점수 유지
    assert s["answer_accuracy"] == 0.5


def test_official_results_file_loads():
    res = W.load_official_results()
    assert res and res[0]["commit"] == "cdf3317"
    r = res[0]
    assert abs(100 * (0.7 * r["answer"] + 0.3 * r["evidence"]) - r["composite"]) < 0.05


# ------------------------------------------------------------------ 제출 리허설 (도구 출력 읽기)
PREFLIGHT_OUT = """[usage 판정] 필수 (누락도 FAIL)
[주소] http://127.0.0.1:8000
  [경고] 127.0.0.1은 포털에 등록할 수 없습니다 (내 PC 확인용으로만 사용)
[GET /health]
  [OK] 200 · 0.02초
[POST /agent/invoke]
  질문: MFC-L2805DW의 피크 소비 전력은 얼마입니까?
  [OK] usage.cache_hit = False

[OK] PASS (경고 1개) - 포털 [사전 테스트]에서 한 번 더 확인하세요""".splitlines()

GATE_OUT = """
[1] 제출 주소
  [경고] 127.0.0.1은 포털에서 닿지 않는 주소 (--local 리허설만 가능)

[2] 제출 커밋 (제출한 main 커밋 == 서버에서 실행 중인 코드)
  [실패] 커밋 안 된 변경이 있음 - 서버 코드가 커밋과 달라짐:
M src/ui/page_workspace.py
 M src/ui/workspace.py
  [실패] HEAD abc1234 ≠ origin/main def5678 (지금 브랜치: ui/x) - main을 받아서 서버 재시작

[3] GET /health
  [OK]   200
  [실패] 서버 실행 커밋 17eafa8 ≠ 로컬 HEAD abc1234 - 서버를 이 커밋으로 재시작

[실행] r1  →  http://127.0.0.1:8000  (2문항)
  DEV-01   1.2s  answer 1.00

[4] DEV 전 문항 결과
  [경고] DEV-01: 정답형인데 거부 (오답)
  추정 Composite 92.7

============================================================
NO-GO  - 실패 2건. 고친 뒤 다시 실행하세요. (경고 1건)
============================================================""".splitlines()


def test_parse_preflight_output_skips_summary_and_keeps_sections():
    items = W.parse_check_output(PREFLIGHT_OUT)
    assert [(c.section.split()[0], c.level) for c in items] == [("[주소]", "WARN"), ("[GET", "OK"), ("[POST", "OK")]


def test_gate_output_verdict_and_commit_only_failure():
    items = W.parse_check_output(GATE_OUT)
    fails = [c for c in items if c.level == "FAIL"]
    assert len(fails) == 3 and all(W.is_commit_failure(c) for c in fails)
    assert items[-1].message == "DEV-01: 정답형인데 거부 (오답)"  # 뒤 요약 줄이 붙지 않음
    assert fails[0].message.endswith("M src/ui/page_workspace.py\nM src/ui/workspace.py")
    assert W.gate_verdict(GATE_OUT, 1) == "NO-GO" and W.only_commit_check_failed(items)
    assert W.gate_verdict(["GO  - 제출 커밋 abc1234 · 경고 0건"], 0) == "GO"
    assert W.gate_verdict([], 0) == "GO" and W.gate_verdict([], 1) == "NO-GO"
    items.append(W.CheckLine("[4] DEV 전 문항 결과", "FAIL", "DEV-01: 60초 초과"))
    assert not W.only_commit_check_failed(items)


def test_scoreboard_row_and_delta_like_official_board():
    rows = [{**_orow("a", True), "usage": {"total_tokens": 1000}}, {**_orow("u", False, abstained=True),
                                                                     "usage": {"total_tokens": 500}}]
    s = {"composite_estimate": 80.0, "answer_accuracy": 0.8, "evidence_accuracy": 0.8, "hit_at_5": 1.0,
         "latency_ms": {"p95": 4000}}
    sb = W.scoreboard_row(rows, s)
    assert sb["tokens"] == 1500 and sb["abstention"] == 1.0 and sb["false_answer"] == 0.0
    base = {**sb, "composite": 82.92, "answer": 0.842, "evidence": 0.8, "p95_ms": 5063}
    assert W.delta_text(sb, base, "r1") == ("Composite -2.92 · Answer -4.2%p · Evidence ±0.0%p · "
                                            "P95 -1063 ms (빨라짐) (기준: r1)")
    runs = [({"run_id": "1", "questions": ["A"]}, {"composite": 70}), ({"run_id": "2", "questions": ["A"]},
                                                                       {"composite": 90}),
            ({"run_id": "0", "questions": ["B"]}, {"composite": 99})]
    assert W.previous_best(runs, {"run_id": "3", "questions": ["A"]})[0]["run_id"] == "2"
    assert W.previous_best(runs, {"run_id": "1", "questions": ["A"]}) is None


# ------------------------------------------------------------------ 공식 성적 현황 · 문항 세트
def test_daily_representative_and_standing_match_official_guide():
    res = W.load_official_results()
    reps = W.daily_representatives(res)
    assert reps["2026-11-23"]["submission"] == 2 and reps["2026-11-23"]["composite"] == 91.70
    day1 = W.standing([r for r in res if r["date"] == "2026-11-23"], W.load_scoring())
    assert day1["secured"] == 7.336 and day1["max_possible"] == 99.336  # 가이드 9절 값 (Day-1만 반영했을 때)
    assert reps["2026-11-24"]["submission"] == 2 and reps["2026-11-24"]["composite"] == 89.98  # Day-2 대표 = 2차
    st = W.standing(res, W.load_scoring())
    # Day-3는 정정 후 최종 반영점수 93.01 (기본 91.37 + 토큰 +1.64)
    # Day-4는 1차 62.41까지 확정 (BEST_OF_DAY — 2차가 더 높으면 바뀜)
    assert st["secured"] == round(91.70 * 0.08 + 89.98 * 0.08 + 93.01 * 0.08 + 62.41 * 0.08, 4)
    tie = [{"date": "d", "submission": 1, "composite": 90}, {"date": "d", "submission": 2, "composite": 90},
           {"date": "d", "submission": 3, "composite": 99, "status": "평가 중"}]
    assert W.daily_representatives(tie)["d"]["submission"] == 1  # 같으면 먼저 제출, 미확정은 제외


def test_stage_names_from_scoring_file():
    assert W.stage_for("2026-11-24") == "SCALE" and W.stage_for("2026-11-29") == "FINAL PREPARATION"


def test_run_label_is_readable():
    run = {"run_id": "20261124-121556_B_hybrid_gpt-6-luna_gate", "note": "gate", "commit": "26fc7c0",
           "questions": [f"SPEC-{i:02d}" for i in range(29)]}
    assert W.run_label(run).startswith("11/24 12:15 · 자체29 · 제출 리허설 · 코드 26fc7c0")
    assert W.question_set({"questions": ["DEV-01", "SPEC-01"]}) == "혼합2"


def test_validate_uploaded_questions():
    assert W.validate_questions(W.QUESTION_EXAMPLE) == ([], [])
    errors, warns = W.validate_questions([
        {"query_id": "A", "question": "q", "gold_evidence": [{"document_id": "NOPE", "pdf_page": 1}]},
        {"query_id": "A", "question": "q2", "gold_evidence": [{"document_id": "MAN-LASER-CVL2508", "pdf_page": "3"}]},
        {"question": "no id"}])
    assert any("공지에 없는 문서" in e for e in errors) and any("중복" in e for e in errors)
    assert any("정수" in e for e in errors) and any("필수" in e for e in errors)
    assert any("key_facts 없음" in w for w in warns)
    assert W.validate_questions({"not": "list"})[0]


def test_sample_like_official_keeps_ratio_and_is_stable():
    qs = ([{"query_id": f"S{i:03d}", "type": "spec"} for i in range(60)]
          + [{"query_id": f"P{i:03d}", "type": "procedure"} for i in range(30)]
          + [{"query_id": f"U{i:03d}", "type": "unanswerable", "answerable": False} for i in range(10)])
    a = W.sample_like_official(qs, 30, seed="2026-11-24")
    assert len(a) == 30 and a == W.sample_like_official(qs, 30, seed="2026-11-24")
    assert sum(q["query_id"].startswith("U") for q in a) == 3 and sum(q["query_id"].startswith("S") for q in a) == 18
    assert W.sample_like_official(qs[:5], 30) == qs[:5]


# --- 요일별 보기 · Hidden 보정 ---
def test_run_and_rehearsal_on_date():
    assert W.run_on_date({"run_id": "20261124-171251_B_hybrid_gpt-6-luna_gate"}, "2026-11-24")
    assert not W.run_on_date({"run_id": "20261124-171251_B_hybrid_gpt-6-luna_gate"}, "2026-11-25")
    assert W.rehearsal_on_date({"at": "2026-11-25 10:03"}, "2026-11-25")


def test_hidden_gap_uses_team_record_or_same_commit_run_before_submission(tmp_path):
    results = [{"date": "2026-11-24", "submission": 1, "composite": 82.24,
                "local_rehearsal": {"composite": 89.53, "label": "리허설"}},
               {"date": "2026-11-24", "submission": 2, "composite": 89.98, "commit": "e7d08f7",
                "submitted_at": "2026-11-24 20:10"}]
    qs = [f"GEN-{i}" for i in range(30)]
    runs = [{"run_id": "20261124-200704_C_rerank_x_main", "commit": "e7d08f7", "questions": qs},   # 제출 전 같은 커밋
            {"run_id": "20261124-203000_C_rerank_x_late", "commit": "e7d08f7", "questions": qs},   # 제출 후 → 제외
            {"run_id": "20261124-195000_C_rerank_x_old", "commit": "8a5fac6", "questions": qs}]    # 다른 커밋 → 제외
    gaps = W.hidden_gaps(results, runs, lambda run: {"20261124-200704_C_rerank_x_main": 92.0}.get(run["run_id"]),
                         runs_dir=tmp_path)
    assert [(g["submission"], g["gap"]) for g in gaps] == [(1, -7.29), (2, -2.02)]
