"""Usage 보존(#62) 기록의 서버 backend 분기 테스트.

Supabase sink(색인 backend가 supabase이거나 AGENT_LOG_SINK=supabase)이면 파일을 쓰지 않고
<스키마>.usage_audit에 요청당 한 문장으로 넣는다. 기본(chroma, PC·VM)은 지금처럼 logs/usage_audit.jsonl.
"""
from __future__ import annotations

import json
import sys
from types import SimpleNamespace as NS

import pytest

from src import api
from src.common import config
from src.common import supabase_db as db
from src.common.schemas import AgentResult, InvokeRequest, Metrics, Status
from src.generation import answer as gen
from src.ops import request_log
from src.ops import usage_audit_check as chk
from src.retrieval import embedding, rerank

QUESTION = "비밀 질문 원문 audit"


def _llm_client(text, n, m):
    resp = NS(usage=NS(prompt_tokens=n, completion_tokens=m, total_tokens=n + m),
              choices=[NS(message=NS(content=text))], _request_id=f"req-{n}")
    return NS(chat=NS(completions=NS(create=lambda **kw: resp)))


def _fake_answer(_):
    resp = NS(usage=NS(prompt_tokens=5, total_tokens=5), data=[NS(index=0, embedding=[1.0])])
    embedding.embed_with(NS(embeddings=NS(create=lambda **kw: resp)), ["test"])
    rerank.openai_llm("test", client=_llm_client('{"1": 5}', 20, 4))
    gen._call_llm("test", client=_llm_client("test answer", 10, 3))
    return AgentResult(status=Status.INSUFFICIENT_EVIDENCE, answer="No evidence",
                       metrics=Metrics(input_tokens=30, output_tokens=7))


class RecordingDB:
    def __init__(self):
        self.executed: list[tuple[str, tuple]] = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def rows(self, table):
        return [p for s, p in self.executed if f"rag.{table}" in s]


@pytest.fixture
def server(monkeypatch, tmp_path):
    monkeypatch.setattr(request_log, "LOG_PATH", tmp_path / "agent.jsonl")
    monkeypatch.setattr(api, "git_short_sha", lambda: "c78aafe")
    monkeypatch.setattr(gen, "answer", _fake_answer)
    monkeypatch.delenv("AGENT_LOG_SINK", raising=False)
    monkeypatch.setenv(db.SCHEMA_ENV, "rag")
    fake = RecordingDB()
    monkeypatch.setattr(db, "execute", fake.execute)
    return fake


def test_supabase_backend_stores_journal_in_one_insert_without_file(server, monkeypatch, tmp_path):
    monkeypatch.setitem(config.VECTOR_STORE, "backend", "supabase")
    result = api.invoke(InvokeRequest(question=QUESTION, request_id="runner-a"))
    assert result.usage.total_tokens == 37
    assert not (tmp_path / "usage_audit.jsonl").exists() and not (tmp_path / "agent.jsonl").exists()

    audit_inserts = server.rows("usage_audit")
    assert len(audit_inserts) == 1  # 요청당 왕복 1번
    journal = json.loads(audit_inserts[0][0])
    assert [r["event"] for r in journal] == ["request_started", "call_started", "call_finished", "call_started",
                                             "call_finished", "call_started", "call_finished", "request_finished"]
    assert QUESTION not in audit_inserts[0][0]  # 질문 원문 없음
    api_rows = [json.loads(p[2]) for p in server.rows("request_logs")]
    assert chk.verify(journal, api_rows)["results"] == {"verified": 1}
    assert journal[-1]["audit_complete"] is True


def test_agent_log_sink_env_selects_supabase_on_chroma(server, monkeypatch, tmp_path):
    monkeypatch.setitem(config.VECTOR_STORE, "backend", "chroma")
    monkeypatch.setenv("AGENT_LOG_SINK", "supabase")
    api.invoke(InvokeRequest(question=QUESTION, request_id="runner-b"))
    assert len(server.rows("usage_audit")) == 1
    assert not (tmp_path / "usage_audit.jsonl").exists()


