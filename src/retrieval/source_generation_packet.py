"""Offline generation-owner dispatch handoff; never invokes an LLM or API."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json

from src.retrieval.source_rendered import pack_rendered_source_candidate, verify_final_render


@dataclass(frozen=True)
class GenerationPacket:
    prepared: object
    requirements_json: str
    payload_sha256: str
    production_enabled: bool = False


def _contract(candidate):
    return json.dumps([{"requirement_id":r.requirement.requirement_id,
                        "model":r.requirement.model,"item":r.requirement.item,
                        "clause":r.requirement.clause,"conditions":list(r.requirement.conditions),
                        "source":r.source.model_dump(),
                        "evidence":e.model_dump()}
                       for r,e in zip(candidate.analysis.requirements,candidate.context,strict=True)],
                      ensure_ascii=False,sort_keys=True,separators=(",",":"))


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
                "다른 요구사항의 근거로 미확인 조건을 보충하지 마세요.")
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
