"""검색 로그·일괄 실행 테스트. fixture 청크 + 가짜 임베딩 (비용 0)."""
from __future__ import annotations

import json

import pytest

from src.common.errors import RetrievalError
from src.common.schemas import GoldEvidence, Question
from src.retrieval.base import retrieve_with
from src.retrieval.run_search import load_questions, p95, run
from src.retrieval.search_log import gold_rank, make_record, redact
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
    assert row["index_fingerprint"] == "fp" and row["config"]["rrf_k"] == 20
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
