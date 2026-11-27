"""Synthetic table facts only: source mapping, relation and context handoff."""
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from src.common import config
from src.common.schemas import Chunk
from src.retrieval.corpus import ChunkStore, chunks_fingerprint
from src.retrieval.source_query import analyze_sources
from src.retrieval.source_spec_query import query_for_requirement
from src.retrieval.source_specs import EvidencePin, ReviewedSpecBinding, select_spec, source_evidence_digest
from src.retrieval.source_handoff import rehearse_source_handoff
from src.retrieval.structure_loader import Bundle, Edge, Record, Span
from src.retrieval.structure_matching import FactRequirement
from src.retrieval import source_search

DOCS = json.loads((Path(__file__).parent / "fixtures/day5_source_catalog.json").read_text(
    encoding="utf-8"))["documents"]
MODEL = "MFC-L2805DW"
MAN = "MAN-LASER-CVL2508"
BRO = "BRO-LASER-L2805"
PATH = ("Synthetic specifications", "Print speed")


def analyze(q):
    return analyze_sources(q, documents=DOCS)


def chunk(cid, doc, page, *, models=(MODEL,), text="Synthetic evidence"):
    return Chunk(chunk_id=cid, document_id=doc, applicable_models=list(models),
                 source_url="https://example.invalid", title="Synthetic", pdf_page=page,
                 version="test", collected_at="2026-11-27", text=text)


def record(rid, doc, cid, page, condition, value, *, unit="ipm", **kw):
    return Record(rid, doc, "synthetic-scope", (MODEL,), "table_cell", PATH, (cid,),
                  (Span(page, "cell", "synthetic locator"),), (page,), "Synthetic value",
                  "existing_text", True, "reviewed", value_text=value, unit=unit,
                  condition_text=condition, **kw)


@pytest.fixture
def prepared():
    chunks = [chunk("a4", MAN, 10), chunk("letter", MAN, 11), chunk("bro", BRO, 2),
              chunk("note", BRO, 1)]
    store = ChunkStore(chunks)
    a4 = record("r-a4", MAN, "a4", 10, "A4 양면", "101")
    letter = record("r-letter", MAN, "letter", 11, "Letter 양면", "202")
    bro = record("r-bro", BRO, "bro", 2, "A4 양면", "303", required_relations=("has_footnote:i",))
    note = Record("r-note", BRO, "synthetic-scope", (MODEL,), "footnote", PATH, ("note",),
                  (Span(1, "note", "synthetic locator"),), (1,), "Synthetic condition note",
                  "existing_text", True, "reviewed", footnote_label="i")
    edge = Edge("r-bro", "r-note", "has_footnote", (MODEL,),
                (Span(1, "note", "synthetic locator"),), True, "reviewed")
    # A synthetic offline fixture, NOT a bundle accepted by the current loader.
    bundle = Bundle("validated", "synthetic fixture", "synthetic-atomic-test",
                    chunks_fingerprint(chunks), (a4, letter, bro, note), (edge,))
    return store, bundle


def binding(scoped, *, doc=None, condition=None, unit="ipm"):
    req = scoped.requirement
    return ReviewedSpecBinding(req.item, req.conditions, FactRequirement(
        req.requirement_id, req.model, PATH,
        condition if condition is not None else " ".join(req.conditions) or None,
        unit, doc or scoped.source.allowed_document_ids[0]))


def synthetic_pin(store, bundle):
    # Deliberately synthetic, not a trusted production approval manifest.
    hashes = {doc: "a" * 64 for doc in {c.document_id for c in store.all()}}
    return EvidencePin(hashes, source_evidence_digest(store, bundle, hashes))


def select(scoped, b, prepared, **kw):
    store, bundle = prepared
    return select_spec(scoped, b, bundle=bundle, store=store,
                       ready_document_ids=kw.get("ready", [MAN, BRO]),
                       pin=kw.get("pin", synthetic_pin(store, bundle)))


def a4_letter():
    return analyze(f"{MODEL} 설명서 기준 A4와 Letter 양면 인쇄 속도 각각 ipm")


def two_sources():
    return analyze(f"{MODEL} 설명서와 브로슈어 기준 A4 양면 인쇄 속도 비교 ipm")


