from decimal import Decimal
from types import SimpleNamespace

import pytest

from src.common import request_budget, usage_audit
from src.evaluation import efficiency, run
from src.generation.grounding_review import CitedFact, Fact, Scope, check_fact
from src.ops.request_log import question_fingerprint
from src.retrieval import multi_query, telemetry
from src.retrieval.query_understanding import analyze


def test_request_audit_zero_known_retry_and_failure(tmp_path):
    lines = []
    req = "run:q"
    q = "q"
    with usage_audit.capture(req, path=tmp_path / "unused", store=lines.extend) as audit:
        with usage_audit.phase("question_embedding"):
            usage_audit.call("embedding", lambda: SimpleNamespace(
                usage={"prompt_tokens": 0, "total_tokens": 0}, model="text-embedding-3-small",
                _request_id="embedding-request",
            ))
        with usage_audit.phase("initial"):
            usage_audit.call("generation", lambda: SimpleNamespace(
                usage={"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120,
                       "prompt_tokens_details": {"cached_tokens": 50}},
                model="gpt-6-luna", service_tier="default", _request_id="generation-request",
            ))
        audit.reconcile(100, 20)
    row = {"run_id": "run", "query_id": "q", "question": q, "kind": "ok", "attempts": 1, "latency_ms": 500,
           "usage": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}}
    logged = {"request_id": req, "usage_audit_id": audit.invocation_id, "question_sha": question_fingerprint(q),
              "input_tokens": 100, "output_tokens": 20, "http_status": 200}
    r = efficiency.request_report(row, lines, [logged])
    assert r["stages"]["question_embedding"]["actual_sdk_tokens"]["total_tokens"] == 0
    assert r["stages"]["initial"]["calls"][0]["provider_request_id"] == "generation-request"
    assert r["actual_sdk_tokens"]["total_tokens"] == 120 and r["official_matches_agent"] is True
    assert Decimal(r["complete_sdk_list_cost_usd"]) == Decimal("0.0000155")
    assert r["sdk_internal_retries"] is None
    with usage_audit.capture(req, path=tmp_path / "unused", store=lines.extend) as failed:
        with usage_audit.phase("reconfirm"), pytest.raises(TimeoutError):
            def fail():
                raise TimeoutError

            usage_audit.call("generation", fail)
        failed.reconcile(0, 0)
    failed_row = {**logged, "usage_audit_id": failed.invocation_id, "input_tokens": 0,
                  "output_tokens": 0, "http_status": 504}
    r = efficiency.request_report({**row, "attempts": 2}, lines, [failed_row, logged])
    assert r["runner_retries"] == 1 and r["agent_invocations_observed"] == 2
    assert r["stages"]["reconfirm"]["failures"] == 1 and r["actual_sdk_tokens"] is None
    assert r["stages"]["question_embedding"]["known_sdk_tokens"]["total_tokens"] == 0
    assert r["official_matches_agent"] is True and r["complete_sdk_list_cost_usd"] is None


def test_efficiency_latency_includes_failed_requests():
    base = {"run_id": "r", "attempts": 1, "question": "q"}
    rows = [{**base, "query_id": "1", "kind": "ok", "latency_ms": 1000},
            {**base, "query_id": "2", "kind": "timeout", "latency_ms": 60_000}]
    report = efficiency.summarize(rows, [], [])
    assert report["measured_all_outcome_latency"] == 2
    assert report["latency_ms"]["p50"] == 30500 and report["latency_ms"]["max"] == 60000
    assert report["requests"]["r:2"]["actual_sdk_tokens"] is None


def test_budget_and_nested_exclusive_timing(monkeypatch):
    clock = [1.0]
    monkeypatch.setattr(telemetry.time, "perf_counter", lambda: clock[0])
    with request_budget.capture(seconds=10, clock=lambda: clock[0]) as budget, telemetry.capture() as trace:
        with telemetry.span("pipeline"):
            clock[0] += 1
            with telemetry.span("sdk"):
                clock[0] += 3
        assert budget.timeout_for(20, reserve_s=2, minimum_s=1) == 4
        assert budget.timeout_for(20, reserve_s=2, minimum_s=5) is None
    times = trace.snapshot()["exclusive_stages"]
    assert times["pipeline"]["ms"] == 1000 and times["sdk"]["ms"] == 3000
    assert request_budget.current() is None


def test_same_scope_subquery_reuse_preserves_per_group_rrf():
    analysis = analyze("MFC-L2805DW와 MFC-L2885DW의 급지 용량과 레이저 모델 공통 사양")
    groups = [[model] for model in analysis.requested_models]
    plan = multi_query.plan(analysis, list(analysis.requested_models))
    initial = [[("base1", 1)], [("base2", 1)]]

    def hits(text, models):
        return [((text + models[-1]), 1)]

    expected = [multi_query.weighted_rrf([rank, *(hits(s.text, list(s.models)) for s in subs)],
                                        [1, *[multi_query.SUB_TOTAL_WEIGHT / len(subs)] * len(subs)], 20)
                for rank, group in zip(initial, groups, strict=True)
                if (subs := multi_query.subqueries_for(plan, group))]
    calls = []

    def search(text, models):
        calls.append((text, tuple(models)))
        return hits(text, models)

    with telemetry.capture() as trace:
        actual = multi_query.apply(plan, groups, initial, search, 20)
    assert actual == expected and len(calls) == 3 and trace.snapshot()["search_reuses"] == 1


def test_manifest_mismatch_blocks_before_invoke(monkeypatch):
    manifest = {"version": 1, "git_sha": "a" * 40, "tracked_dirty": False, "issues": [],
                "retrieval_config": "B_hybrid", "settings": {"model": "gpt-6-luna"},
                "corpus_fingerprint": "corpus", "corpus_count": 1, "evidence_fingerprint": "evidence",
                "index_fingerprint": "corpus", "pdf_sha256": {"doc": "sha"}}
    monkeypatch.setattr(run, "get_health", lambda *_a, **_k: (200, {
        "commit": "a" * 7, "runtime_manifest": manifest,
    }, None))
    monkeypatch.setattr(run, "run_one", lambda *_a: pytest.fail("run should be blocked"))
    assert run.verify_server_runtime("test", "B_hybrid", "gpt-6-luna") == manifest
    with pytest.raises(SystemExit, match="HOLD"):
        run.run("test", [], "C_rerank", None, None, verify_runtime=True)


def test_typed_grounding_distinguishes_missing_scope_and_accepts_independent_model_rows():
    def fact(models, item, conditions, n=11):
        return Fact(Scope(frozenset(models), item, conditions), "value", Decimal(n), "kg")

    a, b = "A", "B"
    clear = frozenset()
    verified = (CitedFact("left", fact([a], "weight", clear)), CitedFact("right", fact([b], "weight", clear)))
    assert check_fact(fact([a, b], "weight", clear), verified) == "supported"
    assert check_fact(fact([a], None, clear), verified) == "unmeasured"
    assert check_fact(fact([a], "weight", None), verified) == "unmeasured"
    assert check_fact(fact([a], "weight", clear), (CitedFact("unknown", fact([a], "weight", None)),)) == "unmeasured"
    assert check_fact(fact([a], "weight", frozenset({"other"})), verified) == "unsupported"
