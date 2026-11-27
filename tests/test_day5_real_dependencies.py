"""Real lexical/Chroma and disposable CI pgvector; synthetic inputs, no API."""
import os
from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest

from src.common import supabase_db as db
from src.retrieval.bm25 import BM25Index
from src.retrieval.corpus import ChunkStore
from src.retrieval.remote_index import DIM, SupabaseVectorIndex, vector_literal
from src.retrieval.source_consumer import prepare_source_consumer_candidate
from src.retrieval.source_query import analyze_sources
from src.retrieval.source_search import search_requirement_with
from src.retrieval.tokenizer import tokenize
from src.retrieval.vector import VectorIndex
from test_day5_source_connection import prepared, two_sources, binding, synthetic_pin, chunk, DOCS, MAN, BRO, MODEL

OTHER = "MFC-L2885DW"


def forbid(*args, **kwargs):
    pytest.fail("external embedding is forbidden in this test")


def vector(score):
    v = np.zeros(DIM, dtype=np.float32)
    v[:2] = [score, np.sqrt(1 - score ** 2)]
    return v


@pytest.fixture
def actual_indexes(tmp_path):
    # Two closer vectors are outside the required document/model intersection.
    chunks = [chunk("wrong-doc", MAN, 1, text="인쇄 속도"),
              chunk("wrong-model", BRO, 1, models=(OTHER,), text="인쇄 속도"),
              chunk("valid", BRO, 2, text="인쇄 속도"),
              chunk("valid-lower", BRO, 3, text="용지 설정")]
    chunks += [chunk(f"filler-{i}", MAN, 2+i, text="네트워크 연결") for i in range(5)]
    vectors = np.stack([vector(s) for s in [.99, .98, .6, .4, *([-0.5] * 5)]])
    store = ChunkStore(chunks)
    bm25 = BM25Index.build(chunks)
    local, sent = VectorIndex.build(chunks, path=tmp_path / "chroma", vectors=vectors, embed_fn=forbid)
    assert sent == 0
    return store, bm25, local, vectors


def test_real_kiwi_bm25_chroma_scoped_top_k(actual_indexes):
    store, bm25, local, _ = actual_indexes
    assert "mfcl2805dw" in tokenize(f"{MODEL} 인쇄 속도")
    assert bm25.search("인쇄 속도", k=1, allowed=store.ids_for_scope(
        models=[MODEL], document_ids=[BRO]))[0][0] == "valid"
    q = vector(1.0)
    assert local.search_vector(q, k=1, models=[MODEL])[0][0] == "wrong-doc"
    assert local.search_vector(q, k=1, models=[MODEL], document_ids=[BRO])[0][0] == "valid"
    assert local.search_vector(q, k=1, models=[MODEL, OTHER], document_ids=[BRO])[0][0] == "wrong-model"
    assert local.search_vector(q, k=1, models=[MODEL], document_ids=[BRO, MAN])[0][0] == "wrong-doc"
    a = analyze_sources(f"{MODEL} 브로슈어 기준 인쇄 속도", documents=DOCS)
    assert not a.reasons and len(a.requirements) == 1
    result = search_requirement_with(a.requirements[0], ready_document_ids=[MAN, BRO],
             store=store, bm25=bm25, vector=local, embed=lambda _: q, k=1)
    assert result.state == "candidates" and result.hits[0][0] == "valid"


def test_real_chroma_consumer_handoff(prepared, tmp_path):
    store, bundle = prepared
    bm25 = BM25Index.build(store.all())
    vectors = np.stack([vector(s) for s in [.9, .8, .7, .6]])
    local, sent = VectorIndex.build(store.all(), path=tmp_path / "consumer-chroma",
                                    vectors=vectors, embed_fn=forbid)
    assert sent == 0
    a = two_sources()
    out = prepare_source_consumer_candidate(a,
          bindings={r.requirement.requirement_id: binding(r) for r in a.requirements},
          bundle=bundle, store=store, ready_document_ids=[MAN, BRO], bm25=bm25,
          vector=local, embed=lambda _: vector(1.), max_chunks=3, pin=synthetic_pin(store, bundle))
    assert [r.state for r in out.context] == ["complete", "complete"]
    assert [(c.document_id, c.pdf_page) for c in out.chunks] == [(MAN, 10), (BRO, 2), (BRO, 1)]
    assert not out.production_enabled
    # Exercise the actual existing generation context renderer without an API call.
    from src.generation.answer import _context, _prompt
    from src.retrieval.source_rendered import pack_rendered_source_candidate, verify_final_render
    packed = pack_rendered_source_candidate(out, render_context=_context,
              render_prompt=lambda context: _prompt('v2').format(models=MODEL,
                   question='Synthetic source comparison', context=context),
              estimate_tokens=lambda prompt: len(prompt.encode('utf-8')), max_prompt_tokens=100000)
    assert [e.state for e in packed.candidate.context] == ['complete', 'complete']
    assert packed.citation_keys == ((MAN, 10), (BRO, 2), (BRO, 1))
    verify_final_render(packed, chunks=packed.candidate.chunks,
                        rendered_context=packed.rendered_context, rendered_prompt=packed.rendered_prompt)


@pytest.mark.skipif(os.environ.get("DAY5_TEST_LOCAL_PG") != "1", reason="disposable CI pgvector only")
def test_real_pgvector_scoped_sql(actual_indexes, monkeypatch):
    # Explicit loopback-only service; never use a supplied team DSN or schema.
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    import psycopg
    from psycopg import sql
    from psycopg.types.json import Jsonb

    store, bm25, local, vectors = actual_indexes
    schema = "day5_ci_" + uuid4().hex[:12]
    dsn = "postgresql://day5_ci:day5_ci_local_only@127.0.0.1:5432/day5_ci"
    monkeypatch.setenv(db.SCHEMA_ENV, schema)
    monkeypatch.setenv(db.ENV, dsn)
    db.reset()
    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as conn:
        try:
            migration = (Path(__file__).resolve().parents[1] / "supabase/migrations/20261125090000_rag_index.sql")
            conn.execute(migration.read_text(encoding="utf-8").replace("__SCHEMA__", schema))
            for pos, (c, v) in enumerate(zip(store.all(), vectors, strict=True)):
                conn.execute(sql.SQL("insert into {}.chunks (pos,chunk_id,data,applicable_models,bm25_tokens,embedding) "
                    "values (%s,%s,%s,%s,%s,%s::extensions.vector)").format(sql.Identifier(schema)),
                    (pos, c.chunk_id, Jsonb(c.model_dump()), c.applicable_models,
                     tokenize(c.text), vector_literal(v)))
            remote = SupabaseVectorIndex({"chunks": len(store)}, embed_fn=forbid)
            q = vector(1.)
            for docs, models in [(None, [MODEL]), ([BRO], [MODEL]),
                                 ([BRO], [MODEL, OTHER]), ([BRO, MAN], [MODEL]), ([BRO], None)]:
                a = local.search_vector(q, k=1, models=models, document_ids=docs)
                b = remote.search_vector(q, k=1, models=models, document_ids=docs)
                assert a and b and a[0][0] == b[0][0]
                assert a[0][1] == pytest.approx(b[0][1], abs=1e-5)
            assert remote.search_vector(q, k=1, models=[MODEL], document_ids=[]) == []
            assert remote.search_vector(q, k=1, models=[MODEL], document_ids=[BRO])[0][0] == "valid"
        finally:
            db.reset()
            conn.execute(sql.SQL("drop schema if exists {} cascade").format(sql.Identifier(schema)))
