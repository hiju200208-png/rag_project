"""Read-only, strict reconciliation of call journals and the API request log.

Every API row in scope must link (usage_audit_id) to exactly one complete journal
invocation whose raw usage matches the reported totals. Unlinked, duplicate or
invalid links fail. An empty scope fails. Legacy rows are excluded only by an
explicit --since boundary; rows whose time cannot be read stay in scope.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime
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


def _before(row: dict, since: datetime | None) -> bool:
    """True only when the row has a readable timezone-aware ts strictly before since."""
    if since is None:
        return False
    try:
        ts = datetime.fromisoformat(row["ts"])
    except (KeyError, TypeError, ValueError):
        return False
    return ts.tzinfo is not None and ts < since


def verify(journal: list[dict], api_rows: list[dict], since: datetime | None = None) -> dict:
    """Count issues without printing request IDs, prompts or evidence text."""
    excluded_journal = sum(_before(r, since) for r in journal)
    excluded_api = sum(_before(r, since) for r in api_rows)
    journal = [r for r in journal if not _before(r, since)]
    api_rows = [r for r in api_rows if not _before(r, since)]
    groups = defaultdict(list)
    invalid = 0
    for row in journal:
        iid = row.get("invocation_id")
        if row.get("version") != 1 or not isinstance(iid, str) or not iid:
            invalid += 1
            continue
        groups[iid].append(row)
    api_groups = defaultdict(list)
    unlinked = 0
    for row in api_rows:
        iid = row.get("usage_audit_id")
        if isinstance(iid, str) and iid:
            api_groups[iid].append(row)
        else:
            unlinked += 1  # missing or invalid link inside scope: never a pass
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
    invocations = len(set(groups) | set(api_groups))
    result = {"mode": "strict", "since": since.isoformat() if since else None,
              "excluded_before_since": {"journal_rows": excluded_journal, "api_rows": excluded_api},
              "api_rows_in_scope": len(api_rows), "invocations": invocations,
              "invalid_journal_rows": invalid, "unlinked_api_rows": unlinked,
              "results": dict(sorted(counts.items()))}
    return result


def passed(result: dict) -> bool:
    """Strict pass: a non-empty scope where every invocation and every API row verifies."""
    return bool(result["invocations"] > 0 and result["api_rows_in_scope"] > 0
                and not result.get("malformed_journal_lines") and not result.get("malformed_api_lines")
                and not result["invalid_journal_rows"] and not result["unlinked_api_rows"]
                and result["results"].get("verified", 0) == result["invocations"] == result["api_rows_in_scope"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", type=Path)
    parser.add_argument("--api-log", type=Path)
    parser.add_argument("--supabase", action="store_true",
                        help="read <RAG_DB_SCHEMA>.usage_audit and request_logs instead of files (Vercel server)")
    parser.add_argument("--since", help="exclude rows strictly before this timezone-aware ISO time "
                        "(e.g. 2026-11-25T13:00+09:00). Use an isolated log file when possible.")
    args = parser.parse_args()
    since = None
    if args.since:
        try:
            since = datetime.fromisoformat(args.since)
        except ValueError:
            since = None
        if since is None or since.tzinfo is None:
            print("INVALID: --since needs a timezone-aware ISO time")
            return 2
    files = args.journal is not None and args.api_log is not None
    if (args.supabase and (args.journal or args.api_log)) or (not args.supabase and not files):
        print("INVALID: give --journal and --api-log, or --supabase alone")
        return 2
    try:
        if args.supabase:
            from src.ops import request_log

            journal, jbad = request_log.load_usage_audit_supabase(), 0
            api, abad = request_log.load_supabase(), 0
        else:
            journal, jbad = read_rows(args.journal)
            api, abad = read_rows(args.api_log)
    except Exception as exc:  # noqa: BLE001 - OSError (files) or RetrievalError (DB): never a pass
        print(f"UNAVAILABLE: {type(exc).__name__}")
        return 2
    result = verify(journal, api, since)
    result["malformed_journal_lines"] = jbad
    result["malformed_api_lines"] = abad
    result["passed"] = passed(result)
    print(json.dumps(result, indent=2, ensure_ascii=True))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