def test_split_condition_ranking_queries(monkeypatch, prepared):
    a = a4_letter()
    assert not a.reasons and len(a.requirements) == 2
    calls = []
    def ranked(q, *args, **kwargs):
        calls.append(q)
        return [("a4" if "A4" in q else "letter", 1.0)]
    monkeypatch.setattr(source_search, "_search_one", ranked)
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "procedure_first_step", {"window": 0})
    for r in a.requirements:
        out = source_search.search_requirement_with(r, ready_document_ids=[MAN], store=prepared[0],
              bm25=None, vector=None, embed=lambda _: pytest.fail("unexpected embedding"))
        assert out.state == "candidates"
    assert "A4" in calls[0] and "Letter" not in calls[0]
    assert "Letter" in calls[1] and "A4" not in calls[1]
    assert all("양면" in q and "ipm" in q for q in calls)


def test_single_condition_unchanged():
    r = two_sources().requirements[0]
    assert query_for_requirement(r) == r.requirement.clause


def test_exact_atomic_values_are_not_swapped(prepared):
    a = a4_letter()
    results = [select(r, binding(r), prepared) for r in a.requirements]
    assert [r.state for r in results] == ["candidate", "candidate"]
    assert [r.group.fact.value_text for r in results] == ["101", "202"]
    assert [r.group.anchor_chunk_ids for r in results] == [("a4",), ("letter",)]


@pytest.mark.parametrize("fault", ["swapped_condition", "unit", "model", "document", "id", "item", "conditions"])
def test_wrong_binding_never_selects(prepared, fault):
    r = a4_letter().requirements[0]
    b = binding(r)
    if fault == "swapped_condition":
        b = replace(b, fact=replace(b.fact, condition_text="Letter 양면"))
    elif fault in {"unit", "model", "document", "id"}:
        key, val = {"unit": ("unit", "ppm"), "model": ("model", "DCP-T830DW"),
                    "document": ("document_id", BRO), "id": ("requirement_id", "wrong")}[fault]
        b = replace(b, fact=replace(b.fact, **{key: val}))
    else:
        b = replace(b, **{fault: "무게" if fault == "item" else ("Letter", "양면")})
    out = select(r, b, prepared)
    assert out.state == "unresolved" and out.group is None


@pytest.mark.parametrize("state,schema,enabled", [("disabled", "0.1-draft", False),
                         ("validated", "v2", False), ("validated", "0.1-draft", False),
                         ("validated", "synthetic-atomic-test", True)])
def test_unavailable_bundle_never_activates(prepared, state, schema, enabled):
    store, bundle = prepared
    r = a4_letter().requirements[0]
    out = select(r, binding(r), (store, replace(bundle, state=state, schema=schema,
                                                production_enabled=enabled)))
    assert out.state == "not_ready" and out.group is None


def test_missing_review_and_manifest(prepared):
    r = a4_letter().requirements[0]
    assert select(r, None, prepared).reason == "reviewed_binding_required"
    assert select(r, binding(r), prepared, ready=[BRO]).state == "not_ready"
    store, bundle = prepared
    assert select(r, binding(r), (store, replace(bundle, corpus_fingerprint="other"))).state == "not_ready"


@pytest.mark.parametrize("fault", ["unreviewed", "duplicate", "wrong_anchor", "wrong_page"])
def test_bad_structure_record(prepared, fault):
    store, bundle = prepared
    root = bundle.records[0]
    if fault == "duplicate":
        records = (*bundle.records, replace(root, record_id="duplicate"))
    else:
        changes = {"unreviewed": {"verified": False}, "wrong_anchor": {"anchor_chunk_ids": ("bro",)},
                   "wrong_page": {"source_pages": (99,), "source_spans": (Span(99,"cell","synthetic"),)}}[fault]
        records = (replace(root, **changes), *bundle.records[1:])
    r = a4_letter().requirements[0]
    out = select(r, binding(r), (store, replace(bundle, records=records)))
    assert out.state in {"missing", "unresolved"} and out.group is None


