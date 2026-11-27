import json
from copy import deepcopy

import pytest

from src.common.schemas import Chunk
from src.data.day5_baseline import capture_baseline
from src.data.day5_candidate_chunks import build_candidate
from src.data.day5_review_gate import template
from src.retrieval.corpus import chunks_fingerprint


def enc(x):
    return json.dumps(x, ensure_ascii=False).encode()


@pytest.fixture
def scenario():
    models = ["DCP-T730DW", "DCP-T830DW", "MFC-T930DW", "MFC-L2805DW"]
    def doc(did, targets, excluded=()):
        return {"document_id": did, "title": "Synthetic", "kind": "brochure" if did.startswith("BRO") else "manual",
                "pages": 8, "sha256": "a"*64, "source_url": "https://example.invalid/"+did,
                "version": "test", "collected_at": "2026-11-27", "product_line": "inkjet",
                "target_models": targets, "out_of_scope_models": list(excluded)}
    old = [doc(f"MAN-{i}" if i < 2 else f"QSG-{i}", models) for i in range(4)]
    ink = doc("BRO-INKJET-T830", models[:3], ["DCP-T236","DCP-T436W","DCP-T536DW","MFC-T935DW"])
    laser = doc("BRO-LASER-L2805", models[3:], ["HL-L2400D"])
    all_docs = old + [ink, laser]
    active, catalog = {"documents": old}, {"documents": all_docs}
    notice = {"dataset": "BROTHER10-PUBLIC-v3", "documents": {
        d["document_id"]: {"sha256": d["sha256"], "pages": d["pages"]} for d in all_docs}}
    chunks = [Chunk(chunk_id=d["document_id"]+"#p1#01", document_id=d["document_id"],
                    applicable_models=models, source_url=d["source_url"], title="Synthetic",
                    pdf_page=1, version="test", collected_at="test", text="Old synthetic") for d in old]
    baseline = b"".join((c.model_dump_json()+"\n").encode() for c in chunks)
    manifest = enc({"chunks": 4, "fingerprint": chunks_fingerprint(chunks),
                    "by_document": {d["document_id"]: 1 for d in old}, "embedding_model": "text-embedding-3-small"})
    pin = capture_baseline(baseline, manifest, {d["document_id"]: d for d in old}, expected_count=4)
    def spans(page):
        return [{"pdf_page": page, "span_index": 0, "bbox_pt": [1,1,2,2], "text": "Synthetic"}]
    note = {"note_id": "n1", "document_id": ink["document_id"], "scope": "test",
            "text": "Synthetic note", "pdf_page": 6, "source_spans": spans(6)}
    cells = []
    for d, model, page in [(ink, models[0], 7), (laser, models[3], 5)]:
        ids = ["n1"] if d is ink else []
        cells.append({"candidate_id": d["document_id"]+":cell", "document_id": d["document_id"],
                      "pdf_page": page, "model": model, "header_models": [model],
                      "notation": "text", "item_path_raw": ["Synthetic spec"], "value_text_raw": "12 ppm",
                      "source_spans": spans(page), "candidate_note_ids": ids,
                      "unresolved_note_labels": [], "verified": False, "review_status": "pending"})
    draft = {"schema": "day5-brochure-fact-review-draft", "production_enabled": False,
             "source_hashes": {d["document_id"]: d["sha256"] for d in [ink,laser]}, "cells": cells, "notes": [note]}
    ledger = template(enc(draft))
    for r, cell in zip(ledger["reviews"], cells):
        ids = cell["candidate_note_ids"]
        r.update(decision="reviewed", reviewer="test", reason="synthetic",
                 note_decisions={i: "applies" for i in ids},
                 atoms=[{"item": "rate", "value": "12", "unit": "ppm", "condition": "A4",
                         "qualifier": "max", "note_ids": ids}])
    args = dict(active=active, draft_catalog=catalog, notice=notice, baseline_raw=baseline,
                manifest_raw=manifest, baseline_pin=pin, expected_count=4)
    return draft, ledger, args


def test_append_and_cross_page_note(scenario):
    draft, ledger, args = scenario
    combined, out = build_candidate(enc(draft), enc(ledger), **args)
    assert combined.startswith(args["baseline_raw"])
    assert out["append_only"]["existing_unchanged"] == 4
    assert out["append_only"]["added"] == 3
    assert len(out["atom_bindings"]) == 2
    note = next(a for a in out["atom_bindings"] if a["notes"])
    assert note["pdf_page"] == 7 and note["notes"][0]["pdf_page"] == 6
    assert not out["production_enabled"] and not out["semantic_approval"]
    assert all(not a["verified"] for a in out["atom_bindings"])
    rows = [Chunk.model_validate_json(x) for x in combined.splitlines()]
    assert [c.pdf_page for c in rows if c.chunk_type == "footnote"] == [6]
    assert all("max" not in c.text for c in rows)


@pytest.mark.parametrize("fault", ["pending", "stale_ledger", "wrong_source", "wrong_header",
                                   "wrong_page", "wrong_note_page", "wrong_pin", "missing_brochure"])
def test_fail_closed(scenario, fault):
    draft, ledger, args = deepcopy(scenario)
    if fault == "pending":
        ledger["reviews"][0].update(decision="pending", atoms=[])
    elif fault == "stale_ledger":
        ledger["draft_sha256"] = "0"*64
    elif fault == "wrong_source":
        draft["source_hashes"]["BRO-INKJET-T830"] = "0"*64
    elif fault == "wrong_header":
        draft["cells"][0]["header_models"] = ["OTHER"]
    elif fault == "wrong_page":
        draft["cells"][0]["source_spans"][0]["pdf_page"] = 2
    elif fault == "wrong_note_page":
        draft["notes"][0]["pdf_page"] = 9
    elif fault == "wrong_pin":
        args["baseline_pin"]["chunks"] = 999
    elif fault == "missing_brochure":
        ledger["reviews"][1].update(decision="excluded", atoms=[])
    if fault in {"wrong_source","wrong_header","wrong_page","wrong_note_page"}:
        import hashlib
        ledger["draft_sha256"] = hashlib.sha256(enc(draft)).hexdigest()
    with pytest.raises(ValueError):
        build_candidate(enc(draft), enc(ledger), **args)


def test_deterministic(scenario):
    draft, ledger, args = scenario
    assert build_candidate(enc(draft), enc(ledger), **args) == build_candidate(enc(draft), enc(ledger), **args)
