import json
from copy import deepcopy

import pytest

from src.common.schemas import Chunk
from src.data.day5_candidate_chunks import build_candidate
from src.data.day5_draft_bundle import build_draft_bundle, sha
from src.retrieval.corpus import chunks_fingerprint
from src.retrieval.structure_loader import validate_bundle
from test_day5_candidate_chunks import scenario, enc


@pytest.fixture
def generated(scenario):
    draft, ledger, args = scenario
    chunks, sidecar = build_candidate(enc(draft), enc(ledger), **args)
    return chunks, sidecar, args["draft_catalog"]


def test_record_edge_and_disabled_loader(generated):
    chunks, sidecar, catalog = generated
    out = build_draft_bundle(chunks, enc(sidecar), catalog)
    assert len(out["records"]) == 3 and len(out["edges"]) == 1
    assert all(not r["verified"] for r in out["records"] + out["edges"])
    root = next(r for r in out["records"] if r.get("required_relations"))
    note = next(r for r in out["records"] if r["content_type"] == "footnote")
    assert root["source_pages"] == [7] and note["source_pages"] == [6]
    assert root["required_relations"] == ["has_footnote:n1"]
    assert out["edges"][0]["from_record_id"] == root["record_id"]
    rows = [Chunk.model_validate_json(l) for l in chunks.splitlines()]
    raw = enc(out)
    docs = {d["document_id"]:d for d in catalog["documents"]}
    result = validate_bundle(raw, rows, corpus_fingerprint=chunks_fingerprint(rows),
        chunks_sha256=sha(chunks), documents=docs, trusted_structure_sha256=sha(raw),
        trusted_chunks_sha256=sha(chunks), trusted_corpus_fingerprint=chunks_fingerprint(rows))
    assert result.state == "disabled" and result.reason == "draft_schema"
    assert not result.records and not result.production_enabled


@pytest.mark.parametrize("fault", ["chunk_bytes", "source_hash", "approval", "atom_approval",
    "duplicate", "wrong_model", "wrong_page", "note_anchor", "note_missing", "span_page"])
def test_invalid_bindings_rejected(generated, fault):
    chunks, sidecar, catalog = deepcopy(generated)
    b = next(b for b in sidecar["atom_bindings"] if b["notes"])
    if fault == "chunk_bytes": chunks += b"\n"
    elif fault == "source_hash": sidecar["source_hashes"][b["document_id"]] = "b"*64
    elif fault == "approval": sidecar["semantic_approval"] = True
    elif fault == "atom_approval": b["verified"] = True
    elif fault == "duplicate": sidecar["atom_bindings"].append(b)
    elif fault == "wrong_model": b["model"] = "MFC-L2805DW"
    elif fault == "wrong_page": b["pdf_page"] = 8
    elif fault == "note_anchor": b["notes"][0]["chunk_id"] = b["anchor_chunk_id"]
    elif fault == "note_missing": b["notes"] = []
    else: b["source_spans"][0]["pdf_page"] = 2
    with pytest.raises(ValueError):
        build_draft_bundle(chunks, enc(sidecar), catalog)


def reviewed_fixture(generated):
    """Artificial independent review for test only; no production approval helper."""
    chunks, sidecar, catalog = generated
    d = build_draft_bundle(chunks, enc(sidecar), catalog)
    d.update(schema_version="day5-atomic-reviewed-v1",
             semantic_approval=True, review_reference="synthetic-test-only")
    for r in d["records"] + d["edges"]:
        r.update(verified=True, review_status="reviewed",
                 reviewer="synthetic reviewer", review_reason="synthetic test")
    return chunks, d, catalog


def checked_reviewed(chunks, d, catalog, *, trusted=True, trusted_sha=None):
    rows = [Chunk.model_validate_json(l) for l in chunks.splitlines()]
    raw = enc(d)
    docs = {x["document_id"]:x for x in catalog["documents"]}
    pins = dict(trusted_structure_sha256=trusted_sha or sha(raw),
                trusted_chunks_sha256=sha(chunks),
                trusted_corpus_fingerprint=chunks_fingerprint(rows)) if trusted else {}
    return validate_bundle(raw, rows, corpus_fingerprint=chunks_fingerprint(rows),
        chunks_sha256=sha(chunks), documents=docs, **pins)


def test_independent_reviewed_schema_loads_offline_and_resolves_note(generated):
    from src.retrieval.structure_engine import find_structure_evidence
    from src.retrieval.structure_matching import FactRequirement
    chunks, d, catalog = reviewed_fixture(generated)
    b = checked_reviewed(chunks, d, catalog)
    assert b.state == "validated" and not b.production_enabled
    root = next(r for r in b.records if r.required_relations)
    match = find_structure_evidence(b, [FactRequirement("R1", root.applicable_models[0],
        root.item_path, root.condition_text, root.unit, root.document_id)], [])
    assert match.state == "candidate"
    assert len(match.groups[0].anchor_chunk_ids) == 2
    assert [r.source_pages for r in match.groups[0].records] == [(7,), (6,)]
    assert checked_reviewed(chunks, d, catalog, trusted=False).state == "disabled"


@pytest.mark.parametrize("fault", ["self_relabel", "record_unreviewed", "edge_unreviewed",
    "reviewer_missing", "wrong_anchor_page", "wrong_edge_page", "tamper", "production"])
