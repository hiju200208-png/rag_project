"""Explicit offline rendered-context gate for the Day-5 consumer candidate.

Use the generation owner's existing renderer and full-prompt builder. Estimates
are not SDK token usage; this module does not invoke a provider or authorize use.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from src.common.schemas import Chunk, RequirementEvidence
from src.retrieval.source_consumer import SourceConsumerCandidate


@dataclass(frozen=True)
class RenderedSourceCandidate:
    candidate: SourceConsumerCandidate
    rendered_context: str
    rendered_prompt: str
    estimated_prompt_tokens: int
    citation_keys: tuple[tuple[str, int], ...]
    chunk_snapshot: tuple[str, ...]
    production_enabled: bool = False


def pack_rendered_source_candidate(
    candidate: SourceConsumerCandidate, *,
    render_context: Callable[[Sequence[Chunk]], str],
    render_prompt: Callable[[str], str],
    estimate_tokens: Callable[[str], int],
    max_prompt_tokens: int, max_citations: int = 5, page_deduplicated_citations: bool = False,
) -> RenderedSourceCandidate:
    """Admit complete groups within the rendered prompt and citation budgets.

    Default counts conservatively by chunk. Opt in to unique-page budgeting only
    when the generation adapter enforces deduplication at its response boundary. A record
    page must be directly representable by an anchor's citation page; a range
    spanning pages is not automatically an accurate citation to every page.
    """
    if (candidate.production_enabled or type(max_prompt_tokens) is not int or max_prompt_tokens < 1
            or type(max_citations) is not int or not 1 <= max_citations <= 5
            or type(page_deduplicated_citations) is not bool):
        raise ValueError("invalid rendered source candidate or budget")
    lookup = {c.chunk_id: c for c in candidate.chunks}
    if len(lookup) != len(candidate.chunks):
        raise ValueError("duplicate context chunk")
    if len(candidate.context) != len(candidate.selections) or any(
            e.requirement_id != s.requirement_id or e.stage != "context"
            for e, s in zip(candidate.context, candidate.selections, strict=True)):
        raise ValueError("context requirements misaligned")

    def render(ids):
        chunks = [lookup[cid] for cid in ids]
        context = render_context(chunks)
        if not isinstance(context, str):
            raise ValueError("invalid rendered context")
        for c in chunks:
            block = render_context([c])
            if (not isinstance(block, str) or not block or block not in context
                    or f"[{c.chunk_id}]" not in block or not c.text or c.text not in block):
                raise ValueError("rendered context lost required chunk content")
            canonical = c.chunk_id.startswith(f"{c.document_id}#p{c.pdf_page}#")
            if not canonical and (c.document_id not in block or str(c.pdf_page) not in block):
                raise ValueError("rendered context lost source provenance")
        prompt = render_prompt(context)
        if not isinstance(prompt, str) or (context and context not in prompt):
            raise ValueError("rendered prompt lost complete context")
        tokens = estimate_tokens(prompt)
        if type(tokens) is not int or tokens < 0 or (prompt and tokens == 0):
            raise ValueError("invalid prompt token estimate")
        return context, prompt, tokens

    chosen = {}
    admitted = set()
    rejected = {}
    context, prompt, tokens = render(())
    if tokens > max_prompt_tokens:
        raise ValueError("prompt overhead exceeds budget")
    for evidence, selection in zip(candidate.context, candidate.selections, strict=True):
        rid = evidence.requirement_id
        if evidence.state != "complete" or selection.group is None:
            continue
        group = selection.group
        required = evidence.required_chunk_ids
        if (not required or set(required) != set(group.anchor_chunk_ids)
                or not set(required) <= set(lookup)
                or not set(required) <= set(evidence.available_chunk_ids)):
            raise ValueError("context group differs from verified anchors")
        # Exact citation pages, not guessed pages within a chunk range.
        if any(not set(record.source_pages) <= {
                lookup[cid].pdf_page for cid in record.anchor_chunk_ids
                if cid in lookup and lookup[cid].document_id == record.document_id
        } for record in group.records):
            rejected[rid] = "citation_page_unrepresentable"
            continue
        proposed = dict.fromkeys([*chosen, *required])
        keys = {(lookup[cid].document_id, lookup[cid].pdf_page) for cid in proposed}
        if (not page_deduplicated_citations and len(proposed) > max_citations) or len(keys) > max_citations:
            rejected[rid] = "citation_budget"
            continue
        new_context, new_prompt, new_tokens = render(proposed)
        if new_tokens > max_prompt_tokens:
            rejected[rid] = "prompt_token_budget"
            continue
        chosen = proposed
        admitted.add(rid)
        context, prompt, tokens = new_context, new_prompt, new_tokens

    statuses = []
    for old in candidate.context:
        rid = old.requirement_id
        required = old.required_chunk_ids
        available = [cid for cid in required if cid in chosen]
        missing = [cid for cid in required if cid not in chosen]
        if rid in admitted:
            statuses.append(RequirementEvidence.model_validate(old.model_dump()))
        elif not required:
            statuses.append(RequirementEvidence.model_validate(old.model_dump()))
        else:
            reason = rejected.get(rid, old.reason if old.state != "complete" else "rendered_context_incomplete")
            # A shared anchor cannot authorize a group rejected for provenance
            # or budget, even if all of its IDs happen to be present.
            state = "partial" if available and missing else "missing" if not available else "unresolved"
            statuses.append(RequirementEvidence(
                requirement_id=rid, stage="context", state=state,
                candidate_chunk_ids=old.candidate_chunk_ids,
                required_chunk_ids=required,
                available_chunk_ids=available if state == "partial" else [],
                matched_record_ids=old.matched_record_ids,
                missing_facets=list(dict.fromkeys([*old.missing_facets,
                    *([f"anchor:{cid}" for cid in missing] or [reason])])),
                reason=reason))
    chunks = tuple(lookup[cid] for cid in chosen)
    packed = replace(candidate, context=tuple(statuses), chunks=chunks)
    return RenderedSourceCandidate(packed, context, prompt, tokens, tuple(dict.fromkeys(
        (c.document_id, c.pdf_page) for c in chunks)),
        tuple(c.model_dump_json() for c in chunks))


def verify_final_render(prepared: RenderedSourceCandidate, *, chunks: Sequence[Chunk],
                        rendered_context: str, rendered_prompt: str) -> None:
    """Reject post-packing truncation, mutation, reorder or prompt changes.

    The generation caller must invoke this at its actual dispatch boundary.
    An unchanged render still does not establish answer correctness or SDK cost.
    """
    if (prepared.production_enabled or prepared.candidate.production_enabled
            or tuple(c.model_dump_json() for c in chunks) != prepared.chunk_snapshot
            or tuple(c.model_dump_json() for c in prepared.candidate.chunks) != prepared.chunk_snapshot
            or rendered_context != prepared.rendered_context
            or rendered_prompt != prepared.rendered_prompt):
        raise ValueError("final render differs from reviewed candidate")
