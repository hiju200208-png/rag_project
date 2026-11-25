import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from src.common import usage_audit as audit


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def response(usage=None, request_id="req-provider"):
    return SimpleNamespace(usage=usage, _request_id=request_id, id="completion-1", model="gpt-6-luna")


def usage(n=10, m=3):
    return {"prompt_tokens": n, "completion_tokens": m, "total_tokens": n + m,
            "prompt_tokens_details": {"cached_tokens": 2}, "completion_tokens_details": {"reasoning_tokens": 1}}


def test_original_usage_and_identifiers(tmp_path):
    path = tmp_path / "audit.jsonl"
    original = usage()
    result = response(original)
    with audit.capture("runner-1", path=path) as scope:
        with audit.phase("initial"):
            assert audit.call("generation", lambda **kw: result, model="gpt-6-luna", secret="not-logged") is result
        scope.reconcile(10, 3)
    saved = rows(path)
    assert [r["event"] for r in saved] == ["request_started", "call_started", "call_finished", "request_finished"]
    assert saved[2]["raw_usage"] == original
    assert saved[2]["phase"] == "initial"
    assert saved[2]["provider_request_id"] == "req-provider"
    assert saved[1]["call_id"] == saved[2]["call_id"]
    assert saved[-1]["audit_complete"] is True
    assert "not-logged" not in path.read_text(encoding="utf-8")


def test_sdk_dump_retains_nested_fields(tmp_path):
    class ProviderUsage:
        def model_dump(self, *, mode, exclude_unset):
            assert mode == "json" and exclude_unset is True
            return usage()

    path = tmp_path / "audit.jsonl"
    with audit.capture(None, path=path) as scope:
        audit.call("rerank", lambda: response(ProviderUsage(), None))
        scope.reconcile(10, 3)
    record = rows(path)[2]
    assert record["raw_usage"] == usage()
    assert record["request_id_source"] == "internal_call_id"
    assert record["call_id"]


def test_multiple_calls_and_embedding_separate(tmp_path):
    path = tmp_path / "audit.jsonl"
    with audit.capture("r", path=path) as scope:
        audit.call("embedding", lambda: response({"prompt_tokens": 5, "total_tokens": 5}))
        audit.call("rerank", lambda: response(usage(20, 4)))
        for phase in ("initial", "empty_retry", "grounding_retry"):
            with audit.phase(phase):
                audit.call("generation", lambda: response(usage(10, 3)))
        scope.reconcile(50, 13)
    summary = rows(path)[-1]
    assert summary["llm_calls"] == 4
    assert summary["llm_total_tokens"] == 63
    assert summary["embedding_total_tokens"] == 5
    assert summary["audit_complete"] is True


