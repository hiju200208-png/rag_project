"""Bounded, deterministic candidate selection; no search or LLM calls.

The caller supplies question requirements and *positive evidence matches* derived
from actual chunk content and scope. Model membership alone is NOT a match.
Uncertain matches must be omitted; this module cannot establish factual support.
It is intentionally not wired into production until that matcher is validated.
"""
from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

MAX_CANDIDATES = 20
MAX_REQUIREMENTS = 12


@dataclass(frozen=True)
class CoverageSelection:
    ordered_ids: tuple[str, ...]
    selected_ids: tuple[str, ...]
    baseline_covered: tuple[str, ...]
    covered: tuple[str, ...]
    unconfirmed: tuple[str, ...]
    status: Literal["improved", "unchanged", "fallback"]
    reason: str


def select_coverage(
    ranked_ids: Sequence[str],
    requirement_ids: Sequence[str],
    matches: Mapping[str, Collection[str]],
    *,
    k: int = 5,
    protected_ids: Collection[str] = (),
) -> CoverageSelection:
    """Promote candidates only if coverage strictly improves without losing any
    baseline requirement or protected chunk. Keep all remaining IDs in rank order.

    Requirements are atomic (AND across IDs); several chunks may support the same
    ID (OR). Jointly required facts must have separate IDs. A match is an upstream
    signal, not a gold label or a guarantee of answer correctness. With no reliable
    signals, preserve the baseline. Candidate IDs are deduplicated in input order.
    Protected chunks must already be in baseline (e.g. validated safety steps).
    """
    if not 1 <= k <= MAX_CANDIDATES:
        raise ValueError("k must be between 1 and 20")
    pool = tuple(dict.fromkeys(ranked_ids))
    requirements = tuple(dict.fromkeys(requirement_ids))
    baseline = pool[:k]
    base_set = set(baseline)
    protected = set(protected_ids)

    def coverage(ids: Sequence[str]) -> tuple[str, ...]:
        found = {r for cid in ids for r in matches.get(cid, ())}
        return tuple(r for r in requirements if r in found)

    before = coverage(baseline)

    def result(selected: tuple[str, ...], status: Literal["improved", "unchanged", "fallback"],
               reason: str) -> CoverageSelection:
        covered = coverage(selected)
        chosen = set(selected)
        return CoverageSelection(
            selected + tuple(cid for cid in pool if cid not in chosen), selected,
            before, covered, tuple(r for r in requirements if r not in covered), status, reason,
        )

    if len(pool) > MAX_CANDIDATES or len(requirements) > MAX_REQUIREMENTS:
        return result(baseline, "fallback", "search_bound_exceeded")
    if not protected <= base_set:
        return result(baseline, "fallback", "protected_chunk_not_in_baseline")
    if not requirements or len(before) == len(requirements) or len(pool) <= k:
        return result(baseline, "unchanged", "no_selection_needed")
    if not coverage(pool):
        return result(baseline, "unchanged", "no_evidence_signals")

    bits = {r: 1 << i for i, r in enumerate(requirements)}
    masks = [sum(bits[r] for r in set(matches.get(cid, ())) if r in bits) for cid in pool]
    base_mask = sum(bits[r] for r in before)
    # DP state: selected count, coverage mask -> best (promotions, rank bitset).
    # Prefer fewer changes, then higher original ranks for deterministic ties.
    n = len(pool)
    initial_mask = initial_ranks = 0
    for i, cid in enumerate(pool):
        if cid in protected:
            initial_mask |= masks[i]
            initial_ranks |= 1 << (n - 1 - i)
    dp: list[dict[int, tuple[int, int]]] = [{} for _ in range(k + 1)]
    dp[len(protected)][initial_mask] = (0, initial_ranks)
    for i, cid in enumerate(pool):
        if cid in protected:
            continue
        rank_bit = 1 << (n - 1 - i)
        for size in range(k - 1, len(protected) - 1, -1):
            for mask, (promotions, ranks) in dp[size].items():
                new_mask = mask | masks[i]
                candidate = (promotions + int(i >= k), -(ranks | rank_bit))
                old = dp[size + 1].get(new_mask)
                if old is None or candidate < (old[0], -old[1]):
                    dp[size + 1][new_mask] = (candidate[0], -candidate[1])
    feasible = [(mask.bit_count(), -promotions, ranks)
                for mask, (promotions, ranks) in dp[k].items()
                if mask & base_mask == base_mask]
    best = max(feasible, default=(0, 0, 0))
    if best[0] <= len(before):
        return result(baseline, "unchanged", "no_strict_coverage_gain")
    selected = tuple(cid for i, cid in enumerate(pool) if best[2] & (1 << (n - 1 - i)))
    return result(selected, "improved", "additional_requirements_matched")
