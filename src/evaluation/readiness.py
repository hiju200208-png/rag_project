"""Offline DEV replay, paired regression, and two-run readiness gate."""
from __future__ import annotations

import argparse
import json
import math
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

from src.common.config import EVIDENCE_SCORED
from src.evaluation import efficiency, metrics, reviewed_claims
from src.evaluation.dispatch_evidence import verify_dispatch_links
from src.evaluation.run import file_sha256, load_questions, read_log
from src.ops.request_log import question_fingerprint
from src.ops.usage_audit_check import passed, verify
from src.retrieval import evidence_eval
from src.retrieval.corpus import chunks_fingerprint, load_chunks
from src.retrieval.telemetry import CONTEXT_PHASES, structural_context_valid

CONTROLS = ("corpus_fingerprint", "corpus_count", "settings", "evidence_fingerprint", "index_fingerprint")
SETTINGS = (
    "index", "model", "embedding_model", "prompt_sha256", "retrieval", "generation",
    "cache", "timeout_s", "retry_policy", "latency_scope", "currency",
)
CLAIM_FIELDS = ("model", "item", "value", "unit", "condition", "conclusion")
NUMBER = re.compile(r"(?<![\w.])[+-]?\d+(?:,\d{3})*(?:\.\d+)?")
NUMBER_UNIT = re.compile(f"({NUMBER.pattern})\\s*([a-z°%]+|[가-힣]+)?")
CLAUSES = re.compile(r"[\r\n;]+|(?<=[.!?。])\s+")
WORD = re.compile(r"\s+")
ENGLISH_NEGATION = re.compile(r"\b(?:not|never|unsupported|unavailable|cannot|no)\b")
ENGLISH_SUPPORT = re.compile(r"\b(?:supports?|supported|available|can)\b")


def normalized(value: str) -> str:
    return WORD.sub(" ", unicodedata.normalize("NFKC", value).casefold()).strip()


def has_text(sentence: str, label: str) -> bool:
    value = normalized(label)
    return bool(re.search(r"(?<![a-z0-9.])" + re.escape(value) + r"(?![a-z0-9])", sentence))


def polarity(clause: str) -> bool | None:
    korean = metrics._polarity(clause)
    if korean is False or ENGLISH_NEGATION.search(clause):
        return False
    return True if korean is True or ENGLISH_SUPPORT.search(clause) else None


def claim_hits(answer: str | None, claims: list[dict]) -> list[bool] | None:
    """Literal, reviewed clause labels. Ambiguous scopes cannot earn credit."""
    if not claims:
        return None
    clauses = [normalized(clause) for clause in CLAUSES.split(answer or "")]
    hits = []
    for claim in claims:
        scoped = []
        for clause in clauses:
            models = set(metrics.MODEL_CODE_RE.findall(clause.upper()))
            if models != {claim["model"].upper()}:
                continue
            if not all(has_text(clause, claim[key]) for key in ("item", "condition")):
                continue
            scoped.append(clause)
        expected = normalized(claim["value"]).replace(",", "")
        unit = re.escape(normalized(claim["unit"]))
        value_unit = re.compile(r"(?<![\w.])" + re.escape(expected) + r"\s*" + unit + r"(?![a-z0-9])")
        hits.append(bool(scoped) and all(
            {n.replace(",", "") for n in NUMBER.findall(clause)} == {expected}
            and value_unit.search(clause.replace(",", ""))
            and has_text(clause, claim["conclusion"])
            and ("polarity" not in claim or polarity(clause) is claim["polarity"])
            for clause in scoped
        ))
    return hits


def claim_signature(answer: str, claims: list[dict]) -> list[dict]:
    signatures = []
    clauses = [normalized(clause) for clause in CLAUSES.split(answer)]
    for claim in claims:
        relevant = [clause for clause in clauses
                    if claim["model"].upper() in metrics.MODEL_CODE_RE.findall(clause.upper())
                    and has_text(clause, claim["item"])]
        signatures.append({
            "values_units": sorted({(value.replace(",", ""), unit)
                                    for clause in relevant for value, unit in NUMBER_UNIT.findall(clause)}),
            "condition": any(has_text(clause, claim["condition"]) for clause in relevant),
            "conclusion": any(has_text(clause, claim["conclusion"]) for clause in relevant),
            "polarities": sorted({str(polarity(clause)) for clause in relevant}),
        })
    return signatures


