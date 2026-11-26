"""S7 운영 로직: 비율 · 날짜/프로필 분리 · 자료 범위 · 스냅샷 · 잠금 · 공지 비교 · 성적 · 오류 분류."""
import json
import os
import shutil

import pytest

from src.ui import s7ops as O
from src.ui import workspace as W


# ------------------------------------------------------------------ 비율 (문항 수와 비율이 정확히 일치)
@pytest.mark.parametrize("n", [10, 30, 50, 100, 200])
def test_plan_counts_exact_total_and_zero_stays_zero(n):
    out = O.plan_counts(n, {"a": 37, "b": 0, "c": 13, "d": 50})
    assert sum(out.values()) == n and out["b"] == 0


def test_reasoning_profile_matches_day4_table_and_reasoning_only_redistributes():
    full = O.profile_targets("REASONING", 100)
    assert full["regression"] == 10 and full["multi_hop"] == 12 and full["evidence_boundary"] == 4
    assert sum(full.values()) == 100
    only = O.profile_targets("REASONING", 30, reasoning_only=True)
    assert "regression" not in only and sum(only.values()) == 30


def test_mixed_profiles_exact_and_no_double_regression():
    t = O.mix_targets(100, {"STRUCTURE": 40, "REASONING": 60})
    assert sum(t["STRUCTURE"].values()) == 40 and sum(t["REASONING"].values()) == 60
    assert "regression" not in t["REASONING"]  # STRUCTURE가 회귀 몫
    assert set(O.mix_targets(30, {"BASELINE": 0, "REASONING": 100})) == {"REASONING"}  # 0% = 0문항


def test_custom_include_exclude():
    t = O.profile_targets("REASONING", 10, custom={"numerical": 1, "constraint": 1})
    assert t == {"numerical": 5, "constraint": 5}
    t = O.profile_targets("STRUCTURE", 20, exclude=["figure", "insufficient_info"])
    assert "figure" not in t and sum(t.values()) == 20


def test_date_and_profile_are_independent():
    from src.ui import qgen as G

    only3 = G.resolve_targets(30, date="2026-11-26", profile="STRUCTURE")
    assert list(only3) == ["STRUCTURE"] and sum(only3["STRUCTURE"].values()) == 30
    default = G.resolve_targets(30, date="2026-11-26")  # 프로필 미지정이면 그날 공지의 기본 프로필
    assert list(default) == ["REASONING"]
    legacy = G.resolve_targets(30, date="2026-11-25", preset_name="hidden100")  # 예전 프리셋 호환
    assert list(legacy) == ["LEGACY:hidden100"] and sum(legacy["LEGACY:hidden100"].values()) == 30


# ------------------------------------------------------------------ 자료 범위 (과거 날짜 범위는 바뀌지 않음)
def test_allowed_documents_by_date():
    assert O.allowed_documents("2026-11-23") == ["MAN-INKJET-CVT830", "MAN-LASER-CVL2508"]
    assert len(O.allowed_documents("2026-11-24")) == 4 and len(O.allowed_documents("2026-11-26")) == 4
    d5 = O.allowed_documents("2026-11-27")  # 신규 이름은 안내용, 평가 범위는 기존 4종
    assert d5 == O.allowed_documents("2026-11-26")
    assert not {"BRO-INKJET-T830", "BRO-LASER-L2805"} & set(d5)
    assert "BRO-INKJET-T830" not in O.allowed_documents("2026-11-26")  # 새 자료가 과거 날짜 범위를 바꾸지 않음
    assert O.allowed_documents("2026-11-28") == d5  # 공지 전 = 직전 공지


def test_load_chunks_scope(tmp_path):
    from src.ui import qgen as G

    p = tmp_path / "c.jsonl"
    p.write_text("\n".join(json.dumps({"chunk_id": f"{d}#1", "document_id": d, "pdf_page": 1, "text": "x",
                                       "applicable_models": []}) for d in ("MAN-A", "QSG-B", "BROCHURE-C")),
                 encoding="utf-8")
    assert [c["document_id"] for c in G.load_chunks(p, allowed_docs=["MAN-A", "QSG-B"])] == ["MAN-A", "QSG-B"]
    assert len(G.load_chunks(p)) == 3


