"""검색 로그·일괄 실행 테스트. fixture 청크 + 가짜 임베딩 (비용 0)."""
from __future__ import annotations

import json

import pytest

from src.common.config import QUESTIONS_PATH
from src.common.errors import RetrievalError
from src.common.schemas import GoldEvidence, Question
from src.retrieval import run_search
from src.retrieval.base import retrieve_with
from src.retrieval.run_search import default_out, load_questions, p95, run
from src.retrieval.search_log import (
    LOG_PATH,
    SCRATCH_LOG_PATH,
    gold_rank,
    index_info,
    make_record,
    new_run_id,
    redact,
    search_settings,
)
from tests.test_retrieve import env  # noqa: F401  (모듈 fixture 재사용)

I = "MAN-INKJET-CVT830"
QS = [
    Question(query_id="T1", question="DCP-T830DW 용지 걸림", type="troubleshooting",
             gold_evidence=[GoldEvidence(document_id=I, pdf_page=321), GoldEvidence(document_id=I, pdf_page=320)]),
    Question(query_id="T2", question="DCP-T830DW 지금 얼마예요?", type="no_evidence", answerable=False),
    Question(query_id="T3", question="MFC-L2885DW 자동 양면 송신", type="spec",
             gold_evidence=[GoldEvidence(document_id="MAN-LASER-CVL2508", pdf_page=999)]),  # 일부러 틀린 정답
]


def fn(indexes):
    return lambda q, m: retrieve_with(q, method=m, k=20, models=None, **indexes)


def read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_run_writes_one_line_per_question_and_method(env, tmp_path):  # noqa: F811
    out = tmp_path / "r.jsonl"
    s = run(QS, ["A_vector", "B_hybrid"], fn(env), env["store"], out, "fp")
    rows = read(out)
    assert len(rows) == 6
    assert {r["method"] for r in rows} == {"A_vector", "B_hybrid"}
    b = {x["method"]: x for x in s}["B_hybrid"]
    assert b["questions"] == 3 and b["scored"] == 2  # 근거 없는 질문은 Hit@5 분모에서 뺀다
    assert b["hit5"] == 1 and b["misses"] == ["T3"] and b["errors"] == 0


def test_log_has_no_chunk_text_but_has_page(env, tmp_path):  # noqa: F811
    out = tmp_path / "r.jsonl"
    run(QS[:1], ["B_hybrid"], fn(env), env["store"], out, "fp")
    row = read(out)[0]
    assert row["index_fingerprint"] == "fp" and row["config"]["retrieval"]["rrf_k"] == 20
    c = row["candidates"][0]
    assert set(c) == {"chunk_id", "rank", "score", "before_rank", "document_id", "pdf_page"}
    assert "[fixture]" not in out.read_text(encoding="utf-8")  # 본문 문자열이 없어야 함
    assert row["gold_rank"] in (1, 2, 3, 4, 5) and row["hit5"] is True


def test_append_not_overwrite(env, tmp_path):  # noqa: F811
    out = tmp_path / "r.jsonl"
    run(QS[:1], ["B_hybrid"], fn(env), env["store"], out)
    run(QS[:1], ["B_hybrid"], fn(env), env["store"], out)
    assert len(read(out)) == 2


def test_retrieval_error_is_logged_and_run_continues(env, tmp_path):  # noqa: F811
    def broken(q, m):
        if "얼마" in q:
            raise RetrievalError("임베딩 API 실패: AuthenticationError: Incorrect API key provided: sk-proj-abcd****wxyz")
        return fn(env)(q, m)

    out = tmp_path / "r.jsonl"
    s = run(QS, ["B_hybrid"], broken, env["store"], out)
    rows = read(out)
    bad = next(r for r in rows if r["query_id"] == "T2")
    assert bad["status"] == "retrieval_error" and "sk-proj" not in bad["error"] and "[가림]" in bad["error"]
    assert "candidates" not in bad
    assert s[0]["errors"] == 1 and len(rows) == 3


def test_gold_rank():
    g = [GoldEvidence(document_id="D", pdf_page=3)]
    assert gold_rank([("D", 1), ("D", 3)], g) == 2
    assert gold_rank([("D", 1)], g) is None


def test_make_record_without_gold_has_no_hit_fields():
    r = make_record(run_id="x", query="q", method="B_hybrid", result=None, store=None)
    assert "hit5" not in r and r["status"] == "ok"


