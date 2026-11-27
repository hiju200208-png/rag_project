"""Convert private candidate bindings into a disabled, loader-validated draft.

This step does not turn review ledger decisions into approved facts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from src.common.schemas import Chunk
from src.retrieval.corpus import chunks_fingerprint, evidence_fingerprint
from src.retrieval.structure_loader import validate_bundle


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _span(s, role):
    return {"pdf_page": s["pdf_page"], "role": role,
            "locator": f"pdf-text-span:{s['span_index']}", "bbox_pt": s["bbox_pt"]}


def build_draft_bundle(chunk_bytes, binding_bytes, catalog):
    sidecar = json.loads(binding_bytes)
    if (sidecar["schema"] != "day5-brochure-chunk-candidate-v1"
            or sidecar["production_enabled"] is not False
            or sidecar["semantic_approval"] is not False):
        raise ValueError("expected unapproved candidate")
    docs = {d["document_id"]: d for d in catalog["documents"]}
    if len(docs) != len(catalog["documents"]):
        raise ValueError("duplicate document")
    hashes = {d: v["sha256"] for d, v in docs.items()}
    if sidecar["source_hashes"] != {d: h for d,h in hashes.items() if d.startswith("BRO-")}:
        raise ValueError("source hash mismatch")
    chunks = [Chunk.model_validate_json(line) for line in chunk_bytes.splitlines()]
    by_id = {c.chunk_id: c for c in chunks}
    if not chunks or len(by_id) != len(chunks) or {c.document_id for c in chunks} != set(docs):
        raise ValueError("invalid corpus")
    fp = chunks_fingerprint(chunks)
    pin = sidecar["append_only"]
    if (pin["candidate_sha256"] != sha(chunk_bytes) or pin["corpus_fingerprint"] != fp
            or pin["evidence_fingerprint"] != evidence_fingerprint(chunks, hashes)):
        raise ValueError("candidate corpus pin mismatch")

    def anchor(cid, doc, model, page, kind):
        c = by_id.get(cid)
        if (c is None or c.document_id != doc or c.applicable_models != [model]
                or c.pdf_page != page or c.chunk_type != kind or not doc.startswith("BRO-")):
            raise ValueError("anchor provenance mismatch")
        return c

    records, edges, seen = [], [], set()
    for binding in sidecar["atom_bindings"]:
        rid = binding["atom_id"]
        if binding["verified"] is not False or rid in seen:
            raise ValueError("unexpected approval or duplicate atom")
        seen.add(rid)
        doc, model, page = binding["document_id"], binding["model"], binding["pdf_page"]
        root = anchor(binding["anchor_chunk_id"], doc, model, page, "table_row")
        atom = binding["atom"]
        item = atom["item"].strip()
        value = atom["value"].strip()
        if not item or not value:
            raise ValueError("missing atomic item or value")
        path = [item]
        scope = rid
        root_spans = [_span(s,"cell") for s in binding["source_spans"]]
        root_record = {"record_id": rid, "document_id": doc, "scope_id": scope,
                       "applicable_models": [model], "content_type": "table_cell",
                       "item_path": path, "anchor_chunk_ids": [root.chunk_id],
                       "source_pages": [page], "source_spans": root_spans,
                       "evidence_text": root.text, "evidence_origin": "existing_text",
                       "verified": False, "review_status": "pending",
                       "value_text": " ".join(filter(None, [atom["qualifier"].strip(), value])),
                       "unit": atom["unit"].strip() or None,
                       "condition_text": atom["condition"].strip() or None,
                       "required_relations": []}
        records.append(root_record)
        actual_notes = [n["note_id"] for n in binding["notes"]]
        if len(set(actual_notes)) != len(actual_notes) or set(actual_notes) != set(atom["note_ids"]):
            raise ValueError("note binding mismatch")
        for note in binding["notes"]:
            nid = note["note_id"]
            label = nid.rsplit(":",1)[-1]
            nrid = rid + ":note:" + sha(nid.encode())[:24]
            if nrid in seen or not label:
                raise ValueError("duplicate or empty note")
            seen.add(nrid)
            np = note["pdf_page"]
            nc = anchor(note["chunk_id"], doc, model, np, "footnote")
            nspans = [_span(s,"footnote") for s in note["source_spans"]]
            root_record["required_relations"].append("has_footnote:"+label)
            records.append({"record_id": nrid, "document_id": doc, "scope_id": scope,
                            "applicable_models": [model], "content_type": "footnote",
                            "item_path": path, "anchor_chunk_ids": [nc.chunk_id],
                            "source_pages": [np], "source_spans": nspans,
                            "evidence_text": nc.text, "evidence_origin": "existing_text",
                            "verified": False, "review_status": "pending", "footnote_label": label})
            edges.append({"from_record_id": rid, "to_record_id": nrid,
                          "relation_type": "has_footnote", "applicable_models": [model],
                          "source_spans": root_spans + nspans,
                          "verified": False, "review_status": "pending"})
    if not records:
        raise ValueError("no draft records")
    bundle = {"schema_version": "0.1-draft", "production_enabled": False,
              "corpus_fingerprint": fp, "chunks_sha256": sha(chunk_bytes),
              "documents": {d: {"sha256": v["sha256"], "pages": v["pages"]} for d,v in docs.items()},
              "records": records, "edges": edges,
              "candidate_bindings_sha256": sha(binding_bytes)}
    raw = json.dumps(bundle, ensure_ascii=False, sort_keys=True).encode()
    checked = validate_bundle(raw, chunks, corpus_fingerprint=fp,
                              chunks_sha256=sha(chunk_bytes), documents=docs)
    if checked.state != "disabled" or checked.reason != "draft_schema":
        raise ValueError("draft structure rejected: " + checked.reason)
    return bundle


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("chunks", "bindings", "catalog", "output"):
        p.add_argument("--"+name, type=Path, required=True)
    a = p.parse_args()
    result = build_draft_bundle(a.chunks.read_bytes(), a.bindings.read_bytes(),
                                json.loads(a.catalog.read_bytes()))
    with a.output.open("x", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, sort_keys=True)
    print(json.dumps({"state":"draft_only", "records":len(result["records"]),
                      "edges":len(result["edges"]), "production_enabled":False}))


if __name__ == "__main__":
    main()