def test_default_chroma_keeps_file_journal_and_never_touches_db(server, monkeypatch, tmp_path):
    monkeypatch.setitem(config.VECTOR_STORE, "backend", "chroma")
    assert request_log.usage_audit_store() is None
    api.invoke(InvokeRequest(question=QUESTION, request_id="runner-c"))
    assert server.executed == []
    journal = [json.loads(line) for line in (tmp_path / "usage_audit.jsonl").read_text(encoding="utf-8").splitlines()]
    assert chk.verify(journal, request_log.load(tmp_path / "agent.jsonl"))["results"] == {"verified": 1}


def test_supabase_store_failure_does_not_break_response(server, monkeypatch, tmp_path, capsys):
    monkeypatch.setitem(config.VECTOR_STORE, "backend", "supabase")

    def boom(sql, params=None):
        raise OSError("db down")

    monkeypatch.setattr(db, "execute", boom)
    result = api.invoke(InvokeRequest(question=QUESTION, request_id="runner-d"))
    assert result.usage.total_tokens == 37
    err = capsys.readouterr().err
    assert "[usage_audit] store failed: OSError" in err and "db down" not in err
    assert not (tmp_path / "usage_audit.jsonl").exists()


def test_migration_adds_locked_usage_audit_table(monkeypatch):
    monkeypatch.setenv(db.SCHEMA_ENV, "p3_x_rag")
    sql = db.migration_sql()
    assert sql.index("p3_x_rag.request_logs") < sql.index("p3_x_rag.usage_audit")  # 파일 이름 순
    assert "alter table p3_x_rag.usage_audit enable row level security" in sql
    assert "revoke all on table p3_x_rag.usage_audit" in sql
    assert "question" not in sql.split("p3_x_rag.usage_audit (", 1)[1].split(");", 1)[0]


def _run(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["usage_audit_check", *argv])
    return chk.main()


def test_check_cli_reads_supabase(monkeypatch, capsys):
    iid = "a" * 32
    journal = [
        {"version": 1, "event": "request_started", "invocation_id": iid},
        {"version": 1, "event": "call_started", "invocation_id": iid, "call_id": "c1", "stage": "generation"},
        {"version": 1, "event": "call_finished", "invocation_id": iid, "call_id": "c1", "stage": "generation",
         "missing_reason": None, "raw_usage": {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13}},
        {"version": 1, "event": "request_finished", "invocation_id": iid, "audit_complete": True,
         "llm_totals_match": True, "llm_calls": 1, "embedding_calls": 0, "llm_total_tokens": 13,
         "embedding_total_tokens": 0, "reported_input_tokens": 10, "reported_output_tokens": 3},
    ]
    monkeypatch.setattr(request_log, "load_usage_audit_supabase", lambda: journal)
    monkeypatch.setattr(request_log, "load_supabase",
                        lambda since=None: [{"usage_audit_id": iid, "input_tokens": 10, "output_tokens": 3}])
    assert _run(monkeypatch, "--supabase") == 0
    monkeypatch.setattr(request_log, "load_supabase", lambda since=None: [])
    assert _run(monkeypatch, "--supabase") == 1  # 빈 API 기록 = 통과 아님
    capsys.readouterr()


def test_check_cli_rejects_mixed_or_missing_sources(monkeypatch, tmp_path):
    assert _run(monkeypatch) == 2
    assert _run(monkeypatch, "--journal", str(tmp_path / "j")) == 2
    assert _run(monkeypatch, "--supabase", "--journal", str(tmp_path / "j")) == 2


def test_check_cli_supabase_unavailable_exits_2(monkeypatch, capsys):
    from src.common.errors import RetrievalError

    def fail():
        raise RetrievalError("SUPABASE_DB_URL가 없음")

    monkeypatch.setattr(request_log, "load_usage_audit_supabase", fail)
    assert _run(monkeypatch, "--supabase") == 2
    assert "UNAVAILABLE: RetrievalError" in capsys.readouterr().out
