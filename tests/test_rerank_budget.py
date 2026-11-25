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
    }):
        with patch(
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
    }):
        with pytest.raises(ValueError):
            rerank_lists(
                "test query",
                ["DCP-T830DW"],
                [make_hits()],
                None,
            )
