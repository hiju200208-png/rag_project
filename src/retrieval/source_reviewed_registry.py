"""Independently pinned semantic mappings and reviewed manual evidence, offline only.

Mappings describe reusable requirement signatures, not question IDs, answers or
unreviewed synonym guesses. A digest is not itself a semantic approval.
"""
from __future__ import annotations
from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import hmac
import json

from src.retrieval.corpus import ChunkStore, chunks_fingerprint
from src.retrieval.source_facets import explicit_support, unreviewed_facets
from src.retrieval.source_specs import EvidencePin, ReviewedSpecBinding, SpecSelection, _pin_matches
from src.retrieval.structure_engine import EvidenceGroup
from src.retrieval.structure_loader import Bundle
from src.retrieval.structure_matching import FactRequirement


def signature(scoped):
    r = scoped.requirement
    return {"model": r.model, "item": r.item, "conditions": sorted(r.conditions),
            "features": sorted(r.features), "intents": sorted(r.intents),
            "attributes": sorted(r.attributes), "answer_type": r.answer_type,
            "requested_unit": scoped.source.requested_unit,
            "facets": sorted(set(scoped.unresolved_facets) | set(unreviewed_facets(r.clause)))}


@dataclass(frozen=True)
class ReviewedTextBinding:
    signature: dict
    document_id: str
    record_ids: tuple[str, ...]


def resolve_reviewed_bindings(analysis, raw: bytes, *, expected_sha256: str,
                              bundle: Bundle, store: ChunkStore, pin: EvidencePin):
    """Return only exact, unique reviewed mappings from independently pinned bytes."""
    if (not isinstance(expected_sha256, str) or not hmac.compare_digest(
            hashlib.sha256(raw).hexdigest(), expected_sha256)):
        raise ValueError("independent registry digest mismatch")
    if (bundle.state != "validated" or bundle.production_enabled
            or bundle.schema != "day5-atomic-reviewed-v1" or not _pin_matches(store,bundle,pin)):
        raise ValueError("registry requires independently pinned reviewed bundle")
    data = json.loads(raw)
    if (data["schema"] != "day5-reviewed-mapping-v1" or data["production_enabled"] is not False
            or data["evidence_fingerprint"] != pin.expected_fingerprint):
        raise ValueError("registry evidence pin mismatch")
    rows = data["mappings"]
    if not isinstance(rows, list):
        raise ValueError("invalid registry")
    records = {r.record_id:r for r in bundle.records}
    for row in rows:
        if (row["review_status"] != "reviewed" or not row["reviewer"].strip()
                or not row["review_reason"].strip()
                or row["kind"] not in {"spec", "text"}):
            raise ValueError("unreviewed registry mapping")
        if row["kind"] == "text":
            ids = row["record_ids"]
            if not ids or len(set(ids)) != len(ids) or not set(ids) <= records.keys():
                raise ValueError("invalid registry record IDs")
        else:
            if not row["item_path"] or not all(isinstance(x,str) and x.strip() for x in row["item_path"]):
                raise ValueError("missing registry item path")
    out = {}
    for scoped in analysis.requirements:
        r = scoped.requirement
        sig = signature(scoped)
        docs = scoped.source.allowed_document_ids or []
        hits = [x for x in rows if x["signature"] == sig and x["document_id"] in docs]
        if len(hits) != 1:
            continue  # unresolved, never arbitrarily select a default
        hit = hits[0]
        if hit["kind"] == "spec":
            out[r.requirement_id] = ReviewedSpecBinding(r.item, r.conditions,
                FactRequirement(r.requirement_id, r.model, tuple(hit["item_path"]),
                    hit.get("condition_text"), hit.get("unit"), hit["document_id"],
                    hit.get("scope_id")), tuple(sig["facets"]))
        else:
            out[r.requirement_id] = ReviewedTextBinding(sig, hit["document_id"], tuple(hit["record_ids"]))
    return out


def _norm(text):
    return " ".join(text.casefold().split())


