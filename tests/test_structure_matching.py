"""C04 synthetic facts only; no hidden or official question data."""
from dataclasses import replace
from itertools import permutations

import pytest

from src.retrieval.structure_loader import Bundle, Record, Span
from src.retrieval.structure_matching import FactRequirement, match_facts


def fact(rid="r", **changes):
    base = Record(
        record_id=rid, document_id="doc", scope_id="scope", applicable_models=("A",),
        content_type="table_cell", item_path=("print media", "weight"),
        anchor_chunk_ids=("chunk",), source_spans=(Span(1, "value", "cell"),),
        source_pages=(1,), evidence_text="synthetic evidence", evidence_origin="existing_text",
        verified=True, review_status="reviewed", value_text="synthetic value", unit="g/m²",
    )
    return replace(base, **changes)


def req(rid="q", **changes):
    return replace(FactRequirement(rid, "A", ("print media", "weight")), **changes)


def bundle(*records):
    return Bundle("validated", "synthetic only", "test", records=records)


def test_exact_fact_preserves_source_and_pending_relations():
    row = fact(required_relations=("has_footnote:1",))
    result = match_facts(bundle(row), [req(unit="g/m²")])
    assert result.state == "candidate"
    assert result.matches[0].record is row
    assert result.reason == "atomic_matches_require_relation_check"


@pytest.mark.parametrize("changes", [
    {"model": "B"},
    {"item_path": ("device", "weight")},
    {"item_path": ("ADF original", "weight")},
    {"item_path": ("weight",)},
    {"item_path": ("print", "weight")},
    {"unit": "kg"},
    {"condition_text": "quiet"},
    {"document_id": "other"},
    {"scope_id": "other"},
])
def test_wrong_scope_or_fact_falls_back(changes):
    result = match_facts(bundle(fact()), [req(**changes)])
    assert result.state == "fallback" and result.unmet == ("q",)
    assert not result.matches


def test_cross_model_item_pairs_never_combined():
    a = fact("a", item_path=("device", "power"))
    b = fact("b", applicable_models=("B",), item_path=("device", "weight"))
    requests = [req("a-weight", item_path=("device", "weight")),
                req("b-weight", model="B", item_path=("device", "weight"))]
    result = match_facts(bundle(a, b), requests)
    assert result.state == "fallback" and result.unmet == ("a-weight",)
    assert not result.matches


def test_correct_model_item_pairs_and_record_order():
    a = fact("a", item_path=("device", "power"))
    b = fact("b", applicable_models=("B",), item_path=("device", "weight"))
    requests = [req("a-power", item_path=("device", "power")),
                req("b-weight", model="B", item_path=("device", "weight"))]
    for records in permutations((a, b)):
        result = match_facts(bundle(*records), requests)
        assert result.state == "candidate"
        assert tuple(m.record.record_id for m in result.matches) == ("a", "b")


def test_conditions_are_exact_not_wildcards():
    a = fact("normal", condition_text="normal")
    b = fact("quiet", condition_text="quiet")
    assert match_facts(bundle(a, b), [req()]).state == "fallback"
    result = match_facts(bundle(a, b), [req(condition_text="quiet")])
    assert result.matches[0].record.record_id == "quiet"


def test_ambiguous_facts_do_not_use_rank_or_id_tiebreak():
    result = match_facts(bundle(fact("a"), fact("b")), [req()])
    assert result.state == "fallback" and result.unmet == ("q",)


@pytest.mark.parametrize("changes", [
    {"verified": False}, {"review_status": "draft"}, {"review_status": "producer_verified"},
    {"content_type": "table_row"}, {"content_type": "figure_label"},
    {"value_text": None}, {"value_text": " "},
])
def test_ineligible_records(changes):
    assert match_facts(bundle(fact(**changes)), [req()]).state == "fallback"


@pytest.mark.parametrize("state", ["disabled", "invalid"])
def test_unavailable_bundle(state):
    data = replace(bundle(fact()), state=state)
    assert match_facts(data, [req()]).reason == "structure_unavailable"


def test_production_not_activated():
    data = replace(bundle(fact()), production_enabled=True)
    assert match_facts(data, [req()]).reason == "structure_unavailable"


def test_invalid_and_duplicate_requirements():
    data = bundle(fact())
    assert match_facts(data, []).reason == "invalid_requirements"
    assert match_facts(data, [req(item_path=())]).reason == "invalid_requirements"
    assert match_facts(data, [req(model=" ")]).reason == "invalid_requirements"
    assert match_facts(data, [req(), req()]).reason == "duplicate_requirement_id"


def test_duplicate_record_ids_are_rejected():
    assert match_facts(bundle(fact(), fact()), [req()]).reason == "duplicate_record_id"


def test_no_value_or_unit_conversion():
    row = fact(unit="g/m²")
    assert match_facts(bundle(row), [req(unit="kg/m²")]).state == "fallback"
    assert match_facts(bundle(row), [req(unit="g/m2")]).state == "fallback"
    assert match_facts(bundle(fact(unit="mW")), [req(unit="MW")]).state == "fallback"


def test_figure_fact_is_atomic_but_not_figure_label():
    row = fact(content_type="figure_fact", evidence_origin="visual_only", anchor_chunk_ids=())
    assert match_facts(bundle(row), [req()]).state == "candidate"


def test_normalization_does_not_remove_inner_spaces():
    row = fact(item_path=("print media", "weight"))
    assert match_facts(bundle(row), [req(item_path=("printmedia", "weight"))]).state == "fallback"
    assert match_facts(bundle(row), [req(item_path=(" PRINT  MEDIA ", "weight"))]).state == "candidate"
