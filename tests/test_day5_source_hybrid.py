"""Day 5 scope filtering: synthetic chunks, deterministic backend doubles; no API."""
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from src.common import config, supabase_db as db
from src.common.errors import RetrievalError
from src.common.schemas import RequirementSource
from src.retrieval.base import _search_one
from src.retrieval.corpus import ChunkStore
from src.retrieval.remote_index import SupabaseVectorIndex
from src.retrieval.source_query import ScopedRequirement, analyze_sources
from src.retrieval.source_search import search_requirement_with
from src.retrieval.vector import VectorIndex, where_for_scope

BRO = "BRO-INKJET-T830"
MAN = "MAN-INKJET-CVT830"
OTHER = "DCP-T730DW"
MODEL = "DCP-T830DW"
# Wrong document and wrong model deliberately outrank all valid evidence.
ROWS = [("wrong-doc", MAN, [MODEL], .99),
        ("wrong-model", BRO, [OTHER], .98),
        ("valid-a", BRO, [MODEL], .6),
        ("valid-b", BRO, [MODEL, OTHER], .4)]
READY = [BRO, MAN]


def store():
    return ChunkStore(SimpleNamespace(chunk_id=cid, document_id=doc,
                      applicable_models=models, section="부록 > 사양",
                      chunk_type="table_row") for cid, doc, models, _ in ROWS)


def scoped(docs, *, policy="explicit", kind="brochure", model=MODEL, rid="R1"):
    return ScopedRequirement(SimpleNamespace(requirement_id="R1", model=model,
                             clause="인쇄 속도"), RequirementSource(
        requirement_id=rid, source_kind=kind, source_policy=policy,
        allowed_document_ids=docs))


def eligible(doc, models, docs, wanted):
    return (docs is None or doc in docs) and (not wanted or bool(set(wanted) & set(models)))


def matches(meta, where):
    if not where:
        return True
    if "$and" in where:
        return all(matches(meta, x) for x in where["$and"])
    if "$or" in where:
        return any(matches(meta, x) for x in where["$or"])
    return all(meta.get(key) in val["$in"] if isinstance(val, dict)
               else meta.get(key) == val for key, val in where.items())


class Collection:
    def __init__(self):
        self.calls = []

    def count(self):
        return len(ROWS)

    def query(self, *, query_embeddings, n_results, where, include):
        self.calls.append(where)
        rows = [(cid, score) for cid, doc, models, score in ROWS
                if matches({"document_id": doc, **{f"m_{m}": True for m in models}}, where)]
        rows = rows[:n_results]
        return {"ids": [[cid for cid, _ in rows]],
                "distances": [[1 - score for _, score in rows]]}


class Lexical:
    def __init__(self):
        self.calls = []

    def search(self, query, k=20, allowed=None, extra_tokens=()):
        self.calls.append(allowed)
        return [(cid, score) for cid, _, _, score in ROWS
                if allowed is None or cid in allowed][:k]


def fake_remote(monkeypatch):
    calls = []

    def fetch(sql, params):
        calls.append((sql, params))
        if "match_chunks(" in sql:
            _, k, models = params
            docs = None
        else:
            assert "where c.data->>'document_id' = any(%s::text[])" in sql
            assert sql.index("where ") < sql.index(" order by ") < sql.index(" limit ")
            _, docs, *rest = params
            if "c.applicable_models && %s::text[]" in sql:
                models, k = rest
            else:
                models, k = None, rest[0]
        return [(cid, score) for cid, doc, ms, score in ROWS
                if eligible(doc, ms, docs, models)][:k]

    monkeypatch.setattr(db, "schema", lambda: "rag")
    monkeypatch.setattr(db, "fetch", fetch)
    return SupabaseVectorIndex({"chunks": len(ROWS)}), calls


@pytest.fixture
def mock_config(monkeypatch):
    # Match a small top-k to expose filtering-after-ranking mistakes.
    for key, val in {"bm25_k": 1, "vector_k": 1, "query_synonyms": False,
                     "bm25_family_token": False, "vector_strip_model_codes": False,
                     "spec_section": {"prefix": "부록 > 사양", "k": 1},
                     "procedure_first_step": {"window": 0}}.items():
        monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], key, val)


def embed(_):
    return np.array([1., 0.])


def test_store_intersection():
    s = store()
    assert s.ids_for_scope(models=[MODEL], document_ids=[BRO]) == {"valid-a", "valid-b"}
    assert s.ids_for_scope(models=[MODEL, OTHER], document_ids=[BRO]) == {
        "wrong-model", "valid-a", "valid-b"}
    assert s.ids_for_scope(document_ids=[]) == set()
    assert s.ids_for_scope(document_ids=[MAN]) == {"wrong-doc"}