def select_reviewed_text(scoped, binding: ReviewedTextBinding, *, bundle: Bundle,
                         store: ChunkStore, ready_document_ids, pin: EvidencePin | None):
    """Protect exact reviewed procedure steps or explicit support statements."""
    r, src = scoped.requirement, scoped.source
    risks = tuple(signature(scoped)["facets"])
    def result(state, reason, group=None):
        return SpecSelection(r.requirement_id,state,reason,group,risks if group is None else ())
    if (src.requirement_id != r.requirement_id or src.source_policy == "unresolved"
            or src.allowed_document_ids is None):
        return result("unresolved","source_scope_unresolved")
    docs = src.allowed_document_ids
    if not docs:
        return result("not_applicable","no_official_applicable_document")
    ready = set(docs).intersection(ready_document_ids)
    if not ready or (src.source_policy=="explicit" and ready != set(docs)):
        return result("not_ready","required_document_not_verified")
    if (binding.signature != signature(scoped) or not r.model or not r.item
            or binding.document_id not in docs or not binding.document_id.startswith(("MAN-","QSG-"))):
        return result("unresolved","text_binding_requirement_mismatch")
    if binding.document_id not in ready:
        return result("not_ready","bound_document_not_verified")
    if (bundle.state != "validated" or bundle.production_enabled or bundle.schema != "day5-atomic-reviewed-v1"
            or bundle.corpus_fingerprint != chunks_fingerprint(store.all()) or not _pin_matches(store,bundle,pin)):
        return result("not_ready","reviewed_text_bundle_unavailable")
    if risks and any(x.partition(":")[0] not in {"media","environment"} for x in risks):
        return result("unresolved","unreviewed_request_facets")
    if set(r.intents).intersection({"spec","numeric_range"}):
        return result("unresolved","not_text_requirement")
    support = r.answer_type=="yes_no" and "support" in r.intents
    procedure = r.answer_type in {"steps","menu_path"} and bool(set(r.intents).intersection(
        {"how_to","setup","maintenance","troubleshooting","menu_path"}))
    if not (support or procedure):
        return result("unresolved","not_text_requirement")
    if not binding.record_ids or len(set(binding.record_ids)) != len(binding.record_ids):
        return result("unresolved","invalid_text_record_ids")
    by_id = {x.record_id:x for x in bundle.records}
    selected = [by_id.get(i) for i in binding.record_ids]
    if any(x is None for x in selected):
        return result("missing","missing_text_record")
    if len({x.scope_id for x in selected}) != 1 or (support and len(selected)!=1):
        return result("unresolved","text_scope_ambiguous")
    anchors = {}
    for record in selected:
        if (not record.verified or record.review_status!="reviewed" or record.document_id!=binding.document_id
                or r.model not in record.applicable_models or record.content_type!=("support_statement" if support else "procedure")
                or record.required_relations or any(e.from_record_id==record.record_id or e.to_record_id==record.record_id for e in bundle.edges)
                or not record.anchor_chunk_ids or not record.source_pages or not record.source_spans
                or set(record.source_pages)!={s.pdf_page for s in record.source_spans}):
            return result("unresolved","text_record_not_complete")
        if _norm(record.condition_text or "") != _norm(" ".join(r.conditions)):
            return result("unresolved","text_condition_mismatch")
        if any(_norm(x.partition(":")[2]) not in _norm(record.condition_text or "") for x in risks):
            return result("unresolved","literal_condition_evidence_missing")
        if support and (record.unit is not None or explicit_support(record.value_text) is None):
            return result("missing","support_polarity_not_explicit")
        texts=[]; pages=set()
        for cid in record.anchor_chunk_ids:
            if cid not in store:
                return result("not_ready","missing_anchor")
            c=store.get(cid)
            if c.document_id!=record.document_id or r.model not in c.applicable_models:
                return result("unresolved","anchor_scope_mismatch")
            pages.add(c.pdf_page)
            texts.append(c.text)
            anchors[cid]=None
        if not set(record.source_pages)<=pages or _norm(record.evidence_text) not in _norm(" ".join(texts)):
            return result("unresolved","text_anchor_provenance_mismatch")
    fact=selected[0]
    requirement=FactRequirement(r.requirement_id,r.model,fact.item_path,fact.condition_text,
                                fact.unit,fact.document_id,fact.scope_id)
    return result("candidate","offline_reviewed_text_group",EvidenceGroup(requirement,fact,tuple(selected),(),tuple(anchors)))
