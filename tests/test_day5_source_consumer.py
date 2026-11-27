"""Synthetic end-to-end consumer candidate; no production data or API."""
from dataclasses import replace

import pytest

from src.common.errors import RetrievalError
from src.retrieval import source_consumer
from src.retrieval.source_search import ScopedSearch
from test_day5_source_connection import prepared, two_sources, a4_letter, binding, MAN, BRO


def run(prepared, monkeypatch, *, analysis=None, max_chunks=3, ready=(MAN, BRO), miss=(), fail=False):
    store, bundle = prepared
    a = analysis or two_sources()
    calls = []
    def rank(scoped, **kw):
        rid = scoped.requirement.requirement_id
        calls.append(rid)
        if fail:
            raise RetrievalError("synthetic backend error")
        doc = scoped.source.allowed_document_ids[0]
        cid = "bro" if doc == BRO else "letter" if "Letter" in scoped.requirement.conditions else "a4"
        if rid in miss:
            return ScopedSearch(rid, "missing", "no_hits")
        return ScopedSearch(rid, "candidates", "ranked_not_verified", ((cid, 1.0),), (doc,))
    monkeypatch.setattr(source_consumer, "search_requirement_with", rank)
    out = source_consumer.prepare_source_consumer_candidate(a,
          bindings={r.requirement.requirement_id: binding(r) for r in a.requirements},
          bundle=bundle, store=store, ready_document_ids=ready, bm25=None, vector=None,
          embed=lambda _: pytest.fail("unexpected embedding"), max_chunks=max_chunks)
    return out, calls


def test_complete_independent_groups_and_original_citations(prepared, monkeypatch):
    out, calls = run(prepared, monkeypatch)
    assert calls == ["R1", "R2"] and not out.production_enabled
    assert [e.state for e in out.search] == ["complete", "complete"]
    assert [e.state for e in out.context] == ["complete", "complete"]
    assert [c.chunk_id for c in out.chunks] == ["a4", "bro", "note"]
    assert [(c.document_id, c.pdf_page) for c in out.chunks] == [(MAN, 10), (BRO, 2), (BRO, 1)]


def test_missing_root_retains_other_source(prepared, monkeypatch):
    out, _ = run(prepared, monkeypatch, miss=("R1",))
    assert [e.state for e in out.context] == ["missing", "complete"]
    assert [c.chunk_id for c in out.chunks] == ["bro", "note"]


def test_verified_root_must_be_ranked(prepared, monkeypatch):
    store, bundle = prepared
    a = a4_letter()
    monkeypatch.setattr(source_consumer, "search_requirement_with", lambda r, **kw:
                        ScopedSearch(r.requirement.requirement_id, "candidates", "ranked", (("letter", 1.),)))
    out = source_consumer.prepare_source_consumer_candidate(a,
          bindings={r.requirement.requirement_id: binding(r) for r in a.requirements},
          bundle=bundle, store=store, ready_document_ids=[MAN], bm25=None, vector=None,
          embed=lambda _: pytest.fail("unexpected embedding"), max_chunks=3)
    assert [e.state for e in out.context] == ["missing", "complete"]
    assert out.search[0].reason == "verified_root_not_ranked"
    assert [c.chunk_id for c in out.chunks] == ["letter"]


def test_budget_never_splits_group(prepared, monkeypatch):
    out, _ = run(prepared, monkeypatch, max_chunks=2)
    assert [e.state for e in out.search] == ["complete", "complete"]
    assert [e.state for e in out.context] == ["complete", "missing"]
    assert out.context[1].missing_facets == ["anchor:bro", "anchor:note"]
    assert [c.chunk_id for c in out.chunks] == ["a4"]


def test_not_ready_is_not_search_miss(prepared, monkeypatch):
    out, calls = run(prepared, monkeypatch, ready=(MAN,))
    assert calls == ["R1"]
    assert [e.state for e in out.context] == ["complete", "not_ready"]


def test_backend_error_is_not_missing(prepared, monkeypatch):
    with pytest.raises(RetrievalError, match="synthetic backend error"):
        run(prepared, monkeypatch, fail=True)


@pytest.mark.parametrize("budget", [0, -1, True, 1.5])
def test_invalid_budget(prepared, monkeypatch, budget):
    with pytest.raises(ValueError, match="budget"):
        run(prepared, monkeypatch, max_chunks=budget)