def labels_for(questions: list[dict], known_ids: set[str]) -> tuple[dict, dict]:
    """Keep legacy datasets replayable while surfacing incomplete internal labels."""
    labels, issues = {}, {}
    for q in questions:
        qid = q["query_id"]
        errors = []
        if type(q.get("answerable")) is not bool:
            errors.append("answerable")
        if q.get("answerable", True):
            pages = q.get("gold_evidence")
            if not isinstance(pages, list) or not pages or any(
                not isinstance(p, dict) or not isinstance(p.get("document_id"), str)
                or not p["document_id"].strip() or type(p.get("pdf_page")) is not int
                or p["pdf_page"] < 1 for p in pages
            ):
                errors.append("gold_evidence")
            facts = q.get("key_facts", [])
            model_claims = q.get("model_claims", [])
            claims = q.get("readiness_claims", [])
            reviewed = q.get("reviewed_claims")
            if reviewed is not None and (q.get("source_review") != "pdf_reviewed"
                                         or not reviewed_claims.valid(reviewed)):
                errors.append("reviewed_claims")
            if not isinstance(facts, list) or any(
                not (isinstance(f, str) and f.strip() or isinstance(f, list) and f
                     and all(isinstance(v, str) and v.strip() for v in f)) for f in facts
            ):
                errors.append("key_facts")
            if not isinstance(model_claims, list) or any(
                not isinstance(c, dict) or not isinstance(c.get("model"), str)
                or not c["model"].strip() or type(c.get("supported")) is not bool for c in model_claims
            ) or len({c["model"] for c in model_claims}) != len(model_claims):
                errors.append("model_claims")
            if not isinstance(claims, list) or any(
                not isinstance(c, dict) or any(not isinstance(c.get(k), str) or not c[k].strip()
                                               for k in CLAIM_FIELDS)
                or not metrics.MODEL_CODE_RE.fullmatch(c["model"].upper())
                or not NUMBER.fullmatch(normalized(c["value"]))
                or ("polarity" in c and type(c["polarity"]) is not bool)
                for c in claims
            ):
                errors.append("readiness_claims")
            if not claims and not model_claims and not reviewed:
                errors.append("structured_answer_unmeasured")
            if q.get("evidence_match", "any") not in ("all", "any"):
                errors.append("evidence_match")
        try:
            label = evidence_eval.parse_label(q, known_ids)
            if label:
                labels[qid] = label
            elif q.get("answerable", True):
                errors.append("required_groups_unmeasured")
        except ValueError as exc:
            errors.append(str(exc))
        if errors:
            issues[qid] = errors
    return labels, issues


def manifest_issues(meta: dict, rows: dict, question_hash: str) -> list[str]:
    issues = []
    if "runtime_verification" in meta and meta["runtime_verification"] != "verified":
        issues.append("runtime_verification")
    if meta.get("questions_sha256") != question_hash:
        issues.append("questions_sha256")
    if (not meta.get("run_id") or any(r.get("run_id") != meta["run_id"] for r in rows.values())):
        issues.append("run_id")
    ids = rank_ids(meta.get("questions"))
    if ids is None or sorted(rows) != sorted(ids):
        issues.append("questions")
    commit = meta.get("server_commit")
    if (not isinstance(commit, str) or not re.fullmatch(r"[0-9a-fA-F]{7,40}", commit)
            or any(not isinstance(meta.get(key), str) or not re.fullmatch(r"[0-9a-fA-F]{7,40}", meta[key])
                   or not (commit.startswith(meta[key]) or meta[key].startswith(commit))
                   for key in ("server_commit_start", "server_commit_end"))):
        issues.append("server_commit")
    if not isinstance(meta.get("corpus_fingerprint"), str) or not meta["corpus_fingerprint"].strip():
        issues.append("corpus_fingerprint")
    if type(meta.get("corpus_count")) is not int or meta["corpus_count"] < 1:
        issues.append("corpus_count")
    settings = meta.get("settings")
    if (not isinstance(settings, dict) or any(settings.get(key) in (None, "", {}) for key in SETTINGS)
            or settings.get("timeout_s") != 60):
        issues.append("settings")
    return issues


