"""Supabase 색인 backend (Vercel 서버용) 테스트.

기본은 가짜 DB(파이썬 안에서 match_chunks를 흉내)로 돌려 Postgres 없이 실행된다.
RAG_TEST_PG_URL(빈 Postgres + pgvector 데이터베이스)을 주면 마이그레이션 → 업로드 → 대조까지 실제 DB로 확인한다.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pytest

from src.common import config
from src.common import supabase_db as db
from src.common.errors import RetrievalError
from src.retrieval import remote_index, runtime
from src.retrieval.bm25 import BM25Index
from src.retrieval.corpus import chunks_fingerprint, index_text, load_chunks
from src.retrieval.tokenizer import tokenize

FIXTURE = Path(__file__).parent / "fixtures" / "chunks_fixture.jsonl"


def fake_vec(text: str) -> np.ndarray:
    """토큰 해시 벡터 (1536차원). 단어가 겹치면 가까워진다."""
    v = np.zeros(remote_index.DIM, dtype=np.float32)
    for tok in tokenize(text) or ["_"]:
        v[int(hashlib.md5(tok.encode()).hexdigest(), 16) % remote_index.DIM] += 1
    return v / np.linalg.norm(v)


def fake_embed(texts: list[str]) -> list[list[float]]:
    return [fake_vec(t).tolist() for t in texts]


class FakeDB:
    """rag 스키마를 흉내 내는 가짜 DB. SQL 문장 앞부분으로 어떤 쿼리인지 구분한다."""

    def __init__(self, chunks, tokens, meta):
        self.chunks, self.tokens, self.meta = chunks, tokens, meta
        self.vecs = [fake_vec(index_text(c)) for c in chunks]
        self.executed: list[tuple[str, tuple]] = []
        self.match_calls: list[tuple] = []

    def fetch(self, sql, params=None):
        if "from rag.index_meta" in sql:
            m = self.meta
            return [(m["fingerprint"], m["chunks"], m["embedding_model"], m["dim"], m["bm25"], None, None, None)] \
                if m else []
        if sql.startswith("select chunk_id, data, bm25_tokens"):
            return [(c.chunk_id, c.model_dump(mode="json"), t) for c, t in zip(self.chunks, self.tokens, strict=True)]
        if sql.startswith("select chunk_id, embedding::text"):
            return [(self.chunks[0].chunk_id, remote_index.vector_literal(self.vecs[0]))]
        if "rag.match_chunks" in sql:
            q, k, models = params
            self.match_calls.append((k, models))
            qv = remote_index.parse_vector(q)
            rows = [(i, c.chunk_id, float(1 - (1 - v @ qv))) for i, (c, v) in enumerate(zip(self.chunks, self.vecs))
                    if not models or set(models) & set(c.applicable_models)]
            rows.sort(key=lambda r: (-r[2], r[0]))
            return [(cid, s) for _, cid, s in rows[:k]]
        raise AssertionError(f"예상하지 못한 SQL: {sql}")

    def execute(self, sql, params=None):
        self.executed.append((sql, params))


@pytest.fixture
def chunks():
    return load_chunks(FIXTURE)


@pytest.fixture
def fake_db(monkeypatch, chunks):
    tokens = [tokenize(index_text(c, config.BM25["use_section"])) for c in chunks]
    meta = {"fingerprint": chunks_fingerprint(chunks), "chunks": len(chunks), "embedding_model": "text-embedding-3-small",
            "dim": remote_index.DIM, "bm25": {k: config.BM25[k] for k in ("tokenizer", "k1", "b", "use_section")}}
    fake = FakeDB(chunks, tokens, meta)
    monkeypatch.setenv(db.SCHEMA_ENV, "rag")  # PC .env에 개인 스키마가 있어도 가짜 DB는 rag 기준
    monkeypatch.setattr(db, "fetch", fake.fetch)
    monkeypatch.setattr(db, "execute", fake.execute)
    monkeypatch.setitem(config.VECTOR_STORE, "backend", "supabase")
    monkeypatch.setattr(remote_index, "openai_embed_query", fake_embed)
    monkeypatch.setattr("src.retrieval.embedding._client", lambda purpose: object())
    runtime.reset()
    yield fake
    runtime.reset()


def _vector(fake):
    v = runtime.vector()
    v._embed_fn = fake_embed
    return v


# ------------------------------------------------------------------ 읽기·검증
def test_runtime_reads_store_bm25_from_db_in_file_order(fake_db, chunks):
    assert [c.chunk_id for c in runtime.store().all()] == [c.chunk_id for c in chunks]
    file_bm25 = BM25Index.build(chunks)
    db_bm25 = runtime.bm25()
    assert db_bm25.fingerprint == file_bm25.fingerprint
    for q in ("용지 걸림", "DCP-T830DW 잉크", "무선 LAN 설정"):
        assert db_bm25.search(q, k=10) == file_bm25.search(q, k=10)


def test_warmup_passes_and_vector_self_check(fake_db):
    runtime.warmup()
    assert runtime.vector().count() == len(fake_db.chunks)


@pytest.mark.parametrize("field,value,needle", [
    ("fingerprint", "0" * 64, "fingerprint"),
    ("chunks", 1, "청크 수"),
    ("embedding_model", "other-model", "임베딩 모델"),
    ("dim", 768, "차원"),
    ("bm25", {"tokenizer": "kiwi", "k1": 9.9, "b": 0.75, "use_section": True}, "k1"),
])
def test_warmup_fails_when_db_index_does_not_match(fake_db, field, value, needle):
    fake_db.meta[field] = value
    with pytest.raises(RetrievalError) as e:
        runtime.warmup()
    assert needle in str(e.value) and "upload_index" in str(e.value)


def test_missing_index_meta_points_to_upload(fake_db):
    fake_db.meta = None
    with pytest.raises(RetrievalError, match="upload_index"):
        runtime.store()


def test_row_id_must_match_chunk_data(fake_db, monkeypatch):
    real = fake_db.fetch

    def swapped(sql, params=None):
        rows = real(sql, params)
        if sql.startswith("select chunk_id, data"):
            rows[0] = ("WRONG#p1#01", *rows[0][1:])
        return rows

    monkeypatch.setattr(db, "fetch", swapped)
    with pytest.raises(RetrievalError, match="ID 불일치"):
        runtime.store()


# ------------------------------------------------------------------ 벡터 검색
def test_vector_search_filters_models_and_caps_k(fake_db, chunks):
    v = _vector(fake_db)
    models = [chunks[0].applicable_models[0]]
    hits = v.search("용지 걸림", k=999, models=models)
    assert fake_db.match_calls[-1] == (len(chunks), models)
    allowed = {c.chunk_id for c in chunks if set(models) & set(c.applicable_models)}
    assert hits and {cid for cid, _ in hits} <= allowed
    assert [s for _, s in hits] == sorted((s for _, s in hits), reverse=True)


def test_vector_search_empty_query_and_zero_k(fake_db):
    v = _vector(fake_db)
    assert v.search("   ") == [] and v.search_vector(np.ones(remote_index.DIM, np.float32), k=0) == []
    assert fake_db.match_calls == []


def test_vector_literal_round_trips_float32_exactly():
    v = np.random.default_rng(0).standard_normal(remote_index.DIM).astype(np.float32) / 30
    back = remote_index.parse_vector(remote_index.vector_literal(v))
    assert back.dtype == np.float32 and np.array_equal(back, v)


def test_hybrid_retrieval_same_as_file_backend(fake_db, chunks, monkeypatch):
    """같은 청크·같은 벡터면 B_hybrid 결과가 파일 backend(가짜 Chroma 대신 같은 정확 검색)와 같다."""
    from src.retrieval import base

    v = _vector(fake_db)
    file_bm25 = BM25Index.build(chunks)
    from src.retrieval.corpus import ChunkStore

    for q in ("DCP-T830DW 용지 걸림 해결", "MFC-T930DW 팩스", "무선 설정 방법"):
        a = base.search_with(q, method="B_hybrid", k=20, models=None, store=ChunkStore(chunks), bm25=file_bm25,
                             vector=v).result
        b = base.retrieve_detailed(q, method="B_hybrid").result
        assert [c.chunk_id for c in a.candidates] == [c.chunk_id for c in b.candidates]


# ------------------------------------------------------------------ 요청 기록 · /health
def test_request_log_goes_to_supabase_and_never_raises(fake_db, tmp_path, monkeypatch):
    from src.ops import request_log

    monkeypatch.setattr(request_log, "LOG_PATH", tmp_path / "agent.jsonl")
    assert request_log.sink() == "supabase"
    request_log.write_record({"request_id": "r-1", "commit": "abc1234", "question_sha": "x"})
    sql, params = fake_db.executed[-1]
    assert "rag.request_logs" in sql and params[0] == "r-1" and json.loads(params[2])["question_sha"] == "x"
    assert not (tmp_path / "agent.jsonl").exists()

    def boom(*a, **k):
        raise OSError("down")

    monkeypatch.setattr(db, "execute", boom)
    request_log.write_record({"request_id": "r-2"})  # 예외 없이 넘어간다


def test_request_log_sink_env_override(monkeypatch):
    from src.ops import request_log

    monkeypatch.setitem(config.VECTOR_STORE, "backend", "supabase")
    monkeypatch.setenv("AGENT_LOG_SINK", "file")
    assert request_log.sink() == "file"
    monkeypatch.setitem(config.VECTOR_STORE, "backend", "chroma")
    monkeypatch.delenv("AGENT_LOG_SINK")
    assert request_log.sink() == "file"


def test_health_commit_from_vercel_env(monkeypatch):
    from src import api

    api.git_short_sha.cache_clear()
    monkeypatch.delenv("GIT_COMMIT_SHA", raising=False)
    monkeypatch.setenv("VERCEL_GIT_COMMIT_SHA", "8a5fac6b849d027e0a89498287a5bb4e5de0b120")
    try:
        assert api.health() == {"status": "ok", "commit": "8a5fac6"}
    finally:
        api.git_short_sha.cache_clear()


def test_schema_name_from_env_and_validated(monkeypatch):
    monkeypatch.setenv(db.SCHEMA_ENV, "p3_yg920_rag")
    assert db.schema() == "p3_yg920_rag"
    sql = db.migration_sql()
    assert "__SCHEMA__" not in sql and "p3_yg920_rag.match_chunks" in sql
    monkeypatch.setenv(db.SCHEMA_ENV, "rag; drop table x")
    with pytest.raises(RetrievalError, match="형식"):
        db.schema()


def test_connect_error_shows_reason_without_password(monkeypatch):
    import psycopg

    password = "fake@password"
    encoded_password = "fake%40password"
    monkeypatch.setenv(db.ENV, f"postgresql://p3_user.ref:{encoded_password}@127.0.0.1:1/postgres")

    def fail_connect(*args, **kwargs):
        raise psycopg.OperationalError(
            f"connection to 127.0.0.1:1 failed: {password} ({encoded_password})"
        )

    monkeypatch.setattr(psycopg, "connect", fail_connect)
    db.reset()
    with pytest.raises(RetrievalError) as error:
        db.connection()

    assert str(error.value) == (
        "Supabase 접속 실패: OperationalError: connection to 127.0.0.1:1 failed: *** (***)"
    )


def test_unknown_backend_is_rejected(monkeypatch):
    monkeypatch.setitem(config.VECTOR_STORE, "backend", "pinecone")
    with pytest.raises(ValueError, match="backend"):
        runtime.backend()


# ------------------------------------------------------------------ 실제 Postgres (선택)
@pytest.mark.skipif(not os.environ.get("RAG_TEST_PG_URL"), reason="RAG_TEST_PG_URL 없음 (실제 Postgres 테스트 생략)")
def test_real_postgres_migration_upload_and_verify(monkeypatch, chunks):
    import psycopg

    from src.ops import upload_index

    url = os.environ["RAG_TEST_PG_URL"]  # 스키마 소유자 + extensions USAGE만 있는 계정이어도 된다 (공용 Supabase 개인 계정)
    schema = os.environ.get("RAG_TEST_PG_SCHEMA", "rag")
    monkeypatch.setenv(db.ENV, url)
    monkeypatch.setenv(db.SCHEMA_ENV, schema)
    db.reset()
    with psycopg.connect(url, autocommit=True) as c:
        c.execute(f"drop table if exists {schema}.chunks, {schema}.index_meta, {schema}.request_logs, "
                  f"{schema}.usage_audit cascade")
        c.execute(f"drop function if exists {schema}.match_chunks")
    upload_index.setup()
    upload_index.setup()  # 두 번 실행해도 된다
    db.reset()
    tokens = [tokenize(index_text(c, config.BM25["use_section"])) for c in chunks]
    rng = np.random.default_rng(0)  # 해시 벡터는 동점이 많아 순서 비교가 흔들리므로 작은 잡음을 더한다
    mat = np.stack([fake_vec(index_text(c)) + rng.normal(0, 0.01, remote_index.DIM).astype(np.float32)
                    for c in chunks])
    mat = (mat / np.linalg.norm(mat, axis=1, keepdims=True)).astype(np.float32)
    manifest = {"fingerprint": chunks_fingerprint(chunks), "embedding_model": "text-embedding-3-small",
                "by_document": {}, "built_at": "2026-11-25T00:00:00+00:00", "git_commit": None}
    upload_index.upload(manifest, chunks, tokens, mat)
    upload_index.upload(manifest, chunks, tokens, mat)  # 다시 올려도 교체 (중복 없음)

    class ExactChroma:  # 같은 벡터의 정확 검색 = Chroma 대역
        def search_vector(self, q, k=20, models=None):
            rows = [(i, c.chunk_id, float(mat[i] @ q / np.linalg.norm(q))) for i, c in enumerate(chunks)
                    if not models or set(models) & set(c.applicable_models)]
            rows.sort(key=lambda r: (-r[2], r[0]))
            return [(cid, s) for _, cid, s in rows[:k]]

    monkeypatch.setattr("src.retrieval.embedding._client", lambda purpose: object())
    assert upload_index.verify(chunks, tokens, mat, ExactChroma()) == []
    monkeypatch.setitem(config.VECTOR_STORE, "backend", "supabase")
    runtime.reset()
    try:
        runtime.warmup()
        from src.ops import request_log

        request_log.write_record({"request_id": "pg-1", "commit": "abc1234"})
        assert db.fetch(f"select record->>'commit' from {schema}.request_logs where request_id = 'pg-1'") == [("abc1234",)]
        request_log.write_usage_audit([{"version": 1, "event": "request_started", "invocation_id": "i-pg",
                                        "request_id": "pg-1"},
                                       {"version": 1, "event": "request_finished", "invocation_id": "i-pg",
                                        "request_id": "pg-1"}])
        assert db.fetch(f"select event from {schema}.usage_audit where invocation_id = 'i-pg' order by id") == [
            ("request_started",), ("request_finished",)]
        assert [r["event"] for r in request_log.load_usage_audit_supabase()][-2:] == [
            "request_started", "request_finished"]
        anon = os.environ.get("RAG_TEST_PG_ANON_URL")  # anon 역할로 접속 (없으면 생략)
        if anon:
            with psycopg.connect(anon, autocommit=True) as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(f"select count(*) from {schema}.chunks")
            with psycopg.connect(anon, autocommit=True) as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(f"select count(*) from {schema}.usage_audit")
    finally:
        runtime.reset()
        db.reset()


# ------------------------------------------------------------------ CORS (외부 검증 페이지)
def _app_with_env(monkeypatch, value):
    import importlib

    import src.api as api_module

    if value is None:
        monkeypatch.delenv("CORS_ALLOW_ORIGINS", raising=False)
    else:
        monkeypatch.setenv("CORS_ALLOW_ORIGINS", value)
    return importlib.reload(api_module).app


def test_cors_off_by_default(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("GIT_COMMIT_SHA", "abc1234")
    app = _app_with_env(monkeypatch, None)
    r = TestClient(app).get("/health", headers={"Origin": "https://checker.example.com"})
    assert r.status_code == 200 and "access-control-allow-origin" not in r.headers


def test_cors_allows_only_listed_origin(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("GIT_COMMIT_SHA", "abc1234")
    app = _app_with_env(monkeypatch, "https://checker.example.com/, https://other.example.com")
    c = TestClient(app)
    ok = c.options("/agent/invoke", headers={"Origin": "https://checker.example.com",
                                             "Access-Control-Request-Method": "POST",
                                             "Access-Control-Request-Headers": "content-type"})
    assert ok.status_code == 200 and ok.headers["access-control-allow-origin"] == "https://checker.example.com"
    bad = c.get("/health", headers={"Origin": "https://evil.example.com"})
    assert "access-control-allow-origin" not in bad.headers
    _app_with_env(monkeypatch, None)  # 다른 테스트가 쓰는 모듈 상태 복구
