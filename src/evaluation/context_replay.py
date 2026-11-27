"""Public DEV only. Replay ranked pools and classify evidence loss without model calls."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import time
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from src.common.config import CHUNKS_PATH, METADATA_PATH, RETRIEVAL, ROOT
from src.data import structure_g03, structure_records
from src.data.verify_sources import sha256
from src.evaluation.readiness import labels_for, manifest_issues, rank_ids
from src.evaluation.run import load_questions, read_log
from src.generation.answer import CONTEXT_POOL, _context, _context_limit, _select_context
from src.retrieval import adaptive, evidence_eval, multi_query
from src.retrieval.bm25 import BM25Index
from src.retrieval.context_packing import pack_context
from src.retrieval.context_requirements import context_requirements
from src.retrieval.corpus import ChunkStore, chunks_fingerprint, evidence_fingerprint, load_chunks
from src.retrieval.hybrid import interleave
from src.retrieval.manual_terms import manual_expansion_terms
from src.retrieval.query_understanding import analyze
from src.retrieval.reviewed_structure import resolve_conditional, reviewed_records
from src.retrieval.structure import LinkResult, resolve_links
from src.retrieval.structure_engine import find_structure_evidence
from src.retrieval.structure_loader import load_structure_bundle

_CHUNK_ID = re.compile(r"(.+)#p(\d+)#\d+")


def audit_sources(chunks, documents: dict) -> dict:
    issues = Counter()
    hashes = {}
    for doc_id, doc in documents.items():
        path = ROOT / doc["local_file"]
        if not path.is_file():
            issues["missing_pdf"] += 1
            continue
        actual = sha256(path)
        if actual != doc["sha256"]:
            issues["pdf_sha256_mismatch"] += 1
        hashes[doc_id] = actual
    ids = set()
    texts = Counter()
    for chunk in chunks:
        if chunk.chunk_id in ids:
            issues["duplicate_chunk_id"] += 1
        ids.add(chunk.chunk_id)
        if chunk.document_type != "pdf":
            continue
        doc = documents.get(chunk.document_id)
        if not doc:
            issues["unknown_document"] += 1
            continue
        end = chunk.pdf_page if chunk.pdf_page_end is None else chunk.pdf_page_end
        if not 1 <= chunk.pdf_page <= end <= doc["pages"]:
            issues["invalid_page_span"] += 1
        match = _CHUNK_ID.fullmatch(chunk.chunk_id)
        if not match or (match[1], int(match[2])) != (chunk.document_id, chunk.pdf_page):
            issues["chunk_id_source_mismatch"] += 1
        if not chunk.applicable_models or not set(chunk.applicable_models) <= set(doc["target_models"]):
            issues["invalid_model_scope"] += 1
        if doc["source_url"] != chunk.source_url:
            issues["source_url_mismatch"] += 1
        texts[chunk.text.strip()] += 1
    return {"corpus_count": len(chunks), "corpus_fingerprint": chunks_fingerprint(chunks),
            "evidence_fingerprint": evidence_fingerprint(chunks, hashes), "source_hashes": hashes,
            "issues": dict(issues),
            "identical_pdf_text_extra_copies": sum(n - 1 for n in texts.values() if n > 1)}


def audit_context(label, ranked, selected):
    """Separate pool misses from omissions at the actual selection boundary."""
    pool = evidence_eval.score(label, ranked, 20)
    context = evidence_eval.score(label, selected, max(1, len(selected)))
    groups = {
        group.id: ("in_context" if context["groups"][group.id] else
                   "context_omission" if pool["groups"][group.id] else "retrieval_miss")
        for group in label.groups
    }
    return {"pool": pool, "context": context, "groups": groups}


def resolve_requirements(analysis, requirements, ranked, records) -> LinkResult:
    """Adapt complete B03 model–item requirements to the existing B08 link resolver."""
    if (analysis.fallback_required or not requirements
            or set(analysis.relation_types) - {"comparison", "multi_item", "multi_part"}
            or any(not r.model or not r.item for r in requirements)):
        return LinkResult("fallback", reason="unconfirmed_query_requirements")
    seeds = [r.record_id for r in records if r.parent_chunk_id in ranked]
    selected = {}
    for requirement in requirements:
        result = resolve_links(records, seeds, models=(requirement.model,), item_terms=(requirement.item,))
        if result.state != "candidate":
            return result
        selected.update((row.record_id, row) for row in result.records)
        if len(selected) > 20:
            return LinkResult("fallback", reason="combined_record_budget")
    return LinkResult("candidate", tuple(selected.values()))


def replay_item(question, ranked, lookup, records, label, token_budget, *, reviewed_root_ids=()):
    analysis = analyze(question)
    models = list(analysis.requested_models)
    plan = multi_query.plan(analysis, models)
    limit = _context_limit(models)
    if max(CONTEXT_POOL, limit) > 20:
        raise ValueError("saved Top20 cannot reconstruct this Context pool")
    picks = _select_context([lookup[cid] for cid in ranked], limit)
    baseline = tuple(c.chunk_id for c in picks)
    decision = adaptive.choose_context(analysis, ranked, lookup.__getitem__, limit)
    requirements = context_requirements(analysis)
    packing_requirements = requirements
    if (reviewed_root_ids and not analysis.fallback_required and requirements
            and not set(analysis.relation_types) - {"comparison", "multi_item", "multi_part", "conditional"}
            and any(r.conditions for r in requirements)):
        linked, packing_requirements = resolve_conditional(requirements, records, ranked, reviewed_root_ids)
    elif any(r.conditions for r in requirements):
        linked = LinkResult("fallback", reason="unconfirmed_query_requirements")
    else:
        linked = resolve_requirements(analysis, requirements, ranked, records)

    def rendered_bytes(ids):
        return _context([lookup[cid] for cid in ids], requested_models=models).encode()

    def estimate(ids):
        # Every byte is conservatively allowed one token. No tokenizer downloads.
        return len(rendered_bytes(ids))

    pack = pack_context(
        ranked, baseline, lookup, link=linked, limit=decision.context_k,
        requirements=packing_requirements or requirements,
        token_budget=token_budget, estimate_tokens=estimate,
    )
    return {
        "top5": ranked[:5], "top20": ranked,
        "requirements": [{"model": r.model, "item": r.item, "conditions": r.conditions}
                         for r in analysis.requirements],
        "candidate_requirements": [asdict(r) for r in requirements],
        "relation_types": analysis.relation_types,
        "decomposition_subqueries": len(plan.subqueries) if plan else 0,
        "adaptive": asdict(decision), "link_state": linked.state, "link_reason": linked.reason,
        "baseline": {"context_chunk_ids": baseline, "context_sha256": hashlib.sha256(rendered_bytes(baseline)).hexdigest(),
                     "context": audit_context(label, ranked, baseline)},
        "candidate": {"context_chunk_ids": pack.chunk_ids, "context": audit_context(label, ranked, pack.chunk_ids),
                      "context_sha256": hashlib.sha256(rendered_bytes(pack.chunk_ids)).hexdigest(),
                      "state": pack.state, "fallback_reason": pack.reason if pack.state == "fallback" else None,
                      "protected_ids": pack.protected_ids, "unmet": pack.unmet,
                      "context_token_upper_bound": estimate(pack.chunk_ids), "budget": token_budget},
    }


def lexical_ablation(question: str, label, bm25: BM25Index, store: ChunkStore) -> dict:
    """Use the actual index for a BM25-only ablation. No vectors or online recovery."""
    analysis = analyze(question)
    models = list(analysis.requested_models)
    groups = [[m] for m in models] or [[]]
    plan = multi_query.plan(analysis, models)
    rrf_k = RETRIEVAL["B_hybrid"]["rrf_k"]

    def search(text, models):
        allowed = set().union(*(store.ids_for_model(m) for m in models)) if models else None
        return bm25.search(text, k=20, allowed=allowed, extra_tokens=manual_expansion_terms(text))

    def rank(lists):
        hits = interleave(lists, 20) if len(lists) > 1 else lists[0][:20]
        return [cid for cid, _ in hits]

    def merge(active_plan, active_groups, lists, search_fn):
        return multi_query.apply(active_plan, active_groups, lists, search_fn, rrf_k=rrf_k)

    original = [search(question, group) for group in groups]
    decomposed = merge(plan, groups, original, search) if plan else original
    recovered, decision = adaptive.recover_lists(
        analysis, rank(original), store.get, plan, groups, original, search, merge,
        rank=rank, started=time.perf_counter(), protected_k=_context_limit(models),
    )
    variants = {}
    for key, lists in (("bm25", original), ("decomposition", decomposed), ("adaptive", recovered)):
        ranked = rank(lists)
        variants[key] = {"top5": ranked[:5], "top20": ranked,
                         "groups_at_5": evidence_eval.score(label, ranked, 5)["groups"],
                         "groups_at_20": evidence_eval.score(label, ranked, 20)["groups"]}
    return {"variants": variants, "recovery": asdict(decision), "model_count": len(models)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--questions", type=Path, required=True)
    parser.add_argument("--rankings", type=Path, required=True, help="Saved public DEV Runner JSONL")
    parser.add_argument("--token-budget", type=int, default=12000)
    parser.add_argument("--reviewed-links", type=Path, help="Offline PDF-reviewed relation manifest")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    chunks = load_chunks()
    lookup = {c.chunk_id: c for c in chunks}
    store = ChunkStore(chunks)
    docs = {d["document_id"]: d for d in json.loads(METADATA_PATH.read_text(encoding="utf-8"))["documents"]}
    source = audit_sources(chunks, docs)
    records_data = json.loads(structure_records.OUT_PATH.read_text(encoding="utf-8"))
    if source["issues"] or structure_records.check():
        parser.error(f"source or Structure Records validation failed: {source['issues']}")
    review = json.loads(args.reviewed_links.read_text(encoding="utf-8")) if args.reviewed_links else None
    records = reviewed_records(records_data, review, source["source_hashes"])
    reviewed_root_ids = {entry["root"] for entry in review["relations"]} if review else set()
    bundle = load_structure_bundle(structure_g03.OUT_PATH, CHUNKS_PATH, documents=docs)
    if bundle.state == "invalid":
        parser.error(f"invalid G03 bundle: {bundle.reason}")
    questions = load_questions(args.questions)
    if any(q.get("answerable", True) and q.get("source_review") != "pdf_reviewed" for q in questions):
        parser.error("answerable labels must be independently reviewed against the PDF")
    labels, issues = labels_for(questions, set(lookup))
    if issues:
        parser.error(f"invalid reviewed labels: {issues}")
    rows = read_log(args.rankings)
    bm25 = BM25Index.load()
    if bm25.fingerprint != source["corpus_fingerprint"]:
        parser.error("BM25 index differs from the verified corpus")
    qmap = {q["query_id"]: q for q in questions}
    items, skipped = {}, {}
    seen = set()
    for row in rows:
        qid = row["query_id"]
        if qid in seen or qid not in qmap or row.get("question") != qmap[qid]["question"]:
            parser.error("duplicate or mismatched public DEV question")
        seen.add(qid)
        if qid not in labels:
            continue
        ranked = rank_ids(row.get("retrieved_chunk_ids"))
        if not ranked or len(ranked) > 20 or len(set(ranked)) != len(ranked) or not set(ranked) <= lookup.keys():
            skipped[qid] = "missing_or_incompatible_ranked_ids"
            continue
        items[qid] = replay_item(qmap[qid]["question"], ranked, lookup, records, labels[qid], args.token_budget,
                                 reviewed_root_ids=reviewed_root_ids)
    lexical = {qid: lexical_ablation(qmap[qid]["question"], label, bm25, store)
               for qid, label in labels.items()}
    old_manifest = args.rankings.with_suffix(".summary.json")
    historical = json.loads(old_manifest.read_text(encoding="utf-8")) if old_manifest.exists() else {}
    manifest = {
        "mode": "replay_on_saved_rankings", "status": "HOLD",
        "git_sha": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "tracked_changes": bool(subprocess.check_output(
            ["git", "status", "--porcelain", "--untracked-files=no"], text=True).strip()),
        "questions_sha256": sha256(args.questions), "rankings_sha256": sha256(args.rankings),
        "records_sha256": sha256(structure_records.OUT_PATH), "bundle_sha256": sha256(structure_g03.OUT_PATH),
        "source": source, "g03": {"validation": bundle.state, "production_enabled": bundle.production_enabled,
                                   "engine_reason": find_structure_evidence(bundle, (), ()).reason},
        "evidence_with_structure_fingerprint": evidence_fingerprint(
            chunks, source["source_hashes"], structure={
                "records": records_data, "bundle_sha256": sha256(structure_g03.OUT_PATH), "review": review,
            },
        ),
        "evaluation_denominator": {"questions": len(questions), "answerable": len(labels),
                                   "eligible_replay": len(items),
                                   "eligible_groups": sum(len(labels[qid].groups) for qid in items),
                                   "required_groups": sum(len(label.groups) for label in labels.values())},
        "rankings_comparison_issues": manifest_issues(historical, {row["query_id"]: row for row in rows},
                                                     sha256(args.questions)),
        "missing_question_ids": sorted(qmap.keys() - seen),
        "settings": {"generation_policy": "replayed_baseline", "context_pool": CONTEXT_POOL,
                     "candidate_token_upper_bound": args.token_budget,
                     "new_hybrid_search": False, "lexical_ablation": "bm25_only",
                     "offline_candidate": "B08_B10_adaptive_prefix"},
        "items": items, "skipped": skipped, "lexical_ablation": lexical,
    }
    with args.output.open("x", encoding="utf-8") as out:
        json.dump(manifest, out, ensure_ascii=False, indent=2)
    print(json.dumps({"items": len(items), "skipped": skipped, **source,
                      "fallbacks": dict(Counter(it["candidate"]["fallback_reason"] for it in items.values()))}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
