"""Synthetic final export: normalized line endings, marketing, manifest pins."""
from copy import deepcopy
import json
import pytest

from src.common.schemas import Chunk
from src.data.day5_baseline import capture_baseline, check_append_only, validate_catalog
from src.data.day5_candidate_chunks import build_candidate, sha
from src.data.day5_enrichment_rebind import rebind_enriched
from src.data.day5_final_corpus import bind_final_corpus
from src.retrieval.corpus import chunks_fingerprint
from test_day5_candidate_chunks import scenario, enc
from test_day5_enrichment_rebind import sample


def test_explicit_missing_manifest_and_lf_normalization(sample):
    args=deepcopy(sample)
    old,_=validate_catalog(args["active"],args["catalog"],args["notice"])
    raw=args["baseline_raw"].replace(b"\n",b"\r\n")
    pin=capture_baseline(raw,args["manifest_raw"],old,expected_count=4)
    facts,ledger=json.loads(args["facts_raw"]),json.loads(args["ledger_raw"])
    candidate,side=build_candidate(args["facts_raw"],args["ledger_raw"],active=args["active"],
        draft_catalog=args["catalog"],notice=args["notice"],baseline_raw=raw,
        manifest_raw=args["manifest_raw"],baseline_pin=pin,expected_count=4)
    side["source_chain"]=json.loads(args["bindings_raw"])["source_chain"]
    args.update(baseline_raw=raw,baseline_pin=pin,candidate_raw=candidate,bindings_raw=enc(side),manifest_raw=None)
    with pytest.raises(ValueError):
        rebind_enriched(**args)
    with pytest.raises(ValueError):
        rebind_enriched(**args,allow_missing_manifest=True)
    out,_=rebind_enriched(**args,allow_missing_manifest=True,allow_lf_normalization=True)
    assert out["enrichment_rebind"]["baseline_line_endings_normalized"]
    assert not out["enrichment_rebind"]["historical_index_manifest_verified"]


@pytest.fixture
def final_case(sample):
    args=deepcopy(sample)
    old,added=validate_catalog(args["active"],args["catalog"],args["notice"])
    r=next(json.loads(l) for l in args["enriched_raw"].splitlines()
           if json.loads(l)["document_id"]=="BRO-INKJET-T830")
    r.update(chunk_id="BRO-INKJET-T830#p1#01",pdf_page=1,pdf_page_end=None,printed_page=None,
        chunk_type="text",section="제품 브로슈어 소개 > synthetic",text="Synthetic marketing")
    final=args["enriched_raw"]+enc(r)+b"\n"
    pin=check_append_only(args["baseline_raw"],final,args["baseline_pin"],old,added)
    index=enc({"chunks":8,"by_document":pin["by_document"],"fingerprint":pin["corpus_fingerprint"],
        "embedding_model":"text-embedding-3-small"})
    runtime=enc({"corpus_count":8,"corpus_fingerprint":pin["corpus_fingerprint"],
        "index_fingerprint":pin["corpus_fingerprint"],"evidence_fingerprint":pin["evidence_fingerprint"],
        "index_sha256":sha(index),"pdf_sha256":{k:d["sha256"] for k,d in (old|added).items()}})
    return dict(**args,final_raw=final,index_manifest_raw=index,runtime_manifest_raw=runtime,
                expected_final_sha256=sha(final),expected_marketing_count=1)


def test_final_corpus_retains_note_and_separates_marketing(final_case):
    out,draft=bind_final_corpus(**final_case)
    assert len(draft["records"])==3 and len(draft["edges"])==1
    assert out["final_export"]["marketing_chunk_ids"]==["BRO-INKJET-T830#p1#01"]
    assert not out["final_export"]["physical_index_verified"]
    assert not out["semantic_approval"] and not draft["production_enabled"]


@pytest.mark.parametrize("fault",["prefix","sha","marketing_type","model","runtime_pin","index_count","marketing_count"])
def test_final_corpus_rejects_invalid_exports(final_case,fault):
    a=deepcopy(final_case)
    if fault=="prefix":a["final_raw"]=a["final_raw"].replace(b"Old synthetic",b"changed",1)
    elif fault=="sha":a["expected_final_sha256"]="0"*64
    elif fault=="runtime_pin":
        r=json.loads(a["runtime_manifest_raw"]);r["evidence_fingerprint"]="0"*64;a["runtime_manifest_raw"]=enc(r)
    elif fault=="index_count":
        r=json.loads(a["index_manifest_raw"]);r["chunks"]=99;a["index_manifest_raw"]=enc(r)
    elif fault=="marketing_count":a["expected_marketing_count"]=2
    else:
        r=json.loads(a["final_raw"].splitlines()[-1])
        if fault=="marketing_type":r["chunk_type"]="table_row"
        else:r["applicable_models"]=["OTHER"]
        a["final_raw"]=a["enriched_raw"]+enc(r)+b"\n"
        a["expected_final_sha256"]=sha(a["final_raw"])
    with pytest.raises(ValueError):
        bind_final_corpus(**a)