@pytest.mark.parametrize("raw,reason", [
    (None, "provider_usage_missing"),
    ({"prompt_tokens": 4}, "invalid_or_missing_token_fields"),
    ({"prompt_tokens": True, "completion_tokens": 2, "total_tokens": 3}, "invalid_or_missing_token_fields"),
    ({"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 9}, "invalid_provider_total"),
])
def test_missing_usage_never_means_zero(tmp_path, raw, reason):
    path = tmp_path / "audit.jsonl"
    with audit.capture("r", path=path) as scope:
        audit.call("generation", lambda: response(raw))
        scope.reconcile(0, 0)
    saved = rows(path)
    assert saved[2]["missing_reason"] == reason
    assert saved[-1]["llm_total_tokens"] is None
    assert saved[-1]["llm_totals_match"] is None
    assert saved[-1]["audit_complete"] is False


def test_exception_is_preserved_and_recorded(tmp_path):
    path = tmp_path / "audit.jsonl"
    err = TimeoutError("secret error body")
    with pytest.raises(TimeoutError) as caught, audit.capture("r", path=path):
        audit.call("rerank", lambda: (_ for _ in ()).throw(err))
    assert caught.value is err
    saved = rows(path)
    assert saved[2]["missing_reason"] == "sdk_exception:TimeoutError"
    assert saved[-1]["outcome"] == "request_interrupted"
    assert saved[-1]["audit_complete"] is False
    assert "secret error body" not in path.read_text(encoding="utf-8")


def test_mismatched_aggregate(tmp_path):
    path = tmp_path / "audit.jsonl"
    with audit.capture("r", path=path) as scope:
        audit.call("rerank", lambda: response(usage()))
        scope.reconcile(1, 0)
    summary = rows(path)[-1]
    assert summary["llm_total_tokens"] == 13
    assert summary["llm_totals_match"] is False
    assert summary["audit_complete"] is False


def test_no_call_and_outside_scope(tmp_path):
    path = tmp_path / "audit.jsonl"
    original = response(usage())
    assert audit.call("generation", lambda: original) is original
    assert not path.exists()
    with audit.capture("r", path=path) as scope:
        scope.reconcile(0, 0)
    assert rows(path)[-1]["audit_complete"] is True
    assert rows(path)[-1]["llm_calls"] == 0


def test_nested_scope(tmp_path):
    path = tmp_path / "audit.jsonl"
    with audit.capture("outer", path=path) as outer:
        audit.call("rerank", lambda: response(usage()))
        with audit.capture("inner", path=path) as inner:
            audit.call("generation", lambda: response(usage(2, 1)))
            inner.reconcile(2, 1)
        audit.call("generation", lambda: response(usage()))
        outer.reconcile(20, 6)
    assert len(outer.calls) == 2 and len(inner.calls) == 1
    assert all(r["audit_complete"] for r in rows(path) if r["event"] == "request_finished")


def test_concurrent_request_isolation(tmp_path):
    path = tmp_path / "audit.jsonl"

    def work(i):
        with audit.capture(str(i), path=path) as scope:
            audit.call("generation", lambda: response(usage(i, 1)))
            scope.reconcile(i, 1)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(work, range(8)))
    saved = rows(path)
    summaries = [r for r in saved if r["event"] == "request_finished"]
    assert len(summaries) == 8 and len({r["invocation_id"] for r in summaries}) == 8
    assert all(r["audit_complete"] and r["llm_calls"] == 1 for r in summaries)


def test_write_failure_does_not_change_answer(tmp_path):
    with audit.capture("r", path=tmp_path) as scope:
        assert audit.call("generation", lambda: response(usage())).usage == usage()
        scope.reconcile(10, 3)
        assert scope.summary()["audit_complete"] is False
        assert scope.write_errors > 0


def test_offline_verifier_recalculates_from_raw(tmp_path):
    from src.ops.usage_audit_check import verify

    path = tmp_path / "audit.jsonl"
    with audit.capture("runner", path=path) as scope:
        audit.call("rerank", lambda: response(usage()))
        scope.reconcile(10, 3)
    journal = rows(path)
    api_rows = [{"usage_audit_id": scope.invocation_id, "input_tokens": 10, "output_tokens": 3}]
    assert verify(journal, api_rows)["results"] == {"verified": 1}
    api_rows[0]["input_tokens"] = 0
    assert verify(journal, api_rows)["results"] == {"aggregate_mismatch_or_incomplete": 1}
    assert verify(journal[:-2], api_rows)["results"] == {"incomplete_or_invalid_journal": 1}


def test_offline_verifier_does_not_treat_legacy_as_zero():
    from src.ops.usage_audit_check import verify

    result = verify([], [{"input_tokens": 20, "output_tokens": 2}])
    assert result["invocations"] == 0
    assert result["unlinked_api_rows"] == 1


# --- strict CLI (review P1: false success) ---
def one_request(path, request_id="r1", n=10, m=3):
    with audit.capture(request_id, path=path) as scope:
        audit.call("rerank", lambda: response(usage(n, m)))
        scope.reconcile(n, m)
    return scope.invocation_id


def run_cli(tmp_path, journal_path, api_rows, *extra, raw_api=None):
    import sys

    from src.ops import usage_audit_check as chk
    api = tmp_path / "api.jsonl"
    api.write_text(raw_api if raw_api is not None else "".join(json.dumps(r) + "\n" for r in api_rows),
                   encoding="utf-8")
    old = sys.argv
    sys.argv = ["usage_audit_check", "--journal", str(journal_path), "--api-log", str(api), *extra]
    try:
        return chk.main()
    finally:
        sys.argv = old


def test_cli_linked_request_passes(tmp_path):
    j = tmp_path / "audit.jsonl"
    iid = one_request(j)
    assert run_cli(tmp_path, j, [{"usage_audit_id": iid, "input_tokens": 10, "output_tokens": 3}]) == 0


def test_cli_new_unlinked_api_row_fails(tmp_path, capsys):
    # Review counterexample: one linked request + one API row without usage_audit_id → previously exit 0
    j = tmp_path / "audit.jsonl"
    iid = one_request(j)
    rows_ = [{"usage_audit_id": iid, "input_tokens": 10, "output_tokens": 3},
             {"input_tokens": 5, "output_tokens": 1}]
    assert run_cli(tmp_path, j, rows_) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["unlinked_api_rows"] == 1 and out["passed"] is False


@pytest.mark.parametrize("bad_id", ["", 123, None])
def test_cli_invalid_link_fails(tmp_path, bad_id):
    j = tmp_path / "audit.jsonl"
    iid = one_request(j)
    rows_ = [{"usage_audit_id": iid, "input_tokens": 10, "output_tokens": 3},
             {"usage_audit_id": bad_id, "input_tokens": 1, "output_tokens": 1}]
    assert run_cli(tmp_path, j, rows_) == 1


def test_cli_legacy_excluded_only_with_explicit_since(tmp_path):
    j = tmp_path / "audit.jsonl"
    iid = one_request(j)
    legacy = {"ts": "2026-11-24T10:00:00+09:00", "input_tokens": 5, "output_tokens": 1}
    linked = {"ts": "2099-01-01T00:00:00+09:00", "usage_audit_id": iid, "input_tokens": 10, "output_tokens": 3}
    assert run_cli(tmp_path, j, [legacy, linked]) == 1                      # no boundary → fails
    assert run_cli(tmp_path, j, [legacy, linked], "--since", "2026-11-25T00:00+09:00") == 0


def test_cli_missing_link_inside_scope_fails(tmp_path):
    j = tmp_path / "audit.jsonl"
    iid = one_request(j)
    rows_ = [{"ts": "2099-01-01T00:00:00+09:00", "usage_audit_id": iid, "input_tokens": 10, "output_tokens": 3},
             {"ts": "2099-01-01T00:01:00+09:00", "input_tokens": 5, "output_tokens": 1}]
    assert run_cli(tmp_path, j, rows_, "--since", "2026-11-25T00:00+09:00") == 1


@pytest.mark.parametrize("ts", [None, "not-a-time", "2026-11-24T10:00:00"])
def test_cli_unreadable_time_stays_in_scope(tmp_path, ts):
    # A row cannot be hidden from the check by a missing, malformed or naive timestamp
    j = tmp_path / "audit.jsonl"
    iid = one_request(j)
    unlinked = {"input_tokens": 5, "output_tokens": 1, **({"ts": ts} if ts else {})}
    rows_ = [{"usage_audit_id": iid, "input_tokens": 10, "output_tokens": 3}, unlinked]
    assert run_cli(tmp_path, j, rows_, "--since", "2026-11-25T00:00+09:00") == 1


@pytest.mark.parametrize("since", ["2026-11-25T00:00", "yesterday"])
def test_cli_rejects_naive_or_bad_since(tmp_path, since):
    j = tmp_path / "audit.jsonl"
    iid = one_request(j)
    assert run_cli(tmp_path, j, [{"usage_audit_id": iid, "input_tokens": 10, "output_tokens": 3}],
                   "--since", since) == 2


def test_cli_empty_scope_fails(tmp_path):
    j = tmp_path / "audit.jsonl"
    j.write_text("", encoding="utf-8")
    assert run_cli(tmp_path, j, []) == 1
    iid = one_request(j)
    old = {"ts": "2026-11-24T10:00:00+09:00", "usage_audit_id": iid, "input_tokens": 10, "output_tokens": 3}
    # Everything excluded by --since (API row before; journal rows are "now", so they stay and fail alone)
    assert run_cli(tmp_path, j, [old], "--since", "2026-11-25T00:00+09:00") == 1


def test_cli_malformed_jsonl_fails(tmp_path):
    j = tmp_path / "audit.jsonl"
    iid = one_request(j)
    good = json.dumps({"usage_audit_id": iid, "input_tokens": 10, "output_tokens": 3})
    assert run_cli(tmp_path, j, None, raw_api=good + "\n{broken\n") == 1
    with j.open("a", encoding="utf-8") as f:
        f.write("[1, 2]\n")
    assert run_cli(tmp_path, j, None, raw_api=good + "\n") == 1


def test_cli_duplicate_api_link_and_duplicate_call_fail(tmp_path):
    j = tmp_path / "audit.jsonl"
    iid = one_request(j)
    row = {"usage_audit_id": iid, "input_tokens": 10, "output_tokens": 3}
    assert run_cli(tmp_path, j, [row, row]) == 1
    journal = rows(j)
    call_end = next(r for r in journal if r["event"] == "call_finished")
    with j.open("a", encoding="utf-8") as f:
        f.write(json.dumps(call_end) + "\n")                                   # same call recorded twice
    assert run_cli(tmp_path, j, [row]) == 1


def test_cli_aggregate_mismatch_fails(tmp_path):
    j = tmp_path / "audit.jsonl"
    iid = one_request(j)
    assert run_cli(tmp_path, j, [{"usage_audit_id": iid, "input_tokens": 9, "output_tokens": 3}]) == 1


def test_cli_journal_without_api_row_fails(tmp_path):
    j = tmp_path / "audit.jsonl"
    one_request(j)
    iid2 = one_request(j, "r2")
    assert run_cli(tmp_path, j, [{"usage_audit_id": iid2, "input_tokens": 10, "output_tokens": 3}]) == 1