def test_redact():
    assert redact("key sk-abcdEFGH1234 and Bearer abc.def") == "key [가림] and [가림]"


def test_p95():
    assert p95([]) is None
    assert p95([float(i) for i in range(1, 21)]) == 19.0


def test_empty_questions_file(tmp_path):
    p = tmp_path / "q.json"
    p.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError):
        load_questions(p)


def test_questions_extra_keys_ok(tmp_path):
    p = tmp_path / "q.json"
    p.write_text(json.dumps([{"query_id": "X", "question": "q", "type": "spec", "key_facts": ["a"], "note": "n"}]),
                 encoding="utf-8")
    assert load_questions(p)[0].query_id == "X"


# --- PR #6 리뷰 반영 ---
def test_run_id_unique_even_at_same_instant():
    """P0: 같은 시각(같은 초)에 여러 번 실행해도 run_id가 겹치지 않는다."""
    from datetime import UTC, datetime

    now = datetime(2026, 11, 22, 13, 15, 0, tzinfo=UTC)
    ids = {new_run_id("B_hybrid", now) for _ in range(10_000)}
    assert len(ids) == 10_000
    one = ids.pop()
    assert one.startswith("20261122-221500KST_B_hybrid_search_")  # UTC 13:15 → KST 22:15


@pytest.mark.parametrize("method", ["A_vector", "B_hybrid", "C_rerank"])
def test_run_id_format(method):
    """TASK 3: KST 시각·검색 구성 형식은 그대로, 끝 난수만 12자리 16진수."""
    import re
    from datetime import UTC, datetime

    from src.retrieval.search_log import RUN_ID_RANDOM_HEX

    rid = new_run_id(method, datetime(2026, 11, 23, 0, 30, 5, tzinfo=UTC))
    assert RUN_ID_RANDOM_HEX == 12
    assert re.fullmatch(rf"20261123-093005KST_{method}_search_[0-9a-f]{{12}}", rid)
    prefix, _, rand = rid.rpartition("_")
    assert prefix == f"20261123-093005KST_{method}_search" and len(rand) == 12


def test_run_id_sorts_by_time():
    """앞부분이 시각이라 문자열 정렬 = 시간 순 (난수 길이와 무관)."""
    from datetime import UTC, datetime

    early = new_run_id("B_hybrid", datetime(2026, 11, 22, 23, 59, 59, tzinfo=UTC))
    late = new_run_id("B_hybrid", datetime(2026, 11, 23, 0, 0, 0, tzinfo=UTC))
    assert early < late


def test_run_id_converts_naive_or_other_timezone_to_kst():
    from datetime import datetime, timedelta, timezone

    la = datetime(2026, 11, 22, 5, 0, 0, tzinfo=timezone(timedelta(hours=-8)))
    assert new_run_id("A_vector", la).startswith("20261122-220000KST_A_vector_search_")


def test_two_runs_same_minute_are_distinguishable(env, tmp_path):  # noqa: F811
    out = tmp_path / "r.jsonl"
    run(QS[:1], ["B_hybrid"], fn(env), env["store"], out)
    run(QS[:1], ["B_hybrid"], fn(env), env["store"], out)
    assert len({r["run_id"] for r in read(out)}) == 2


def test_record_has_full_settings_and_index_manifest(env, tmp_path):  # noqa: F811
    """P1-3: 구성 설정 + BM25 + 임베딩 설정 + 색인 manifest를 함께 남긴다."""
    out = tmp_path / "r.jsonl"
    manifest = {"fingerprint": "fp", "chunks": 20, "embedding_model": "text-embedding-3-small",
                "built_at": "2026-11-22T13:02:34+00:00", "git_commit": "abc", "by_document": {"x": 1}}
    run(QS[:1], ["B_hybrid"], fn(env), env["store"], out, "fp", index_info(manifest, verified=True))
    row = read(out)[0]
    assert set(row["config"]) == {"retrieval", "bm25", "embedding"}
    assert row["config"]["bm25"]["k1"] == 1.5 and "path" not in row["config"]["bm25"]
    assert row["config"]["embedding"]["model"] == "text-embedding-3-small"
    expected = {k: manifest[k] for k in ("fingerprint", "chunks", "embedding_model", "built_at", "git_commit")}
    assert row["index"] == {**expected, "verified": True, "problem": None}
    assert row["logged_at"].endswith("+09:00")


