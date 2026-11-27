"""Synthetic QA input pin and offline ranking checks."""
import json
from copy import deepcopy

import pytest

from src.common.schemas import Chunk
from src.retrieval.corpus import chunks_fingerprint
from src.evaluation.day5_private_retrieval import digest,load_private_inputs,bm25_ranks,evaluate_ranks,question_scope

def enc(x):return json.dumps(x,ensure_ascii=False).encode()

@pytest.fixture
def qa():
    def row(cid,model,doc,page,text):
        return Chunk(chunk_id=cid,document_id=doc,applicable_models=[model],source_url="https://example.invalid",
            title="synthetic",version="test",collected_at="test",pdf_page=page,text=text)
    model="DCP-T830DW"
    chunks=[row("a",model,"BRO-TEST",1,"인쇄 속도 12"),row("b",model,"BRO-TEST",2,"측정 조건"),
            row("c","MFC-T930DW","BRO-TEST",1,"인쇄 속도 15"),row("d",model,"MAN-TEST",1,"인쇄 속도")]
    raw=b"".join((c.model_dump_json()+"\n").encode() for c in chunks)
    facts=[{"model":model,"required_chunk_ids":["a","b"]}]
    pages=[{"document_id":"BRO-TEST","pdf_page":1},{"document_id":"BRO-TEST","pdf_page":2}]
    cases=[{"query_id":"local-1","question":model+" 브로슈어 인쇄 속도 측정 조건",
        "category":"synthetic","expected_status":"answered","expected_abstained":False,
        "facts":facts,"gold_evidence":pages,"review_status":"pending_human_review"}]
    labels={"official":False,"human_approved":False,"corpus_sha256":digest(raw),
        "corpus_fingerprint":chunks_fingerprint(chunks),"cases":cases}
    questions=[{"query_id":"local-1","question":cases[0]["question"],"gold_evidence":pages,"answerable":True}]
    pin={"schema":"day5-private-qa-draft-pin-v1","official":False,"human_approved":False,
        "corpus_sha256":digest(raw),"corpus_fingerprint":chunks_fingerprint(chunks),
        "cases":1,"fact_groups":1,"sha256":{"qa_fact_labels.draft.json":digest(enc(labels)),
        "qa_questions.draft.json":digest(enc(questions))}}
    return raw,enc(labels),enc(questions),enc(pin)

def test_pin_and_real_bm25(qa):
    chunks,cases,fp=load_private_inputs(*qa)
    assert question_scope(cases[0]["question"],chunks)=={"a","b"}
    ranks=bm25_ranks(chunks,cases)
    assert set(ranks["local-1"])<= {"a","b"}
    report=evaluate_ranks(chunks,cases,{"local-1":["a","b"]},method="synthetic")
    assert report["summary"]["metrics"]["5"]["complete_fact_groups"]==1
    assert report["summary"]["answer_accuracy_measured"] is False

def test_partial_group_and_scope_violation(qa):
    chunks,cases,_=load_private_inputs(*qa)
    report=evaluate_ranks(chunks,cases,{"local-1":["a","c"]},method="synthetic")
    assert report["summary"]["metrics"]["5"]["any_gold_chunk_cases"]==1
    assert report["summary"]["metrics"]["5"]["complete_fact_groups"]==0
    assert report["summary"]["scope_violation_cases"]==1

@pytest.mark.parametrize("i",[0,1,2])
def test_pin_tamper(qa,i):
    args=list(qa);args[i]+=b" "
    with pytest.raises(ValueError):load_private_inputs(*args)

@pytest.mark.parametrize("ranks",[{},{"local-1":["a","a"]},{"local-1":["unknown"]}])
def test_invalid_ranks(qa,ranks):
    chunks,cases,_=load_private_inputs(*qa)
    with pytest.raises(ValueError):evaluate_ranks(chunks,cases,ranks,method="synthetic")