def test_preflight_blocks_out_of_scope_duplicates_and_rejected():
    qs = [{"query_id": "A", "question": "q", "gold_evidence": [{"document_id": "QSG-INKJET-CVT830", "pdf_page": 1}]},
          {"query_id": "A", "question": "q2"},
          {"query_id": "B", "question": "q3", "review_status": "rejected"}]
    errors, _ = O.preflight_questions(qs, O.allowed_documents("2026-11-23"))  # Day-1은 설명서 2종만
    text = " ".join(errors)
    assert "허용 자료 밖" in text and "중복" in text and "제외한 문항" in text
    ok, warns = O.preflight_questions([{"query_id": "C", "question": "q", "review_status": "needs_review"}], [])
    assert not ok and warns


# ------------------------------------------------------------------ 스냅샷 · 선택=호출 · 잠금
def test_snapshot_is_immutable_and_matches(tmp_path):
    qs = [{"query_id": "Q2", "question": "b"}, {"query_id": "Q1", "question": "a"}]
    path, info = O.snapshot_questions(qs, {"purpose": "개발 테스트"}, out_dir=tmp_path)
    assert json.loads(path.read_text(encoding="utf-8")) == qs and info["n"] == 2
    assert O.verify_snapshot(path, info)
    assert O.list_snapshots(tmp_path)[0]["snapshot_id"] == info["snapshot_id"]
    ok, _ = O.run_matches_snapshot(["Q1", "Q2"], info["query_ids"])
    bad, msg = O.run_matches_snapshot(["Q1", "Q2", "Q3"], info["query_ids"])
    assert ok and not bad and "Q3" in msg
    os.chmod(path, 0o666)
    path.write_text("[]", encoding="utf-8")  # 누가 바꾸면 검증 실패
    assert not O.verify_snapshot(path, info)


def test_run_lock_blocks_second_run_and_ignores_dead_process(tmp_path):
    lock = tmp_path / "s7.lock"
    assert O.acquire_lock("first", lock) and not O.acquire_lock("second", lock)
    O.release_lock(lock)
    assert O.lock_status(lock) is None
    lock.write_text(json.dumps({"pid": 999999, "label": "죽은 실행", "started": "x"}), encoding="utf-8")
    assert O.lock_status(lock) is None and O.acquire_lock("third", lock)


# ------------------------------------------------------------------ 공지 비교 · 새 날짜 (기존 날짜 보존)
def test_requirement_comparison_marks_new_and_deleted():
    prev = {"requirements": [{"key": "a", "text": "A"}, {"key": "gone", "text": "G"}]}
    cur = {"requirements": [{"key": "a", "text": "A"}, {"key": "b", "text": "B"}, {"key": "c", "text": "C", "change": "강화"}]}
    ch = {r["key"]: r["change"] for r in O.compare_requirements(prev, cur)}
    assert ch == {"a": "유지", "b": "신규", "c": "강화", "gone": "삭제"}
    assert O.compare_documents(["X", "Y"], ["Y", "Z"]) == {"추가": ["Z"], "제외": ["X"], "유지": ["Y"]}


def test_day4_plan_requirements_cover_notice_and_link_git():
    rows = O.compare_requirements(O.plan("2026-11-25"), O.plan("2026-11-26"))
    new = {r["key"] for r in rows if r["change"] == "신규"}
    assert {"cross_document", "multi_step", "conditional_judgment"} <= new
    assert all(r.get("git_status") in O.GIT_STATES for r in rows)
    assert all(r.get("evidence") for r in rows if r["change"] in ("신규", "강화"))
    tasks = O.day_tasks("2026-11-26")
    assert {t.owner for t in tasks} >= {"나경", "희주", "강"}
    assert not {"D5-H1", "D5-N1", "D5-J1"} & {t.id for t in tasks}
    assert O.parallel_groups(tasks)["바로 시작 (병렬 가능)"]