@pytest.mark.parametrize("docs,models", [([BRO], [MODEL]), ([BRO, MAN], [MODEL]),
                                        ([BRO], [OTHER]), ([BRO], None)])
def test_vector_backend_parity(monkeypatch, docs, models):
    local = VectorIndex(Collection())
    remote, calls = fake_remote(monkeypatch)
    a = local.search_vector(embed(""), 1, models, document_ids=docs)
    b = remote.search_vector(embed(""), 1, models, document_ids=docs)
    expected = [cid for cid, doc, ms, _ in ROWS if eligible(doc, ms, docs, models)][:1]
    assert [x[0] for x in a] == [x[0] for x in b] == expected
    assert a[0][1] == pytest.approx(b[0][1])
    assert calls[0][1][1] == docs


def test_where_combines_model_or_and_document():
    assert where_for_scope([MODEL, OTHER], [BRO, MAN]) == {
        "$and": [{"$or": [{f"m_{MODEL}": True}, {f"m_{OTHER}": True}]},
                 {"document_id": {"$in": [BRO, MAN]}}]}


def test_empty_scope_does_not_call_backend(monkeypatch):
    col = Collection()
    local = VectorIndex(col)
    remote, calls = fake_remote(monkeypatch)
    for v in (local, remote):
        assert v.search_vector(embed(""), document_ids=[]) == []
        assert v.search("never embed", document_ids=[]) == []
    assert not col.calls and not calls


def test_legacy_vector_unchanged(monkeypatch):
    col = Collection()
    local = VectorIndex(col)
    remote, calls = fake_remote(monkeypatch)
    assert local.search_vector(embed(""), 1, [MODEL])[0][0] == "wrong-doc"
    assert remote.search_vector(embed(""), 1, [MODEL])[0][0] == "wrong-doc"
    assert col.calls == [{f"m_{MODEL}": True}]
    assert "match_chunks(" in calls[0][0]


@pytest.mark.parametrize("backend", ["chroma", "supabase"])
def test_hybrid_top_k_before_ranking(monkeypatch, mock_config, backend):
    v = VectorIndex(Collection()) if backend == "chroma" else fake_remote(monkeypatch)[0]
    bm = Lexical()
    r = search_requirement_with(scoped([BRO]), ready_document_ids=READY,
                                store=store(), bm25=bm, vector=v, embed=embed, k=1)
    assert r.state == "candidates" and r.reason == "ranked_not_verified"
    assert [x[0] for x in r.hits] == ["valid-a"]
    assert bm.calls == [{"valid-a", "valid-b"}, {"valid-a", "valid-b"}]


@pytest.mark.parametrize("docs,ready,policy,kind,model,state", [
    ([], READY, "explicit", "brochure", MODEL, "not_applicable"),
    ([BRO], [MAN], "explicit", "brochure", MODEL, "not_ready"),
    (None, READY, "unresolved", None, MODEL, "unresolved"),
    (None, READY, "any", None, MODEL, "unresolved"),
    ([BRO], READY, "explicit", "brochure", "DCP-T835DW", "missing"),
])
def test_no_unrestricted_fallback(docs, ready, policy, kind, model, state):
    def forbidden(_):
        pytest.fail("unexpected embedding")
    bm, col = Lexical(), Collection()
    r = search_requirement_with(scoped(docs, policy=policy, kind=kind, model=model),
                                ready_document_ids=ready, store=store(), bm25=bm,
                                vector=VectorIndex(col), embed=forbidden)
    assert r.state == state and not r.hits and not bm.calls and not col.calls


def test_mismatched_source_rejected_even_if_validation_bypassed():
    # Normal construction rejects this mismatch in #106. Exercise the
    # search guard separately with a deliberately unvalidated object.
    bad = RequirementSource.model_construct(
        requirement_id="R1", source_kind="brochure", source_policy="explicit",
        allowed_document_ids=[MAN])
    req = SimpleNamespace(requirement_id="R1", model=MODEL, clause="인쇄 속도")
    bm, col = Lexical(), Collection()
    result = search_requirement_with(
        ScopedRequirement(req, bad), ready_document_ids=READY,
        store=store(), bm25=bm, vector=VectorIndex(col),
        embed=lambda _: pytest.fail("unexpected embedding"))
    assert result.state == "unresolved"
    assert result.reason == "source_kind_document_mismatch"
    assert not result.hits and not bm.calls and not col.calls


