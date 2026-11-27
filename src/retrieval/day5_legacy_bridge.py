"""Offline compatibility for independently pinned Day-4 evidence on v3.

Never repin the old review, promote brochure facts, or enable runtime flags.
Only an exact old corpus prefix and independently pinned v3 corpus can coexist.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from collections.abc import Collection, Mapping, Sequence

from src.common.schemas import Chunk
from src.data.day5_baseline import capture_baseline, check_append_only, read_records, validate_catalog, verify_pinned_baseline_export
from src.retrieval.context_packing import PackRequirement
from src.retrieval.verified_context import (
    VerifiedContextBundle, VerifiedPacking, prepare_bundle, pack_verified_conditional,
)


@dataclass(frozen=True)
class LegacyBridge:
    legacy: VerifiedContextBundle
    legacy_documents: frozenset[str]
    v3_corpus_fingerprint: str
    v3_evidence_fingerprint: str
    v3_chunks_sha256: str


def prepare_legacy_bridge(*, baseline_raw: bytes, enriched_raw: bytes, manifest_raw: bytes,
                          baseline_pin: dict, active: dict, catalog: dict, notice: dict,
                          structure: dict, review: dict, source_hashes: Mapping[str, str],
                          expected_legacy_evidence: str, expected_v3_corpus: str,
                          expected_v3_evidence: str, expected_v3_chunks_sha256: str,
                          expected_count: int = 1836, allow_missing_manifest: bool = False,
                          allow_lf_normalization: bool = False) -> LegacyBridge:
    """Keep the approved v2 bundle intact; verify v3 separately.

    All expected pins and source hashes must come from an independently
    authorized source. This function cannot establish semantic approval.
    The v3 evidence digest is for corpus provenance, not a reviewed structure.
    """
    old, added = validate_catalog(active, catalog, notice)
    docs = old | added
    if dict(source_hashes) != {k:v["sha256"] for k,v in docs.items()}:
        raise ValueError("source hash set or value mismatch")
    if manifest_raw is None and allow_missing_manifest:
        verify_pinned_baseline_export(baseline_raw,old,baseline_pin,expected_count=expected_count)
    elif manifest_raw is None or capture_baseline(baseline_raw, manifest_raw, old, expected_count=expected_count) != baseline_pin:
        raise ValueError("baseline pin mismatch")
    prefix = baseline_raw + (b"" if baseline_raw.endswith(b"\n") else b"\n")
    if (not enriched_raw.startswith(prefix) and
            (not allow_lf_normalization or not enriched_raw.startswith(prefix.replace(b"\r\n",b"\n")))):
        raise ValueError("old corpus byte prefix changed")
    checked = check_append_only(baseline_raw, enriched_raw, baseline_pin, old, added)
    for field, expected in (("corpus_fingerprint", expected_v3_corpus),
                            ("evidence_fingerprint", expected_v3_evidence),
                            ("candidate_sha256", expected_v3_chunks_sha256)):
        if not isinstance(expected,str) or not re.fullmatch(r"[0-9a-f]{64}",expected) or checked[field] != expected:
            raise ValueError("independent v3 pin mismatch: "+field)
    old_chunks = read_records(baseline_raw,old)
    legacy = prepare_bundle(old_chunks,structure,review,{k:source_hashes[k] for k in old},
                            expected_fingerprint=expected_legacy_evidence)
    by_record = {r.record_id:r for r in legacy.records}
    for r in legacy.records:
        c = legacy.lookup.get(r.parent_chunk_id)
        if (c is None or r.document_id not in old or r.document_id != c.document_id
                or not r.applicable_models or not set(r.applicable_models) <= set(c.applicable_models)
                or not r.source_pages or not all(type(p) is int and c.pdf_page <= p <= (c.pdf_page_end or c.pdf_page)
                                                for p in r.source_pages)
                or any(l not in by_record or by_record[l].document_id != r.document_id for l in r.linked_record_ids)):
            raise ValueError("legacy record scope, page or anchor mismatch")
    return LegacyBridge(legacy,frozenset(old),checked["corpus_fingerprint"],
                        checked["evidence_fingerprint"],checked["candidate_sha256"])


def pack_legacy_scoped(bridge: LegacyBridge, *, ranked: Sequence[Chunk], baseline: Sequence[Chunk],
                       allowed_document_ids: Collection[str], requirements: Sequence[PackRequirement],
                       limit: int, token_budget: int, estimate_tokens,
                       max_external_chunks: int = 0, citation_limit: int = 5) -> VerifiedPacking | None:
    """Return an old approved candidate only for a separately resolved legacy scope.

    Caller must establish that every requirement has this explicit source scope.
    Mixed/new/unresolved scope returns None; the caller keeps its original
    baseline and handles other requirements separately. No filtering away BRO
    hits, no certification of their content, no reordering on failed checks.
    """
    allowed = set(allowed_document_ids)
    if not allowed or not allowed <= bridge.legacy_documents or not requirements or not ranked:
        return None
    lookup = bridge.legacy.lookup
    if any(c.document_id not in allowed or c.chunk_id not in lookup or c != lookup[c.chunk_id]
           for c in (*ranked,*baseline)):
        return None
    out = pack_verified_conditional(bridge.legacy,[c.chunk_id for c in ranked],
        [c.chunk_id for c in baseline],requirements=requirements,limit=limit,
        token_budget=token_budget,estimate_tokens=estimate_tokens,
        max_external_chunks=max_external_chunks,citation_limit=citation_limit)
    if out.pack.state != "packed" or any(cid not in lookup or lookup[cid].document_id not in allowed
                                        for cid in out.pack.chunk_ids):
        return None
    return out