def rank_ids(value) -> list[str] | None:
    return value if isinstance(value, list) and all(isinstance(v, str) and v for v in value) else None


def number(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def join_usage(rows: list[dict], journal: list[dict], api_rows: list[dict]) -> list[dict]:
    """Match saved Runner requests to the B09/Usage Audit inputs."""
    journal_by_id, api_by_id = defaultdict(list), defaultdict(list)
    for event in journal:
        journal_by_id[event.get("request_id")].append(event)
    for api in api_rows:
        api_by_id[api.get("request_id")].append(api)
    joined = []
    for row in rows:
        request_id = f"{row.get('run_id')}:{row.get('query_id')}"
        scoped, records = journal_by_id[request_id], api_by_id[request_id]
        audit = {}
        if scoped and records:
            result = verify(scoped, records)
            if any(event.get("llm_totals_match") is False for event in scoped):
                audit["llm_totals_match"] = False
            if (passed(result) and len(records) == 1 and row.get("attempts") == 1
                    and isinstance(row.get("question"), str)
                    and records[0].get("question_sha") == question_fingerprint(row["question"])):
                audit = next(event for event in scoped if event["event"] == "request_finished")
        dispatch = (verify_dispatch_links(records[0].get("retrieval_trace") or {}, scoped,
                                          records[0].get("usage_audit_id"))
                    if len(records) == 1 and row.get("attempts") == 1 and audit.get("audit_complete") is True
                    else {"state": "unmeasured", "reason": "request_audit_not_verified", "linked_calls": 0})
        joined.append({**row, "usage_audit": audit, "usage_efficiency": efficiency.request_report(row, scoped, records),
                       "dispatch_evidence": dispatch})
    return joined


def join_context(rows: list[dict], api_rows: list[dict], commit: str | None, *,
                 trusted_structure_fingerprint: str | None = None) -> list[dict]:
    """Attach observed initial Context only when server and Runner records agree."""
    by_request = defaultdict(list)
    for entry in api_rows:
        by_request[entry.get("request_id")].append(entry)
    joined = []
    for row in rows:
        matches = by_request[f"{row.get('run_id')}:{row.get('query_id')}"]
        if len(matches) == 1 and row.get("attempts") == 1 and isinstance(row.get("question"), str):
            entry = matches[0]
            actual_commit = entry.get("commit")
            envelope = entry.get("retrieval_trace")
            trace = envelope.get("context") if isinstance(envelope, dict) else None
            trace = trace if isinstance(trace, dict) else {}
            ranked = rank_ids(row.get("retrieved_chunk_ids"))
            selected = rank_ids(trace.get("chunk_ids"))
            digest = trace.get("content_sha256")
            if (isinstance(commit, str) and len(commit) >= 7
                    and isinstance(actual_commit, str) and re.fullmatch(r"[0-9a-fA-F]{7,40}", actual_commit)
                    and (commit.startswith(actual_commit) or actual_commit.startswith(commit))
                    and entry.get("question_sha") == question_fingerprint(row["question"])
                    and entry.get("http_status") == row.get("http_status") == 200
                    and ranked is not None and ranked == entry.get("retrieved_chunk_ids") == trace.get("top20")
                    and ranked[:5] == trace.get("top5") and selected is not None
                    and len(set(selected)) == len(selected)
                    and structural_context_valid(ranked, selected, policy=trace.get("policy", "baseline"),
                                                 additions=trace.get("structural_additions", ()),
                                                 fingerprint=trace.get("structure_evidence_fingerprint"))
                    and (set(selected) <= set(ranked) or (
                        trusted_structure_fingerprint is not None
                        and trusted_structure_fingerprint == trace.get("structure_evidence_fingerprint")))
                    and isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)):
                row = {**row, "context_chunk_ids": selected, "context_sha256": digest,
                       "context_fallback_reason": trace.get("fallback_reason"),
                       "context_settings": trace.get("settings"),
                       "context_structural_additions": trace.get("structural_additions", []),
                       "context_structure_evidence_fingerprint": trace.get("structure_evidence_fingerprint"),
                       "context_attempts": context_attempts(envelope.get("context_attempts")),
                       "evidence_chunk_ids": entry.get("evidence_chunk_ids")}
        joined.append(row)
    return joined


