"""Offline B07 evaluation of independently reviewed gold evidence groups.

Each requirement is an AND of groups; each group is an OR of complete chunk sets.
Never use these labels in retrieval, generation, or online context selection.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from statistics import mean


@dataclass(frozen=True)
class Group:
    id: str
    models: tuple[str, ...]
    alternatives: tuple[frozenset[str], ...]
    item: str | None = None
    condition: str | None = None


@dataclass(frozen=True)
class Label:
    groups: tuple[Group, ...]
    models: tuple[str, ...] = ()
    source: str = "explicit_groups"


def strings(value, name: str, *, empty: bool = False) -> tuple[str, ...]:
    if (not isinstance(value, list) or (not value and not empty)
            or any(not isinstance(x, str) or not x.strip() for x in value)
            or len(set(value)) != len(value)):
        raise ValueError(f"invalid {name}")
    return tuple(value)


def parse_label(q: dict, known_ids: set[str]) -> Label | None:
    if not q.get("answerable", True):
        if q.get("evidence_groups"):
            raise ValueError("unanswerable question has evidence groups")
        return None
    if "evidence_groups" not in q:
        # A legacy flat list is ambiguous unless its all/any semantics were reviewed.
        mode = q.get("gold_chunk_match")
        if mode is None:
            return None
        if mode not in ("all", "any"):
            raise ValueError("invalid gold_chunk_match")
        ids = strings(q.get("gold_chunk_ids"), "gold_chunk_ids")
        groups = (tuple(Group(f"legacy_{i}", (), (frozenset([cid]),)) for i, cid in enumerate(ids))
                  if mode == "all" else (Group("legacy_any", (), tuple(frozenset([cid]) for cid in ids)),))
        label = Label(groups, source=f"legacy_{mode}")
    else:
        models = strings(q.get("evidence_models", []), "evidence_models", empty=True)
        raw = q["evidence_groups"]
        if not isinstance(raw, list) or not raw:
            raise ValueError("invalid evidence_groups")
        groups_list = []
        for g in raw:
            if not isinstance(g, dict):
                raise ValueError("invalid evidence group")
            gid = g.get("id")
            if not isinstance(gid, str) or not gid.strip():
                raise ValueError("invalid group id")
            scope = strings(g.get("models", []), "group models", empty=True)
            if not set(scope) <= set(models):
                raise ValueError("group model not in evidence_models")
            alt = g.get("alternatives")
            if not isinstance(alt, list) or not alt:
                raise ValueError("invalid alternatives")
            options = tuple(frozenset(strings(a, "alternative chunk ids")) for a in alt)
            if len(set(options)) != len(options):
                raise ValueError("duplicate alternative")
            item, condition = g.get("item"), g.get("condition")
            if any(v is not None and not isinstance(v, str) for v in (item, condition)):
                raise ValueError("invalid item or condition")
            groups_list.append(Group(gid, scope, options, item, condition))
        groups = tuple(groups_list)
        if len({g.id for g in groups}) != len(groups):
            raise ValueError("duplicate group id")
        if set(models) != {m for g in groups for m in g.models}:
            raise ValueError("requested model has no reviewed group")
        label = Label(groups, models)
    if any(not alt <= known_ids for g in label.groups for alt in g.alternatives):
        raise ValueError("gold chunk absent from corpus")
    return label


def score(label: Label, ranked: list[str], k: int) -> dict:
    if type(k) is not int or k < 1:
        raise ValueError("k must be positive")
    top = set(ranked[:k])
    found = {g.id: any(alt <= top for alt in g.alternatives) for g in label.groups}
    # Any complete reviewed requirement vs all reviewed requirements for each model.
    model_hits = {m: any(found[g.id] for g in label.groups if m in g.models) for m in label.models}
    model_full = {m: all(found[g.id] for g in label.groups if m in g.models) for m in label.models}
    return {
        "all_evidence": all(found.values()),
        "group_recall": mean(found.values()),
        "model_coverage": mean(model_hits.values()) if model_hits else None,
        "model_full_coverage": mean(model_full.values()) if model_full else None,
        "groups": found,
    }


def load_run(rows: list[dict], run_id: str, questions: dict[str, dict], fingerprint: str,
             known_ids: set[str]) -> tuple[dict[str, list[str]], dict]:
    chosen = [r for r in rows if r.get("run_id") == run_id]
    if not chosen:
        raise ValueError("run not found")
    first = chosen[0]
    config = first.get("config")
    commit, method = first.get("commit"), first.get("method")
    if not isinstance(config, dict) or not commit or not method:
        raise ValueError("missing run provenance")
    out = {}
    errors = 0
    for r in chosen:
        qid = r.get("query_id")
        if qid not in questions or qid in out:
            raise ValueError("unexpected or duplicate query id")
        if r.get("query") != questions[qid].get("question"):
            raise ValueError("query text mismatch")
        index = r.get("index") or {}
        if (index.get("verified") is not True or index.get("fingerprint") != fingerprint
                or r.get("index_fingerprint") != fingerprint
                or index.get("embedding_model") != "text-embedding-3-small"):
            raise ValueError("unverified or mismatched corpus")
        if (r.get("commit"), r.get("method"), r.get("config")) != (commit, method, config):
            raise ValueError("mixed run provenance")
        if r.get("status") == "retrieval_error":
            out[qid] = []  # scored as miss, not excluded from denominator
            errors += 1
            continue
        if r.get("status") != "ok" or not isinstance(r.get("candidates"), list):
            raise ValueError("invalid search status or candidates")
        ids = []
        for rank, c in enumerate(r["candidates"], 1):
            cid = c.get("chunk_id")
            if c.get("rank") != rank or cid not in known_ids:
                raise ValueError("invalid candidate rank or id")
            ids.append(cid)
        if len(set(ids)) != len(ids) or len(ids) > 20:
            raise ValueError("duplicate candidates or over 20")
        out[qid] = ids
    if set(out) != set(questions):
        raise ValueError("incomplete run: question set differs")
    return out, {"run_id": run_id, "commit": commit, "method": method, "config": config, "errors": errors}


def summarize(labels: dict[str, Label], ranked: dict[str, list[str]], k: int) -> dict:
    results = [score(label, ranked[qid], k) for qid, label in labels.items()]
    def avg(key):
        values = [r[key] for r in results if r[key] is not None]
        return mean(values) if values else None
    return {"questions_scored": len(results),
            "model_questions_scored": sum(r["model_coverage"] is not None for r in results),
            "all_evidence_recall": avg("all_evidence"), "mean_group_recall": avg("group_recall"),
            "model_coverage": avg("model_coverage"), "model_full_coverage": avg("model_full_coverage")}


def compare(labels: dict[str, Label], before: dict[str, list[str]], after: dict[str, list[str]], k: int,
            *, details: bool = False) -> dict:
    old, new = summarize(labels, before, k), summarize(labels, after, k)
    pairs = [(score(l, before[q], k), score(l, after[q], k)) for q, l in labels.items()]
    result = {"k": k, "baseline": old, "candidate": new,
            "all_evidence_gains": sum(not a["all_evidence"] and b["all_evidence"] for a, b in pairs),
            "all_evidence_losses": sum(a["all_evidence"] and not b["all_evidence"] for a, b in pairs),
            "group_losses": sum(any(v and not b["groups"][g] for g, v in a["groups"].items()) for a, b in pairs)}
    if details:
        result["details"] = [
            {"query_id": qid, "source": label.source,
             "groups": [{"id": g.id, "models": g.models, "item": g.item, "condition": g.condition,
                         "baseline": a["groups"][g.id], "candidate": b["groups"][g.id]} for g in label.groups]}
            for (qid, label), (a, b) in zip(labels.items(), pairs, strict=True)
        ]
    return result


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Offline evidence-group evaluation (no API calls)")
    p.add_argument("--questions", type=Path, required=True)
    p.add_argument("--baseline-log", type=Path, required=True)
    p.add_argument("--baseline-run", required=True)
    p.add_argument("--candidate-log", type=Path, required=True)
    p.add_argument("--candidate-run", required=True)
    p.add_argument("--k", type=int, nargs="+", default=[5, 8, 10, 20])
    p.add_argument("--details", action="store_true", help="include local per-requirement diagnostics")
    args = p.parse_args(argv)
    if any(not 1 <= k <= 20 for k in args.k):
        p.error("k must be 1..20")
    from src.retrieval.corpus import chunks_fingerprint, load_chunks

    chunks = load_chunks()
    known = {c.chunk_id for c in chunks}
    if len(known) != len(chunks):
        raise ValueError("duplicate corpus chunk id")
    fingerprint = chunks_fingerprint(chunks)
    raw = args.questions.read_bytes()
    rows = json.loads(raw.decode("utf-8-sig"))
    questions = {q["query_id"]: q for q in rows}
    if not questions or len(questions) != len(rows):
        raise ValueError("empty or duplicate question ids")
    labels = {qid: label for qid, q in questions.items() if (label := parse_label(q, known)) is not None}
    if not labels:
        raise ValueError("no reviewed evidence groups or explicit legacy all/any labels")
    def read(path):
        return [json.loads(s) for s in path.read_text(encoding="utf-8-sig").splitlines() if s.strip()]
    before, bmeta = load_run(read(args.baseline_log), args.baseline_run, questions, fingerprint, known)
    after, ameta = load_run(read(args.candidate_log), args.candidate_run, questions, fingerprint, known)
    print(json.dumps({"version": 1, "index_fingerprint": fingerprint,
                      "labels_sha256": hashlib.sha256(raw).hexdigest(), "questions": len(questions),
                      "unscored": len(questions) - len(labels),
                      "explicit_group_questions": sum(l.source == "explicit_groups" for l in labels.values()),
                      "baseline": bmeta, "candidate": ameta,
                      "metrics": [compare(labels, before, after, k, details=args.details) for k in args.k]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
