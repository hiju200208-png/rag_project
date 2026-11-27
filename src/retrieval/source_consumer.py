"""Explicit Day-5 consumer candidate, never an activated runtime path."""
from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass

import numpy as np

from src.common.schemas import Chunk, RequirementEvidence
from src.retrieval.corpus import ChunkStore
from src.retrieval.source_handoff import rehearse_source_handoff
from src.retrieval.source_query import SourceQuery
from src.retrieval.source_quarantine import quarantined_ids
from src.retrieval.source_search import ScopedSearch, search_requirement_with
from src.retrieval.source_specs import EvidencePin, ReviewedSpecBinding, SpecSelection
from src.retrieval.structure_loader import Bundle
from src.retrieval.source_reviewed_registry import ReviewedTextBinding


@dataclass(frozen=True)
class SourceConsumerCandidate:
    analysis: SourceQuery
    ranked: tuple[ScopedSearch | None, ...]
    selections: tuple[SpecSelection, ...]
    search: tuple[RequirementEvidence, ...]
    context: tuple[RequirementEvidence, ...]
    chunks: tuple[Chunk, ...]
    production_enabled: bool = False


def prepare_source_consumer_candidate(
    analysis: SourceQuery, *, bindings: Mapping[str, ReviewedSpecBinding | ReviewedTextBinding],
    bundle: Bundle, store: ChunkStore, ready_document_ids: Collection[str],
    bm25, vector, embed: Callable[[str], np.ndarray], max_chunks: int, k: int = 20,
    pin: EvidencePin | None = None,
) -> SourceConsumerCandidate:
    """Exercise actual scoped ranking and exact groups with injected dependencies.

    A reviewed root must occur in ranked hits. Linked verified anchors may be
    added from the same group. Admit whole groups in requirement order within
    the chunk budget; remeasure against the final context. No API invocation,
    automatic mapping, runtime authorization or new persisted schema.
    """
    if type(max_chunks) is not int or max_chunks < 1 or type(k) is not int or not 1 <= k <= 20:
        raise ValueError("invalid source consumer budget")
    offline = rehearse_source_handoff(analysis, bindings=bindings, bundle=bundle,
              store=store, ready_document_ids=ready_document_ids, context_chunks=(), pin=pin)
    ranks, selections, search = [], [], []
    chosen = {}
    for scoped, sel, prior in zip(analysis.requirements, offline.selections, offline.search, strict=True):
        rid = scoped.requirement.requirement_id
        if sel.group is None:
            ranks.append(None)
            selections.append(sel)
            search.append(prior)
            continue
        if quarantined_ids(store, sel.group.anchor_chunk_ids):
            ranks.append(None)
            selections.append(SpecSelection(rid,"unresolved","quarantined_source_observation"))
            search.append(RequirementEvidence(requirement_id=rid,stage="search",state="unresolved",
                reason="quarantined_source_observation"))
            continue
        ranked = search_requirement_with(scoped, ready_document_ids=ready_document_ids,
                 store=store, bm25=bm25, vector=vector, embed=embed, k=k)
        ranks.append(ranked)
        hits = list(dict.fromkeys(cid for cid, _ in ranked.hits))
        group = sel.group
        if ranked.state != "candidates" or not set(group.fact.anchor_chunk_ids).intersection(hits):
            state = ranked.state if ranked.state != "candidates" else (
                "not_ready" if ranked.unready_document_ids else "missing")
            reason = ranked.reason if ranked.state != "candidates" else "verified_root_not_ranked"
            selections.append(SpecSelection(rid, state, reason))
            search.append(RequirementEvidence(requirement_id=rid, stage="search", state=state,
                          candidate_chunk_ids=hits, reason=reason))
            continue
        selections.append(sel)
        required = list(group.anchor_chunk_ids)
        # A candidate hit alone is not evidence; only verified group anchors qualify.
        search.append(RequirementEvidence(requirement_id=rid, stage="search", state="complete",
                      candidate_chunk_ids=list(dict.fromkeys([*hits, *required])),
                      required_chunk_ids=required, available_chunk_ids=required,
                      matched_record_ids=[r.record_id for r in group.records],
                      reason="offline_ranked_verified_group"))
        if len(set(chosen).union(required)) <= max_chunks:
            chosen.update(dict.fromkeys(required))
    context = []
    for sel, evidence in zip(selections, search, strict=True):
        required = evidence.required_chunk_ids
        available = [cid for cid in required if cid in chosen]
        missing = [cid for cid in required if cid not in chosen]
        state = evidence.state if sel.group is None else (
            "complete" if not missing else "partial" if available else "missing")
        context.append(RequirementEvidence(requirement_id=evidence.requirement_id, stage="context",
                       state=state, candidate_chunk_ids=evidence.candidate_chunk_ids,
                       required_chunk_ids=required, available_chunk_ids=available,
                       matched_record_ids=evidence.matched_record_ids,
                       missing_facets=list(dict.fromkeys([*evidence.missing_facets, *(f"anchor:{cid}" for cid in missing)])),
                       reason=("offline_context_group" if state == "complete" else
                               "context_budget_missing_anchor" if missing else evidence.reason)))
    return SourceConsumerCandidate(analysis, tuple(ranks), tuple(selections), tuple(search),
                                   tuple(context), tuple(store.get_many(chosen)))
