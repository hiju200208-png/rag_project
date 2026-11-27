"""Synthetic exact append-only bridge; no production flags, API or source files."""
from copy import deepcopy
import json

import pytest

from src.common.schemas import Chunk
from src.data.day5_baseline import capture_baseline, check_append_only, validate_catalog
from src.data.day5_candidate_chunks import build_candidate
from src.retrieval.context_packing import PackRequirement
from src.retrieval.corpus import chunks_fingerprint, evidence_fingerprint
from src.retrieval.day5_legacy_bridge import prepare_legacy_bridge, pack_legacy_scoped
from src.retrieval.reviewed_structure import record_digest
from test_day5_candidate_chunks import scenario, enc


@pytest.fixture
def bridge_case(scenario):
    facts,ledger,args=deepcopy(scenario)
    rows=[Chunk.model_validate_json(l) for l in args["baseline_raw"].splitlines()]
    row=rows[0].model_copy(update={"chunk_type":"table_row","text":"synthetic row"})
    other=row.model_copy(update={"chunk_id":row.document_id+"#p1#02","chunk_type":"text","text":"other"})
    note=row.model_copy(update={"chunk_id":row.document_id+"#p2#01","chunk_type":"footnote","pdf_page":2,"text":"note"})
    rows=[row,other,note,*rows[1:]]
    raw=b"".join((c.model_dump_json()+"\n").encode() for c in rows)
    old,added=validate_catalog(args["active"],args["draft_catalog"],args["notice"])
    counts={d:sum(c.document_id==d for c in rows) for d in old}
    manifest=enc({"chunks":len(rows),"fingerprint":chunks_fingerprint(rows),"by_document":counts,
                  "embedding_model":"text-embedding-3-small"})
    pin=capture_baseline(raw,manifest,old,expected_count=len(rows))
    args.update(baseline_raw=raw,manifest_raw=manifest,baseline_pin=pin,expected_count=len(rows))
    final,_=build_candidate(enc(facts),enc(ledger),**args)
    model=row.applicable_models[0]
    r={"record_id":"r","parent_chunk_id":row.chunk_id,"document_id":row.document_id,
       "content_type":"table_row","applicable_models":[model],"item_path":["전력","인쇄 (저소음 모드)"],
       "source_pages":[1],"scope_id":"table","linked_record_ids":["n"],"verified":False,
       "audit":{"problems":["next_page_not_continuation"]}}
    n={**r,"record_id":"n","parent_chunk_id":note.chunk_id,"content_type":"footnote",
       "source_pages":[2],"linked_record_ids":[],"verified":True}
    structure={"chunks_fingerprint":chunks_fingerprint(rows),"records":[r,n]}
    hashes={d:x["sha256"] for d,x in (old|added).items()}
    review={"version":1,"corpus_fingerprint":chunks_fingerprint(rows),"relations":[
        {"root":"r","pdf_sha256":hashes[row.document_id],"records":{"r":record_digest(r),"n":record_digest(n)}}]}
    expected=evidence_fingerprint(rows,{d:hashes[d] for d in old},structure={"structure":structure,"review":review})
    v3=check_append_only(raw,final,pin,old,added)
    inputs=dict(baseline_raw=raw,enriched_raw=final,manifest_raw=manifest,baseline_pin=pin,
        active=args["active"],catalog=args["draft_catalog"],notice=args["notice"],structure=structure,review=review,
        source_hashes=hashes,expected_legacy_evidence=expected,expected_v3_corpus=v3["corpus_fingerprint"],
        expected_v3_evidence=v3["evidence_fingerprint"],expected_v3_chunks_sha256=v3["candidate_sha256"],
        expected_count=len(rows))
    return inputs,rows,model


