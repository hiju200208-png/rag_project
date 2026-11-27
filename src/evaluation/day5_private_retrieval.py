"""Offline private development-set retrieval diagnostics, not answer scoring.

Use real team Kiwi/BM25 on explicit private files or replay observed ranks.
Gold labels are used only after ranking. No SDK calls, production files, hidden
evaluation material, or automatic semantic approval.
"""
from __future__ import annotations

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re

from src.common.schemas import Chunk
from src.retrieval.bm25 import BM25Index
from src.retrieval.corpus import chunks_fingerprint
from src.retrieval.tokenizer import MODEL_CODE


def digest(raw):
    return sha256(raw).hexdigest()


def load_private_inputs(chunk_raw, label_raw, question_raw, pin_raw):
    pin=json.loads(pin_raw)
    schema=pin.get("schema")
    versions={
        "day5-private-qa-draft-pin-v1": ("qa_fact_labels.draft.json","qa_questions.draft.json"),
        "day5-private-qa-v2.2-pin": ("qa_fact_labels.v2.2.draft.json","qa_questions.v2.2.draft.json"),
    }
    names=versions.get(schema)
    hashes=pin.get("sha256",{})
    if (names is None or not isinstance(hashes,dict)
            or pin.get("official") is not False or pin.get("human_approved") is not False
            or pin.get("corpus_sha256")!=digest(chunk_raw)
            or hashes.get(names[0])!=digest(label_raw)
            or hashes.get(names[1])!=digest(question_raw)):
        raise ValueError("private QA draft pin mismatch")
    chunks=[Chunk.model_validate_json(l) for l in chunk_raw.splitlines()]
    lookup={c.chunk_id:c for c in chunks}
    if not chunks or len(lookup)!=len(chunks):
        raise ValueError("duplicate or empty corpus")
    label=json.loads(label_raw)
    questions=json.loads(question_raw)
    fp=chunks_fingerprint(chunks)
    if (label.get("official") is not False or label.get("human_approved") is not False
            or label.get("corpus_sha256")!=digest(chunk_raw)
            or label.get("corpus_fingerprint")!=fp or pin.get("corpus_fingerprint")!=fp):
        raise ValueError("label corpus mismatch")
    cases=label["cases"]
    qids={q["query_id"] for q in cases}
    if not cases or len(qids)!=len(cases) or len(questions)!=len(cases):
        raise ValueError("duplicate/missing QA cases")
    if schema=="day5-private-qa-v2.2-pin":
        counts=pin.get("counts",{})
        states=Counter(c.get("scoring_state") for c in cases)
        hold_ids=[c["query_id"] for c in cases if c.get("scoring_state")=="hold"]
        observation_ids=[c["query_id"] for c in cases if c.get("scoring_state")=="observation_review"]
        if (not isinstance(counts,dict) or label.get("schema")!="day5-private-qa-v2-draft"
                or label.get("revision")!="v2.2"
                or set(states)-{"draft_review","observation_review","hold"}
                or counts.get("cases")!=len(cases)
                or counts.get("fact_count")!=sum(len(c["facts"]) for c in cases)
                or counts.get("review_ready_cases")!=states["draft_review"]
                or counts.get("review_ready_facts")!=sum(len(c["facts"]) for c in cases if c["scoring_state"]=="draft_review")
                or counts.get("observation_review_cases")!=states["observation_review"]
                or counts.get("observation_review_facts")!=sum(len(c["facts"]) for c in cases if c["scoring_state"]=="observation_review")
                or counts.get("hold_ids")!=hold_ids or counts.get("observation_review_ids")!=observation_ids
                or any(bool(c.get("exclude_from_automatic_full_evidence_pass"))!=(c["scoring_state"]=="hold") for c in cases)):
            raise ValueError("QA v2.2 status/count mismatch")
    elif pin.get("cases")!=len(cases) or pin.get("fact_groups")!=sum(len(c["facts"]) for c in cases):
        raise ValueError("QA count mismatch")
    # Enforce consistency, not truth: the human reviewer still approves labels.
    for q,c in zip(questions,cases,strict=True):
        if (q["query_id"]!=c["query_id"] or q["question"]!=c["question"]
                or q["gold_evidence"]!=c["gold_evidence"]
                or q["answerable"] is not (not c["expected_abstained"])
                or c["review_status"]!="pending_human_review"):
            raise ValueError("question and label mismatch")
        ids=set()
        for fact in c["facts"]:
            fids=fact["required_chunk_ids"]
            if (not fids or len(set(fids))!=len(fids) or any(i not in lookup or
                    fact["model"] not in lookup[i].applicable_models for i in fids)):
                raise ValueError("fact anchor/model mismatch")
            ids.update(fids)
        pages={(lookup[i].document_id,lookup[i].pdf_page) for i in ids}
        missing={(g["document_id"],g["pdf_page"]) for g in c.get("additional_required_source_pages",[])}
        gold={(g["document_id"],g["pdf_page"]) for g in c["gold_evidence"]}
        if pages|missing!=gold or len(gold)>5 or len(gold)!=len(c["gold_evidence"]):
            raise ValueError("gold page mismatch")
    return chunks,cases,fp


