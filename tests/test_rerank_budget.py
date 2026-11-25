from unittest.mock import patch

import pytest

from src.retrieval.base import _b_final_order
from src.retrieval.rerank import (
    LlmUsage,
    RerankFailed,
    cfg,
    rerank_lists,
)

LIMITS = [None, 20, 15, 10]


def make_hits():
    return [(f"chunk-{i:02}", 1 / i) for i in range(1, 21)]


def mock_score(query, models, ids, store, llm_fn):
    scores = {cid: 5.0 for cid in ids}
    scores[ids[-1]] = 10.0
    return scores, LlmUsage(
        input_tokens=100,
        output_tokens=20,
        calls=1,
    )


@pytest.mark.parametrize("limit", LIMITS)
def test_score_budget_preserves_candidates(limit):
    hits = make_hits()
    expected = 20 if limit is None else limit

    with patch.dict(cfg(), {
        "candidates": 20,
        "score_candidates_limit": limit,
    }):
        with patch(
            "src.retrieval.rerank.score_candidates",
            side_effect=mock_score,
        ) as scorer:
            output, result = rerank_lists(
                "test query", ["DCP-T830DW"], [hits], None
            )

        assert len(scorer.call_args.args[2]) == expected
        assert len(output[0]) == 20
        assert len(result.before) == 20
        assert len(_b_final_order([hits])) == 20
        assert output[0][0][0] == f"chunk-{expected:02}"
        assert {cid for cid, _ in output[0]} == {
            cid for cid, _ in hits
        }
        assert output[0][expected:] == [
            (cid, -1.0) for cid, _ in hits[expected:]
        ]
        assert result.usage.total_tokens == 120
        assert result.usage.calls == 1


@pytest.mark.parametrize("limit", LIMITS)
@pytest.mark.parametrize(
    "reason",
    ["timeout", "parse_error", "incomplete_scores"],
)
def test_score_budget_fallback_preserves_pool(limit, reason):
    hits = make_hits()
    usage = LlmUsage(
        input_tokens=100,
        output_tokens=20,
        calls=1,
    )

    with patch.dict(cfg(), {
        "candidates": 20,
        "score_candidates_limit": limit,
    }), patch(
        "src.retrieval.rerank.score_candidates",
        side_effect=RerankFailed(reason, usage),
    ):
        output, result = rerank_lists(
            "test query", ["DCP-T830DW"], [hits], None
        )

    assert output[0] == hits
    assert result.fallback == reason
    assert len(result.before) == 20
    assert result.usage.total_tokens == 120


@pytest.mark.parametrize("limit", [0, -1, 21])
def test_invalid_score_budget_rejected(limit):
    with patch.dict(cfg(), {
        "candidates": 20,
        "score_candidates_limit": limit,
    }), pytest.raises(ValueError):
        rerank_lists(
            "test query",
            ["DCP-T830DW"],
            [make_hits()],
            None,
        )


@pytest.mark.parametrize("limit", [True, False, 10.0, 10.5, "10"])
def test_non_integer_score_budget_rejected(limit):
    with (
        patch.dict(cfg(), {"candidates": 20, "score_candidates_limit": limit}),
        pytest.raises(ValueError, match="integer"),
    ):
        rerank_lists("query", ["DCP-T830DW"], [make_hits()], None)


@pytest.mark.parametrize("shared", [False, True])
@pytest.mark.parametrize("limit", [10, 15, 20])
def test_explicit_budget_is_global(shared, limit):
    from src.retrieval.hybrid import interleave

    first = make_hits()
    second = [(f"other-{i:02}", 1 / i) for i in range(1, 21)]
    if shared:
        second[:3] = first[:3]
    lists = [first, second]
    expected = [cid for cid, _ in interleave(lists, limit)]
    with (
        patch.dict(cfg(), {"candidates": 20, "score_candidates_limit": limit}),
        patch("src.retrieval.rerank.score_candidates", side_effect=mock_score) as scorer,
    ):
        out, result = rerank_lists("query", ["A", "B"], lists, None)
    assert scorer.call_args.args[2] == expected
    assert len(expected) == len(set(expected)) == limit
    assert result.usage.calls == 1
    for original, ranked in zip(lists, out, strict=True):
        assert len(ranked) == len(original)
        assert {cid for cid, _ in ranked} == {cid for cid, _ in original}
        assert [cid for cid, score in ranked if score == -1.0] == [
            cid for cid, _ in original if cid not in expected
        ]


def test_none_budget_preserves_legacy_union_order():
    first = make_hits()
    second = first[:2] + [("other", 0.1)]
    expected = [cid for cid, _ in first] + ["other"]
    with (
        patch.dict(cfg(), {"candidates": 20, "score_candidates_limit": None}),
        patch("src.retrieval.rerank.score_candidates", side_effect=mock_score) as scorer,
    ):
        out, _ = rerank_lists("query", ["A", "B"], [first, second], None)
    assert scorer.call_args.args[2] == expected
    assert [len(hits) for hits in out] == [20, 3]


def test_invalid_json_after_budgeted_call_preserves_usage():
    from src.retrieval.rerank import LlmReply

    hits = make_hits()
    with (
        patch.dict(cfg(), {"candidates": 20, "score_candidates_limit": 10}),
        patch("src.retrieval.rerank.build_prompt", return_value="mock prompt") as build,
    ):
        out, result = rerank_lists(
            "query", ["A"], [hits], None, lambda _: LlmReply("not json", 100, 20)
        )
    assert len(build.call_args.args[2]) == 10
    assert out == [hits]
    assert result.fallback == "parse_error"
    assert result.usage.calls == 1
    assert result.usage.total_tokens == 120


def test_empty_budgeted_candidates_preserve_failure():
    with (
        patch.dict(cfg(), {"candidates": 20, "score_candidates_limit": 10}),
        patch("src.retrieval.rerank.score_candidates") as scorer,
    ):
        out, result = rerank_lists("query", ["A"], [[]], None)
    scorer.assert_not_called()
    assert out == [[]]
    assert result.fallback == "no_candidates"
    assert result.usage.calls == 0
