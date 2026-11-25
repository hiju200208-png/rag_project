"""Read-only reconciliation of call journals and the existing API request log."""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from src.common.usage_audit import _usage_reason


def read_rows(path: Path) -> tuple[list[dict], int]:
    rows, invalid = [], 0
    with path.open(encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise TypeError("row is not an object")
                rows.append(row)
            except (ValueError, TypeError):
                invalid += 1
    return rows, invalid


def verify(journal: list[dict], api_rows: list[dict]) -> dict:
    """Count issues without printing request IDs, prompts or evidence text."""
    groups = defaultdict(list)
    invalid = 0
    for row in journal:
        iid = row.get("invocation_id")
        if row.get("version") != 1 or not isinstance(iid, str) or not iid:
            invalid += 1
            continue
        groups[iid].append(row)
    api_groups = defaultdict(list)
    for row in api_rows:
        iid = row.get("usage_audit_id")
        if isinstance(iid, str) and iid:
            api_groups[iid].append(row)
    counts = Counter()
    for iid in set(groups) | set(api_groups):
        records = groups[iid]
        starts = [r for r in records if r.get("event") == "request_started"]
        ends = [r for r in records if r.get("event") == "request_finished"]
        call_starts = [r.get("call_id") for r in records if r.get("event") == "call_started"]
        calls = [r for r in records if r.get("event") == "call_finished"]
        call_ends = [r.get("call_id") for r in calls]
        if (len(starts) != 1 or len(ends) != 1 or any(not isinstance(i, str) or not i for i in call_starts)
                or any(not isinstance(i, str) or not i for i in call_ends)
                or len(set(call_starts)) != len(call_starts) or Counter(call_starts) != Counter(call_ends)
                or len(records) != len(starts) + len(ends) + len(call_starts) + len(calls)):
            counts["incomplete_or_invalid_journal"] += 1
            continue
        if any(r.get("stage") not in {"rerank", "generation", "embedding"} for r in calls):
            counts["invalid_call_stage"] += 1
            continue
        if any(r.get("missing_reason") or not isinstance(r.get("raw_usage"), dict)
               or _usage_reason(r["stage"], r["raw_usage"]) for r in calls):
            counts["missing_or_invalid_usage"] += 1
            continue
        llm = [r["raw_usage"] for r in calls if r["stage"] != "embedding"]
        embedding = [r["raw_usage"] for r in calls if r["stage"] == "embedding"]
        input_tokens = sum(r["prompt_tokens"] for r in llm)
        output_tokens = sum(r["completion_tokens"] for r in llm)
        end = ends[0]
        api = api_groups[iid]
        if len(api) != 1:
            counts["missing_or_duplicate_api_record"] += 1
            continue
        if (end.get("audit_complete") is not True or end.get("llm_totals_match") is not True
                or end.get("llm_calls") != len(llm) or end.get("embedding_calls") != len(embedding)
                or end.get("llm_total_tokens") != input_tokens + output_tokens
                or end.get("embedding_total_tokens") != sum(r["total_tokens"] for r in embedding)
                or end.get("reported_input_tokens") != input_tokens
                or end.get("reported_output_tokens") != output_tokens
                or api[0].get("input_tokens") != input_tokens or api[0].get("output_tokens") != output_tokens):
            counts["aggregate_mismatch_or_incomplete"] += 1
            continue
        counts["verified"] += 1
    return {"invocations": len(set(groups) | set(api_groups)), "invalid_journal_rows": invalid,
            "legacy_or_unlinked_api_rows": len(api_rows) - sum(map(len, api_groups.values())),
            "results": dict(sorted(counts.items()))}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", required=True, type=Path)
    parser.add_argument("--api-log", required=True, type=Path)
    args = parser.parse_args()
    try:
        journal, jbad = read_rows(args.journal)
        api, abad = read_rows(args.api_log)
    except OSError as exc:
        print(f"UNAVAILABLE: {type(exc).__name__}")
        return 2
    result = verify(journal, api)
    result["malformed_journal_lines"] = jbad
    result["malformed_api_lines"] = abad
    print(json.dumps(result, indent=2, ensure_ascii=True))
    return 0 if (result["invocations"] > 0 and not jbad and not abad and not result["invalid_journal_rows"]
                 and result["results"].get("verified", 0) == result["invocations"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