def test_search_settings_per_method():
    assert search_settings("A_vector")["retrieval"] == {"top_k": 20, "vector_strip_model_codes": True}
    assert "rrf_k" in search_settings("B_hybrid")["retrieval"]


def test_default_out_protects_official_log(tmp_path):
    """P1-4: 공개 DEV 파일만 공식 로그, 다른 질문 파일은 scratch."""
    assert default_out(QUESTIONS_PATH) == LOG_PATH
    assert default_out(tmp_path / "my_questions.json") == SCRATCH_LOG_PATH
    assert "scratch" in SCRATCH_LOG_PATH.parts


def test_p95_counts_only_successful_searches(env, tmp_path):  # noqa: F811
    """P1-6: 실패한 검색은 지연 P95에서 빼고 오류 수로 따로 센다."""
    def broken(q, m):
        if "얼마" in q:
            raise RetrievalError("x")
        return fn(env)(q, m)

    s = run(QS, ["B_hybrid"], broken, env["store"], tmp_path / "r.jsonl")[0]
    assert s["errors"] == 1 and s["error_ids"] == ["T2"]
    assert s["latency_p95_ok_ms"] is not None


@pytest.mark.parametrize(("errors", "strict", "code"), [(0, True, 0), (1, False, 0), (1, True, 1)])
def test_strict_exit_code(monkeypatch, tmp_path, errors, strict, code):
    """P1-2: 문항별 오류는 기록하고 계속 가되, --strict면 오류가 있을 때 종료 코드 1."""
    from tests.test_manifest_check import fake_runtime, good_manifest

    q = tmp_path / "q.json"
    q.write_text(json.dumps([{"query_id": "X", "question": "q", "type": "spec"}]), encoding="utf-8")
    fake_runtime(monkeypatch)
    good_manifest(monkeypatch, tmp_path)
    summary = {"run_id": "r", "method": "B_hybrid", "questions": 1, "scored": 0, "hit5": 0, "mrr20": None,
               "errors": errors, "error_ids": ["X"] if errors else [], "latency_p95_ok_ms": None, "misses": []}
    monkeypatch.setattr(run_search, "run", lambda *a, **k: [summary])
    argv = ["--questions", str(q), "--methods", "B_hybrid", "--out", str(tmp_path / "o.jsonl")]
    assert run_search.main(argv + (["--strict"] if strict else [])) == code


# --- H2 지표: Recall@20 · 비교 질문 모델별 근거 · 모델 범위 혼입 ---
def test_recall20_and_scope_metrics(env, tmp_path):  # noqa: F811
    out = tmp_path / "r.jsonl"
    s = run(QS, ["B_hybrid"], fn(env), env["store"], out)[0]
    rows = {r["query_id"]: r for r in read(out)}
    assert rows["T1"]["recall20"] is True and rows["T3"]["recall20"] is False  # T3 정답 쪽(999)은 없음
    assert "recall20" not in rows["T2"] or rows["T2"]["recall20"] is None  # 근거 없는 질문은 분모 밖
    assert s["recall20"] == 1 and s["recall_misses"] == ["T3"]
    assert s["scope_violations"] == 0 and all(r["scope_violations"] == [] for r in rows.values())


def test_comparison_model_coverage(env, tmp_path):  # noqa: F811
    L = "MAN-LASER-CVL2508"
    qs = [Question(query_id="C1", question="MFC-L2805DW랑 MFC-L2885DW LCD 화면 차이", type="comparison",
                   gold_evidence=[GoldEvidence(document_id=L, pdf_page=622)])]
    out = tmp_path / "r.jsonl"
    s = run(qs, ["B_hybrid"], fn(env), env["store"], out)[0]
    row = read(out)[0]
    assert set(row["model_coverage5"]) == {"MFC-L2805DW", "MFC-L2885DW"}
    assert s["comparison_total"] == 1
    assert s["comparison_full5"] == int(all(row["model_coverage5"].values()))


def test_scope_violation_detected(env):  # noqa: F811
    """필터 밖 청크가 섞이면 기록된다 (정상 경로에서는 생기지 않음 → 데이터·코드 회귀 감지용)."""
    from src.common.schemas import Candidate, RetrievalResult

    bad = RetrievalResult(method="B_hybrid", query="q", filter_models=["MFC-L2805DW"],
                          candidates=[Candidate(chunk_id="MAN-LASER-CVL2508#p625#01", rank=1, score=1.0)])
    rec = make_record(run_id="r", query="q", method="B_hybrid", result=bad, store=env["store"])
    assert rec["scope_violations"] == ["MAN-LASER-CVL2508#p625#01"]


