"""Read-only Day-5 baseline / append-only guard. No index creation or approval.

All input paths are explicit. Never use historical counts as a verified runtime.
The report contains only IDs, counts and digests, not PDF or chunk text.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

from src.common.schemas import Chunk
from src.retrieval.corpus import chunks_fingerprint, evidence_fingerprint


# Dataset-specific scope pinned to BROTHER10-PUBLIC-v3 and the reviewed
# brochure column headers; do not infer coverage from the ten-model union.
BROCHURE_SCOPE = {
    "BRO-INKJET-T830": (
        frozenset({"DCP-T730DW", "DCP-T830DW", "MFC-T930DW"}),
        frozenset({"DCP-T236", "DCP-T436W", "DCP-T536DW", "MFC-T935DW"}),
    ),
    "BRO-LASER-L2805": (
        frozenset({"MFC-L2805DW"}), frozenset({"HL-L2400D"}),
    ),
}


def validate_input_combination(*, chunks, manifest, candidate, baseline_pin) -> None:
    """Reject incomplete verification requests before reading any input."""
    if (chunks is None) != (manifest is None):
        raise ValueError("chunks and manifest must be supplied together")
    if (candidate is None) != (baseline_pin is None):
        raise ValueError("candidate and independent baseline pin must be supplied together")
    if candidate is not None and (chunks is None or manifest is None):
        raise ValueError("candidate verification requires chunks and manifest")


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def catalog_by_id(catalog: dict) -> dict:
    docs = catalog["documents"]
    result = {d["document_id"]: d for d in docs}
    if not docs or len(result) != len(docs):
        raise ValueError("duplicate or empty document catalog")
    for doc in docs:
        models = doc["target_models"]
        if not models or len(set(models)) != len(models) or set(models) & set(doc.get("out_of_scope_models", [])):
            raise ValueError("invalid model scope")
    return result


def validate_catalog(active: dict, draft: dict, notice: dict) -> tuple[dict, dict]:
    old, all_docs = catalog_by_id(active), catalog_by_id(draft)
    if len(old) != 4 or any(k.startswith("BRO-") for k in old):
        raise ValueError("expected existing four-document baseline")
    if any(all_docs.get(k) != d for k, d in old.items()):
        raise ValueError("existing metadata changed")
    added = {k: d for k, d in all_docs.items() if k not in old}
    if set(added) != set(BROCHURE_SCOPE) or any(d.get("kind") != "brochure" for d in added.values()):
        raise ValueError("expected two official brochure documents")
    for doc_id, (targets, excluded) in BROCHURE_SCOPE.items():
        doc = added[doc_id]
        if set(doc["target_models"]) != targets or set(doc.get("out_of_scope_models", [])) != excluded:
            raise ValueError(f"brochure model scope mismatch: {doc_id}")
    if notice.get("dataset") != "BROTHER10-PUBLIC-v3" or set(notice["documents"]) != set(all_docs):
        raise ValueError("official document set mismatch")
    old_models = {m for d in old.values() for m in d["target_models"]}
    for doc_id, doc in all_docs.items():
        official = notice["documents"][doc_id]
        if any(doc.get(k) != official[k] for k in ("sha256", "pages")):
            raise ValueError("official source mismatch")
        if "url" in official and doc["source_url"] != official["url"]:
            raise ValueError("official URL mismatch")
        if "bytes" in official and "bytes" in doc and doc["bytes"] != official["bytes"]:
            raise ValueError("official byte count mismatch")
        if not set(doc["target_models"]) <= old_models:
            raise ValueError("new model outside baseline")
    return old, added


def verify_pdf_files(docs: dict, notice: dict, paths: dict[str, Path]) -> dict:
    import pymupdf

    if set(paths) - set(docs):
        raise ValueError("unexpected PDF path")
    report = {}
    for doc_id, doc in docs.items():
        path = paths.get(doc_id)
        if path is None or not path.is_file():
            report[doc_id] = {"state": "missing"}
            continue
        raw = path.read_bytes()
        sha = digest(raw)
        if sha != doc["sha256"]:
            raise ValueError(f"PDF hash mismatch: {doc_id}")
        with pymupdf.open(stream=raw, filetype="pdf") as pdf:
            pages = pdf.page_count
        expected = notice["documents"][doc_id]
        if pages != doc["pages"] or ("bytes" in expected and len(raw) != expected["bytes"]):
            raise ValueError(f"PDF length mismatch: {doc_id}")
        report[doc_id] = {"state": "verified", "sha256": sha, "pages": pages, "bytes": len(raw)}
    return report


def read_records(raw: bytes, docs: dict) -> list[Chunk]:
    chunks = []
    seen = set()
    for line in raw.splitlines():
        if not line.strip():
            raise ValueError("blank chunk line")
        c = Chunk.model_validate_json(line)
        d = docs.get(c.document_id)
        if (d is None or c.chunk_id in seen or not c.applicable_models
                or not set(c.applicable_models) <= set(d["target_models"])
                or not 1 <= c.pdf_page <= (c.pdf_page_end or c.pdf_page) <= d["pages"]
                or c.source_url != d["source_url"] or c.version != d["version"]):
            raise ValueError("chunk identity, source, scope or page mismatch")
        seen.add(c.chunk_id)
        chunks.append(c)
    if not chunks:
        raise ValueError("empty corpus")
    return chunks


def capture_baseline(raw: bytes, manifest_raw: bytes, docs: dict, *, expected_count: int) -> dict:
    """Check actual exported files, not remote DB connectivity or index contents."""
    chunks = read_records(raw, docs)
    manifest = json.loads(manifest_raw)
    counts = dict(Counter(c.document_id for c in chunks))
    fp = chunks_fingerprint(chunks)
    if (type(expected_count) is not int or expected_count != len(chunks)
            or manifest.get("chunks") != len(chunks) or manifest.get("fingerprint") != fp
            or manifest.get("by_document") != counts or set(counts) != set(docs)
            or manifest.get("embedding_model") != "text-embedding-3-small"):
        raise ValueError("baseline manifest mismatch")
    return {"chunks": len(chunks), "by_document": counts, "chunks_sha256": digest(raw),
            "manifest_sha256": digest(manifest_raw), "corpus_fingerprint": fp,
            "evidence_fingerprint": evidence_fingerprint(chunks, {k: d["sha256"] for k, d in docs.items()})}


def verify_pinned_baseline_export(raw: bytes, docs: dict, pin: dict, *, expected_count: int) -> dict:
    """Verify independently pinned export when the historical index manifest is absent.

    This does NOT verify the historical index manifest or physical index.
    """
    chunks = read_records(raw, docs)
    actual = {"chunks": len(chunks), "by_document": dict(Counter(c.document_id for c in chunks)),
              "chunks_sha256": digest(raw), "corpus_fingerprint": chunks_fingerprint(chunks),
              "evidence_fingerprint": evidence_fingerprint(chunks, {k:d["sha256"] for k,d in docs.items()})}
    if (len(chunks) != expected_count or set(actual["by_document"]) != set(docs)
            or set(pin) != {*actual, "manifest_sha256"}
            or any(pin[k] != v for k,v in actual.items())
            or not isinstance(pin["manifest_sha256"],str) or len(pin["manifest_sha256"]) != 64
            or any(c not in "0123456789abcdef" for c in pin["manifest_sha256"])):
        raise ValueError("baseline export pin mismatch")
    return dict(pin)


def check_append_only(baseline_raw: bytes, candidate_raw: bytes, baseline_pin: dict,
                      old: dict, added: dict) -> dict:
    """Compare against the separately captured baseline; no re-chunking old PDFs."""
    if digest(baseline_raw) != baseline_pin["chunks_sha256"]:
        raise ValueError("baseline export differs from pin")
    original = read_records(baseline_raw, old)
    if (len(original) != baseline_pin["chunks"]
            or chunks_fingerprint(original) != baseline_pin["corpus_fingerprint"]
            or evidence_fingerprint(original, {k: d["sha256"] for k, d in old.items()}) != baseline_pin["evidence_fingerprint"]):
        raise ValueError("baseline corpus differs from pin")
    # Exact JSONL records preserve every old field, including unknown metadata.
    original_lines, candidate_lines = baseline_raw.splitlines(), candidate_raw.splitlines()
    if candidate_lines[:len(original_lines)] != original_lines:
        raise ValueError("existing chunk records changed or reordered")
    candidate = read_records(candidate_raw, old | added)
    new = candidate[len(original):]
    if {c.document_id for c in new} != set(added):
        raise ValueError("new records must cover only the two brochures")
    return {"existing_unchanged": len(original), "added": len(new),
            "by_document": dict(Counter(c.document_id for c in candidate)),
            "candidate_sha256": digest(candidate_raw), "corpus_fingerprint": chunks_fingerprint(candidate),
            "evidence_fingerprint": evidence_fingerprint(candidate, {k: d["sha256"] for k, d in (old | added).items()})}


def main() -> int:
    import argparse

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--active", type=Path, required=True)
    p.add_argument("--draft", type=Path, required=True)
    p.add_argument("--notice", type=Path, required=True)
    p.add_argument("--raw-dir", type=Path, required=True)
    p.add_argument("--chunks", type=Path)
    p.add_argument("--manifest", type=Path)
    p.add_argument("--expected-count", type=int, default=1836)
    p.add_argument("--candidate", type=Path)
    p.add_argument("--baseline-pin", type=Path)
    args = p.parse_args()
    try:
        validate_input_combination(chunks=args.chunks, manifest=args.manifest,
                                   candidate=args.candidate, baseline_pin=args.baseline_pin)
    except ValueError as exc:
        p.error(str(exc))
    active, draft, notice = (json.loads(f.read_bytes()) for f in (args.active, args.draft, args.notice))
    old, added = validate_catalog(active, draft, notice)
    docs = old | added
    pdfs = verify_pdf_files(docs, notice, {k: args.raw_dir / Path(d["local_file"]).name for k, d in docs.items()})
    report = {"pdfs": pdfs, "catalog": "matched", "state": "HOLD", "production_enabled": False}
    if all(x["state"] == "verified" for x in pdfs.values()) and args.chunks and args.manifest:
        raw = args.chunks.read_bytes()
        report["baseline"] = capture_baseline(raw, args.manifest.read_bytes(), old, expected_count=args.expected_count)
        report["state"] = "baseline_files_verified"
        if args.candidate:
            pin = json.loads(args.baseline_pin.read_bytes())["baseline"]
            if pin != report["baseline"]:
                raise ValueError("baseline pin mismatch")
            report["append_only"] = check_append_only(raw, args.candidate.read_bytes(), pin, old, added)
            report["state"] = "append_only_files_verified"
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 2 if report["state"] == "HOLD" else 0


if __name__ == "__main__":
    raise SystemExit(main())
