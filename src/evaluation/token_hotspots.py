"""Offline SDK Usage hotspot report. No model calls or answer text in output."""
from collections import defaultdict
from src.evaluation.efficiency import stage_usage


def summarize(rows, events):
    calls=defaultdict(list)
    requests=defaultdict(list)
    for e in events:
        rid=e.get("request_id")
        if e.get("event") in {"call_started", "call_finished"}:
            calls[rid].append(e)
        if e.get("event") == "request_finished":
            requests[rid].append(e)
    per_question=defaultdict(list); missing=[]
    for r in rows:
        rid=f"{r['run_id']}:{r['query_id']}"
        started=[e for e in calls[rid] if e["event"]=="call_started"]
        finished=[e for e in calls[rid] if e["event"]=="call_finished"]
        keys=lambda es: sorted((str(e.get("invocation_id")),str(e.get("call_id"))) for e in es)
        usage=[stage_usage(e) for e in finished]
        if (not requests[rid] or not all(x.get("audit_complete") is True for x in requests[rid])
                or keys(started)!=keys(finished) or any(u is None for u in usage)):
            missing.append(rid);continue
        generation=[u for e,u in zip(finished,usage) if e.get("stage")=="generation"]
        per_question[r["query_id"]].append({"sdk_total":sum(u["total_tokens"] for u in usage),
            "generation_input":sum(u["input_tokens"] for u in generation),
            "generation_output":sum(u["output_tokens"] for u in generation),
            "generation_calls":len(generation), "sdk_calls":len(finished)})
    summary=[]
    for q,entries in per_question.items():
        summary.append({"query_id":q,"observations":len(entries),**{
            f"mean_{key}":sum(e[key] for e in entries)/len(entries) for key in entries[0]},
            "max_generation_input":max(e["generation_input"] for e in entries)})
    summary.sort(key=lambda e:(-e["mean_sdk_total"],e["query_id"]))
    return {"top10":summary[:10],"observed_questions":len(summary),"missing_requests":missing,
            "generation_input_over_4000": [e for e in summary if e["max_generation_input"]>4000],
            "scope":"SDK reported totals including correction and embedding; input is per request, not per call"}