def test_readiness_conflict_is_error():
    with pytest.raises(RetrievalError, match="verified document missing"):
        search_requirement_with(scoped(["BRO-LASER-L2805"]),
                                ready_document_ids=["BRO-LASER-L2805"], store=store(),
                                bm25=Lexical(), vector=VectorIndex(Collection()), embed=embed)


def test_vector_leak_is_error(mock_config):
    class Leaky:
        def search_vector(self, *args, **kwargs):
            return [("wrong-doc", 1.)]
    with pytest.raises(RetrievalError, match="filter mismatch"):
        search_requirement_with(scoped([BRO]), ready_document_ids=READY,
                                store=store(), bm25=Lexical(), vector=Leaky(), embed=embed)


def test_bm25_leak_is_error(mock_config):
    class Leaky:
        def search(self, *args, **kwargs):
            return [("wrong-model", 1.)]
    with pytest.raises(RetrievalError, match="filter mismatch"):
        search_requirement_with(scoped([BRO]), ready_document_ids=READY,
                                store=store(), bm25=Leaky(), vector=VectorIndex(Collection()), embed=embed)


def test_empty_scope_low_level_never_embeds(mock_config):
    assert _search_one("인쇄 속도", "B_hybrid", [MODEL], store(), Lexical(),
                       VectorIndex(Collection()), lambda _: pytest.fail("embedding"),
                       document_ids=[]) == []


@pytest.mark.parametrize("backend", ["chroma", "supabase"])
@pytest.mark.parametrize("ready,expected,unready", [
    ([MAN], "wrong-doc", BRO), ([BRO], "valid-a", MAN),
])
def test_any_searches_only_ready_authorized_documents(monkeypatch, mock_config, backend, ready, expected, unready):
    bm = Lexical()
    vector = VectorIndex(Collection()) if backend == "chroma" else fake_remote(monkeypatch)[0]
    r = search_requirement_with(scoped([MAN, BRO], policy="any", kind=None),
                                ready_document_ids=ready, store=store(), bm25=bm,
                                vector=vector, embed=embed, k=1)
    assert r.state == "candidates"
    assert r.reason == "ranked_not_verified_partial_source_availability"
    assert [cid for cid, _ in r.hits] == [expected]
    assert r.searched_document_ids == tuple(ready)
    assert r.unready_document_ids == (unready,)
    assert all(ids <= store().ids_for_scope(models=[MODEL], document_ids=ready) for ids in bm.calls)


def test_any_all_unready_never_searches():
    bm, col = Lexical(), Collection()
    r = search_requirement_with(scoped([MAN, BRO], policy="any", kind=None),
                                ready_document_ids=[], store=store(), bm25=bm,
                                vector=VectorIndex(col), embed=lambda _: pytest.fail("unexpected embedding"))
    assert r.state == "not_ready" and r.unready_document_ids == (MAN, BRO)
    assert not r.searched_document_ids and not bm.calls and not col.calls


def test_explicit_scope_requires_all_authorized_documents_ready():
    bm, col = Lexical(), Collection()
    r = search_requirement_with(scoped([BRO, "BRO-LASER-L2805"]),
                                ready_document_ids=[BRO], store=store(), bm25=bm,
                                vector=VectorIndex(col), embed=lambda _: pytest.fail("unexpected embedding"))
    assert r.state == "not_ready" and r.unready_document_ids == ("BRO-LASER-L2805",)
    assert not r.searched_document_ids and not bm.calls and not col.calls


def test_partial_ready_search_no_hits_is_not_ready(mock_config):
    bm = SimpleNamespace(search=lambda *a, **kw: [])
    vector = SimpleNamespace(search_vector=lambda *a, **kw: [])
    r = search_requirement_with(scoped([MAN, BRO], policy="any", kind=None),
                                ready_document_ids=[MAN], store=store(), bm25=bm,
                                vector=vector, embed=embed)
    assert r.state == "not_ready" and r.reason == "no_hits_in_ready_scope"
    assert r.searched_document_ids == (MAN,) and r.unready_document_ids == (BRO,)


def test_partial_ready_scope_has_no_model_chunks():
    r = search_requirement_with(scoped([MAN, BRO], policy="any", kind=None, model=OTHER),
                                ready_document_ids=[MAN], store=store(), bm25=Lexical(),
                                vector=VectorIndex(Collection()), embed=lambda _: pytest.fail("unexpected embedding"))
    assert r.state == "not_ready" and r.reason == "no_chunks_in_ready_scope"
    assert not r.searched_document_ids and r.unready_document_ids == (BRO,)


