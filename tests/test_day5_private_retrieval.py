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
