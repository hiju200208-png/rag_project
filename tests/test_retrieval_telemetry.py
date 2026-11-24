from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace as NS

import pytest

from src.retrieval import telemetry as t


def outcome(info=None, recovery=None, context=None):
    return NS(result=NS(candidates=["x"]), rerank=info,
              llm_usage=NS(as_dict=lambda: {"input_tokens": 3, "output_tokens": 2, "total_tokens": 5}),
              recovery=recovery, context_decision=context)


@pytest.mark.parametrize("info,status", [(None, "not_attempted"), ({"skipped": "comparison"}, "skipped"),
                                         ({"fallback": "timeout"}, "fallback"), ({"latency_ms": 2}, "success")])
def test_rerank_states(info, status):
    @t.trace_search
    def search(*, method):
        t.base_method("B_hybrid")
        return outcome(info)
    with t.capture() as trace:
        search(method="C_rerank")
    row = trace.snapshot()["searches"][0]
    assert (row["method"], row["base"], row["rerank_status"]) == ("C_rerank", "B_hybrid", status)
    assert row["rerank_tokens"]["total_tokens"] == 5
    assert row["status"] == "ok"


def test_stage_reuse_and_sdk_usage_distinguished():
    @t.trace_search
    def search(*, method):
        t.observe("embedding", lambda: 1)
        t.observe("embedding_sdk", lambda: 1)
        t.embedding_usage(NS(usage=NS(total_tokens=17)))
        t.embedding_reuse()
        t.observe("vector", lambda: 2)
        t.observe("vector", lambda: 2)
        return outcome()
    with t.capture() as trace:
        search(method="B_hybrid")
    row = trace.snapshot()["searches"][0]
    assert row["embedding_reuses"] == 1
    assert row["embedding_tokens"] == 17 and row["embedding_usage_reports"] == 1
    assert row["stages"]["vector"]["calls"] == 2
    assert row["stages"]["embedding_sdk"]["calls"] == 1


def test_unreported_usage_is_none_and_no_text_leak():
    @t.trace_search
    def search(query, *, method):
        t.embedding_usage(NS(usage=NS(total_tokens=True)))
        return outcome()
    with t.capture() as trace:
        search("secret question", method="A_vector")
    assert trace.snapshot()["searches"][0]["embedding_tokens"] is None
    assert "secret question" not in str(trace.snapshot())


def test_failure_preserves_exception_and_records_stage():
    error = RuntimeError("secret")
    def fail():
        raise error
    @t.trace_search
    def search(*, method):
        return t.observe("bm25", fail)
    with t.capture() as trace, pytest.raises(RuntimeError) as caught:
        search(method="B_hybrid")
    assert caught.value is error
    row = trace.snapshot()["searches"][0]
    assert row["status"] == "error" and row["stages"]["bm25"]["errors"] == 1
    assert "secret" not in str(row)


def test_optional_b05_data():
    @t.trace_search
    def search(*, method):
        return outcome(recovery=NS(reason="no_signal_gain", searched=2), context=NS(context_k=8))
    with t.capture() as trace:
        search(method="B_hybrid")
    row = trace.snapshot()["searches"][0]
    assert (row["recovery_reason"], row["recovery_searches"], row["context_k"]) == ("no_signal_gain", 2, 8)


def test_nested_and_concurrent_captures():
    @t.trace_search
    def search(*, method):
        return outcome()
    def run(method):
        with t.capture() as trace:
            search(method=method)
        return trace.snapshot()
    with t.capture() as outer:
        with ThreadPoolExecutor(max_workers=2) as pool:
            a, b = pool.map(run, ["A_vector", "C_rerank"])
        nested = run("B_hybrid")
        search(method="A_vector")
    assert [x["method"] for x in outer.snapshot()["searches"]] == ["A_vector"]
    assert a["searches"][0]["method"] == "A_vector"
    assert b["searches"][0]["method"] == "C_rerank"
    assert nested["searches"][0]["method"] == "B_hybrid"


def test_no_capture_and_no_search():
    expected = outcome()
    @t.trace_search
    def search(*, method):
        return expected
    assert search(method="B_hybrid") is expected
    with t.capture() as trace:
        assert t.observe("x", lambda: expected) is expected
    assert trace.snapshot()["searches"] == []
