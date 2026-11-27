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
