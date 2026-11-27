"""Synthetic end-to-end consumer candidate; no production data or API."""
from dataclasses import replace

import pytest

from src.common.errors import RetrievalError
from src.retrieval import source_consumer
from src.retrieval.source_search import ScopedSearch
from test_day5_source_connection import prepared, two_sources, a4_letter, binding, synthetic_pin, MAN, BRO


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
          embed=lambda _: pytest.fail("unexpected embedding"), max_chunks=max_chunks, pin=synthetic_pin(store, bundle))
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
          embed=lambda _: pytest.fail("unexpected embedding"), max_chunks=3, pin=synthetic_pin(store, bundle))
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


from src.retrieval.source_rendered import pack_rendered_source_candidate, verify_final_render


def render_chunks(chunks):
    return "\n\n".join(f"[{c.chunk_id}]\n{c.document_id} PDF {c.pdf_page}\n{c.text}" for c in chunks)


def render_full(context):
    return "Synthetic question and instructions\n" + context


def render_candidate(out, **overrides):
    settings = dict(render_context=render_chunks, render_prompt=render_full,
                    estimate_tokens=lambda s: len(s.encode("utf-8")),
                    max_prompt_tokens=10000, max_citations=5)
    settings.update(overrides)
    return pack_rendered_source_candidate(out, **settings)


def test_rendered_groups_keep_actual_pages_and_full_prompt(prepared, monkeypatch):
    out, _ = run(prepared, monkeypatch)
    rendered = render_candidate(out)
    assert [e.state for e in rendered.candidate.context] == ["complete", "complete"]
    assert rendered.citation_keys == ((MAN, 10), (BRO, 2), (BRO, 1))
    assert rendered.estimated_prompt_tokens == len(rendered.rendered_prompt.encode("utf-8"))
    verify_final_render(rendered, chunks=rendered.candidate.chunks,
                        rendered_context=rendered.rendered_context, rendered_prompt=rendered.rendered_prompt)


@pytest.mark.parametrize("limit", ["prompt", "citations"])
def test_rendered_budget_keeps_whole_groups(prepared, monkeypatch, limit):
    out, _ = run(prepared, monkeypatch)
    settings = {"max_prompt_tokens": len(render_full(render_chunks(out.chunks[:1])).encode("utf-8"))}
    if limit == "citations":
        settings = {"max_citations": 2}
    rendered = render_candidate(out, **settings)
    assert [e.state for e in rendered.candidate.context] == ["complete", "missing"]
    assert [c.chunk_id for c in rendered.candidate.chunks] == ["a4"]
    assert rendered.candidate.context[1].reason == ("prompt_token_budget" if limit == "prompt" else "citation_budget")


@pytest.mark.parametrize("fault", ["text", "context", "prompt", "order"])
def test_final_render_changes_block_dispatch(prepared, monkeypatch, fault):
    out, _ = run(prepared, monkeypatch)
    r = render_candidate(out)
    args = dict(chunks=r.candidate.chunks, rendered_context=r.rendered_context,
                rendered_prompt=r.rendered_prompt)
    if fault == "text":
        args["chunks"] = (r.candidate.chunks[0].model_copy(update={"text": "changed"}), *r.candidate.chunks[1:])
    elif fault == "context":
        args["rendered_context"] = r.rendered_context[:-1]
    elif fault == "prompt":
        args["rendered_prompt"] = r.rendered_prompt[:-1]
    else:
        args["chunks"] = tuple(reversed(r.candidate.chunks))
    with pytest.raises(ValueError, match="final render"):
        verify_final_render(r, **args)


def test_render_truncation_and_prompt_overhead_rejected(prepared, monkeypatch):
    out, _ = run(prepared, monkeypatch)
    with pytest.raises(ValueError, match="lost required chunk"):
        render_candidate(out, render_context=lambda chunks: "\n".join(f"[{c.chunk_id}]" for c in chunks))
    with pytest.raises(ValueError, match="lost complete context"):
        render_candidate(out, render_prompt=lambda _: "No context")
    with pytest.raises(ValueError, match="overhead"):
        render_candidate(out, max_prompt_tokens=1)


def test_record_page_must_be_citable(prepared, monkeypatch):
    out, _ = run(prepared, monkeypatch)
    selected = out.selections[1]
    group = selected.group
    bad = replace(group.fact, source_pages=(99,))
    changed = replace(group, fact=bad, records=(bad, *group.records[1:]))
    out = replace(out, selections=(out.selections[0], replace(selected, group=changed)))
    rendered = render_candidate(out)
    assert [e.state for e in rendered.candidate.context] == ["complete", "missing"]
    assert rendered.candidate.context[1].reason == "citation_page_unrepresentable"


def test_final_render_detects_in_place_chunk_mutation(prepared, monkeypatch):
    out, _ = run(prepared, monkeypatch)
    rendered = render_candidate(out)
    chunks = rendered.candidate.chunks
    # Same Pydantic object on both sides, no replacement instance.
    chunks[0].source_url = "https://changed.invalid"
    with pytest.raises(ValueError, match="final render"):
        verify_final_render(rendered, chunks=chunks,
                            rendered_context=rendered.rendered_context,
                            rendered_prompt=rendered.rendered_prompt)