def test_legacy_review_retains_original_pin_and_external_note(bridge_case):
    inputs,rows,model=bridge_case
    original=deepcopy(inputs)
    b=prepare_legacy_bridge(**inputs)
    assert inputs==original and b.legacy.fingerprint==inputs["expected_legacy_evidence"]
    assert b.v3_evidence_fingerprint==inputs["expected_v3_evidence"]
    assert set(b.legacy.lookup)=={c.chunk_id for c in rows}
    out=pack_legacy_scoped(b,ranked=rows[:2],baseline=rows[:2],
        allowed_document_ids=[rows[0].document_id],requirements=[PackRequirement(model,"전력",("저소음","인쇄"))],
        limit=2,token_budget=40,estimate_tokens=lambda ids:len(ids)*10,max_external_chunks=1)
    assert out is not None and out.pack.chunk_ids==(rows[0].chunk_id,rows[2].chunk_id)
    assert out.structure_evidence_fingerprint==inputs["expected_legacy_evidence"]


@pytest.mark.parametrize("fault",["prefix","baseline_pin","source","old_pin","v3_corpus","v3_evidence","v3_bytes",
    "review","structure","new_record","wrong_anchor_page"])
def test_legacy_bridge_rejects_untrusted_inputs(bridge_case,fault):
    inputs,rows,model=deepcopy(bridge_case)
    if fault=="prefix": inputs["enriched_raw"]=inputs["enriched_raw"].replace(b"synthetic row",b"modified row",1)
    elif fault=="baseline_pin": inputs["baseline_pin"]["chunks"]+=1
    elif fault=="source": inputs["source_hashes"][rows[0].document_id]="b"*64
    elif fault=="old_pin": inputs["expected_legacy_evidence"]="0"*64
    elif fault=="v3_corpus": inputs["expected_v3_corpus"]="0"*64
    elif fault=="v3_evidence": inputs["expected_v3_evidence"]="0"*64
    elif fault=="v3_bytes": inputs["expected_v3_chunks_sha256"]="0"*64
    elif fault=="review": inputs["review"]["corpus_fingerprint"]="0"*64
    elif fault=="structure": inputs["structure"]["records"][0]["item_path"]=["wrong"]
    else:
        r=deepcopy(inputs["structure"]["records"][1])
        r["record_id"]="unexpected"
        if fault=="new_record":
            r.update(document_id="BRO-INKJET-T830",parent_chunk_id="BRO-INKJET-T830#p7#01")
        else: r["source_pages"]=[7]
        inputs["structure"]["records"].append(r)
        old_hashes={c.document_id:inputs["source_hashes"][c.document_id] for c in rows}
        inputs["expected_legacy_evidence"]=evidence_fingerprint(rows,old_hashes,
            structure={"structure":inputs["structure"],"review":inputs["review"]})
    with pytest.raises(ValueError):
        prepare_legacy_bridge(**inputs)


@pytest.mark.parametrize("fault",["mixed_scope","unknown_scope","mixed_rank","mixed_baseline","wrong_doc","modified_rank","no_requirements","budget"])
def test_legacy_bridge_does_not_certify_mixed_or_unresolved_scope(bridge_case,fault):
    inputs,rows,model=bridge_case
    b=prepare_legacy_bridge(**inputs)
    new=next(Chunk.model_validate_json(l) for l in inputs["enriched_raw"].splitlines()
             if json.loads(l)["document_id"].startswith("BRO-"))
    args=dict(ranked=rows[:2],baseline=rows[:2],allowed_document_ids=[rows[0].document_id],
        requirements=[PackRequirement(model,"전력",("저소음","인쇄"))],
        limit=2,token_budget=40,estimate_tokens=lambda ids:len(ids)*10,max_external_chunks=1)
    if fault=="mixed_scope": args["allowed_document_ids"].append(new.document_id)
    elif fault=="unknown_scope": args["allowed_document_ids"]=[]
    elif fault=="mixed_rank": args["ranked"]=[rows[0],new]
    elif fault=="mixed_baseline": args["baseline"]=[rows[0],new]
    elif fault=="wrong_doc": args["allowed_document_ids"]=[rows[-1].document_id]
    elif fault=="modified_rank": args["ranked"]=[rows[0].model_copy(update={"text":"changed"}),rows[1]]
    elif fault=="no_requirements": args["requirements"]=[]
    else: args["token_budget"]=1
    assert pack_legacy_scoped(b,**args) is None
