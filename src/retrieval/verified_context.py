"""Opt-in conditional evidence packing against a pinned, reviewed local corpus.

Prepare once from a source-reviewed artifact and an independently pinned full
fingerprint. Runtime has no evaluation labels and makes no extra search/API call.
This is an integration candidate; production activation remains separate.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType

from src.common.schemas import Chunk
from src.retrieval.context_packing import PackRequirement, PackResult, pack_context
from src.retrieval.corpus import chunks_fingerprint, evidence_fingerprint
from src.retrieval.reviewed_structure import resolve_conditional, reviewed_records
from src.retrieval.structure import StructureRecord


@dataclass(frozen=True)
class VerifiedContextBundle:
    lookup: Mapping[str, Chunk]
    records: tuple[StructureRecord, ...]
    reviewed_root_ids: frozenset[str]
    fingerprint: str
    chunk_digests: Mapping[str, str]


@dataclass(frozen=True)
class VerifiedPacking:
    pack: PackResult
    structural_additions: tuple[dict, ...] = ()
    structure_evidence_fingerprint: str | None = None


def prepare_bundle(chunks: Sequence[Chunk], structure: dict, review: dict,
                   source_hashes: Mapping[str, str], *, expected_fingerprint: str) -> VerifiedContextBundle:
    """Reject stale data; expected_fingerprint must be pinned independently of loaded files."""
    if not isinstance(expected_fingerprint, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_fingerprint):
        raise ValueError("a full trusted evidence fingerprint is required")
    if ({c.document_id for c in chunks} - set(source_hashes)
            or any(not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                   for digest in source_hashes.values())):
        raise ValueError("missing or invalid source hashes")
    if structure.get("chunks_fingerprint") != chunks_fingerprint(chunks):
        raise ValueError("structure corpus fingerprint mismatch")
    actual = evidence_fingerprint(chunks, source_hashes, structure={"structure": structure, "review": review})
    if actual != expected_fingerprint:
        raise ValueError("reviewed evidence fingerprint mismatch")
    lookup = {c.chunk_id: c.model_copy(deep=True) for c in chunks}
    if len(lookup) != len(chunks):
        raise ValueError("duplicate corpus chunk ID")
    records = reviewed_records(structure, review, dict(source_hashes))
    # Convert JSON-loaded lists to immutable tuples; retain original source identity.
    records = tuple(replace(r, applicable_models=tuple(r.applicable_models), item_path=tuple(r.item_path),
                            source_pages=tuple(r.source_pages), linked_record_ids=tuple(r.linked_record_ids))
                    for r in records)
    approved = frozenset(row["root"] for row in review["relations"])
    digests = {cid: _chunk_digest(chunk) for cid, chunk in lookup.items()}
    return VerifiedContextBundle(MappingProxyType(lookup), records, approved, actual, MappingProxyType(digests))


def _chunk_digest(chunk: Chunk) -> str:
    return hashlib.sha256(chunk.model_dump_json().encode()).hexdigest()


def pack_verified_conditional(bundle: VerifiedContextBundle, ranked_ids: Sequence[str],
                              baseline_ids: Sequence[str], *, requirements: Sequence[PackRequirement],
                              limit: int, token_budget: int, estimate_tokens: Callable[[tuple[str, ...]], int],
                              max_external_chunks: int = 0, citation_limit: int = 5) -> VerifiedPacking:
    """Protect exact reviewed row/footnote groups or retain the existing selection."""
    if type(citation_limit) is not int or not 1 <= citation_limit <= 5:
        raise ValueError("invalid citation limit")
    options = dict(limit=limit, token_budget=token_budget, estimate_tokens=estimate_tokens)
    lookup = bundle.lookup

    def fallback(reason):
        base = pack_context(ranked_ids, baseline_ids, lookup, requirements=requirements, link=None, **options)
        return VerifiedPacking(replace(base, reason=reason))

    if not requirements or any(cid not in lookup for cid in (*ranked_ids, *baseline_ids)):
        return fallback("missing_context_or_requirements")
    if not set(baseline_ids) <= set(ranked_ids):
        return fallback("baseline_outside_ranked_pool")
    linked, proved = resolve_conditional(requirements, bundle.records, ranked_ids, bundle.reviewed_root_ids,
                                         max_external_chunks=max_external_chunks)
    if linked.state != "candidate":
        return fallback(linked.reason)
    if any(cid not in lookup or _chunk_digest(lookup[cid]) != bundle.chunk_digests.get(cid)
           for cid in set((*baseline_ids, *linked.chunk_ids))):
        return fallback("prepared_chunk_changed")
    packed = pack_context(ranked_ids, baseline_ids, lookup, requirements=proved, link=linked, **options)
    if packed.state != "packed":
        return VerifiedPacking(packed)
    protected = set(packed.protected_ids)
    by_id = {r.record_id: r for r in linked.records}
    # The public citation emits the start page, not the complete page range.
    # Do not claim an exact required source page if only the range contains it.
    if any(r.parent_chunk_id in protected and tuple(r.source_pages) != (lookup[r.parent_chunk_id].pdf_page,)
           for r in linked.records):
        return fallback("required_source_page_not_citable")
    pages = {(lookup[cid].document_id, lookup[cid].pdf_page) for cid in protected}
    if len(pages) > citation_limit:
        return fallback("required_citation_budget")
    external = set(packed.chunk_ids) - set(ranked_ids)
    proofs = []
    for root in linked.records:
        if (root.record_id not in bundle.reviewed_root_ids or root.parent_chunk_id not in protected
                or root.parent_chunk_id not in ranked_ids):
            continue
        for target_id in root.linked_record_ids:
            target = by_id.get(target_id)
            if target is not None and target.parent_chunk_id in external and target.parent_chunk_id in protected:
                proofs.append({"root_chunk_id": root.parent_chunk_id, "target_chunk_id": target.parent_chunk_id,
                               "root_record_id": root.record_id, "target_record_id": target.record_id})
    if {p["target_chunk_id"] for p in proofs} != external:
        return fallback("external_evidence_not_proved")
    return VerifiedPacking(packed, tuple(proofs), bundle.fingerprint)