# --- [P1] 쪽 적중과 청크(항목) 기준 근거 적합성 분리 ---
L622 = "MAN-LASER-CVL2508"


def _res(filter_models, ids_):
    from src.common.schemas import Candidate, RetrievalResult

    return RetrievalResult(method="B_hybrid", query="q", filter_models=filter_models,
                           candidates=[Candidate(chunk_id=c, rank=i, score=1.0) for i, c in enumerate(ids_, 1)])


def test_same_page_unrelated_row_is_page_hit_but_not_chunk_hit(env):  # noqa: F811
    """LCD 질문에 같은 622쪽 메모리 행이 나오면: 쪽 기준은 적중, 청크 기준은 미적중."""
    res = _res(["HL-L2464DW"], ["MAN-LASER-CVL2508#p622#01", "MAN-INKJET-CVT830#p14#01"])  # 622#01 = 메모리 128MB
    rec = make_record(run_id="r", query="q", method="B_hybrid", result=res, store=env["store"],
                      gold=[GoldEvidence(document_id=L622, pdf_page=622)], answerable=True,
                      gold_chunks=["MAN-LASER-CVL2508#p622#03"])  # 정답 = LCD 2줄 행
    assert rec["hit5"] is True and rec["gold_rank"] == 1  # 쪽 기준 (기존 의미 그대로)
    assert rec["chunk_hit5"] is False and rec["chunk_gold_rank"] is None and rec["chunk_recall20"] is False


def test_same_model_different_spec_item(env):  # noqa: F811
    """모델은 같고(MFC-L2885DW) 사양 항목이 다른 행(메모리 vs LCD)은 청크 기준으로 구분된다."""
    res = _res(["MFC-L2885DW"], ["MAN-LASER-CVL2508#p622#02", "MAN-LASER-CVL2508#p622#04"])
    rec = make_record(run_id="r", query="q", method="B_hybrid", result=res, store=env["store"],
                      gold=[GoldEvidence(document_id=L622, pdf_page=622)], answerable=True,
                      gold_chunks=["MAN-LASER-CVL2508#p622#04"])
    assert rec["gold_rank"] == 1 and rec["chunk_gold_rank"] == 2 and rec["chunk_hit5"] is True


def test_comparison_chunk_coverage_per_model(env):  # noqa: F811
    gold = ["MAN-LASER-CVL2508#p622#03", "MAN-LASER-CVL2508#p622#04"]  # L2805DW용 LCD, L2885DW용 LCD
    both = _res(["MFC-L2805DW", "MFC-L2885DW"], ["MAN-LASER-CVL2508#p622#03", "MAN-LASER-CVL2508#p622#04"])
    one = _res(["MFC-L2805DW", "MFC-L2885DW"], ["MAN-LASER-CVL2508#p622#04", "MAN-LASER-CVL2508#p622#02"])
    kw = {"run_id": "r", "query": "q", "method": "B_hybrid", "store": env["store"],
          "gold": [GoldEvidence(document_id=L622, pdf_page=622)], "answerable": True, "gold_chunks": gold}
    r_both, r_one = make_record(result=both, **kw), make_record(result=one, **kw)
    assert r_both["chunk_model_coverage5"] == {"MFC-L2805DW": True, "MFC-L2885DW": True}
    assert r_one["chunk_model_coverage5"] == {"MFC-L2805DW": False, "MFC-L2885DW": True}
    assert r_one["model_coverage5"] == {"MFC-L2805DW": True, "MFC-L2885DW": True}  # 쪽 기준은 둘 다 적중으로 셈


def test_comparison_model_without_gold_chunk_is_unmeasured(env):  # noqa: F811
    res = _res(["MFC-L2805DW", "MFC-L2885DW"], ["MAN-LASER-CVL2508#p622#04"])
    rec = make_record(run_id="r", query="q", method="B_hybrid", result=res, store=env["store"],
                      gold=[GoldEvidence(document_id=L622, pdf_page=622)], answerable=True,
                      gold_chunks=["MAN-LASER-CVL2508#p622#04"])  # L2885DW용만 검증됨
    assert rec["chunk_model_coverage5"] == {"MFC-L2805DW": None, "MFC-L2885DW": True}