def test_new_day_draft_is_test_marked_and_never_overwrites(tmp_path):
    nd, pd_ = tmp_path / "notices", tmp_path / "plans"
    shutil.copytree(O.NOTICES_DIR, nd)
    shutil.copytree(O.PLANS_DIR, pd_)
    before = (nd / "2026-11-26.json").read_text(encoding="utf-8")
    n_path, _ = O.new_day_draft("2099-01-01", "2026-11-26", test=True, notices_dir=nd, plans_dir=pd_)
    n = json.loads(n_path.read_text(encoding="utf-8"))
    assert n["notice_status"] == "test" and n["date"] == "2099-01-01"
    assert (nd / "2026-11-26.json").read_text(encoding="utf-8") == before  # 과거 공지 그대로
    with pytest.raises(FileExistsError):
        O.new_day_draft("2099-01-01", "2026-11-26", notices_dir=nd, plans_dir=pd_)
    profs = {p.date: p for p in W.profiles(nd)}
    assert not profs["2099-01-01"].confirmed  # 테스트 날짜는 PASS 불가
    assert profs["2026-11-25"].confirmed and not profs["2026-11-26"].confirmed  # 참고 정리 공지도 미확정


def test_register_document_refuses_duplicates(tmp_path):
    path = tmp_path / "docs.json"
    shutil.copy(O.DOCUMENTS_PATH, path)
    with pytest.raises(ValueError):
        O.register_document({"document_id": "MAN-INKJET-CVT830", "file": "x.pdf", "pages": 1, "sha256": "f",
                             "added": "2099-01-01", "eval_from": "2099-01-02"}, path)
    with pytest.raises(ValueError):  # 같은 파일(SHA)을 다른 ID로
        O.register_document({"document_id": "NEW", "file": "x.pdf", "pages": 1,
                             "sha256": O.documents()[0]["sha256"], "added": "2099-01-01", "eval_from": "2099-01-02"}, path)
    O.register_document({"document_id": "TEST-DOC", "file": "t.pdf", "pages": 3, "sha256": "abc",
                         "added": "2099-01-01", "eval_from": "2099-01-02"}, path)
    assert O.documents(path)[-1]["index_status"] == "미색인"


# ------------------------------------------------------------------ 공식 성적 · 정정 (과거 보존)
def test_official_scores_day3_correction_and_summary():
    days = {d["date"]: d for d in O.daily_scores()}
    d3 = days["2026-11-25"]
    assert d3["base_score"] == 91.37 and d3["token_adjustment"] == 1.64 and d3["final_score"] == 93.01 and d3["rank"] == 1
    assert {c["before"] for c in d3["corrections"] if c["field"] == "final_score"} == {88.14}
    assert days["2026-11-24"]["rank"] == 4 and days["2026-11-26"]["final_score"] == 77.65
    s = O.score_summary(O.daily_scores())
    assert s["n"] == 4 and abs(s["avg"] - (91.70 + 89.98 + 93.01 + 77.65) / 4) < 1e-9
    assert s["secured"] == round((91.70 + 89.98 + 93.01 + 77.65) * 0.08, 4) and s["pending"] == ["2026-11-27"]
    assert days["2026-11-25"]["leaderboard"][1]["team"] == "DNFLWHGHKDLXLD"


def test_correction_keeps_before_after_and_other_days(tmp_path):
    path = tmp_path / "d.json"
    shutil.copy(O.DAILY_SCORES_PATH, path)
    e = O.correct_score("2026-11-24", "final_score", 90.5, "테스트 정정", "test", path)
    days = {d["date"]: d for d in O.daily_scores(path)}
    assert e["before"] == 89.98 and days["2026-11-24"]["final_score"] == 90.5
    assert days["2026-11-25"]["final_score"] == 93.01  # 다른 날짜는 그대로
    assert days["2026-11-24"]["corrections"][-1]["after"] == 90.5


def test_add_submission_refuses_duplicate(tmp_path):
    path = tmp_path / "r.json"
    shutil.copy(W.OFFICIAL_RESULTS_PATH, path)
    with pytest.raises(ValueError):
        O.add_submission("2026-11-25", {"submission": 2, "composite": 1}, path)
    with pytest.raises(ValueError):  # Day-4 1차는 이미 기록됨
        O.add_submission("2026-11-26", {"submission": 1, "composite": 1}, path)
    O.add_submission("2026-11-27", {"submission": 1, "composite": None}, path)
    assert json.loads(path.read_text(encoding="utf-8"))[-1]["date"] == "2026-11-27"


