"""Synthetic C08 tests; no hidden questions, API or index mutation."""
import copy
import hashlib
import json
from types import SimpleNamespace

import pytest

from src.retrieval.structure_loader import load_structure_bundle, validate_bundle

FP = "a" * 64
SHA = "b" * 64
DOCS = {"doc": {"sha256": "c" * 64, "pages": 10, "target_models": ["A", "B"]}}
CHUNKS = [SimpleNamespace(chunk_id=cid, document_id="doc", applicable_models=["A", "B"],
                          pdf_page=page, pdf_page_end=None) for cid, page in [("row", 1), ("note", 2)]]


def legacy():
    common = {"document_id": "doc", "scope_id": "table-1", "applicable_models": ["A"], "verified": True}
    return {"version": 2, "chunks_fingerprint": FP, "skipped": [], "records": [
        dict(common, record_id="r", parent_chunk_id="row", content_type="table_row",
             item_path=["power"], source_pages=[1], linked_record_ids=["f"], audit={"chunk_line": "power: 2 W"}),
        dict(common, record_id="f", parent_chunk_id="note", content_type="footnote",
             item_path=["power", "note 1"], source_pages=[2], linked_record_ids=[],
             audit={"footnote_no": 1, "footnote_text": "condition"}),
    ]}


def span(page):
    return {"pdf_page": page, "role": "fact", "locator": "synthetic", "bbox_pt": None}


def draft():
    common = {"document_id": "doc", "scope_id": "table-1", "applicable_models": ["A"],
                  "review_status": "draft", "verified": False, "evidence_origin": "visual_plus_text"}
    return {"schema_version": "0.1-draft", "production_enabled": False, "corpus_fingerprint": FP,
            "chunks_sha256": SHA, "documents": {"doc": {"sha256": "c" * 64, "pages": 10}},
            "records": [dict(common, record_id="r", content_type="table_cell", item_path=["power"],
                             evidence_text="power", anchor_chunk_ids=["row"], source_pages=[3],
                             source_spans=[span(3)], value_text="2", unit="W", required_relations=["has_footnote:1"]),
                        dict(common, record_id="f", content_type="footnote", item_path=["power", "note"],
                             evidence_text="condition", anchor_chunk_ids=["note"], source_pages=[2],
                             source_spans=[span(2)], footnote_label="1")],
            "edges": [{"from_record_id": "r", "to_record_id": "f", "relation_type": "has_footnote",
                           "applicable_models": ["A"], "source_spans": [span(2)], "verified": False, "review_status": "draft"}]}


def check(data, trusted=True, **overrides):
    raw = json.dumps(data).encode()
    args = {"corpus_fingerprint": FP, "chunks_sha256": SHA, "documents": DOCS}
    if trusted:
        args.update(trusted_structure_sha256=hashlib.sha256(raw).hexdigest(),
                    trusted_chunks_sha256=SHA, trusted_corpus_fingerprint=FP)
    args.update(overrides)
    return validate_bundle(raw, CHUNKS, **args)


def test_legacy_verified_offline():
    b = check(legacy())
    assert b.state == "validated" and not b.production_enabled
    assert len(b.records) == 2 and len(b.edges) == 1
    assert b.records[0].value_text is None and b.records[0].condition_text is None
    assert b.edges[0].relation_type == "has_footnote" and b.edges[0].applicable_models == ("A",)


def test_without_external_manifest_disabled():
    b = check(legacy(), trusted=False)
    assert b.state == "disabled" and not b.records and not b.edges


def test_draft_disabled_even_with_manifest_and_cross_page_anchor():
    b = check(draft())
    assert b.state == "disabled" and b.reason == "draft_schema" and not b.records


def test_unverified_records_not_promoted():
    d = legacy()
    d["records"][0]["verified"] = False
    b = check(d)
    assert b.state == "validated" and not b.records[0].verified and not b.edges[0].verified


@pytest.mark.parametrize("field,value,reason", [
    ("version", True, "unsupported_schema"), ("version", 3, "unsupported_schema"),
    ("chunks_fingerprint", "e" * 64, "corpus_fingerprint_mismatch"),
])
def test_invalid_header(field, value, reason):
    d = legacy()
    d[field] = value
    assert check(d).reason == reason


