"""Synthetic scoped route tests, no provider calls."""
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from src.common import config
from src.common.errors import RetrievalError
from src.retrieval import day5_live_scoped as route
from src.retrieval.corpus import ChunkStore, chunks_fingerprint, evidence_fingerprint
from src.retrieval.source_search import ScopedSearch
from test_day5_source_connection import chunk, MAN, BRO, MODEL

DOCS = json.loads((Path(__file__).parent/"fixtures/day5_source_catalog.json").read_text(encoding="utf-8"))["documents"]
Q = f"{MODEL} 설명서와 브로슈어 기준 A4 양면 인쇄 속도 비교 ipm"


def test_default_route_does_not_load_runtime(monkeypatch):
    monkeypatch.setitem(config.GENERATION, "day5_scoped_candidate", False)
    monkeypatch.setattr(config, "metadata", lambda: pytest.fail("default must not load metadata"))
    assert route.maybe_route(Q, [MODEL], "B_hybrid", 5) is None


def test_explicit_compound_reserves_both_sources(monkeypatch):
    analysis = route.plan(Q, [MODEL], documents=DOCS)
    assert analysis is not None and len(analysis.requirements) == 2
    rows = [chunk("m1", MAN, 10), chunk("m2", MAN, 11), chunk("b1", BRO, 2), chunk("b2", BRO, 3)]
    store = ChunkStore(rows)
    calls, embeds = [], []

    def search(scoped, **kw):
        doc = scoped.source.allowed_document_ids[0]
        calls.append(doc)
        kw["embed"]("shared")
        ids = ["m1", "m2"] if doc == MAN else ["b1", "b2"]
        return ScopedSearch(scoped.requirement.requirement_id, "candidates", "ranked_not_verified",
                            tuple((cid, 1.0-i/10) for i, cid in enumerate(ids)))

    monkeypatch.setattr(route, "search_requirement_with", search)
    result = route.build_route(Q, [MODEL], analysis, store=store, bm25=None, vector=None,
        ready=[MAN, BRO], embed=lambda q: embeds.append(q) or np.array([1.]), context_limit=2)
    assert calls == [MAN, BRO]
    assert embeds == ["shared"]
    assert [c.chunk_id for c in result.retrieval.candidates] == ["m1", "b1", "m2", "b2"]
    assert result.protected_ids == ("m1", "b1")
    assert "검증된 사실이 아닙니다" in result.guidance
    assert route.plan(f"{MODEL} 인쇄 속도", [MODEL], documents=DOCS) is None
    with pytest.raises(RetrievalError, match="budget"):
        route.build_route(Q, [MODEL], analysis, store=store, bm25=None, vector=None,
            ready=[MAN, BRO], embed=lambda _: pytest.fail("budget first"), context_limit=1)


def test_pins_and_index_order_are_required():
    # Scope-only fixture deliberately has no source hash. Supply synthetic pins.
    docs = [{"document_id": MAN, "sha256": "a"*64},
            {"document_id": BRO, "sha256": "b"*64}]
    rows = [chunk("m1", MAN, 10), chunk("b1", BRO, 2)]
    store = ChunkStore(rows)
    fp = chunks_fingerprint(rows)
    ep = evidence_fingerprint(rows, {d["document_id"]: d["sha256"] for d in docs})
    bm = SimpleNamespace(fingerprint=fp, chunk_ids=["m1", "b1"])
    vec = SimpleNamespace(fingerprint=fp, count=lambda: 2)
    assert set(route.verify_runtime(store, bm, vec, docs, expected_corpus=fp, expected_evidence=ep)) == {MAN, BRO}
    with pytest.raises(RetrievalError, match="pin mismatch"):
        route.verify_runtime(store, bm, vec, docs, expected_corpus=fp, expected_evidence="0"*64)
    bm.chunk_ids.reverse()
    with pytest.raises(RetrievalError, match="pin mismatch"):
        route.verify_runtime(store, bm, vec, docs, expected_corpus=fp, expected_evidence=ep)


def test_missing_source_hash_fails_closed():
    with pytest.raises(RetrievalError, match="pin mismatch"):
        route.verify_runtime(ChunkStore([]), None, None, [{"document_id": MAN}],
            expected_corpus="a"*64, expected_evidence="b"*64)


def test_single_brochure_spec_is_separately_opt_in(monkeypatch):
    question = f"{MODEL} 브로슈어 기준 인쇄 속도"
    assert route.plan(question, [MODEL], documents=DOCS) is None
    analysis = route.plan(question, [MODEL], documents=DOCS, allow_single_brochure_spec=True)
    assert analysis is not None and len(analysis.requirements) == 1
    assert analysis.requirements[0].source.allowed_document_ids == [BRO]
    store = ChunkStore([chunk("b1", BRO, 2), chunk("m1", MAN, 10)])
    def search(scoped, **kw):
        assert scoped.source.allowed_document_ids == [BRO]
        return ScopedSearch(scoped.requirement.requirement_id, "candidates", "ranked_not_verified",
                            (("b1", 1.0),))
    monkeypatch.setattr(route, "search_requirement_with", search)
    result = route.build_route(question, [MODEL], analysis, store=store, bm25=None, vector=None,
        ready=[MAN, BRO], embed=lambda _: pytest.fail("unexpected embedding"), context_limit=1)
    assert [x.chunk_id for x in result.retrieval.candidates] == ["b1"]
    assert result.protected_ids == ("b1",)


@pytest.mark.parametrize("question", [
    f"{MODEL} 인쇄 속도",
    f"{MODEL} 설명서 기준 인쇄 속도",
    f"{MODEL} 브로슈어 말고 인쇄 속도",
])
def test_single_brochure_opt_in_does_not_expand_other_queries(question):
    assert route.plan(question, [MODEL], documents=DOCS, allow_single_brochure_spec=True) is None


def test_single_brochure_switch_alone_never_loads_runtime(monkeypatch):
    monkeypatch.setitem(config.GENERATION, "day5_scoped_candidate", False)
    monkeypatch.setitem(config.GENERATION, "day5_single_brochure_candidate", True)
    monkeypatch.setattr(config, "metadata", lambda: pytest.fail("default must not load metadata"))
    assert route.maybe_route(f"{MODEL} 브로슈어 기준 인쇄 속도", [MODEL], "B_hybrid", 5) is None