@pytest.mark.parametrize("docs", [None, [BRO]])
@pytest.mark.parametrize("failure", ["count", "empty", "query", "response"])
def test_chroma_search_failure_is_retrieval_error(docs, failure):
    class Broken(Collection):
        def count(self):
            if failure == "count":
                raise OSError("count failed")
            if failure == "empty":
                return 0
            return super().count()

        def query(self, **kwargs):
            if failure == "query":
                raise OSError("query failed")
            return {"ids": [["x"]], "distances": [[]]}

    with pytest.raises(RetrievalError):
        VectorIndex(Broken()).search_vector(embed(""), document_ids=docs)


def test_empty_explicit_document_scope_does_not_count():
    class Broken(Collection):
        def count(self):
            pytest.fail("count must not be called")

    assert VectorIndex(Broken()).search_vector(embed(""), document_ids=[]) == []


@pytest.fixture
def execute_source_query(monkeypatch, mock_config):
    # A high-scoring QSG candidate must never widen the explicit OR group.
    qsg = "QSG-INKJET-CVT830"
    monkeypatch.setattr(__import__(__name__, fromlist=["ROWS"]), "ROWS",
                        [("qsg-temptation", qsg, [MODEL], 1.0), *ROWS])
    docs = json.loads((Path(__file__).parent / "fixtures/day5_source_catalog.json").read_text(
        encoding="utf-8"))["documents"]

    def run(question, ready, *, no_embed=False):
        analysis = analyze_sources(question, documents=docs)
        bm, col = Lexical(), Collection()
        fn = (lambda _: pytest.fail("unexpected embedding")) if no_embed else embed
        results = [search_requirement_with(r, ready_document_ids=ready, store=store(),
                    bm25=bm, vector=VectorIndex(col), embed=fn, k=1)
                   for r in analysis.requirements]
        return analysis, results, bm, col
    return run


@pytest.mark.parametrize("ready,hit,unready", [
    ([MAN, "QSG-INKJET-CVT830"], "wrong-doc", (BRO,)),
    ([BRO, "QSG-INKJET-CVT830"], "valid-a", (MAN,)),
    ([MAN, BRO, "QSG-INKJET-CVT830"], "wrong-doc", ()),
])
def test_or_source_query_to_search(execute_source_query, ready, hit, unready):
    a, r, bm, _ = execute_source_query(f"{MODEL} 설명서 또는 브로슈어 기준 무게", ready)
    assert not a.reasons and len(r) == 1 and r[0].state == "candidates"
    assert a.requirements[0].source.allowed_document_ids == [MAN, BRO]
    assert [cid for cid, _ in r[0].hits] == [hit]
    assert r[0].unready_document_ids == unready
    assert "QSG-INKJET-CVT830" not in r[0].searched_document_ids
    assert all("qsg-temptation" not in ids for ids in bm.calls)


def test_and_source_query_to_search_independent_readiness(execute_source_query):
    a, r, _, _ = execute_source_query(f"{MODEL} 설명서와 브로슈어 기준 무게 비교", [MAN])
    assert not a.reasons and len(r) == 2
    assert [x.state for x in r] == ["candidates", "not_ready"]
    assert r[1].unready_document_ids == (BRO,) and not r[1].searched_document_ids


def test_inherited_source_query_to_search(execute_source_query):
    a, r, bm, _ = execute_source_query(
        f"{MODEL} 브로슈어 기준 무게 그리고 인쇄 속도", [MAN, BRO, "QSG-INKJET-CVT830"])
    assert not a.reasons and len(r) == 2
    assert all(x.state == "candidates" and x.searched_document_ids == (BRO,)
               and x.hits[0][0] == "valid-a" for x in r)
    assert all("wrong-doc" not in ids and "qsg-temptation" not in ids for ids in bm.calls)


@pytest.mark.parametrize("question", [
    f"{MODEL} 브로슈어 말고 무게",
    f"{MODEL} 설명서 또는 브로슈어 기준 무게 비교",
    f"{MODEL} 무게 그리고 브로슈어 기준 인쇄 속도",
])
def test_unresolved_source_query_never_searches(execute_source_query, question):
    a, r, bm, col = execute_source_query(question, [MAN, BRO, "QSG-INKJET-CVT830"], no_embed=True)
    assert a.reasons and r and all(x.state == "unresolved" and not x.hits for x in r)
    assert not bm.calls and not col.calls


@pytest.mark.parametrize("docs", [None, [BRO]])
@pytest.mark.parametrize("meta", [{}, {"chunks": 0}, {"chunks": -1}, {"chunks": "invalid"}])
def test_invalid_remote_count_is_retrieval_error_before_sql(monkeypatch, docs, meta):
    def forbidden(*a, **kw):
        pytest.fail("unexpected database call")
    monkeypatch.setattr(db, "schema", forbidden)
    monkeypatch.setattr(db, "fetch", forbidden)
    with pytest.raises(RetrievalError, match="Supabase"):
        SupabaseVectorIndex(meta).search_vector(embed(""), document_ids=docs)