@pytest.mark.parametrize("field,value,reason", [
    ("parent_chunk_id", "ghost", "missing_anchor"), ("document_id", "other", "unknown_document"),
    ("applicable_models", ["Z"], "model_outside_document"), ("applicable_models", ["A", "A"], "duplicate_models"),
    ("source_pages", [True], "invalid_page"), ("source_pages", [11], "invalid_page"),
    ("source_pages", [2], "legacy_anchor_page_mismatch"), ("verified", "true", "invalid_verified"),
    ("linked_record_ids", ["ghost"], "invalid_edge_endpoint"), ("linked_record_ids", ["r"], "invalid_edge_endpoint"),
    ("linked_record_ids", ["f", "f"], "duplicate_linked_record_ids"),
])
def test_invalid_legacy_record(field, value, reason):
    d = legacy()
    d["records"][0][field] = value
    b = check(d)
    assert b.state == "invalid" and b.reason == reason and not b.records


def test_duplicate_record():
    d = legacy()
    d["records"].append(copy.deepcopy(d["records"][0]))
    assert check(d).reason == "duplicate_record_id"


def test_scope_and_model_mismatch():
    d = legacy()
    d["records"][1]["scope_id"] = "other"
    assert check(d).reason == "edge_scope_mismatch"
    d = legacy()
    d["records"][1]["applicable_models"] = ["B"]
    assert check(d).reason == "edge_model_mismatch"


def test_manifest_mismatches():
    for key, reason in [("trusted_structure_sha256", "structure_sha256_mismatch"),
                        ("trusted_chunks_sha256", "chunks_sha256_mismatch"),
                        ("trusted_corpus_fingerprint", "manifest_fingerprint_mismatch")]:
        assert check(legacy(), **{key: "f" * 64}).reason == reason
    assert check(legacy(), trusted=False, trusted_structure_sha256="f" * 64).reason == "incomplete_trusted_manifest"


def test_draft_activation_denied():
    d = draft()
    d["production_enabled"] = True
    assert check(d).reason == "draft_activation_forbidden"


def test_draft_document_sha_and_chunk_sha():
    d = draft()
    d["documents"]["doc"]["sha256"] = "f" * 64
    assert check(d).reason == "document_metadata_mismatch"
    d = draft()
    d["chunks_sha256"] = "f" * 64
    assert check(d).reason == "chunks_sha256_mismatch"


def test_draft_page_and_bbox():
    d = draft()
    d["records"][0]["source_pages"] = [4]
    assert check(d).reason == "span_page_mismatch"
    d = draft()
    d["records"][0]["source_spans"][0]["bbox_pt"] = [0, 0, 0, 10]
    assert check(d).reason == "invalid_bbox"


def test_draft_verified_edge_requires_verified_endpoints():
    d = draft()
    d["edges"][0].update(verified=True, review_status="reviewed")
    assert check(d).reason == "edge_endpoint_unverified"


def test_draft_invalid_edge_type():
    d = draft()
    d["edges"][0]["relation_type"] = "label_to_value"
    assert check(d).reason == "edge_type_mismatch"


def test_duplicate_json_key():
    b = validate_bundle(b'{"version":2,"version":2}', CHUNKS, corpus_fingerprint=FP,
                        chunks_sha256=SHA, documents=DOCS)
    assert b.reason == "duplicate_json_key"


def test_file_loader_actual_chunk_contract(tmp_path):
    from src.common.schemas import Chunk
    from src.retrieval.corpus import chunks_fingerprint

    cs = [Chunk(chunk_id=c.chunk_id, document_id=c.document_id, applicable_models=c.applicable_models,
                pdf_page=c.pdf_page, source_url="https://example.invalid", title="synthetic", version="1",
                collected_at="2026-01-01", text="synthetic evidence") for c in CHUNKS]
    cp = tmp_path / "chunks.jsonl"
    cp.write_bytes(("\n".join(c.model_dump_json() for c in cs) + "\n").encode())
    d = legacy()
    d["chunks_fingerprint"] = chunks_fingerprint(cs)
    sp = tmp_path / "structure.json"
    sp.write_bytes(json.dumps(d).encode())
    args = {"documents": DOCS, "trusted_structure_sha256": hashlib.sha256(sp.read_bytes()).hexdigest(),
                "trusted_chunks_sha256": hashlib.sha256(cp.read_bytes()).hexdigest(),
                "trusted_corpus_fingerprint": d["chunks_fingerprint"]}
    assert load_structure_bundle(sp, cp, **args).state == "validated"
    cs[0].pdf_page = 3  # legacy fingerprint does not include page metadata
    cp.write_bytes(("\n".join(c.model_dump_json() for c in cs) + "\n").encode())
    assert chunks_fingerprint(cs) == d["chunks_fingerprint"]
    assert load_structure_bundle(sp, cp, **args).reason == "chunks_sha256_mismatch"
