"""Day-5 offline specification-to-evidence adapter; no runtime activation."""
from __future__ import annotations

import hmac
import re
from collections.abc import Collection, Mapping
from dataclasses import asdict, dataclass

from pydantic import ValidationError

from src.common.schemas import RequirementSource
from src.retrieval.corpus import ChunkStore, chunks_fingerprint, evidence_fingerprint
from src.retrieval.source_facets import explicit_support, normalized_condition, qualifier_gaps, unreviewed_facets
from src.retrieval.source_query import ScopedRequirement, _conditions, measurement_excluded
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
    covered_facets: tuple[str, ...] = ()


@dataclass(frozen=True)
class SpecSelection:
    requirement_id: str
    state: str
    reason: str
    group: EvidenceGroup | None = None
    missing_facets: tuple[str, ...] = ()


@dataclass(frozen=True)
class EvidencePin:
    """Expected digest and source hashes from an independently reviewed manifest.

    A computed digest is not authorization. Synthetic fixtures may create pins
    only for testing; runtime must obtain the expected value independently.
    """
    source_hashes: Mapping[str, str]
    expected_fingerprint: str


def source_evidence_digest(store: ChunkStore, bundle: Bundle,
                           source_hashes: Mapping[str, str]) -> str:
    """Reuse evidence-v1 digest, including citation metadata and structure."""
    hashes = dict(source_hashes)
    if set(hashes) != {c.document_id for c in store.all()} or not hashes or any(
            not isinstance(v, str) or not re.fullmatch(r"[0-9a-f]{64}", v) for v in hashes.values()):
        raise ValueError("invalid source hashes")
    structure = asdict(bundle)
    # Preserve pre-scope pins for legacy edges; non-null scopes are hashed.
    for edge in structure["edges"]:
        if edge.get("applies_to") is None:
            edge.pop("applies_to", None)
    return evidence_fingerprint(store.all(), hashes, structure=structure)


def _pin_matches(store: ChunkStore, bundle: Bundle, pin: EvidencePin | None) -> bool:
    if pin is None or not isinstance(pin.expected_fingerprint, str) or not re.fullmatch(
            r"[0-9a-f]{64}", pin.expected_fingerprint):
        return False
    try:
        return hmac.compare_digest(pin.expected_fingerprint,
                                   source_evidence_digest(store, bundle, pin.source_hashes))
    except (ValueError, TypeError, AttributeError):
        return False


def select_spec(scoped: ScopedRequirement, binding: ReviewedSpecBinding | None, *,
                bundle: Bundle, store: ChunkStore,
                ready_document_ids: Collection[str], pin: EvidencePin | None = None) -> SpecSelection:
    """Match one atomic specification and its explicit relations offline.

    A separately reviewed and independently pinned atomic bundle can exercise
    this offline interface. Draft or synthetic fixtures are not runtime approval.
    """
    req = scoped.requirement
    rid = req.requirement_id

    risks = tuple(dict.fromkeys((*scoped.unresolved_facets, *unreviewed_facets(req.clause))))

    def result(state, reason, group=None, missing_facets=()):
        return SpecSelection(rid, state, reason, group, tuple(dict.fromkeys((*risks, *missing_facets))))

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
    # Do not promote partially understood user conditions into verified facts.
    if risks and (binding is None or set(binding.covered_facets) != set(risks)
                  or any(x.partition(":")[0] not in {"media", "environment"} for x in risks)):
        return result("unresolved", "unreviewed_request_facets", missing_facets=risks)
    is_spec = bool({"spec", "numeric_range"}.intersection(req.intents))
    is_support = ("support" in req.intents and req.answer_type == "yes_no"
                  and bool(req.item and req.item.startswith("function:")) and not is_spec)
    if not req.model or not req.item or not (is_spec or is_support):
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
    # A keyword set alone cannot prove polarity. Excluded/negative condition
    # labels are deliberately unsupported, not automatically inverted.
    if (measurement_excluded(req.clause) or measurement_excluded(" ".join(req.conditions))
            or measurement_excluded(fact.condition_text or "")
            or re.search(r"제외|아닌|아니라|아니고|말고|빼고|미적용|미지원|"
                         r"\b(?:not|except|excluding|without)\b", fact.condition_text or "", re.I)):
        return result("unresolved", "measurement_polarity_unresolved")
    if query_axes != bound_axes:
        return result("unresolved", "measurement_axis_mismatch")
    if is_support and (fact.unit is not None or source.requested_unit is not None
                       or normalized_condition(" ".join(req.conditions)) != normalized_condition(fact.condition_text)):
        return result("unresolved", "support_condition_or_unit_mismatch")
    if fact.document_id not in ready:
        return result("not_ready", "bound_document_not_verified")
    if (bundle.state != "validated" or bundle.production_enabled or not bundle.schema
            or bundle.schema == "v2" or "draft" in bundle.schema.casefold()):
        return result("not_ready", "atomic_structure_unavailable")
    if bundle.corpus_fingerprint != chunks_fingerprint(store.all()):
        return result("not_ready", "structure_corpus_mismatch")
    if not _pin_matches(store, bundle, pin):
        return result("not_ready", "evidence_pin_missing_or_mismatch")
    matched = find_structure_evidence(bundle, [fact], [])
    if matched.state != "candidate":
        return result("missing", matched.reason)
    group = matched.groups[0]
    if group.fact.content_type != "table_cell" or group.fact.unit != fact.unit:
        return result("missing", "not_exact_table_fact")
    if is_support and explicit_support(group.fact.value_text) is None:
        return result("missing", "support_polarity_not_explicit", missing_facets=("explicit_support_statement",))
    if is_spec:
        gaps = qualifier_gaps(req.clause, " ".join(filter(None, (group.fact.value_text, group.fact.condition_text))))
        if gaps:
            return result("missing", "qualifier_not_supported", missing_facets=gaps)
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
    if risks:
        # A reviewed mapping may cover literal media/environment conditions,
        # but must not silently infer policy, guarantees or other risk types.
        condition = group.fact.condition_text or ""
        if any(f.partition(":")[2].casefold() not in condition.casefold() for f in risks):
            return result("unresolved", "literal_condition_evidence_missing", missing_facets=risks)
    return SpecSelection(rid, "candidate", "offline_spec_group_only", group)