def test_rule_versions_by_date_do_not_rewrite_past():
    sc = W.load_scoring()
    assert O.rule_for("2026-11-24", sc)["token_efficiency"] is None
    assert O.rule_for("2026-11-25", sc)["token_efficiency"] == "token-efficiency-v1.1"
    assert O.rule_for("2026-11-26", sc)["version"] == "미확인"


# ------------------------------------------------------------------ 결과 분석
def test_failure_classification_and_metrics():
    q = {"query_id": "R1", "answerable": True, "reasoning_types": ["numerical"], "expected_conclusion": "c",
         "evidence_groups": [{"document_id": "D", "pdf_page": 1}, {"document_id": "D", "pdf_page": 2}]}
    row = {"query_id": "R1", "kind": "ok", "answer": "x", "abstained": False,
           "evidence": [{"document_id": "D", "pdf_page": 1}], "scores": {"answer": 0.0, "evidence": 1.0, "hit5": True}}
    tags = dict(O.classify_failure(row, q))
    assert tags["필수 근거 누락"] is True and tags["산술 오류"] is False and tags["결론 오류"] is False
    assert O.evidence_group_hits(row, q) == (1, 2)
    assert O.classify_failure({"kind": "timeout"}, None) == [("타임아웃", True)]
    assert O.classify_failure({"kind": "ok", "abstained": False, "scores": {}}, {"answerable": False}) == [("근거 없는 단정", True)]
    cost = O.run_cost([{"usage": {"input_tokens": 10, "output_tokens": 5}}], "gpt-6-luna", {"models": {}})
    assert cost["cost"] is None and cost["input_tokens"] == 10  # 단가 미등록 → 0이 아니라 None
    m = O.run_metrics([{**row, "latency_ms": 100, "_groups_hit": 1, "_groups_total": 2, "usage": {"total_tokens": 7}}],
                      {"answer_accuracy": 0.0})
    assert m["internal"]["p95_ms"] == 100 and m["internal"]["evidence_groups_full"] == 0.0
    assert O.run_metrics([], {})["internal"]["p50_ms"] is None  # 미측정은 0이 아님


def test_weakness_mix_counts_failed_reasoning_types():
    w = O.weakness_mix([{"type": "compound", "reasoning_types": ["numerical", "multi_hop"], "ok": False},
                        {"type": "spec", "reasoning_types": [], "ok": False}, {"type": "spec", "ok": True}])
    assert w == {"numerical": 0.5, "multi_hop": 0.5, "spec": 1}


def test_day4_first_result_and_day5_announcement_only():
    from src.ui import workspace as W

    r = next(x for x in W.load_official_results() if x["date"] == "2026-11-26" and x["submission"] == 1)
    assert r["composite"] == 62.41 and r["abstention"] == 0.80 and r["rank"] is None and r["ops_rank"] == 6
    day4 = next(d for d in O.daily_scores() if d["date"] == "2026-11-26")
    assert day4["final_score"] == 77.65 and day4["rank"] == 5 and day4["token_adjustment"] == 1.17
    assert day4["ops_snapshots"][-1]["rows"][-1]["team"] == "YG920"  # 운영 리더보드 스냅샷은 따로 보존
    r2 = next(x for x in W.load_official_results() if x["date"] == "2026-11-26" and x["submission"] == 2)
    assert r2["composite"] == 76.48 and r2["submission_id"] == "#69"
    reg = {d["document_id"]: d for d in O.documents()}
    assert not {"BRO-INKJET-T830", "BRO-LASER-L2805"} & set(reg)
    notes = " ".join(O.notice("2026-11-27")["notes"])
    assert "BRO-INKJET-T830" in notes and "BRO-LASER-L2805" in notes
    assert not {p.date: p for p in W.profiles()}["2026-11-27"].confirmed  # 평가 안내 공지 전 → PASS 없음
    assert "MAXIMUM" not in O.load_profiles()["profiles"]
    tasks = O.day_tasks("2026-11-27")
    assert {t.owner for t in tasks} >= {"나경", "희주", "지나", "강"}