def question_scope(question,chunks):
    """Simple explicit model/source diagnostic; not the production query analyzer."""
    codes={''.join(m.groups()).upper() for m in MODEL_CODE.finditer(question)}
    def normalize(m):return re.sub(r"[^A-Z0-9]","",m.upper())
    sources=set()
    if "브로슈어" in question:sources.add("BRO-")
    if "설명서" in question or "매뉴얼" in question:sources.add("MAN-")
    if "빠른 설정 가이드" in question or "빠른설정가이드" in question or "QSG" in question.upper():sources.add("QSG-")
    return {c.chunk_id for c in chunks if (not codes or codes.intersection(normalize(m) for m in c.applicable_models))
            and (not sources or any(c.document_id.startswith(d) for d in sources))}


def bm25_ranks(chunks,cases):
    index=BM25Index.build(chunks)
    return {c["query_id"]:[cid for cid,_ in index.search(c["question"],k=20,
        allowed=question_scope(c["question"],chunks))] for c in cases}


def evaluate_ranks(chunks,cases,ranks,*,method):
    lookup={c.chunk_id:c for c in chunks}
    if set(ranks)!={c["query_id"] for c in cases}:
        raise ValueError("rank replay case IDs mismatch")
    out=[]
    for c in cases:
        ids=ranks[c["query_id"]]
        if (not isinstance(ids,list) or len(ids)>20 or len(set(ids))!=len(ids)
                or any(i not in lookup for i in ids)):
            raise ValueError("invalid replay rank list")
        allowed=question_scope(c["question"],chunks)
        groups=[set(f["required_chunk_ids"]) for f in c["facts"]]
        gold=set().union(*groups)
        pages={(g["document_id"],g["pdf_page"]) for g in c["gold_evidence"]}
        row={"query_id":c["query_id"],"category":c["category"],"ranked_chunk_ids":ids,
             "fact_groups":len(groups),"expected_status":c["expected_status"],
             "label_caution":c.get("label_caution",False),
             "scoring_state":c.get("scoring_state","draft_review"),
             "hold":c.get("scoring_state")=="hold" or bool(c.get("exclude_from_automatic_full_evidence_pass")),
             "missing_anchor_label":bool(c.get("additional_required_source_pages")),
             "scope_violations":[i for i in ids if i not in allowed]}
        for k in (5,20):
            chosen=set(ids[:k]); observed={(lookup[i].document_id,lookup[i].pdf_page) for i in chosen}
            row[str(k)]={"any_gold_chunk":bool(gold&chosen) if gold else None,
                "all_gold_chunks":gold<=chosen if gold else None,
                "complete_fact_groups":sum(g<=chosen for g in groups),
                "all_gold_pages":pages<=observed if pages else None,
                "missing_chunk_ids":sorted(gold-chosen)}
        out.append(row)
    non_hold=[r for r in out if not r["hold"]]
    held=[r for r in out if r["hold"]]
    scored=[r for r in non_hold if r["fact_groups"]]
    measurable=[r for r in scored if not r["missing_anchor_label"]]
    summary={"method":method,"official":False,"answer_accuracy_measured":False,"sdk_calls_by_this_tool":0,
             "cases":len(out),"non_hold_cases":len(non_hold),"hold_cases":len(held),
             "hold_fact_groups":sum(r["fact_groups"] for r in held),
             "observation_review_cases":sum(r["scoring_state"]=="observation_review" for r in non_hold),
             "answerable_or_partial":len(scored),"no_gold_cases":len(non_hold)-len(scored),
             "fact_groups":sum(r["fact_groups"] for r in scored),"all_pages_measurable_cases":len(measurable),
             "scope_violation_cases":sum(bool(r["scope_violations"]) for r in out),"metrics":{}}
    for k in ("5","20"):
        summary["metrics"][k]={"any_gold_chunk_cases":sum(r[k]["any_gold_chunk"] for r in scored),
            "all_gold_chunk_cases":sum(r[k]["all_gold_chunks"] for r in scored),
            "complete_fact_groups":sum(r[k]["complete_fact_groups"] for r in scored),
            "all_gold_page_cases_measurable":sum(r[k]["all_gold_pages"] for r in measurable)}
    return {"summary":summary,"cases":out,"hold_diagnostic":held}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for n in ("chunks","labels","questions","pin","output"):
        p.add_argument("--"+n,type=Path,required=True)
    p.add_argument("--replay",type=Path,help="JSON object query ID -> observed ordered chunk IDs (max 20)")
    a=p.parse_args()
    chunks,cases,fp=load_private_inputs(a.chunks.read_bytes(),a.labels.read_bytes(),a.questions.read_bytes(),a.pin.read_bytes())
    ranks=json.loads(a.replay.read_bytes()) if a.replay else bm25_ranks(chunks,cases)
    report=evaluate_ranks(chunks,cases,ranks,method="observed_rank_replay_unverified_origin" if a.replay else "team_kiwi_bm25_explicit_scope_diagnostic")
    report["summary"].update(corpus_fingerprint=fp,qa_pin_sha256=digest(a.pin.read_bytes()),
                             semantic_review_complete=False)
    with a.output.open("x",encoding="utf-8") as out:json.dump(report,out,ensure_ascii=False,indent=2)
    print(json.dumps(report["summary"],ensure_ascii=False))
    return 0

if __name__=="__main__":
    raise SystemExit(main())
