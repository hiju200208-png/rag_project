"""Day-5 offline specification-to-evidence adapter; no runtime activation."""
from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

from pydantic import ValidationError

from src.common.schemas import RequirementSource
from src.retrieval.corpus import ChunkStore, chunks_fingerprint
from src.retrieval.source_query import ScopedRequirement, _conditions
from src.retrieval.structure_engine import EvidenceGroup, find_structure_evidence
from src.retrieval.structure_loader import Bundle
from src.retrieval.structure_matching import FactRequirement


@dataclass(frozen=True)
class ReviewedSpecBinding:
    """Caller-reviewed mapping from query item/conditions to exact source fields.

    This is not an automatic label resolver or a new persisted schema. A binding
    must come from independent review; the adapter cannot prove that review.
    """
    item: str
    conditions: tuple[str, ...]
    fact: FactRequirement


@dataclass(frozen=True)
class SpecSelection:
    requirement_id: str
    state: str
    reason: str
    group: EvidenceGroup | None = None


def select_spec(scoped: ScopedRequirement, binding: ReviewedSpecBinding | None, *,
                bundle: Bundle, store: ChunkStore,
                ready_document_ids: Collection[str]) -> SpecSelection:
    """Match one atomic specification and its explicit relations offline.

    The existing loader does not yet authorize atomic v3 records. Synthetic
    reviewed bundles may exercise this interface; never enable them in runtime.
    """
    req = scoped.requirement
    rid = req.requirement_id

    def result(state, reason, group=None):
        return SpecSelection(rid, state, reason, group)

    try:
        source = RequirementSource.model_validate(scoped.source.model_dump())
    except ValidationError:
        return result("unresolved", "invalid_source_contract")
    if source.requirement_id != rid or source.source_policy == "unresolved" or source.allowed_document_ids is None:
        return result("unresolved", "source_scope_unresolved")
    docs = source.allowed_document_ids
    if not docs:
        return result("not_applicable", "no_official_applicable_document")
    ready = set(docs).intersection(ready_document_ids)
    if not ready or (source.source_policy == "explicit" and ready != set(docs)):
        return result("not_ready", "required_document_not_verified")
    if (not req.model or not req.item or not {"spec", "numeric_range"}.intersection(req.intents)):
        return result("unresolved", "not_atomic_specification")
    if binding is None:
        return result("unresolved", "reviewed_binding_required")
    fact = binding.fact
    if (binding.item != req.item or binding.conditions != req.conditions
            or fact.requirement_id != rid or fact.model != req.model
            or fact.document_id not in docs
            or bool(req.conditions) != bool(fact.condition_text)
            or (source.requested_unit is not None and source.requested_unit != fact.unit)):
        return result("unresolved", "binding_requirement_mismatch")
    # Reviewed spelling/path mapping is necessary, but must not swap a known
    # measurement axis (e.g. A4 and Letter) or silently add a default condition.
    query_axes = {k: set(v) for k, v in _conditions(" ".join(req.conditions)).items()}
    bound_axes = {k: set(v) for k, v in _conditions(fact.condition_text or "").items()}
    if query_axes != bound_axes:
        return result("unresolved", "measurement_axis_mismatch")
    if fact.document_id not in ready:
        return result("not_ready", "bound_document_not_verified")
    if (bundle.state != "validated" or bundle.production_enabled or not bundle.schema
            or bundle.schema == "v2" or "draft" in bundle.schema.casefold()):
        return result("not_ready", "atomic_structure_unavailable")
    if bundle.corpus_fingerprint != chunks_fingerprint(store.all()):
        return result("not_ready", "structure_corpus_mismatch")
    matched = find_structure_evidence(bundle, [fact], [])
    if matched.state != "candidate":
        return result("missing", matched.reason)
    group = matched.groups[0]
    if group.fact.content_type != "table_cell" or group.fact.unit != fact.unit:
        return result("missing", "not_exact_table_fact")
    # Verify actual anchor membership, scope, and page coverage, not just IDs.
    for record in group.records:
        if (record.document_id != fact.document_id or not record.source_pages
                or set(record.source_pages) != {s.pdf_page for s in record.source_spans}
                or any(p < 1 for p in record.source_pages)):
            return result("unresolved", "record_provenance_mismatch")
        pages = set()
        for cid in record.anchor_chunk_ids:
            if cid not in store:
                return result("not_ready", "missing_anchor")
            chunk = store.get(cid)
            if (chunk.document_id != record.document_id
                    or req.model not in chunk.applicable_models
                    or chunk.pdf_page < 1 or (chunk.pdf_page_end or chunk.pdf_page) < chunk.pdf_page):
                return result("unresolved", "anchor_scope_mismatch")
            pages.update(p for p in record.source_pages
                         if chunk.pdf_page <= p <= (chunk.pdf_page_end or chunk.pdf_page))
        if pages != set(record.source_pages):
            return result("unresolved", "anchor_page_mismatch")
    return result("candidate", "offline_spec_group_only", group)
