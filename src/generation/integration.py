"""Opt-in Day 4 runtime integration, separate from the legacy baseline.

No evaluation labels, answer cache, network or automatic approval of source links.
The reviewed relation artifact must be pinned independently before enabling packing.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from src.common import config
from src.retrieval.context_requirements import context_requirements
from src.retrieval.query_understanding import analyze
from src.retrieval.verified_context import prepare_bundle, pack_verified_conditional


@dataclass(frozen=True)
class ContextSelection:
    chunks: tuple
    policy: str = "baseline"
    reason: str | None = None
    protected_ids: tuple[str, ...] = ()
    additions: tuple[dict, ...] = ()
    fingerprint: str | None = None


def enabled() -> bool:
    return config.GENERATION.get("day4_integration", False) is True


def packing_requested() -> bool:
    return enabled() and any(config.GENERATION.get(key) for key in (
        "verified_context_records", "verified_context_review", "verified_context_fingerprint"))


@lru_cache(maxsize=2)
def _bundle(records_path: str, review_path: str, fingerprint: str):
    from src.data.verify_sources import sha256
    from src.retrieval import runtime

    if not all((records_path, review_path, fingerprint)):
        raise ValueError("all three verified Context settings are required")
    if runtime.backend() != "chroma":
        raise ValueError("verified context requires a local, pinned corpus")
    hashes = {}
    for doc in config.metadata()["documents"]:
        actual = sha256(config.ROOT / doc["local_file"])
        if actual != doc["sha256"]:
            raise ValueError("official PDF hash mismatch")
        hashes[doc["document_id"]] = actual
    structure = json.loads(Path(records_path).read_text(encoding="utf-8"))
    review = json.loads(Path(review_path).read_text(encoding="utf-8"))
    return prepare_bundle(runtime.store().all(), structure, review, hashes,
                          expected_fingerprint=fingerprint)


def load_bundle():
    settings = config.GENERATION
    return _bundle(settings["verified_context_records"], settings["verified_context_review"],
                   settings["verified_context_fingerprint"])


def select(question: str, ranked, baseline, *, limit: int, render, models) -> ContextSelection:
    """Protect only approved groups; do not claim coverage on fallback."""
    base = ContextSelection(tuple(baseline))
    if not packing_requested():
        return base
    analysis = analyze(question)
    requirements = context_requirements(analysis)
    if (analysis.fallback_required or not requirements or set(analysis.requested_models) != set(models)
            or set(analysis.relation_types) - {"comparison", "multi_item", "multi_part", "conditional"}):
        return ContextSelection(base.chunks, reason="query_requirements_unresolved")
    # An explicitly enabled but invalid artifact is a configuration error, not
    # a reason to silently serve an unverified candidate.
    bundle = load_bundle()
    lookup = bundle.lookup
    for chunk in ranked:
        if chunk.chunk_id not in lookup or chunk != lookup[chunk.chunk_id]:
            raise ValueError("ranked chunk differs from pinned evidence bundle")
    baseline_ids = tuple(c.chunk_id for c in baseline)
    ranked_ids = tuple(c.chunk_id for c in ranked)

    def estimate(ids):
        # Deliberately conservative bytes proxy, never reported as SDK tokens.
        return len(render([lookup[cid] for cid in ids]).encode("utf-8"))

    packed = pack_verified_conditional(
        bundle, ranked_ids, baseline_ids, requirements=requirements, limit=limit,
        token_budget=estimate(baseline_ids), estimate_tokens=estimate,
        max_external_chunks=1,
    )
    if packed.pack.state != "packed":
        return ContextSelection(base.chunks, reason=packed.pack.reason)
    if config.GENERATION.get("day4_compact_verified") and len(packed.pack.chunk_ids) > 5:
        # Reduce only when the verified requirement group itself is complete.
        # Retain all proven sources and require identical protection. The
        # baseline remains available if packing cannot satisfy these rules.
        compact = pack_verified_conditional(
            bundle, ranked_ids, baseline_ids, requirements=requirements, limit=5,
            token_budget=estimate(baseline_ids), estimate_tokens=estimate, max_external_chunks=1,
        )
        if (compact.pack.state == "packed"
                and set(compact.pack.protected_ids) == set(packed.pack.protected_ids)
                and set(compact.pack.chunk_ids) <= set(packed.pack.chunk_ids)
                and len(compact.pack.protected_ids) <= 5
                and estimate(compact.pack.chunk_ids) < estimate(packed.pack.chunk_ids)):
            packed = compact
    return ContextSelection(tuple(lookup[cid] for cid in packed.pack.chunk_ids),
                            "verified_conditional", packed.pack.reason,
                            packed.pack.protected_ids, packed.structural_additions,
                            packed.structure_evidence_fingerprint)