def context_attempts(raw) -> list[dict] | None:
    """Optional per-dispatch evidence is all-or-nothing and carries no inferred attempts."""
    if not isinstance(raw, list) or not raw:
        return None
    clean = []
    previous = 0
    for item in raw:
        if (not isinstance(item, dict) or type(item.get("ordinal")) is not int or item["ordinal"] <= previous
                or not isinstance(item.get("phase"), str) or item["phase"] not in CONTEXT_PHASES
                or rank_ids(item.get("chunk_ids")) is None
                or not isinstance(item.get("policy"), str) or not item["policy"]
                or "compressed" not in item or (item["compressed"] is not None and
                                                type(item["compressed"]) is not bool)
                or any(not isinstance(item.get(key), str) or not re.fullmatch(r"[0-9a-f]{64}", item[key])
                       for key in ("content_sha256", "prompt_sha256"))):
            return None
        previous = item["ordinal"]
        clean.append({key: item[key] for key in ("ordinal", "phase", "chunk_ids", "policy", "compressed",
                                               "content_sha256", "prompt_sha256")})
    return clean


def scored_citation_ids(row: dict) -> list[str] | None:
    """Join actual cited rows to the first five public (document, page) entries.

    Legacy Runner responses can contain duplicate pages in those five slots.
    A page alone never identifies its underlying rows.
    """
    public = row.get("evidence")
    if not isinstance(public, list):
        return None
    if not public:
        return []
    pages = set()
    for entry in public[:EVIDENCE_SCORED]:
        if not isinstance(entry, dict) or not isinstance(entry.get("document_id"), str):
            return None
        page = entry.get("pdf_page")
        if page is None:
            continue  # Document-only credit does not establish any particular row.
        if type(page) is not int or page < 1:
            return None
        pages.add((entry["document_id"], page))
    if not pages:
        return []

    citations = rank_ids(row.get("evidence_chunk_ids"))
    if citations is None:
        return None
    matched = []
    observed_pages = set()
    for cid in citations:
        match = metrics.CHUNK_ID_PAGE.match(cid)
        if match is None or not cid[match.end():]:
            return None
        page_key = (match["doc"], int(match["page"]))
        if page_key in pages:
            matched.append(cid)
            observed_pages.add(page_key)
    return matched if observed_pages == pages else None


