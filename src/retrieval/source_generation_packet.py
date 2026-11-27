"""Offline generation-owner dispatch handoff; never invokes an LLM or API."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json

from src.retrieval.source_rendered import pack_rendered_source_candidate, verify_final_render
from src.retrieval.source_quarantine import is_quarantined_observation


@dataclass(frozen=True)
class GenerationPacket:
    prepared: object
    requirements_json: str
    payload_sha256: str
    production_enabled: bool = False


def _reviewed_group(scoped, evidence, selection, lookup):
    """Carry exact atom/condition and note relationships, never whole-cell approval."""
    if evidence.state != "complete":
        return None
    group = selection.group
    req = scoped.requirement
    if (group is None or group.requirement.requirement_id != req.requirement_id
            or group.requirement.model != req.model
            or selection.requirement_id != req.requirement_id
            or evidence.requirement_id != req.requirement_id
            or evidence.stage != "context"
            or set(group.anchor_chunk_ids) != set(evidence.required_chunk_ids)
            or not set(group.anchor_chunk_ids) <= set(evidence.available_chunk_ids)
            or not set(group.anchor_chunk_ids) <= lookup.keys()
            or group.fact not in group.records):
        raise ValueError("complete requirement lacks matching reviewed group")
    records = []
    by_id = {r.record_id:r for r in group.records}
    if (len(by_id) != len(group.records)
            or set(by_id) != set(evidence.matched_record_ids)):
        raise ValueError("reviewed group record mismatch")
    for r in group.records:
        if (not r.verified or r.review_status != "reviewed"
                or r.document_id != group.fact.document_id
                or req.model not in r.applicable_models
                or not r.anchor_chunk_ids or not r.source_pages
                or not set(r.anchor_chunk_ids) <= set(group.anchor_chunk_ids)
                or any(lookup[c].document_id != r.document_id
                       or req.model not in lookup[c].applicable_models for c in r.anchor_chunk_ids)):
            raise ValueError("reviewed record scope mismatch")
        # Do not call an entire inlined cell an approved claim. Only the
        # normalized reviewed atomic fields are authorized for a table cell.
        row = {"record_id":r.record_id, "document_id":r.document_id,
               "model":req.model,"content_type":r.content_type,
               "item_path":list(r.item_path),"value_text":r.value_text,
               "unit":r.unit,"condition_text":r.condition_text,
               "footnote_label":r.footnote_label,
               "anchor_chunk_ids":list(r.anchor_chunk_ids),
               "source_pages":list(r.source_pages)}
        if r.content_type != "table_cell":
            row["evidence_text"] = r.evidence_text
        records.append(row)
    edges = []
    for e in group.edges:
        if (not e.verified or e.review_status != "reviewed"
                or req.model not in e.applicable_models
                or e.from_record_id not in by_id or e.to_record_id not in by_id):
            raise ValueError("reviewed relation scope mismatch")
        target = e.applies_to
        if target is not None and (e.relation_type != "has_footnote"
                or not isinstance(target, str) or not target.strip()
                or by_id[e.from_record_id].content_type != "table_cell"
                or target not in (by_id[e.from_record_id].value_text or "")):
            raise ValueError("invalid footnote application scope")
        edge = {"from_record_id":e.from_record_id,"to_record_id":e.to_record_id,
                "relation_type":e.relation_type}
        if target is not None:
            edge["applies_to"] = target
        edges.append(edge)
    return {"root_record_id":group.fact.record_id,"records":records,"relations":edges}


def _contract(candidate):
    if any(is_quarantined_observation(c) for c in candidate.chunks):
        raise ValueError("quarantined observation cannot enter generation context")
    lookup = {c.chunk_id:c for c in candidate.chunks}
    if len(lookup) != len(candidate.chunks):
        raise ValueError("duplicate context chunks")
    rows = []
    for r,e,s in zip(candidate.analysis.requirements,candidate.context,candidate.selections,strict=True):
        if r.requirement.requirement_id != e.requirement_id or e.requirement_id != s.requirement_id:
            raise ValueError("generation requirement mismatch")
        rows.append({"requirement_id":r.requirement.requirement_id,
                     "model":r.requirement.model,"item":r.requirement.item,
                     "clause":r.requirement.clause,"conditions":list(r.requirement.conditions),
                     "source":r.source.model_dump(),"evidence":e.model_dump(),
                     "reviewed_group":_reviewed_group(r,e,s,lookup)})
    return json.dumps(rows,ensure_ascii=False,sort_keys=True,separators=(",",":"))

def _digest(prepared, requirements):
    raw=json.dumps({"prompt":prepared.rendered_prompt,"context":prepared.rendered_context,
                    "requirements":requirements,"chunks":prepared.chunk_snapshot,
                    "citation_keys":prepared.citation_keys},ensure_ascii=False,sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def prepare_generation_packet(candidate, *, render_context, render_prompt, estimate_tokens,
                              max_prompt_tokens, max_citations=5):
    """Conservatively keep legacy chunk/citation budget until generation owner accepts page dedup.

    Prompt includes per-requirement status. It is an explicit offline handoff,
    not a replacement for answer.py's grounding, safety, retries or citations.
    """
    initial=_contract(candidate)
    # Budget conservatively for the longest contract; pack again with the
    # actual final statuses until the admitted groups stabilize.
    contract=initial
    for _ in range(len(candidate.context)+3):
        def prompt(context):
            return render_prompt(context) + "\n\n[요구사항별 근거 상태]\n" + contract + (
                "\ncomplete인 요구사항만 해당 근거 범위에서 답변하고, 나머지는 미확인 조건을 명시하세요. "
                "다른 요구사항의 근거로 미확인 조건을 보충하지 마세요. reviewed_group의 원자 값·단위·조건 및 관계만 해당 사실의 검토 범위로 사용하세요. 셀에 인라인된 다른 각주를 이 사실에 적용하지 말고, 관계로 연결된 각주의 실제 source_pages와 anchor_chunk_ids를 사용하세요. applies_to가 있으면 각주를 그 값의 부분에만 적용하고 다른 값으로 확장하지 마세요.")
        packed=pack_rendered_source_candidate(candidate,render_context=render_context,
            render_prompt=prompt,estimate_tokens=estimate_tokens,max_prompt_tokens=max_prompt_tokens,
            max_citations=max_citations)
        current=_contract(packed.candidate)
        if current==contract:
            return GenerationPacket(packed,current,_digest(packed,current))
        contract=current
        candidate=packed.candidate
    raise ValueError("generation packet did not stabilize")


def verify_generation_packet(packet, *, chunks, rendered_context, rendered_prompt, requirements_json):
    """Must be called by generation owner immediately before actual dispatch."""
    if packet.production_enabled or packet.prepared.production_enabled:
        raise ValueError("offline packet only")
    verify_final_render(packet.prepared,chunks=chunks,rendered_context=rendered_context,
                        rendered_prompt=rendered_prompt)
    if (requirements_json != packet.requirements_json
            or _contract(packet.prepared.candidate)!=packet.requirements_json
            or _digest(packet.prepared,requirements_json)!=packet.payload_sha256):
        raise ValueError("generation requirement contract changed")


def validated_citation_pages(packet, cited_chunk_ids, *, max_citations=5):
    """Unique official PDF page keys; never add citations to unprovided chunks."""
    if type(max_citations) is not int or not 1<=max_citations<=5:
        raise ValueError("invalid citation budget")
    prepared=packet.prepared
    verify_generation_packet(packet,chunks=prepared.candidate.chunks,
        rendered_context=prepared.rendered_context,rendered_prompt=prepared.rendered_prompt,
        requirements_json=packet.requirements_json)
    by_id={c.chunk_id:c for c in prepared.candidate.chunks}
    if any(cid not in by_id for cid in cited_chunk_ids):
        raise ValueError("citation outside admitted context")
    pages=tuple(dict.fromkeys((by_id[cid].document_id,by_id[cid].pdf_page) for cid in cited_chunk_ids))
    if len(pages)>max_citations:
        raise ValueError("citation page budget exceeded")
    return pages
