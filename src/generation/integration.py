"""Opt-in Day 4 runtime integration, separate from the legacy baseline.

No evaluation labels, answer cache or automatic approval of source links.
Supabase uses the existing validated runtime store, with no additional LLM calls.
The reviewed relation artifact must be pinned independently before enabling packing.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from src.common import config
from src.retrieval.context_requirements import context_requirements
from src.retrieval import compound_context, fax_context, scoped_evidence
from src.retrieval.query_understanding import RELATIONS, analyze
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


def _source_hashes(*, allow_missing: bool = False) -> dict[str, str]:
    """For a slim server, only a previously verified, independently pinned
    evidence bundle may use metadata hashes for PDFs not shipped at runtime.
    Any PDF present locally must still match its official hash.
    """
    from src.data.verify_sources import sha256

    hashes = {}
    for doc in config.metadata()["documents"]:
        path = config.ROOT / doc["local_file"]
        expected = doc["sha256"]
        if allow_missing and not path.exists():
            actual = expected
        else:
            actual = sha256(path)
        if actual != expected:
            raise ValueError("official PDF hash mismatch")
        if doc["document_id"] in hashes:
            raise ValueError("duplicate source document ID")
        hashes[doc["document_id"]] = actual
    return hashes


@lru_cache(maxsize=2)
def _bundle(records_path: str, review_path: str, fingerprint: str,
            backend: str, remote_pinned: bool):
    from src.retrieval import runtime

    if not all((records_path, review_path, fingerprint)):
        raise ValueError("all three verified Context settings are required")
    if backend != runtime.backend():
        raise ValueError("verified Context backend changed")
    if backend == "supabase" and not remote_pinned:
        raise ValueError("Supabase verified Context requires explicit pinned-bundle approval")
    if backend not in {"chroma", "supabase"}:
        raise ValueError("unsupported verified Context backend")
    hashes = _source_hashes(allow_missing=backend == "supabase" and remote_pinned)
    structure = json.loads(Path(records_path).read_text(encoding="utf-8"))
    review = json.loads(Path(review_path).read_text(encoding="utf-8"))
    # Supabase runtime.store() validates index metadata against the actual corpus.
    # prepare_bundle independently checks the full source/evidence fingerprint.
    return prepare_bundle(runtime.store().all(), structure, review, hashes,
                          expected_fingerprint=fingerprint)


def load_bundle():
    from src.retrieval import runtime

    settings = config.GENERATION
    return _bundle(settings["verified_context_records"], settings["verified_context_review"],
                   settings["verified_context_fingerprint"], runtime.backend(),
                   os.environ.get("RAG_DAY4_REMOTE_PINNED") == "1")


def _select_existing(question: str, ranked, baseline, *, limit: int, render, models) -> ContextSelection:
    """Protect only approved groups; do not claim coverage on fallback."""
    base = ContextSelection(tuple(baseline))
    if not packing_requested():
        return base
    analysis = analyze(question)
    requirements = context_requirements(analysis)
    compound = None
    fax_requirement = None
    if (config.GENERATION.get("day4_compound_context", False) and len(models) == 1
            and set(analysis.requested_models) == set(models) and not analysis.unresolved_mentions
            and not (set(analysis.fallback_reasons) - {"no_intent_matched"})
            and not analysis.compared_families):
        compound = compound_context.classify(question)
        if compound is None:
            fax_requirement = fax_context.classify(question)
            if fax_requirement is not None:
                compound = "fax_separate_cases"
    if not compound and (analysis.fallback_required or not requirements or set(analysis.requested_models) != set(models)
            or set(analysis.relation_types) - {"comparison", "multi_item", "multi_part", "conditional"}):
        return ContextSelection(base.chunks, reason="query_requirements_unresolved")
    # An explicitly enabled but invalid artifact is a configuration error, not
    # a reason to silently serve an unverified candidate.
    bundle = load_bundle()
    lookup = bundle.lookup
    for chunk in ranked:
        if chunk.chunk_id not in lookup or chunk != lookup[chunk.chunk_id]:
            raise ValueError("ranked chunk differs from pinned evidence bundle")
    if compound in {"setup_followup", "clock_setup_retention", "fax_separate_cases"}:
        pair = (fax_context.ranked_pair(fax_requirement, models[0], ranked)
                if compound == "fax_separate_cases"
                else compound_context.ranked_pair(compound, models[0], ranked))
        chosen = compound_context.pack_ranked_pair(pair, ranked, baseline, limit=limit, render=render)
        if chosen:
            return ContextSelection(chosen, "compound_ranked", compound,
                                    tuple(c.chunk_id for c in pair), fingerprint=bundle.fingerprint)
        return ContextSelection(base.chunks, reason="compound_pair_unresolved_or_over_budget")
    if compound:
        requirement = compound_context.reviewed_requirement(compound, models[0], ranked, bundle)
        if requirement is None:
            return ContextSelection(base.chunks, reason="compound_note_not_reviewed")
        requirements = (requirement,)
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


def select(question: str, ranked, baseline, *, limit: int, render, models) -> ContextSelection:
    """Keep existing reviewed groups first; scoped original sources are fallback candidates."""
    existing = _select_existing(question, ranked, baseline, limit=limit, render=render, models=models)
    if (existing.policy != "baseline" or existing.protected_ids or not packing_requested()
            or not config.GENERATION.get("day4_scoped_context") or len(models) != 1):
        return existing
    analysis = analyze(question)
    kind = scoped_evidence.classify(question)
    blocked_relations = set(analysis.relation_types) - {"comparison", "multi_item", "multi_part", "conditional"}
    # The generic analyzer treats "대신" as feature mutual exclusion.
    # A handset-lifting alternative is a single table operation, not a
    # feature combination. Relax only this local gate, never global analysis.
    if kind == "table_reference" and blocked_relations == {"mutually_exclusive"}:
        remainder, count = re.subn(
            r"(?:송수화기|수화기)(?:를)?\s*(?:드는\s*(?:것\s*)?)?대신(?:하여|해)?",
            "송수화기", question)
        if count == 1 and not RELATIONS["mutually_exclusive"].search(remainder):
            blocked_relations.clear()
    if (not kind or set(analysis.requested_models) != set(models)
            or analysis.unresolved_mentions or analysis.compared_families
            or set(analysis.fallback_reasons) - {"no_intent_matched"}
            or blocked_relations):
        return existing
    if config.GENERATION.get("day4_compound_context") and (
            compound_context.classify(question) or fax_context.classify(question)):
        return existing
    bundle = load_bundle()
    lookup = bundle.lookup
    if any(c.chunk_id not in lookup or c != lookup[c.chunk_id] for c in (*ranked, *baseline)):
        raise ValueError("ranked chunk differs from pinned evidence bundle")
    group = scoped_evidence.required(question, models[0], ranked[:20], lookup.values())
    chosen = scoped_evidence.pack(group, ranked[:20], baseline, limit=limit, render=render,
                                  question=question, requirements=getattr(analysis, "requirements", ()))
    if not chosen:
        return existing
    return ContextSelection(chosen, "scoped_original", kind,
                            tuple(c.chunk_id for c in group), fingerprint=bundle.fingerprint)