def snapshot(q: dict, row: dict, label: evidence_eval.Label | None, errors: list[str]) -> dict:
    fatal = set(errors) - {"structured_answer_unmeasured", "required_groups_unmeasured",
                           "gold chunk absent from corpus"}
    score = metrics.score_item(q, row) if not fatal and "kind" in row else None
    completed = row.get("kind") == "ok" and not row.get("contract_fail")
    abstained = row.get("abstained") if completed and type(row.get("abstained")) is bool else None
    answerable = q.get("answerable", True)
    answered = completed and abstained is False
    claims = q.get("readiness_claims") if not fatal else None
    facts = claim_hits(row.get("answer") if answered else "", claims or [])
    reviewed = q.get("reviewed_claims") if not fatal else None
    if reviewed:
        facts = reviewed_claims.score(row.get("answer") or "" if answered else "", reviewed)
    if facts is None and score and q.get("model_claims"):
        facts = [bool(metrics.model_claims_score(row.get("answer") if answered else "", [c]))
                 for c in q["model_claims"]]
    ranked = rank_ids(row.get("retrieved_chunk_ids"))
    context = rank_ids(row.get("context_chunk_ids"))
    citations = scored_citation_ids(row) if answered else []
    groups = (evidence_eval.score(label, citations, max(len(citations), 1))["groups"]
              if label and citations is not None else None)
    retrieved_groups = evidence_eval.score(label, ranked, 20)["groups"] if label and ranked is not None else None
    context_groups = evidence_eval.score(label, context, max(len(context), 1)) if label and context is not None else None
    if context_groups is not None:
        context_groups = context_groups["groups"]

    total, usage = metrics.reported_tokens(row)
    audit = row.get("usage_audit")
    audit = audit if isinstance(audit, dict) else {}
    audit_match = audit.get("llm_totals_match")
    verified = (audit.get("audit_complete") is True and audit_match is True
                and type(audit.get("llm_total_tokens")) is int and total is not None)
    if verified and (audit["llm_total_tokens"] != total or any(
        audit.get("reported_" + key) != row["usage"][key] for key in ("input_tokens", "output_tokens")
    )):
        audit_match, verified = False, False
    actual = [audit.get("llm_total_tokens"), audit.get("embedding_total_tokens")]
    calls = [audit.get("llm_calls"), audit.get("embedding_calls")]
    actual_tokens = sum(actual) if verified and all(type(v) is int and v >= 0 for v in actual) else None
    sdk_calls = sum(calls) if verified and all(type(v) is int and v >= 0 for v in calls) else None
    reported_cost = row.get("actual_cost") if verified and number(row.get("actual_cost")) else None
    breakdown = row.get("usage_efficiency")
    if isinstance(breakdown, dict):
        match = breakdown.get("official_matches_agent")
        if match is False:
            audit_match = False
        if breakdown.get("actual_sdk_tokens") is not None and match is True:
            actual_tokens = breakdown["actual_sdk_tokens"]["total_tokens"]
            sdk_calls = sum(s["observed_calls"] for s in breakdown["stages"].values())
            list_cost = breakdown.get("complete_sdk_list_cost_usd")
            if list_cost is not None and reported_cost is None:
                reported_cost = float(list_cost)
    validation = row.get("validator_decision")
    validation = validation if isinstance(validation, dict) else {}
    validation_result = None
    if all(type(validation.get(k)) is bool for k in ("blocked", "should_block")):
        validation_result = {
            "overblock": validation["blocked"] and not validation["should_block"],
            "false_pass": not validation["blocked"] and validation["should_block"],
        }
    return {
        "legacy_answer": score["answer"] if score else None,
        "answer": (sum(facts) / len(facts) if facts is not None else score["answer"]
                   if score and not answerable else None),
        "facts": facts,
        "claim_signature": claim_signature(row["answer"], claims)
        if answered and claims and isinstance(row.get("answer"), str) else None,
        "models": sorted(set(metrics.MODEL_CODE_RE.findall((row.get("answer") or "").upper())))
        if answered and isinstance(row.get("answer"), str) else None,
        "evidence": (score["evidence"] or 0.0) if score and answerable else None,
        "groups": groups, "retrieved_groups": retrieved_groups, "context_groups": context_groups,
        "cited_chunks": sorted(set(citations)) if citations is not None else None,
        "correct_abstention": not answerable and abstained is True,
        "false_answer": not answerable and answered,
        "false_abstention": answerable and abstained is True,
        "abstained": abstained,
        "failure": None if completed else "contract" if row.get("kind") == "ok" else row.get("kind", "missing"),
        "rank5": ranked[:5] if ranked is not None else None,
        "rank20": ranked[:20] if ranked is not None else None,
        "context": context,
        "context_sha256": row.get("context_sha256"),
        "context_fallback_reason": row.get("context_fallback_reason"),
        "context_settings": row.get("context_settings"),
        "context_attempts": context_attempts(row.get("context_attempts")),
        "dispatch_evidence": row.get("dispatch_evidence"),
        "usage": usage, "reported_tokens": total, "audit_match": audit_match,
        "actual_tokens": actual_tokens, "sdk_calls": sdk_calls, "validator": validation_result,
        "latency_ms": row.get("latency_ms") if number(row.get("latency_ms")) else None,
        "cost": reported_cost,
    }


def compare_item(before: dict, after: dict) -> list[str]:
    losses = []
    for key in ("legacy_answer", "answer", "evidence"):
        if before[key] is not None and after[key] is not None and after[key] < before[key]:
            losses.append(key)
    for key in ("facts", "groups", "retrieved_groups", "context_groups"):
        a, b = before[key], after[key]
        if a is not None and b is not None:
            pairs = zip(a, b) if key == "facts" else ((a[g], b[g]) for g in a)
            losses.extend([key] if any(x and not y for x, y in pairs) else [])
    if before["correct_abstention"] and not after["correct_abstention"]:
        losses.append("correct_abstention")
    for key in ("false_answer", "false_abstention", "failure"):
        if not before[key] and after[key]:
            losses.append(key)
    if before["usage"] == "reported" and after["usage"] != "reported":
        losses.append("api_usage_" + after["usage"])
    if before["audit_match"] is not False and after["audit_match"] is False:
        losses.append("sdk_usage_mismatch")
    if before["validator"] is not None and after["validator"] is not None:
        losses.extend(k for k, old in before["validator"].items() if not old and after["validator"][k])
    return losses


