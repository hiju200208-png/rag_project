"""Synthetic C05 relation cases; no real product facts or hidden questions."""
from dataclasses import replace
from itertools import permutations

import pytest

from src.retrieval.structure_loader import Bundle, Edge, Record, Span
from src.retrieval.structure_relations import resolve_relations

SPAN = (Span(2, "text", "fixture"),)


def rec(rid, kind="table_cell", models=("A",), **kw):
    r = Record(rid, "doc", "scope", models, kind, ("item",), (rid,), SPAN,
               (2,), "synthetic", "existing_text", True, "reviewed")
    return replace(r, **kw)


def edge(src, dst, kind="has_footnote", models=("A",), **kw):
    return replace(Edge(src, dst, kind, models, SPAN, True, "reviewed"), **kw)


def bundle(records, edges, schema="reviewed_fixture"):
    return Bundle("validated", "offline_only", schema, records=tuple(records), edges=tuple(edges))


def example():
    root = rec("r", required_relations=("has_footnote:1", "has_footnote:2"))
    a = rec("a", "footnote", footnote_label="1")
    b = rec("b", "footnote", footnote_label="2")
    return bundle([root, a, b], [edge("r", "a"), edge("r", "b")])


def test_required_notes_and_order():
    data = example()
    for records in permutations(data.records):
        for edges in permutations(data.edges):
            result = resolve_relations(bundle(records, edges), "r", "A")
            assert result.state == "candidate"
            assert tuple(r.record_id for r in result.records) == ("r", "a", "b")
            assert len(result.edges) == 2


def test_model_specific_note_excluded():
    root = rec("r", models=("A", "B"), required_relations=("has_footnote:1",))
    a = rec("a", "footnote", footnote_label="1")
    b = rec("b", "footnote", ("B",), footnote_label="1")
    data = bundle([root, a, b], [edge("r", "a"), edge("r", "b", models=("B",))])
    for model, target in [("A", "a"), ("B", "b")]:
        assert tuple(r.record_id for r in resolve_relations(data, "r", model).records) == ("r", target)


def test_missing_required_note():
    data = example()
    result = resolve_relations(replace(data, edges=data.edges[:1]), "r", "A")
    assert result.reason == "missing_required_relation" and not result.records


def test_bare_relation_requires_an_edge():
    r = rec("r", required_relations=("has_footnote",))
    assert resolve_relations(bundle([r], []), "r", "A").reason == "missing_required_relation"


@pytest.mark.parametrize("field,value", [("scope_id", "wrong"), ("document_id", "other"),
                                         ("applicable_models", ("B",))])
def test_bad_target_scope(field, value):
    data = example()
    records = (data.records[0], replace(data.records[1], **{field: value}), data.records[2])
    assert resolve_relations(replace(data, records=records), "r", "A").reason == "invalid_relation"


@pytest.mark.parametrize("which", ["root", "target", "edge"])
def test_unverified_relation(which):
    data = example()
    if which == "edge":
        data = replace(data, edges=(replace(data.edges[0], verified=False), data.edges[1]))
    else:
        i = 0 if which == "root" else 1
        records = list(data.records)
        records[i] = replace(records[i], verified=False)
        data = replace(data, records=tuple(records))
    assert resolve_relations(data, "r", "A").state == "fallback"


def test_ambiguous_note_number():
    data = example()
    data = replace(data, records=(*data.records[:2], replace(data.records[2], footnote_label="1")))
    assert resolve_relations(data, "r", "A").reason == "ambiguous_relation_label"


def test_missing_note_number():
    data = example()
    data = replace(data, records=(data.records[0], replace(data.records[1], footnote_label=None), data.records[2]))
    assert resolve_relations(data, "r", "A").reason == "missing_footnote_label"


def test_header_incoming():
    root = rec("r", required_relations=("header_to_cell:h",))
    h = rec("h", "table_header")
    data = bundle([root, h], [edge("h", "r", "header_to_cell")])
    assert tuple(r.record_id for r in resolve_relations(data, "r", "A").records) == ("r", "h")


def test_caption_outgoing():
    r = rec("r", "figure_fact", required_relations=("figure_to_caption",))
    c = rec("c", "caption")
    data = bundle([r, c], [edge("r", "c", "figure_to_caption")])
    assert tuple(x.record_id for x in resolve_relations(data, "r", "A").records) == ("r", "c")


def test_nested_obligation_is_not_partial_success():
    data = example()
    records = (data.records[0], replace(data.records[1], required_relations=("has_footnote",)), data.records[2])
    assert resolve_relations(replace(data, records=records), "r", "A").reason == "nested_relation"


@pytest.mark.parametrize("limits,reason", [({"max_links": 1}, "link_budget"),
                                           ({"max_records": 2}, "record_budget"),
                                           ({"max_links": True}, "invalid_request_or_budget")])
def test_budget(limits, reason):
    result = resolve_relations(example(), "r", "A", **limits)
    assert result.reason == reason and not result.records and not result.edges


def test_disabled_and_unknown_root():
    data = example()
    assert resolve_relations(replace(data, state="disabled"), "r", "A").state == "fallback"
    assert resolve_relations(data, "missing", "A").state == "fallback"
    assert resolve_relations(data, "r", "B").state == "fallback"


def test_duplicate_edge():
    data = example()
    assert resolve_relations(replace(data, edges=(*data.edges, data.edges[0])), "r", "A").reason == "duplicate_relation"


def test_unsupported_required_relation():
    r = rec("r", required_relations=("label_to_value",))
    assert resolve_relations(bundle([r], []), "r", "A").reason == "unsupported_required_relation"


def test_legacy_producer_verified_links():
    r = rec("r", "table_row", review_status="producer_verified")
    f = rec("f", "footnote", footnote_label="1", review_status="producer_verified")
    e = edge("r", "f", review_status="producer_verified")
    assert resolve_relations(bundle([r, f], [e], "v2"), "r", "A").state == "candidate"
    assert resolve_relations(bundle([r, f], [], "v2"), "r", "A").state == "fallback"


def test_invalid_target_type():
    data = example()
    records = (data.records[0], replace(data.records[1], content_type="caption"), data.records[2])
    assert resolve_relations(replace(data, records=records), "r", "A").reason == "unsupported_or_invalid_relation"


def test_shared_header_does_not_pull_other_cells():
    r = rec("r", required_relations=("header_to_cell",))
    h = rec("h", "table_header")
    other = rec("other")
    data = bundle([r, h, other], [edge("h", "r", "header_to_cell"),
                                  edge("h", "other", "header_to_cell")])
    assert tuple(x.record_id for x in resolve_relations(data, "r", "A").records) == ("r", "h")
