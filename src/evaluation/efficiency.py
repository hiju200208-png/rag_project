"""Offline stage accounting for Runner rows, Usage Audit and agent logs."""
from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

from src.common.usage_audit import _usage_reason
from src.evaluation.metrics import percentile, reported_tokens
from src.evaluation.run import read_log
from src.ops.request_log import question_fingerprint
from src.ops.usage_audit_check import passed, verify

STAGES = ("question_embedding", "additional_search_embedding", "rerank", "initial",
          "correction", "reconfirm", "other", "unclassified_embedding")
PRICE_DATE = "2026-11-26"
D = Decimal


def stage_of(call: dict) -> str:
    stage, phase = call.get("stage"), call.get("phase")
    if stage == "embedding":
        return phase if phase in STAGES[:2] else "unclassified_embedding"
    if stage == "rerank":
        return "rerank"
    if stage == "generation":
        if phase in {"empty_retry", "grounding_retry", "correction"}:
            return "correction"
        if phase == "initial":
            return "initial"
        if phase in {"reconfirm", "abstain_recheck", "abstention_recheck"}:
            return "reconfirm"
    return "other"


def stage_usage(call: dict) -> dict | None:
    raw = call.get("raw_usage")
    if not isinstance(raw, dict) or call.get("missing_reason") or _usage_reason(call.get("stage"), raw):
        return None
    return {"input_tokens": raw["prompt_tokens"],
            "output_tokens": 0 if call.get("stage") == "embedding" else raw["completion_tokens"],
            "total_tokens": raw["total_tokens"]}


def list_price(call: dict, tokens: dict | None) -> Decimal | None:
    """USD public list price when the observed model and billed token split suffice."""
    if tokens is None:
        return None
    provider_model = call.get("response_model")
    if provider_model == "text-embedding-3-small" and call.get("stage") == "embedding":
        return tokens["input_tokens"] * D("0.02") / 1_000_000 if tokens["total_tokens"] == tokens["input_tokens"] else None
    if provider_model != "gpt-6-luna" or call.get("service_tier") not in {"default", "standard"}:
        return None
    details = call["raw_usage"].get("prompt_tokens_details")
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    if type(cached) is not int or not 0 <= cached <= tokens["input_tokens"]:
        return None
    # Include observed cache writes only when their billing mode is known.
    if call["raw_usage"].get("cache_write_tokens") or details.get("cache_write_tokens"):
        return None
    long_context = tokens["input_tokens"] > 272_000
    input_rate, cache_rate, output_rate = (
        (D("0.20"), D("0.02"), D("0.75")) if long_context else (D("0.10"), D("0.01"), D("0.50"))
    )
    return ((tokens["input_tokens"] - cached) * input_rate + cached * cache_rate
            + tokens["output_tokens"] * output_rate) / 1_000_000


def request_report(row: dict, events: list[dict], records: list[dict]) -> dict:
    starts = Counter((e.get("invocation_id"), e.get("call_id"))
                     for e in events if e.get("event") == "call_started")
    finished = [e for e in events if e.get("event") == "call_finished"]
    ends = Counter((e.get("invocation_id"), e.get("call_id")) for e in finished)
    audit = verify(events, records)
    attempts = row.get("attempts")
    linked = (type(attempts) is int and attempts > 0 and attempts == len(records)
              and isinstance(row.get("question"), str)
              and all(r.get("question_sha") == question_fingerprint(row["question"]) for r in records))
    complete = linked and passed(audit)
    stage_rows = defaultdict(list)
    for event in finished:
        usage = stage_usage(event)
        cost = list_price(event, usage)
        stage_rows[stage_of(event)].append({
            "invocation_id": event.get("invocation_id"), "call_id": event.get("call_id"),
            "ordinal": event.get("sdk_ordinal"), "provider_request_id": event.get("provider_request_id"),
            "outcome": event.get("sdk_outcome") or (
                "failure" if str(event.get("missing_reason")).startswith("sdk_exception:") else "success"),
            "latency_ms": event.get("latency_ms"), "usage": usage, "cost_usd": str(cost) if cost is not None else None,
            "missing_reason": event.get("missing_reason"),
        })
    stages = {}
    for stage in STAGES:
        calls = stage_rows[stage]
        known = [c["usage"] for c in calls if c["usage"] is not None]
        totals = {key: sum(u[key] for u in known) for key in ("input_tokens", "output_tokens", "total_tokens")}
        stages[stage] = {
            "observed_calls": len(calls), "successes": sum(c["outcome"] == "success" for c in calls),
            "failures": sum(c["outcome"] == "failure" for c in calls),
            "missing_usage": len(calls) - len(known),
            "known_sdk_tokens": totals if known or complete else None,
            "actual_sdk_tokens": totals if complete and len(known) == len(calls) else None,
            "calls": calls,
        }
    totals = {key: sum(stage["actual_sdk_tokens"][key] for stage in stages.values())
              for key in ("input_tokens", "output_tokens", "total_tokens")} if complete else None
    costs = [c["cost_usd"] for calls in stage_rows.values() for c in calls]
    official_total, official_status = reported_tokens(row)
    official_matches = None
    final_records = records if attempts == 1 else [r for r in records if r.get("http_status") == 200]
    if linked and len(final_records) == 1 and official_status == "reported":
        usage = row["usage"]
        official_matches = all(final_records[0].get(key) == usage[key] for key in ("input_tokens", "output_tokens"))
    return {
        "query_id": row.get("query_id"), "kind": row.get("kind"), "latency_ms": row.get("latency_ms"),
        "runner_attempts": attempts, "runner_retries": max(0, attempts - 1) if type(attempts) is int else None,
        "sdk_internal_retries": None, "sdk_unfinished": sum((starts - ends).values()),
        "agent_invocations_observed": len(records), "stages": stages,
        "stage_attribution_complete": complete and not (stage_rows["unclassified_embedding"] or stage_rows["other"]),
        "actual_sdk_tokens": totals,
        "official_total_tokens": official_total, "official_usage_status": official_status,
        "official_matches_agent": official_matches,
        "complete_sdk_list_cost_usd": str(sum(map(D, costs), D(0))) if complete and None not in costs else None,
        "agent_exclusive_stages": [(r.get("retrieval_trace") or {}).get("exclusive_stages") for r in records],
        "audit": audit,
    }


def summarize(rows: list[dict], journal: list[dict], agent: list[dict]) -> dict:
    j, a = defaultdict(list), defaultdict(list)
    for event in journal:
        j[event.get("request_id")].append(event)
    for row in agent:
        a[row.get("request_id")].append(row)
    output = {}
    for row in rows:
        request = f"{row['run_id']}:{row['query_id']}"
        if request in output:
            raise ValueError("duplicate Runner request")
        output[request] = request_report(row, j[request], a[request])
    times = [p["latency_ms"] for p in output.values()
             if type(p["latency_ms"]) in (int, float) and math.isfinite(p["latency_ms"]) and p["latency_ms"] >= 0]
    return {"price_date": PRICE_DATE, "rows": len(output),
            "outcomes": dict(Counter(r["kind"] for r in output.values())),
            "measured_all_outcome_latency": len(times),
            "latency_ms": {"p50": percentile(times, 50), "p95": percentile(times, 95),
                           "max": max(times, default=None)},
            "requests": output}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("run", "journal", "agent", "output"):
        parser.add_argument(f"--{key}", type=Path, required=True)
    args = parser.parse_args()
    result = summarize(read_log(args.run), read_log(args.journal), read_log(args.agent))
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps({key: value for key, value in result.items() if key != "requests"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
