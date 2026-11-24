from itertools import combinations
from random import Random

import pytest

from src.retrieval.coverage_selector import select_coverage


def test_promotes_missing_requirement_from_existing_candidates():
    pool = [f"c{i}" for i in range(1, 21)]
    matches = {"c1": {"a"}, "c2": {"b"}, "c9": {"c"}}
    r = select_coverage(pool, ["a", "b", "c"], matches)
    assert r.status == "improved"
    assert r.selected_ids == ("c1", "c2", "c3", "c4", "c9")
    assert r.baseline_covered == ("a", "b")
    assert r.covered == ("a", "b", "c")
    assert not r.unconfirmed
    assert set(r.ordered_ids) == set(pool)
    assert r.ordered_ids[5:] == tuple(c for c in pool if c not in r.selected_ids)


def test_joint_requirements_and_alternative_evidence():
    r = select_coverage(["a", "duplicate", "noise", "b", "alternative"], ["r1", "r2"],
                        {"a": {"r1"}, "duplicate": {"r1"}, "b": {"r2"},
                         "alternative": {"r2"}}, k=2)
    assert r.selected_ids == ("a", "b")
    assert r.covered == ("r1", "r2")


def test_no_regression_even_if_new_candidate_covers_more_other_requirements():
    r = select_coverage(["a", "b", "c"], ["r1", "r2", "r3", "r4"],
                        {"a": {"r1"}, "b": {"r2"}, "c": {"r3", "r4"}}, k=2)
    assert r.selected_ids == ("a", "b")
    assert r.unconfirmed == ("r3", "r4")


def test_protected_safety_chunk_kept():
    r = select_coverage(["a", "safety", "noise", "b"], ["r1", "r2"],
                        {"a": {"r1"}, "b": {"r2"}}, k=3, protected_ids={"safety"})
    assert r.selected_ids == ("a", "safety", "b")


def test_protection_outside_baseline_falls_back():
    r = select_coverage(["a", "b", "safety"], ["r"], {"b": {"r"}},
                        k=1, protected_ids={"safety"})
    assert (r.status, r.reason, r.selected_ids) == (
        "fallback", "protected_chunk_not_in_baseline", ("a",))


@pytest.mark.parametrize("matches", [{}, {"outside": {"r"}}, {"b": {"unknown"}}])
def test_no_reliable_signals_preserve_order(matches):
    r = select_coverage(["a", "b"], ["r"], matches, k=1)
    assert r.status == "unchanged"
    assert r.selected_ids == ("a",)
    assert r.unconfirmed == ("r",)


def test_already_complete_and_empty_requirements_preserve_order():
    for reqs in ([], ["r"]):
        r = select_coverage(["a", "b"], reqs, {"a": {"r"}}, k=1)
        assert r.ordered_ids == ("a", "b")
        assert r.status == "unchanged"


def test_duplicate_ids_are_removed_without_reordering():
    r = select_coverage(["a", "a", "b", "c"], ["r", "r"], {"c": {"r"}}, k=2)
    assert r.selected_ids == ("a", "c")
    assert r.ordered_ids == ("a", "c", "b")
    assert r.covered == ("r",)


@pytest.mark.parametrize("pool,reqs", [([str(i) for i in range(21)], ["r"]),
                                       (["a", "b"], [str(i) for i in range(13)])])
def test_bounds_fallback_preserves_order(pool, reqs):
    r = select_coverage(pool, reqs, {}, k=1)
    assert r.status == "fallback"
    assert r.ordered_ids == tuple(pool)


@pytest.mark.parametrize("k", [0, -1, 21])
def test_invalid_k(k):
    with pytest.raises(ValueError):
        select_coverage([], [], {}, k=k)


def test_empty_and_short_candidate_lists():
    assert select_coverage([], ["r"], {}).selected_ids == ()
    assert select_coverage(["a"], ["r"], {}).selected_ids == ("a",)


@pytest.mark.parametrize("k", [5, 8, 10])
def test_candidate_budget(k):
    pool = [str(i) for i in range(20)]
    r = select_coverage(pool, ["r"], {"19": {"r"}}, k=k)
    assert len(r.selected_ids) == k
    assert r.selected_ids[-1] == "19"


def test_matches_exhaustive_oracle_for_small_random_cases():
    rng = Random(42)
    for _ in range(100):
        pool = [str(i) for i in range(7)]
        reqs = [str(i) for i in range(5)]
        k = 3
        matches = {c: {r for r in reqs if rng.random() < .3} for c in pool}
        protected = {"1"} if rng.random() < .5 else set()

        def covered(ids):
            return set().union(*(matches[c] for c in ids))

        before = covered(pool[:k])
        options = [c for c in combinations(pool, k)
                   if protected <= set(c) and before <= covered(c)]
        best = min(options, key=lambda c: (-len(covered(c)),
                                          len(set(c) - set(pool[:k])), c))
        expected = best if len(covered(best)) > len(before) else tuple(pool[:k])
        assert select_coverage(pool, reqs, matches, k=k, protected_ids=protected).selected_ids == expected
