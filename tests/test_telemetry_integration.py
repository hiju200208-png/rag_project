"""B06 wiring checks: real fixture indexes and fake SDK, no paid calls."""
from types import SimpleNamespace as NS

import pytest

from src.retrieval import base, telemetry
from src.retrieval.embedding import embed_with
from tests.test_retrieve import env  # noqa: F401


@pytest.mark.parametrize("method", ["A_vector", "B_hybrid"])
def test_capture_does_not_change_search_result(env, method):  # noqa: F811
    question = "DCP-T830DW 용지 걸림"
    before = base.search_with(question, method=method, k=20, models=None, **env)
    with telemetry.capture() as trace:
        after = base.search_with(question, method=method, k=20, models=None, **env)
    assert before.result.model_dump(exclude={"latency_ms"}) == after.result.model_dump(exclude={"latency_ms"})
    row = trace.snapshot()["searches"][0]
    assert row["base"] == method and row["status"] == "ok"
    assert row["stages"]["embedding"]["calls"] == 1
    assert row["stages"]["vector"]["calls"] == 1
    assert "embedding_sdk" not in row["stages"]  # fixture uses fake embedding
    if method == "B_hybrid":
        assert row["stages"]["bm25"]["calls"] == 1
        assert row["stages"]["rrf"]["calls"] == 1


def test_sdk_report_is_distinct_from_vector_invocation():
    @telemetry.trace_search
    def search(*, method):
        client = NS(embeddings=NS(create=lambda **kw: NS(
            data=[NS(index=0, embedding=[1.0])], usage=NS(total_tokens=4))))
        assert embed_with(client, ["synthetic input"]) == [[1.0]]
        return base.SearchOutcome(result=NS(candidates=[]))

    with telemetry.capture() as trace:
        search(method="A_vector")
    row = trace.snapshot()["searches"][0]
    assert row["stages"]["embedding_sdk"]["calls"] == 1
    assert row["embedding_tokens"] == 4


def test_api_trace_stays_in_local_log(monkeypatch):
    from src import api
    from src.common.schemas import AgentResult, InvokeRequest, Metrics, Status
    from src.generation import answer as generation
    from src.ops import request_log

    @telemetry.trace_search
    def search(*, method):
        telemetry.base_method("B_hybrid")
        return base.SearchOutcome(result=NS(candidates=[]))

    def fake_answer(question):
        search(method="B_hybrid")
        return AgentResult(status=Status.INSUFFICIENT_EVIDENCE, answer="근거 부족",
                           metrics=Metrics(input_tokens=2, output_tokens=1))

    rows = []
    monkeypatch.setattr(generation, "answer", fake_answer)
    monkeypatch.setattr(api, "git_short_sha", lambda: "testsha")
    monkeypatch.setattr(request_log, "write_record", rows.append)
    result = api.invoke(InvokeRequest(question="synthetic input"))
    assert result.abstained and result.usage.total_tokens == 3
    assert "retrieval_trace" not in result.model_dump()
    assert rows[0]["retrieval_trace"]["searches"][0]["base"] == "B_hybrid"
    assert "synthetic input" not in str(rows[0])
