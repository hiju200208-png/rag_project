"""Build a private append-only brochure chunk candidate after explicit review.

Not a production corpus, semantic approval, or a runtime structure bundle.
No API calls, database writes, or replacement of existing exports.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from src.common.schemas import Chunk
from src.data.day5_baseline import (
    capture_baseline, check_append_only, validate_catalog, verify_pdf_files, verify_pinned_baseline_export,
)
from src.data.day5_review_gate import report
from src.data.day5_brochure_layout import extract_document
from src.data.day5_brochure_facts import build_draft


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _id(doc: str, page: int, role: str, identity: str) -> str:
    return f"{doc}#p{page}#bro-{role}-{sha(identity.encode())[:24]}"


def _spans(row: dict, page: int) -> None:
    spans = row["source_spans"]
    if not spans:
        raise ValueError("missing source spans")
    for s in spans:
        bbox = s["bbox_pt"]
        if (s["pdf_page"] != page or type(s["span_index"]) is not int or s["span_index"] < 0
                or len(bbox) != 4 or not bbox[0] <= bbox[2] or not bbox[1] <= bbox[3]
                or not isinstance(s["text"], str)):
            raise ValueError("invalid source span")


def _chunk(doc, model, page, cid, section, text, kind):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("empty source text")
    if model not in doc["target_models"] or not 1 <= page <= doc["pages"]:
        raise ValueError("invalid document/model/page")
    return Chunk(chunk_id=cid, document_id=doc["document_id"],
                 applicable_models=[model], source_url=doc["source_url"],
                 title=doc["title"], section=section, pdf_page=page,
                 version=doc["version"], collected_at=doc["collected_at"],
                 product_line=doc["product_line"], chunk_type=kind, text=text)


def build_candidate(draft_raw, ledger_raw, *, active, draft_catalog, notice,
                    baseline_raw, manifest_raw, baseline_pin, expected_count=1836, allow_missing_manifest=False):
    old, added = validate_catalog(active, draft_catalog, notice)
    if manifest_raw is None and allow_missing_manifest:
        baseline = verify_pinned_baseline_export(baseline_raw,old,baseline_pin,expected_count=expected_count)
    else:
        if manifest_raw is None:
            raise ValueError("historical manifest required")
        baseline = capture_baseline(baseline_raw, manifest_raw, old, expected_count=expected_count)
    if baseline != baseline_pin:
        raise ValueError("independent baseline pin mismatch")
    draft = json.loads(draft_raw)
    ledger = json.loads(ledger_raw)
    review = report(draft_raw, ledger)
    if review["state"] != "ledger_complete" or not review["reviewed_atom_candidates"]:
        raise ValueError("complete explicit review ledger required")
    if draft["source_hashes"] != {k: d["sha256"] for k, d in added.items()}:
        raise ValueError("fact draft source hash mismatch")
    cells = {c["candidate_id"]: c for c in draft["cells"]}
    notes = {n["note_id"]: n for n in draft["notes"]}
    rows, links, note_chunks = [], [], {}
    for r in sorted(ledger["reviews"], key=lambda x: x["candidate_id"]):
        c = cells[r["candidate_id"]]
        did, model, page = c["document_id"], c["model"], c["pdf_page"]
        doc = added.get(did)
        if (doc is None or model not in doc["target_models"] or model not in c["header_models"]
                or type(page) is not int or not 1 <= page <= doc["pages"]):
            raise ValueError("candidate document/model/page mismatch")
        if r["decision"] != "reviewed":
            continue
        _spans(c, page)
        raw_value, path = c["value_text_raw"], c["item_path_raw"]
        if (not isinstance(raw_value, str) or not raw_value.strip()
                or not path or any(not isinstance(x, str) or not x.strip() for x in path)):
            raise ValueError("missing original cell value or path")
        section = " > ".join(path)
        cid = _id(did, page, "cell", c["candidate_id"])
        # Index source cell text, NOT normalized reviewer values as source quotes.
        rows.append(_chunk(doc, model, page, cid, section,
                           " / ".join(path) + "\n" + raw_value, "table_row"))
        for i, atom in enumerate(r["atoms"]):
            attached = []
            for nid in sorted(atom["note_ids"]):
                n = notes[nid]
                np = n["pdf_page"]
                if (n["document_id"] != did or type(np) is not int or not 1 <= np <= doc["pages"]):
                    raise ValueError("note source mismatch")
                _spans(n, np)
                key = (did, model, nid)
                if key not in note_chunks:
                    ncid = _id(did, np, "note", model + "|" + nid)
                    note_chunks[key] = _chunk(doc, model, np, ncid,
                                               "각주 > " + n["scope"], n["text"], "footnote")
                attached.append({"note_id": nid, "chunk_id": note_chunks[key].chunk_id,
                                 "pdf_page": np, "source_spans": n["source_spans"]})
            links.append({"atom_id": f"{c['candidate_id']}:a{i+1}", "candidate_id": c["candidate_id"],
                          "document_id": did, "model": model, "pdf_page": page,
                          "anchor_chunk_id": cid, "source_spans": c["source_spans"],
                          "atom": atom, "notes": attached, "reviewer": r["reviewer"],
                          "review_reason": r["reason"], "verified": False})
    rows.extend(note_chunks[k] for k in sorted(note_chunks))
    payload = b"".join((c.model_dump_json()+"\n").encode() for c in rows)
    combined = baseline_raw + (b"" if baseline_raw.endswith(b"\n") else b"\n") + payload
    checked = check_append_only(baseline_raw, combined, baseline_pin, old, added)
    sidecar = {"schema": "day5-brochure-chunk-candidate-v1", "production_enabled": False,
               "semantic_approval": False, "draft_sha256": sha(draft_raw),
               "ledger_sha256": sha(ledger_raw), "source_hashes": draft["source_hashes"],
               "baseline": baseline, "append_only": checked, "review": review,
               "atom_bindings": links}
    return combined, sidecar


def verify_source_chain(layout_raw, regions_raw, facts_raw, *, docs, paths):
    """Re-extract from hash-checked original bytes, then rebuild fact candidates.
    Compare canonical JSON, including geometry, text and note linkage. No
    independent semantic approval is implied by reproducible extraction.
    """
    layout = json.loads(layout_raw)
    if layout.get("schema") != "day5-brochure-layout-draft" or layout.get("production_enabled") is not False:
        raise ValueError("invalid layout input")
    ids = [d["document_id"] for d in layout["documents"]]
    if len(ids) != len(set(ids)) or set(ids) != set(docs):
        raise ValueError("layout document set mismatch")
    for d in layout["documents"]:
        actual = extract_document(paths[d["document_id"]], docs[d["document_id"]])
        # PyMuPDF returns tuples in memory and arrays on disk.
        if json.loads(json.dumps(actual, ensure_ascii=False)) != d:
            raise ValueError("layout does not reproduce original PDF")
    expected = build_draft(layout, json.loads(regions_raw))
    expected["layout_sha256"] = sha(layout_raw)
    actual = json.loads(facts_raw)
    # Pre-coverage exports must be regenerated, rather than silently trusting
    # that skipped rows were accounted for.
    if actual != expected:
        raise ValueError("facts do not reproduce source layout and note regions")
    return {"layout_sha256": sha(layout_raw), "regions_sha256": sha(regions_raw),
            "facts_sha256": sha(facts_raw)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("facts", "layout", "regions", "ledger", "active", "catalog", "notice", "raw-dir",
                 "baseline", "manifest", "baseline-pin", "output-dir"):
        p.add_argument("--"+name, type=Path, required=True)
    a = p.parse_args()
    load = lambda path: json.loads(path.read_bytes())
    active, catalog, notice = load(a.active), load(a.catalog), load(a.notice)
    old, added = validate_catalog(active, catalog, notice)
    docs = old | added
    pdfs = verify_pdf_files(docs, notice, {
        k: a.raw_dir / Path(d["local_file"]).name for k, d in docs.items()})
    if not all(x["state"] == "verified" for x in pdfs.values()):
        raise ValueError("all six original PDFs required")
    facts_raw = a.facts.read_bytes()
    provenance = verify_source_chain(a.layout.read_bytes(), a.regions.read_bytes(), facts_raw,
        docs=added, paths={k: a.raw_dir / Path(d["local_file"]).name for k,d in added.items()})
    combined, sidecar = build_candidate(
        facts_raw, a.ledger.read_bytes(), active=active, draft_catalog=catalog,
        notice=notice, baseline_raw=a.baseline.read_bytes(), manifest_raw=a.manifest.read_bytes(),
        baseline_pin=load(a.baseline_pin)["baseline"])
    for did, d in added.items():
        covered = {a["model"] for a in sidecar["atom_bindings"] if a["document_id"] == did}
        if covered != set(d["target_models"]):
            raise ValueError("reviewed model coverage missing: " + did)
    sidecar["source_chain"] = provenance
    # Never overwrite a previous export or use the normal corpus filename.
    a.output_dir.mkdir(parents=True, exist_ok=False)
    with (a.output_dir / "chunks.candidate.jsonl").open("xb") as f:
        f.write(combined)
    with (a.output_dir / "atom_bindings.candidate.json").open("x", encoding="utf-8") as f:
        json.dump(sidecar, f, ensure_ascii=False, indent=2)
    print(json.dumps({"state": "candidate_only", "production_enabled": False,
                      "append_only": sidecar["append_only"],
                      "atomic_candidates": len(sidecar["atom_bindings"])}))


if __name__ == "__main__":
    main()
