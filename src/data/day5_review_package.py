"""Verify a separately authorized semantic-review package. Never create approval."""
from __future__ import annotations

import json
import re

from src.common.schemas import Chunk
from src.data.day5_draft_bundle import build_draft_bundle, sha
from src.retrieval.corpus import ChunkStore, chunks_fingerprint
from src.retrieval.source_specs import EvidencePin, source_evidence_digest
from src.retrieval.structure_loader import validate_bundle


def _without_review(row):
    return {k:v for k,v in row.items() if k not in {
        "verified","review_status","reviewer","review_reason","review_reference"}}


def verify_review_package(*, manifest_raw, expected_manifest_sha256, chunk_bytes,
                          bindings_raw, draft_raw, reviewed_raw, registry_raw, catalog):
    """Check exact authorized bytes and the brochure draft-to-review boundary.

    Human reviewers must independently compare original PDF/legend/coverage and
    mapping semantics. No digest or Boolean here substitutes for that judgment.
    """
    if sha(manifest_raw)!=expected_manifest_sha256:
        raise ValueError("independent approval manifest digest mismatch")
    m=json.loads(manifest_raw)
    files={"chunks":chunk_bytes,"bindings":bindings_raw,"draft":draft_raw,
           "reviewed":reviewed_raw,"registry":registry_raw}
    if (m["schema"]!="day5-review-approval-v1" or m["production_enabled"] is not False
            or m["semantic_approval"] is not True or not m["reviewer"].strip()
            or not m["review_reference"].strip() or m["sha256"]!={k:sha(v) for k,v in files.items()}):
        raise ValueError("approval package mismatch")
    bindings=json.loads(bindings_raw)
    chain=bindings.get("source_chain",{})
    if (set(chain)!={"layout_sha256","regions_sha256","facts_sha256"}
            or any(not isinstance(v,str) or not re.fullmatch(r"[0-9a-f]{64}",v) for v in chain.values())
            or chain["facts_sha256"]!=bindings["draft_sha256"]
            or m["source_chain"]!=chain):
        raise ValueError("source chain approval mismatch")
    expected=build_draft_bundle(chunk_bytes,bindings_raw,catalog)
    if json.loads(draft_raw)!=expected:
        raise ValueError("draft does not reproduce bound candidate")
    reviewed=json.loads(reviewed_raw)
    if reviewed.get("schema_version")!="day5-atomic-reviewed-v1" or reviewed.get("review_reference")!=m["review_reference"]:
        raise ValueError("reviewed schema or reference mismatch")
    docs={d["document_id"]:d for d in catalog["documents"]}
    source_hashes={d:x["sha256"] for d,x in docs.items()}
    if m["source_hashes"]!=source_hashes:
        raise ValueError("approved source hashes mismatch")
    draft_ids={r["record_id"] for r in expected["records"]}
    actual_bro=[r for r in reviewed["records"] if r["document_id"].startswith("BRO-")]
    if (len(actual_bro)!=len(expected["records"])
            or {r["record_id"]:_without_review(r) for r in actual_bro}
               != {r["record_id"]:_without_review(r) for r in expected["records"]}):
        raise ValueError("reviewed brochure facts differ from draft; regenerate first")
    def edge_key(e):
        return (e["from_record_id"],e["to_record_id"],e["relation_type"],tuple(e["applicable_models"]))
    actual_edges=[e for e in reviewed["edges"] if e["from_record_id"] in draft_ids or e["to_record_id"] in draft_ids]
    if (len(actual_edges)!=len(expected["edges"])
            or {edge_key(e):_without_review(e) for e in actual_edges}
               !={edge_key(e):_without_review(e) for e in expected["edges"]}):
        raise ValueError("reviewed brochure relations differ from draft")
    chunks=[Chunk.model_validate_json(l) for l in chunk_bytes.splitlines()]
    fp=chunks_fingerprint(chunks)
    bundle=validate_bundle(reviewed_raw,chunks,corpus_fingerprint=fp,
        chunks_sha256=sha(chunk_bytes),documents=docs,
        trusted_structure_sha256=m["sha256"]["reviewed"],trusted_chunks_sha256=m["sha256"]["chunks"],
        trusted_corpus_fingerprint=m["corpus_fingerprint"])
    if bundle.state!="validated" or bundle.production_enabled:
        raise ValueError("reviewed bundle invalid: "+bundle.reason)
    store=ChunkStore(chunks)
    evidence=source_evidence_digest(store,bundle,source_hashes)
    reg=json.loads(registry_raw)
    if (m["evidence_fingerprint"]!=evidence or reg["schema"]!="day5-reviewed-mapping-v1"
            or reg["production_enabled"] is not False or reg["evidence_fingerprint"]!=evidence):
        raise ValueError("registry or evidence approval mismatch")
    return bundle,EvidencePin(source_hashes,evidence),m["sha256"]["registry"]