def handoff(prepared, *, context=("a4", "bro", "note"), bundle_override=None, ready=(MAN,BRO)):
    store, bundle = prepared
    a = two_sources()
    assert not a.reasons and len(a.requirements) == 2
    selected_bundle = bundle_override or bundle
    return rehearse_source_handoff(a, bindings={r.requirement.requirement_id: binding(r) for r in a.requirements},
           bundle=selected_bundle, store=store, ready_document_ids=ready,
           context_chunks=store.get_many(context), pin=synthetic_pin(store, selected_bundle))


def test_two_sources_independent_complete_groups(prepared):
    h = handoff(prepared)
    assert h.production_enabled is False
    assert [r.state for r in h.search] == ["complete", "complete"]
    assert [r.state for r in h.context] == ["complete", "complete"]
    assert h.context[0].required_chunk_ids == ["a4"]
    assert h.context[1].required_chunk_ids == ["bro", "note"]
    assert h.selections[1].group.fact.source_pages == (2,)
    assert h.selections[1].group.records[1].source_pages == (1,)


def test_context_missing_note_is_partial_and_other_source_survives(prepared):
    h = handoff(prepared, context=("a4", "bro"))
    assert [r.state for r in h.context] == ["complete", "partial"]
    assert h.context[1].missing_facets == ["anchor:note"]
    assert h.context[1].available_chunk_ids == ["bro"]


def test_missing_source_or_relation_does_not_remove_other_source(prepared):
    h = handoff(prepared, ready=(MAN,), context=("a4",))
    assert [r.state for r in h.context] == ["complete", "not_ready"]
    h = handoff(prepared, bundle_override=replace(prepared[1], edges=()))
    assert [r.state for r in h.search] == ["complete", "missing"]
    assert not h.context[1].available_chunk_ids


def test_context_wrong_value_or_duplicate_rejected(prepared):
    store, bundle = prepared
    a = two_sources()
    for context in [(store.get("a4"), store.get("a4")),
                    (store.get("a4").model_copy(update={"text":"mutated"}),)]:
        with pytest.raises(ValueError, match="context chunk"):
            rehearse_source_handoff(a, bindings={}, bundle=bundle, store=store,
                                   ready_document_ids=[MAN,BRO], context_chunks=context)


@pytest.mark.parametrize("condition", ["A4가 아닌 양면", "A4 제외 양면", "A4 양면이 아닌",
                                       "not A4 양면", "A4 양면 미적용"])
def test_negative_record_binding_rejected_even_if_reviewed(prepared, condition):
    store, bundle = prepared
    r = a4_letter().requirements[0]
    changed = replace(bundle, records=(replace(bundle.records[0], condition_text=condition), *bundle.records[1:]))
    out = select(r, binding(r, condition=condition), (store, changed))
    assert out.state == "unresolved" and out.reason == "measurement_polarity_unresolved"


@pytest.mark.parametrize("field,value", [("source_url", "https://changed.invalid"),
                                        ("title", "changed title"), ("pdf_page", 99),
                                        ("version", "changed version")])
def test_citation_metadata_mutation_rejected_by_independent_pin(prepared, field, value):
    store, bundle = prepared
    original = synthetic_pin(store, bundle)
    chunks = store.all()
    mutated = ChunkStore([chunks[0].model_copy(update={field: value}), *chunks[1:]])
    assert chunks_fingerprint(mutated.all()) == bundle.corpus_fingerprint
    r = a4_letter().requirements[0]
    out = select(r, binding(r), (mutated, bundle), pin=original)
    assert out.state == "not_ready" and out.reason == "evidence_pin_missing_or_mismatch"


def test_pin_required_and_structure_and_source_hashes_bound(prepared):
    store, bundle = prepared
    original = synthetic_pin(store, bundle)
    r = a4_letter().requirements[0]
    for altered, pin in [(bundle, None),
                         (replace(bundle, records=(replace(bundle.records[0], value_text="999"), *bundle.records[1:])), original),
                         (replace(bundle, edges=()), original),
                         (bundle, replace(original, source_hashes={MAN: "b"*64, BRO: "a"*64})),
                         (bundle, replace(original, source_hashes={MAN: "a"*64}))]:
        out = select(r, binding(r), (store, altered), pin=pin)
        assert out.state == "not_ready" and out.reason == "evidence_pin_missing_or_mismatch"
    assert select(r, binding(r), prepared, pin=original).state == "candidate"