def test_empty_remote_scope_short_circuits_before_count(monkeypatch):
    def forbidden(*a, **kw):
        pytest.fail("unexpected count, database or embedding call")
    remote = SupabaseVectorIndex({}, embed_fn=forbidden)
    monkeypatch.setattr(remote, "count", forbidden)
    monkeypatch.setattr(db, "schema", forbidden)
    monkeypatch.setattr(db, "fetch", forbidden)
    assert remote.search_vector(embed(""), document_ids=[]) == []
    assert remote.search("never embed", document_ids=[]) == []
    assert remote.search_vector(embed(""), k=0) == []


def test_empty_remote_index_cannot_return_lexical_candidates(monkeypatch, mock_config):
    def forbidden(*a, **kw):
        pytest.fail("unexpected database call")
    monkeypatch.setattr(db, "fetch", forbidden)
    monkeypatch.setattr(db, "schema", forbidden)
    bm = Lexical()
    with pytest.raises(RetrievalError, match="Supabase 벡터 색인이 비어 있음"):
        search_requirement_with(scoped([BRO]), ready_document_ids=READY,
                                store=store(), bm25=bm, vector=SupabaseVectorIndex({"chunks": 0}),
                                embed=embed, k=1)
    assert bm.calls == [{"valid-a", "valid-b"}]


def test_bound_model_items_reach_only_their_documents(execute_source_query, monkeypatch):
    laser = "BRO-LASER-L2805"
    monkeypatch.setattr(__import__(__name__, fromlist=["ROWS"]), "ROWS",
                        [*ROWS, ("laser-value", laser, ["MFC-L2805DW"], .5)])
    a, results, _, _ = execute_source_query(
        f"{MODEL} 브로슈어 기준 무게와 MFC-L2805DW 인쇄 속도", [BRO, laser, MAN])
    assert not a.reasons
    assert [(r.requirement.model, r.requirement.item) for r in a.requirements] == [
        (MODEL, "무게"), ("MFC-L2805DW", "인쇄 속도")]
    assert [r.searched_document_ids for r in results] == [(BRO,), (laser,)]
    assert [r.hits[0][0] for r in results] == ["valid-a", "laser-value"]
    assert all(r.state == "candidates" for r in results)


@pytest.mark.parametrize("question", [
    f"{MODEL} 브로슈어에서 찾지 말고 무게",
    f"{MODEL} 브로슈어 기준으로는 답하지 말고 무게",
    f"{MODEL} 브로슈어 기준 무게 MFC-L2805DW 인쇄 속도",
])
def test_new_unresolved_cases_never_search(execute_source_query, question):
    a, results, bm, col = execute_source_query(question, [BRO, MAN], no_embed=True)
    assert a.reasons and results and all(r.state == "unresolved" and not r.hits for r in results)
    assert not bm.calls and not col.calls


def test_raw_observation_excluded_before_fusion_with_vector_backfill(monkeypatch,mock_config):
    # synthetic section marker from the data generator; no private text or IDs.
    s=store()
    s.get("valid-a").section="제품 브로슈어 사양표 > '-' 표시 항목"
    bm=Lexical()
    v=VectorIndex(Collection())
    out=search_requirement_with(scoped([BRO]),ready_document_ids=READY,
        store=s,bm25=bm,vector=v,embed=embed,k=1)
    assert [cid for cid,_ in out.hits]==["valid-b"]
    assert bm.calls[0]=={"valid-b"}


def test_quarantine_only_does_not_embed(mock_config):
    s=store()
    for cid in ("valid-a","valid-b"):
        s.get(cid).section="제품 브로슈어 사양표 > '-' 표시 항목"
    out=search_requirement_with(scoped([BRO]),ready_document_ids=READY,
        store=s,bm25=Lexical(),vector=VectorIndex(Collection()),
        embed=lambda _:pytest.fail("no eligible candidates"),k=1)
    assert out.reason=="only_quarantined_observations" and not out.hits


def test_quarantine_backfill_remote(monkeypatch,mock_config):
    s=store()
    s.get("valid-a").section="제품 브로슈어 사양표 > '-' 표시 항목"
    v,calls=fake_remote(monkeypatch)
    out=search_requirement_with(scoped([BRO]),ready_document_ids=READY,
        store=s,bm25=Lexical(),vector=v,embed=embed,k=1)
    assert [cid for cid,_ in out.hits]==["valid-b"]
    assert calls[0][1][-1]==2
