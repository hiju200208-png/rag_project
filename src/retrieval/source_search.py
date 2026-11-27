"""Day-5 per-requirement retrieval candidate; not wired into production."""
from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Literal

import numpy as np

from src.common.errors import RetrievalError
from src.retrieval.base import _search_one, ensure_first_step
from src.retrieval.bm25 import BM25Index
from src.retrieval.corpus import ChunkStore
from src.retrieval.source_query import ScopedRequirement
from src.retrieval.source_spec_query import query_for_requirement
from src.retrieval.source_quarantine import quarantined_ids
from src.retrieval.vector import VectorIndex

SearchState = Literal["candidates", "missing", "not_applicable", "not_ready", "unresolved"]


@dataclass(frozen=True)
class ScopedSearch:
    requirement_id: str
    state: SearchState
    reason: str
    hits: tuple[tuple[str, float], ...] = ()
    searched_document_ids: tuple[str, ...] = ()
    unready_document_ids: tuple[str, ...] = ()


def search_requirement_with(
    scoped: ScopedRequirement, *, ready_document_ids: Collection[str],
    store: ChunkStore, bm25: BM25Index, vector: VectorIndex,
    embed: Callable[[str], np.ndarray], k: int = 20,
) -> ScopedSearch:
    """Search one resolved requirement in B_hybrid; no cross-requirement packing.

    ready_document_ids must come from a separately verified runtime manifest,
    never merely from the official catalog. Candidates are NOT verified evidence.
    The caller must supply embeddings (mock or approved); no implicit API call.
    """
    req, source = scoped.requirement, scoped.source
    rid = req.requirement_id

    def result(state: SearchState, reason: str, hits=(), *, searched=(), unready=()) -> ScopedSearch:
        return ScopedSearch(rid, state, reason, tuple(hits), tuple(searched), tuple(unready))

    if source.requirement_id != rid or source.source_policy == "unresolved":
        return result("unresolved", "requirement_scope_unresolved")
    docs = source.allowed_document_ids
    if docs is None:
        return result("unresolved", "document_scope_not_computed")
    if not docs:
        return result("not_applicable", "no_official_applicable_document")
    if source.source_policy == "explicit":
        prefix = {"manual": "MAN-", "qsg": "QSG-", "brochure": "BRO-"}.get(source.source_kind)
        if prefix is None or any(not d.startswith(prefix) for d in docs):
            return result("unresolved", "source_kind_document_mismatch")
    ready = [d for d in docs if d in ready_document_ids]
    unready = tuple(d for d in docs if d not in ready_document_ids)
    # Explicit source groups require their whole authorized scope. An any/OR
    # requirement may search the ready subset, never a document outside it.
    if not ready or (source.source_policy == "explicit" and unready):
        return result("not_ready", "required_document_not_verified", unready=unready)
    models = [req.model] if req.model else []
    allowed = store.ids_for_scope(models=models, document_ids=ready)
    if any(not store.ids_for_scope(document_ids=[doc]) for doc in ready):
        raise RetrievalError("verified document missing from chunk store")
    if not allowed:
        if unready:
            return result("not_ready", "no_chunks_in_ready_scope", unready=unready)
        return result("missing", "no_chunks_in_scope")
    if k <= 0 or not req.clause.strip():
        return result("unresolved", "empty_query_or_budget")

    # Raw observation rows are neither original evidence nor reviewed facts.
    excluded = quarantined_ids(store, allowed)
    if allowed <= excluded:
        return result("missing", "only_quarantined_observations", searched=ready, unready=unready)
    # Reuse existing ranker and its spec-section list; do not add a new engine.
    kwargs = {"excluded_chunk_ids": excluded} if excluded else {}
    hits = _search_one(query_for_requirement(scoped), "B_hybrid", models, store, bm25, vector, embed,
                       document_ids=ready, **kwargs)[:min(k, 20)]
    # Keep the existing procedure first-step guard inside the same scope.
    from src.common.config import RETRIEVAL
    step = RETRIEVAL["B_hybrid"].get("procedure_first_step") or {}
    if hits and int(step.get("window", 0)) > 0:
        hits = ensure_first_step(hits, store, int(step["window"]), min(k, 20))
    if any(cid not in allowed for cid, _ in hits):
        raise RetrievalError("source/model scope violated during candidate selection")
    # The first-step guard may reintroduce a row; enforce final admission too.
    hits = [(cid, score) for cid, score in hits if cid not in excluded]
    if hits:
        reason = "ranked_not_verified_partial_source_availability" if unready else "ranked_not_verified"
        return result("candidates", reason, hits, searched=ready, unready=unready)
    if unready:
        return result("not_ready", "no_hits_in_ready_scope", searched=ready, unready=unready)
    return result("missing", "no_hits", searched=ready)
