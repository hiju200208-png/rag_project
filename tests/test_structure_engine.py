"""Integrated synthetic evidence tests; no official questions or product facts."""
from dataclasses import replace

import pytest

from src.retrieval.structure_engine import find_structure_evidence
from src.retrieval.structure_loader import Bundle, Edge, Record, Span
from src.retrieval.structure_matching import FactRequirement

SPAN = (Span(2, "value", "synthetic"),)
BASE = ("baseline-2", "baseline-1", "baseline-2")
POWER = FactRequirement("r1", "A", ("power", "copy"), unit="W")
WIDTH = FactRequirement("r2", "B", ("size", "width"), unit="mm")


def rec(rid, kind, req, **kw):
    return replace(Record(rid, "doc", "scope", (req.model,), kind, req.item_path,
                          (rid,), SPAN, (2,), "synthetic", "visual_plus_text", True, "reviewed"), **kw)


def edge(a, b, kind, req):
    return Edge(a, b, kind, (req.model,), SPAN, True, "reviewed")


def fixture():
    records = (
        rec("power", "table_cell", POWER, value_text="12", unit="W", required_relations=("has_footnote:1",)),
        rec("note", "footnote", POWER, footnote_label="1"),
        rec("width", "table_cell", WIDTH, value_text="123", unit="mm", figure_label="*",
            required_relations=("label_to_value",)),
        rec("label", "figure_label", WIDTH, figure_label="*", required_relations=("label_to_value",)),
        rec("caption", "caption", WIDTH),
    )
    edges = (edge("power", "note", "has_footnote", POWER),
             edge("label", "width", "label_to_value", WIDTH),
             edge("label", "caption", "figure_to_caption", WIDTH))
    return Bundle("validated", "offline_only", "reviewed_fixture", records=records, edges=edges)


def run(data, reqs=(POWER, WIDTH), **kw):
    return find_structure_evidence(data, reqs, BASE, **kw)


def assert_fallback(result):
    assert result.state == "fallback"
    assert result.baseline_ids == BASE
    assert not result.groups and not result.anchor_chunk_ids


def test_combines_cell_and_figure_with_exact_groups():
    data = fixture()
    result = run(data)
    assert result.state == "candidate" and result.baseline_ids == BASE
    assert [g.requirement for g in result.groups] == [POWER, WIDTH]
    assert [g.fact.record_id for g in result.groups] == ["power", "width"]
    assert [set(g.anchor_chunk_ids) for g in result.groups] == [{"power", "note"}, {"width", "label", "caption"}]
    assert set(result.anchor_chunk_ids) == {r.record_id for r in data.records}
    assert {e for g in result.groups for e in g.edges} == set(data.edges)
    assert all(r.source_spans == SPAN for g in result.groups for r in g.records)


def test_deterministic_with_reordered_records_and_edges():
    data = fixture()
    assert run(replace(data, records=data.records[::-1], edges=data.edges[::-1])) == run(data)


@pytest.mark.parametrize("idx", range(3))
def test_missing_required_or_explicit_unverified_edge(idx):
    data = fixture()
    changed = tuple(replace(e, verified=False) if i == idx else e for i, e in enumerate(data.edges))
    assert_fallback(run(replace(data, edges=changed)))


@pytest.mark.parametrize("idx", [0, 1])
def test_missing_required_relation_does_not_return_partial_groups(idx):
    data = fixture()
    assert_fallback(run(replace(data, edges=data.edges[:idx] + data.edges[idx + 1:])))


def test_wrong_model_and_item_do_not_cross_match():
    assert_fallback(run(fixture(), (POWER, replace(WIDTH, model="A"))))


def test_duplicate_requirement_id():
    assert_fallback(run(fixture(), (POWER, replace(WIDTH, requirement_id="r1"))))


def test_condition_unmatched():
    assert_fallback(run(fixture(), (POWER, replace(WIDTH, condition_text="quiet"))))


@pytest.mark.parametrize("kwargs", [{"max_links": 2}, {"max_records": 4}, {"max_chunks": 4},
                                     {"max_requirements": 1}, {"max_links": True}, {"max_chunks": 0}])
def test_global_budgets(kwargs):
    assert_fallback(run(fixture(), **kwargs))


def test_shared_anchors_preserve_distinct_record_provenance():
    data = fixture()
    records = tuple(replace(r, anchor_chunk_ids=("shared",)) for r in data.records)
    result = run(replace(data, records=records), max_chunks=1)
    assert result.state == "candidate" and result.anchor_chunk_ids == ("shared",)
    assert [len(g.records) for g in result.groups] == [2, 3]


@pytest.mark.parametrize("kwargs", [{"state": "disabled"}, {"state": "invalid"},
                                     {"production_enabled": True}, {"schema": "v2"},
                                     {"schema": "0.1-draft"}])
def test_inactive_bundle(kwargs):
    assert_fallback(run(replace(fixture(), **kwargs)))


def test_no_requirements_keeps_baseline():
    assert_fallback(run(fixture(), ()))


def test_missing_anchor_fails_closed():
    data = fixture()
    records = tuple(replace(r, anchor_chunk_ids=()) if r.record_id == "note" else r for r in data.records)
    assert_fallback(run(replace(data, records=records)))


def test_figure_cell_cannot_bypass_missing_bridge_without_obligation():
    data = fixture()
    records = tuple(replace(r, required_relations=()) if r.record_id == "width" else r for r in data.records)
    assert_fallback(run(replace(data, records=records, edges=(data.edges[0], data.edges[2]))))