def repeat_item(a: dict, b: dict) -> dict:
    fields = ("abstained", "facts", "models", "claim_signature", "groups", "cited_chunks",
              "retrieved_groups", "rank5", "rank20", "context", "context_sha256", "context_attempts",
              "context_groups")
    values = ("legacy_answer", "answer", "evidence")
    return {
        "latency_delta_ms": b["latency_ms"] - a["latency_ms"] if None not in (a["latency_ms"], b["latency_ms"]) else None,
        "minimum": {k: min(a[k], b[k]) if None not in (a[k], b[k]) else None for k in values},
        "same": {k: a[k] == b[k] if None not in (a[k], b[k]) else None for k in fields},
        "measurements": {k: [a[k], b[k]] for k in ("actual_tokens", "sdk_calls", "cost", "latency_ms")},
    }


def evaluate(questions: list[dict], question_hash: str, runs: list[tuple[dict, list[dict]]],
             known_ids: set[str], *, corpus_fingerprint: str | None = None) -> dict:
    labels, label_issues = labels_for(questions, known_ids)
    qmap = {q["query_id"]: q for q in questions}
    blockers, measurements, snapshots, coverage = [], [], [], []
    for i, (meta, rows) in enumerate(runs, 1):
        indexed = {}
        for row in rows:
            qid = row.get("query_id")
            if not isinstance(qid, str) or qid in indexed:
                blockers.append(f"run {i}: missing or duplicate query_id")
                continue
            indexed[qid] = row
            if not isinstance(row.get("kind"), str) or not row["kind"]:
                blockers.append(f"run {i}: missing execution outcome")
        coverage.append({"missing": sorted(qmap.keys() - indexed.keys()),
                         "unknown": sorted(indexed.keys() - qmap.keys()),
                         "question_mismatch": sorted(qid for qid in qmap.keys() & indexed.keys()
                                                     if indexed[qid].get("question") != qmap[qid]["question"])})
        if any(coverage[-1].values()):
            blockers.append(f"run {i}: question coverage")
        blockers.extend(f"run {i}: {issue}" for issue in manifest_issues(meta, indexed, question_hash))
        if corpus_fingerprint is not None and meta.get("corpus_fingerprint") and (
            meta.get("corpus_fingerprint") != corpus_fingerprint or meta.get("corpus_count") != len(known_ids)
        ):
            blockers.append(f"run {i}: corpus differs from label verification corpus")
        current = {qid: snapshot(qmap[qid], indexed[qid], labels.get(qid), label_issues.get(qid, []))
                   for qid in sorted(indexed.keys() & qmap.keys())}
        snapshots.append(current)
        for qid, item in current.items():
            required = ["abstained", "answer", "actual_tokens", "sdk_calls", "cost", "latency_ms",
                        "validator", "rank5", "rank20", "context"]
            if qmap[qid].get("answerable", True):
                required += ["facts", "groups", "retrieved_groups", "context_groups"]
            measurements.extend(f"run {i}/{qid}: {k}" for k in required if item[k] is None)

    if len({meta.get("run_id") for meta, _ in runs}) != len(runs):
        blockers.append("runs are not independent")
    if any(runs[0][0].get(k) != meta.get(k) for meta, _ in runs[1:] for k in CONTROLS):
        blockers.append("environment differs")
    if len(runs) == 4 and any(runs[i][0].get("server_commit") != runs[i + 1][0].get("server_commit")
                              for i in (0, 2)):
        blockers.append("repeat server commits differ")

    items, counts = {}, Counter()
    decision_counts = [dict(Counter(item["failure"] or (
        "false_answer" if item["false_answer"] else "false_abstention" if item["false_abstention"]
        else "correct_abstention" if item["correct_abstention"] else "answered"
        if item["abstained"] is False else "decision_unmeasured"
    ) for item in snapshot_rows.values())) for snapshot_rows in snapshots]
    for qid in sorted(set.intersection(*(set(s) for s in snapshots))):
        s = [run[qid] for run in snapshots]
        losses = compare_item(s[0], s[1]) if len(s) == 2 else []
        repeats = None
        if len(s) == 4:
            baseline, candidate = repeat_item(*s[:2]), repeat_item(*s[2:])
            repeats = {"baseline": baseline, "candidate": candidate}
            losses = sorted({loss for before in s[:2] for after in s[2:]
                             for loss in compare_item(before, after)})
            for key, same in baseline["same"].items():
                if same is True and candidate["same"][key] is False:
                    losses.append("repeat_" + key)
            for key, value in baseline["minimum"].items():
                lower = candidate["minimum"][key]
                if value is not None and lower is not None and lower < value:
                    losses.append("minimum_" + key)
        counts.update(losses)
        items[qid] = {"runs": s, "losses": losses, "repeats": repeats}

    efficiency = {}
    if len(runs) == 4:
        for key in ("actual_tokens", "cost", "latency_ms"):
            samples = [[item[key] for i in indices for item in snapshots[i].values()]
                       for indices in ((0, 1), (2, 3))]
            if any(not sample or None in sample for sample in samples):
                efficiency[key] = None
                continue
            percentiles = (50, 95) if key == "latency_ms" else ()
            pairs = {f"p{p}": [metrics.percentile(sample, p) for sample in samples] for p in percentiles}
            if not percentiles:
                pairs["total"] = [sum(sample) for sample in samples]
            efficiency[key] = pairs
            for stat, (before, after) in pairs.items():
                if after >= before:
                    counts[f"{key}_{stat}_not_improved"] += 1
    else:
        measurements.append("two independent runs per variant required")

    status = ("HOLD" if blockers else "NO-GO" if counts else
              "HOLD" if measurements or label_issues else "PASS")
    return {"status": status, "comparison_issues": blockers, "coverage": coverage,
            "unmeasured": measurements, "label_issues": label_issues,
            "diagnostic_losses": dict(counts), "decision_counts": decision_counts,
            "efficiency": efficiency, "items": items}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--questions", type=Path, required=True)
    parser.add_argument("--corpus", type=Path, help="Verified chunks.jsonl for group labels and fingerprint")
    parser.add_argument("--output", type=Path, help="Write per-question details as JSON")
    parser.add_argument("--usage-journal", type=Path, help="Saved Usage Audit JSONL")
    parser.add_argument("--api-log", type=Path, help="Saved agent request JSONL")
    parser.add_argument("--trusted-structure-fingerprint", help="Independently pinned reviewed evidence SHA-256")
    parser.add_argument("logs", type=Path, nargs="+", help="baseline candidate, or baseline1 baseline2 candidate1 candidate2")
    args = parser.parse_args()
    if len(args.logs) not in (2, 4):
        parser.error("supply two or four logs")
    if args.usage_journal and not args.api_log:
        parser.error("--usage-journal requires --api-log")
    questions = load_questions(args.questions)
    chunks = load_chunks(args.corpus) if args.corpus else []
    known_ids = {c.chunk_id for c in chunks}
    fingerprint = chunks_fingerprint(chunks) if args.corpus else None
    runs = []
    journal = read_log(args.usage_journal) if args.usage_journal else None
    api_rows = read_log(args.api_log) if args.api_log else None
    for path in args.logs:
        manifest = path.with_suffix(".summary.json")
        meta = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else {}
        rows = read_log(path)
        if api_rows is not None:
            rows = join_context(rows, api_rows, meta.get("server_commit"),
                                trusted_structure_fingerprint=args.trusted_structure_fingerprint)
        runs.append((meta, join_usage(rows, journal, api_rows) if journal is not None else rows))
    result = evaluate(questions, file_sha256(args.questions), runs, known_ids, corpus_fingerprint=fingerprint)
    if args.output:
        with args.output.open("x", encoding="utf-8") as out:
            json.dump(result, out, ensure_ascii=False, indent=2)
    print(json.dumps({
        "status": result["status"], "questions_compared": len(result["items"]),
        "comparison_issues": result["comparison_issues"], "diagnostic_losses": result["diagnostic_losses"],
        "label_issue_questions": len(result["label_issues"]), "unmeasured_fields": len(result["unmeasured"]),
    }, ensure_ascii=True))
    return {"PASS": 0, "NO-GO": 1, "HOLD": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