@pytest.mark.parametrize("gc", [None, []])
def test_no_gold_chunks_is_unmeasured(env, gc):  # noqa: F811
    res = _res(["MFC-L2885DW"], ["MAN-LASER-CVL2508#p622#04"])
    rec = make_record(run_id="r", query="q", method="B_hybrid", result=res, store=env["store"],
                      gold=[GoldEvidence(document_id=L622, pdf_page=622)], answerable=True, gold_chunks=gc)
    assert rec.get("chunk_hit5") is None and rec.get("chunk_gold_rank") is None
    assert rec["hit5"] is True  # 쪽 기준 지표는 그대로


def test_unknown_gold_chunk_is_unmeasured(env):  # noqa: F811
    res = _res(["MFC-L2885DW"], ["MAN-LASER-CVL2508#p622#04"])
    rec = make_record(run_id="r", query="q", method="B_hybrid", result=res, store=env["store"],
                      gold=[GoldEvidence(document_id=L622, pdf_page=622)], answerable=True,
                      gold_chunks=["MAN-LASER-CVL2508#p622#04", "MAN-LASER-CVL2508#p999#01"])
    assert rec["chunk_hit5"] is None and rec["gold_chunks_unknown"] == ["MAN-LASER-CVL2508#p999#01"]


def test_run_summary_chunk_metrics_only_for_verified(env, tmp_path):  # noqa: F811
    from src.retrieval.run_search import load_gold_chunks

    qfile = tmp_path / "q.json"
    qfile.write_text(json.dumps([
        {"query_id": "V1", "question": "MFC-L2885DW LCD 화면", "type": "spec",
         "gold_evidence": [{"document_id": L622, "pdf_page": 622}], "gold_chunks": ["MAN-LASER-CVL2508#p622#04"]},
        {"query_id": "V2", "question": "HL-L2464DW 메모리 용량", "type": "spec",
         "gold_evidence": [{"document_id": L622, "pdf_page": 622}]},
        {"query_id": "V3", "question": "가격", "type": "no_evidence", "answerable": False,
         "gold_chunks": ["MAN-LASER-CVL2508#p622#04"]},
    ]), encoding="utf-8")
    gcs = load_gold_chunks(qfile)
    assert gcs == {"V1": ["MAN-LASER-CVL2508#p622#04"], "V3": ["MAN-LASER-CVL2508#p622#04"]}
    s = run(load_questions(qfile), ["B_hybrid"], fn(env), env["store"], tmp_path / "r.jsonl", gold_chunks=gcs)[0]
    assert s["scored"] == 2 and s["chunk_scored"] == 1
    rows = {r["query_id"]: r for r in read(tmp_path / "r.jsonl")}
    assert rows["V2"].get("chunk_hit5") is None and rows["V3"].get("chunk_hit5") is None


def test_page_metrics_unchanged_without_gold_chunks(env, tmp_path):  # noqa: F811
    """gold_chunks를 안 넘기면 기존 쪽 기준 결과·필드가 이전과 같다 (회귀 없음)."""
    a = run(QS, ["B_hybrid"], fn(env), env["store"], tmp_path / "a.jsonl")[0]
    b = run(QS, ["B_hybrid"], fn(env), env["store"], tmp_path / "b.jsonl", gold_chunks=None)[0]
    for k in ("hit5", "recall20", "mrr20", "misses", "comparison_full5", "comparison_total", "scope_violations"):
        assert a[k] == b[k]
    assert a["chunk_scored"] == 0
    assert all("chunk_hit5" not in r for r in read(tmp_path / "a.jsonl"))


def test_load_gold_chunks_reads_evaluator_key_too(tmp_path):
    """평가기와 같은 키 gold_chunk_ids도 읽는다 (자체29 라벨). 둘 다 있으면 gold_chunk_ids 우선, 빈 목록은 미측정."""
    from src.retrieval.run_search import load_gold_chunks

    qfile = tmp_path / "q.json"
    qfile.write_text(json.dumps([
        {"query_id": "A", "gold_chunk_ids": ["X#p1#01"]},
        {"query_id": "B", "gold_chunks": ["X#p2#01"]},
        {"query_id": "C", "gold_chunk_ids": ["X#p3#01"], "gold_chunks": ["X#p9#01"]},
        {"query_id": "D", "gold_chunk_ids": []},
    ]), encoding="utf-8")
    assert load_gold_chunks(qfile) == {"A": ["X#p1#01"], "B": ["X#p2#01"], "C": ["X#p3#01"]}