def test_reviewed_loader_rejects_unapproved_or_invalid(generated, fault):
    chunks, d, catalog = reviewed_fixture(generated)
    prior_sha = sha(enc(d))
    root = next(r for r in d["records"] if r.get("required_relations"))
    if fault == "self_relabel": d.pop("semantic_approval")
    elif fault == "record_unreviewed": root.update(verified=False, review_status="pending")
    elif fault == "edge_unreviewed": d["edges"][0].update(verified=False, review_status="pending")
    elif fault == "reviewer_missing": root["reviewer"] = ""
    elif fault == "wrong_anchor_page":
        root["source_pages"] = [8]
        for s in root["source_spans"]: s["pdf_page"] = 8
    elif fault == "wrong_edge_page": d["edges"][0]["source_spans"][0]["pdf_page"] = 8
    elif fault == "tamper": root["value_text"] = "tampered"
    else: d["production_enabled"] = True
    result = checked_reviewed(chunks, d, catalog, trusted_sha=prior_sha if fault=="tamper" else None)
    assert result.state == "invalid" and not result.records and not result.production_enabled


def test_private_draft_correction_preserves_source_and_scopes():
    from src.data.day5_draft_corrections import apply_draft_corrections
    side = {"atom_bindings":[{"atom_id":"r","atom":{"qualifier":"최대","value":"최대 42매"}}]}
    root = {"record_id":"r","content_type":"table_cell","value_text":"최대 최대 42매",
            "unit":"매","condition_text":"가 나","verified":False}
    note = {"record_id":"n","content_type":"footnote","footnote_label":"a"}
    edge = {"from_record_id":"r","to_record_id":"n","relation_type":"has_footnote"}
    patch = {"schema":"day5-draft-corrections-v1","semantic_approval":False,"production_enabled":False,
             "original_bindings_sha256":sha(json.dumps(side,ensure_ascii=False,sort_keys=True).encode()),
             "review_reference":"synthetic","record_edits":[{"record_id":"r",
             "before":{"value_text":"최대 최대 42매","unit":"매","condition_text":"가 나"},
             "after":{"value_text":"최대 42매","unit":None,"condition_text":"가나"}}],
             "note_scopes":[{"from_record_id":"r","to_record_id":"n","footnote_label":"a","applies_to":"42매"}]}
    side["draft_corrections"] = patch
    for fault in ("pin","approval","wrong_value","wrong_target"):
        bad=deepcopy(side)
        p=bad["draft_corrections"]
        if fault=="pin": p["original_bindings_sha256"]="0"*64
        elif fault=="approval": p["semantic_approval"]=True
        elif fault=="wrong_value": p["record_edits"][0]["after"]["value_text"]="43매"
        else: p["note_scopes"][0]["applies_to"]="absent"
        with pytest.raises(ValueError):
            apply_draft_corrections(bad,deepcopy([root,note]),deepcopy([edge]))
    apply_draft_corrections(side,[root,note],[edge])
    assert root["value_text"]=="최대 42매" and root["unit"] is None and root["condition_text"]=="가나"
    assert edge["applies_to"]=="42매" and root["verified"] is False
    assert side["atom_bindings"][0]["atom"]["value"]=="최대 42매"


def test_reviewed_loader_preserves_footnote_application_scope(generated):
    chunks,d,catalog=reviewed_fixture(generated)
    edge=d["edges"][0]
    root=next(r for r in d["records"] if r["record_id"]==edge["from_record_id"])
    edge["applies_to"]=root["value_text"]
    checked=checked_reviewed(chunks,d,catalog)
    assert checked.state=="validated" and checked.edges[0].applies_to==root["value_text"]
    edge["applies_to"]="not-in-value"
    assert checked_reviewed(chunks,d,catalog).state=="invalid"


@pytest.mark.parametrize("target", [["sample name"], ["different"], [], ["sample", "name"]])
def test_draft_item_path_whitespace_only(target):
    from src.data.day5_draft_corrections import apply_draft_corrections
    side = {"atom_bindings":[{"atom_id":"r","atom":{"qualifier":"","value":"42"}}]}
    root = {"record_id":"r","content_type":"table_cell","item_path":["sam ple name"],
            "value_text":"42","verified":False}
    note = {"record_id":"n","content_type":"footnote","item_path":["sam ple name"]}
    edge = {"from_record_id":"r","to_record_id":"n","relation_type":"has_footnote"}
    patch = {"schema":"day5-draft-corrections-v1","semantic_approval":False,"production_enabled":False,
             "original_bindings_sha256":sha(json.dumps(side,ensure_ascii=False,sort_keys=True).encode()),
             "review_reference":"synthetic","record_edits":[{"record_id":"r",
             "before":{"item_path":["sam ple name"]},"after":{"item_path":target}}],
             "note_scopes":[]}
    side["draft_corrections"]=patch
    if target==["sample name"]:
        apply_draft_corrections(side,[root,note],[edge])
        assert root["item_path"]==note["item_path"]==target
        assert root["value_text"]=="42" and root["verified"] is False
    else:
        with pytest.raises(ValueError,match="preserve item path"):
            apply_draft_corrections(side,[root,note],[edge])
