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


def verified_saved_index(chunks_path, chunks, index_dir, *, manifest_sha256, bm25_sha256):
    """Use only an isolated trusted team bundle; never rebuild or call embeddings.

    BM25 is pickle-based: require independently supplied byte pins BEFORE load.
    The physical vector check is a self-query, not question embedding retrieval.
    """
    from src.common import config
    from src.retrieval.indexing import check

    index_dir=Path(index_dir).resolve()
    chunks_path=Path(chunks_path).resolve()
    root=Path(config.ROOT).resolve()
    if any(p==root or root in p.parents or p in root.parents for p in (index_dir,chunks_path)):
        raise ValueError("use isolated private bundle outside repository")
    manifest=index_dir/"manifest.json"
    bm25_path=index_dir/"bm25.pkl"
    vector_path=index_dir/"chroma"
    if any(not re.fullmatch(r"[0-9a-f]{64}", pin or "") for pin in (manifest_sha256,bm25_sha256)):
        raise ValueError("independent full SHA256 pins required")
    if not manifest.is_file() or not bm25_path.is_file() or not vector_path.is_dir():
        raise ValueError("saved index files missing")
    if any(p.is_symlink() or index_dir not in p.resolve().parents for p in (manifest,bm25_path,vector_path)):
        raise ValueError("saved index path escapes private directory")
    if digest(manifest.read_bytes())!=manifest_sha256 or digest(bm25_path.read_bytes())!=bm25_sha256:
        raise ValueError("saved index byte pin mismatch")
    def forbid(*args,**kwargs):
        raise RuntimeError("private diagnostic must not call embedding API")
    checked=check(chunks_path=chunks_path,bm25_path=bm25_path,vector_path=vector_path,
        lock_path=index_dir/".build.lock",manifest_path=manifest,embed_fn=forbid)
    index=BM25Index.load(bm25_path)
    if (checked["fingerprint"]!=chunks_fingerprint(chunks) or checked["chunks"]!=len(chunks)
            or index.chunk_ids!=[c.chunk_id for c in chunks]
            or digest(bm25_path.read_bytes())!=bm25_sha256 or digest(manifest.read_bytes())!=manifest_sha256):
        raise ValueError("saved index order or corpus mismatch")
    return index,checked


def bm25_ranks(chunks,cases,*,index=None):
    if index is None:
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
    p.add_argument("--saved-index-dir",type=Path,help="trusted isolated team index copy outside repository")
    p.add_argument("--index-manifest-sha256")
    p.add_argument("--bm25-sha256")
    a=p.parse_args()
    if a.saved_index_dir and (a.replay or not a.index_manifest_sha256 or not a.bm25_sha256):
        p.error("saved index requires both independent byte pins and no replay")
    if not a.saved_index_dir and (a.index_manifest_sha256 or a.bm25_sha256):
        p.error("index pins require --saved-index-dir")
    chunks,cases,fp=load_private_inputs(a.chunks.read_bytes(),a.labels.read_bytes(),a.questions.read_bytes(),a.pin.read_bytes())
    index,checked=None,None
    if a.saved_index_dir:
        from src.common.config import ROOT
        out=a.output.resolve()
        root=Path(ROOT).resolve()
        if out==root or root in out.parents or out==a.saved_index_dir.resolve() or a.saved_index_dir.resolve() in out.parents:
            p.error("write diagnostic outside repo and index")
        index,checked=verified_saved_index(a.chunks,chunks,a.saved_index_dir,
            manifest_sha256=a.index_manifest_sha256,bm25_sha256=a.bm25_sha256)
    ranks=json.loads(a.replay.read_bytes()) if a.replay else bm25_ranks(chunks,cases,index=index)
    method=("observed_rank_replay_unverified_origin" if a.replay else
            "team_saved_kiwi_bm25_explicit_scope_diagnostic" if checked else
            "team_kiwi_bm25_explicit_scope_diagnostic")
    report=evaluate_ranks(chunks,cases,ranks,method=method)
    report["summary"]["saved_index_self_check"]=checked
    report["summary"]["question_vector_search_measured"]=False
    if checked:
        report["summary"].update(index_manifest_sha256=a.index_manifest_sha256,bm25_sha256=a.bm25_sha256)
    report["summary"].update(corpus_fingerprint=fp,qa_pin_sha256=digest(a.pin.read_bytes()),
                             semantic_review_complete=False)
    with a.output.open("x",encoding="utf-8") as out:json.dump(report,out,ensure_ascii=False,indent=2)
    print(json.dumps(report["summary"],ensure_ascii=False))
    return 0

if __name__=="__main__":
    raise SystemExit(main())
