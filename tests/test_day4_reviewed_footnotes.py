"""Offline provenance contracts for explicitly reviewed same-page footnotes."""
from copy import deepcopy

import pytest

from src.retrieval.reviewed_structure import record_digest, reviewed_records, resolve_conditional
from src.retrieval.context_packing import PackRequirement


def fixture():
    row = {"record_id": "r", "parent_chunk_id": "row", "document_id": "doc", "content_type": "table_row",
           "applicable_models": ["A"], "item_path": ["사양", "ADF 길이"], "source_pages": [1],
           "scope_id": "table", "linked_record_ids": ["f"], "verified": True,
           "audit": {"problems": [], "markers": [1]}}
    note = {**row, "record_id": "f", "parent_chunk_id": "note", "content_type": "footnote",
            "linked_record_ids": [], "audit": {"footnote_no": 1, "footnote_text": "제한 조건"}}
    data = {"chunks_fingerprint": "corpus", "records": [row, note]}
    review = {"version": 1, "corpus_fingerprint": "corpus", "relations": [{"root": "r",
              "kind": "verified_same_page_footnote", "pdf_sha256": "pdf", "review": "source visually checked",
              "records": {r["record_id"]: record_digest(r) for r in data["records"]}}]}
    return data, review


def test_verified_same_page_requires_explicit_review_and_packs_link():
    data, review = fixture()
    ranked = ["row", "note"]
    req = [PackRequirement("A", "ADF 길이")]
    raw = reviewed_records(data, None, {})
    assert resolve_conditional(req, raw, ranked, set())[0].reason == "condition_relation_not_reviewed"
    checked = reviewed_records(data, review, {"doc": "pdf"})
    result, _ = resolve_conditional(req, checked, ranked, {"r"})
    assert result.state == "candidate" and set(result.chunk_ids) == set(ranked)


@pytest.mark.parametrize("which,field,value", [
    (0, "verified", False), (0, "audit", {"markers": [1], "problems": ["ambiguous"]}),
    (0, "audit", {"markers": [1, 2], "problems": []}),
    (1, "verified", False), (1, "source_pages", [2]), (1, "scope_id", "other"),
    (1, "applicable_models", ["B"]), (1, "linked_record_ids", ["r"]),
    (1, "audit", {"footnote_no": 2, "footnote_text": "제한 조건"}),
])
def test_invalid_relation_rejected_even_with_updated_digests(which, field, value):
    data, review = fixture()
    data["records"][which][field] = value
    review["relations"][0]["records"] = {r["record_id"]: record_digest(r) for r in data["records"]}
    with pytest.raises(ValueError, match="provenance"):
        reviewed_records(data, review, {"doc": "pdf"})


def test_review_tamper_and_missing_kind_rejected():
    data, review = fixture()
    for key, value in [("kind", "unknown"), ("review", ""), ("pdf_sha256", "bad")]:
        wrong = deepcopy(review)
        wrong["relations"][0][key] = value
        with pytest.raises(ValueError, match="provenance"):
            reviewed_records(data, wrong, {"doc": "pdf"})
    data["records"][1]["audit"]["footnote_text"] = "변조"
    with pytest.raises(ValueError, match="provenance"):
        reviewed_records(data, review, {"doc": "pdf"})
