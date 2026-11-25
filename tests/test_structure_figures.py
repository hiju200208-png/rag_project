"""Synthetic C06 tests; no actual product values or official hidden questions."""
from dataclasses import replace
from itertools import permutations

import pytest

from src.retrieval.structure_figures import resolve_figure_value
from src.retrieval.structure_loader import Bundle, Edge, Record, Span
from src.retrieval.structure_matching import FactRequirement

SPAN = (Span(2, "diagram", "synthetic"),)
REQ = FactRequirement("r1", "A", ("size", "width"), unit="mm")


def rec(rid, kind, **kw):
    r = Record(rid, "doc", "scope", ("A",), kind, REQ.item_path, (rid,), SPAN,
               (2,), "synthetic evidence", "visual_plus_text", True, "reviewed")
    return replace(r, **kw)


def edge(src, dst, kind="label_to_value", **kw):
    return replace(Edge(src, dst, kind, ("A",), SPAN, True, "reviewed"), **kw)


def fixture():
    label = rec("label", "figure_label", figure_label="*", required_relations=("label_to_value",))
    cell = rec("cell", "table_cell", figure_label="*", value_text="123", unit="mm",
               required_relations=("label_to_value", "has_footnote:1"))
    note = rec("note", "footnote", footnote_label="1")
    caption = rec("caption", "caption")
    header = rec("header", "table_header")
    return Bundle(
        "validated", "offline_only", "reviewed_fixture", records=(label, cell, note, caption, header),
        edges=(edge("label", "cell"), edge("cell", "note", "has_footnote"),
               edge("label", "caption", "figure_to_caption"), edge("header", "cell", "header_to_cell")),
    )


def edit_record(data, rid, **kw):
    return replace(data, records=tuple(replace(r, **kw) if r.record_id == rid else r for r in data.records))


def test_complete_bundle_keeps_original_records_and_spans():
    data = fixture()
    result = resolve_figure_value(data, REQ)
    assert result.state == "candidate"
    assert set(result.records) == set(data.records)
    assert set(result.edges) == set(data.edges)
    assert result.records[0].record_id == "label"


def test_order_deterministic():
    data = fixture()
    expected = resolve_figure_value(data, REQ)
    for edges in permutations(data.edges):
        assert resolve_figure_value(replace(data, records=data.records[::-1], edges=edges), REQ) == expected


@pytest.mark.parametrize("field,value", [("figure_label", "**"), ("item_path", ("size", "height")),
                                         ("condition_text", "other mode")])
def test_wrong_symbol_path_or_condition(field, value):
    assert resolve_figure_value(edit_record(fixture(), "label", **{field: value}), REQ).state == "fallback"


@pytest.mark.parametrize("field,value", [("scope_id", "other"), ("document_id", "other"),
                                         ("applicable_models", ("B",))])
def test_cross_scope_document_model(field, value):
    assert resolve_figure_value(edit_record(fixture(), "label", **{field: value}), REQ).state == "fallback"


@pytest.mark.parametrize("rid", ["label", "cell", "note", "caption", "header"])
def test_unreviewed_endpoint(rid):
    result = resolve_figure_value(edit_record(fixture(), rid, verified=False), REQ)
    assert result.state == "fallback" and not result.records


@pytest.mark.parametrize("index", range(4))
def test_unreviewed_edge(index):
    data = fixture()
    edges = tuple(replace(e, verified=False) if i == index else e for i, e in enumerate(data.edges))
    assert resolve_figure_value(replace(data, edges=edges), REQ).state == "fallback"


def test_missing_bridge_or_required_note():
    data = fixture()
    for index in (0, 1):
        assert resolve_figure_value(replace(data, edges=data.edges[:index] + data.edges[index + 1:]),
                                    REQ).state == "fallback"


def test_ambiguous_bridge_and_target():
    data = fixture()
    other = rec("other", "figure_label", figure_label="*")
    alt = rec("alt", "table_cell", figure_label="**", item_path=("size", "height"),
              value_text="456", unit="mm")
    for record, link in ((other, edge("other", "cell")), (alt, edge("label", "alt"))):
        result = resolve_figure_value(
            replace(data, records=(*data.records, record), edges=(*data.edges, link)), REQ
        )
        assert result.state == "fallback"


def test_combined_budget():
    data = fixture()
    assert resolve_figure_value(data, REQ, max_links=3).reason == "link_budget"
    assert resolve_figure_value(data, REQ, max_records=4).reason == "combined_budget"
    assert resolve_figure_value(data, REQ, max_links=4, max_records=5).state == "candidate"


def test_wrong_required_bridge_id():
    data = edit_record(fixture(), "cell", required_relations=("label_to_value:other",))
    assert resolve_figure_value(data, REQ).reason == "missing_required_figure_link"


def test_draft_legacy_and_enabled_rejected():
    data = fixture()
    for change in ({"state": "disabled"}, {"schema": "v2"}, {"production_enabled": True}):
        assert resolve_figure_value(replace(data, **change), REQ).reason == "structure_unavailable"


def test_wrong_unit_or_condition():
    for req in (replace(REQ, unit="cm"), replace(REQ, condition_text="mode")):
        assert resolve_figure_value(fixture(), req).state == "fallback"


def test_other_model_bridge_not_included():
    data = edit_record(fixture(), "cell", applicable_models=("A", "B"))
    other = rec("other", "figure_label", applicable_models=("B",), figure_label="*")
    data = replace(data, records=(*data.records, other),
                   edges=(*data.edges, edge("other", "cell", applicable_models=("B",))))
    result = resolve_figure_value(data, REQ)
    assert result.state == "candidate"
    assert other not in result.records
    assert len(result.edges) == 4