def v22(qa, *, state="draft_review"):
    raw, lab, qs, _ = qa
    labels=json.loads(lab)
    labels.update(schema="day5-private-qa-v2-draft", revision="v2.2")
    labels["cases"][0]["scoring_state"]=state
    if state=="hold":
        labels["cases"][0]["exclude_from_automatic_full_evidence_pass"]=True
    lab=enc(labels)
    pin={"schema":"day5-private-qa-v2.2-pin","official":False,"human_approved":False,
         "corpus_sha256":digest(raw),"corpus_fingerprint":labels["corpus_fingerprint"],
         "counts":{"cases":1,"fact_count":1,
                   "review_ready_cases":int(state=="draft_review"),"review_ready_facts":int(state=="draft_review"),
                   "observation_review_cases":int(state=="observation_review"),"observation_review_facts":int(state=="observation_review"),
                   "hold_ids":["local-1"] if state=="hold" else [],
                   "observation_review_ids":["local-1"] if state=="observation_review" else []},
         "sha256":{"qa_fact_labels.v2.2.draft.json":digest(lab),"qa_questions.v2.2.draft.json":digest(qs)}}
    return raw,lab,qs,enc(pin)


@pytest.mark.parametrize("state",["draft_review","observation_review","hold"])
def test_v22_pin_and_hold_separation(qa,state):
    chunks,cases,_=load_private_inputs(*v22(qa,state=state))
    report=evaluate_ranks(chunks,cases,{"local-1":["a","b"]},method="synthetic")
    summary=report["summary"]
    assert summary["hold_cases"]==int(state=="hold")
    assert summary["observation_review_cases"]==int(state=="observation_review")
    assert summary["metrics"]["20"]["complete_fact_groups"]==int(state!="hold")
    assert len(report["hold_diagnostic"])==int(state=="hold")


@pytest.mark.parametrize("i",[0,1,2])
def test_v22_pin_tamper(qa,i):
    args=list(v22(qa))
    args[i]+=b" "
    with pytest.raises(ValueError):load_private_inputs(*args)


def test_v22_hold_count_mismatch(qa):
    raw,lab,qs,pin=v22(qa,state="hold")
    p=json.loads(pin)
    p["counts"]["hold_ids"]=[]
    with pytest.raises(ValueError):load_private_inputs(raw,lab,qs,enc(p))


def test_v22_rejects_promoted_label(qa):
    raw,lab,qs,pin=v22(qa)
    l=json.loads(lab)
    l["human_approved"]=True
    p=json.loads(pin)
    p["sha256"]["qa_fact_labels.v2.2.draft.json"]=digest(enc(l))
    with pytest.raises(ValueError):load_private_inputs(raw,enc(l),qs,enc(p))


def test_saved_physical_index_without_rebuild(qa,tmp_path,monkeypatch):
    import numpy as np
    from src.common import config
    from src.retrieval.bm25 import BM25Index
    from src.retrieval.vector import VectorIndex
    from src.retrieval.remote_index import DIM
    from src.retrieval.embedding import model_name
    from src.evaluation.day5_private_retrieval import verified_saved_index
    chunks,cases,fp=load_private_inputs(*qa)
    cp=tmp_path/"chunks.jsonl"
    cp.write_bytes(qa[0])
    idx=tmp_path/"index"
    idx.mkdir()
    bm=BM25Index.build(chunks)
    bm.save(idx/"bm25.pkl")
    vectors=np.zeros((len(chunks),DIM),dtype=np.float32)
    for i in range(len(chunks)):
        vectors[i,i]=1
    def forbid(*args,**kwargs):
        pytest.fail("API or rebuild forbidden")
    VectorIndex.build(chunks,path=idx/"chroma",vectors=vectors,embed_fn=forbid)
    manifest={"fingerprint":fp,"chunks":len(chunks),"embedding_model":model_name(),
        "built_at":"test","git_commit":None,
        "bm25":{k:config.BM25[k] for k in ("k1","b","use_section")}}
    (idx/"manifest.json").write_bytes(enc(manifest))
    pins={"manifest_sha256":digest((idx/"manifest.json").read_bytes()),
          "bm25_sha256":digest((idx/"bm25.pkl").read_bytes())}
    monkeypatch.setattr(BM25Index,"build",forbid)
    saved,checked=verified_saved_index(cp,chunks,idx,**pins)
    assert checked=={"chunks":len(chunks),"fingerprint":fp}
    assert bm25_ranks(chunks,cases,index=saved)==bm25_ranks(chunks,cases,index=bm)
    for field in pins:
        with pytest.raises(ValueError,match="byte pin mismatch"):
            verified_saved_index(cp,chunks,idx,**(pins|{field:"0"*64}))
    (idx/".build.lock").write_text("test")
    from src.common.errors import RetrievalError
    with pytest.raises(RetrievalError):
        verified_saved_index(cp,chunks,idx,**pins)
