"""Raw dash rows remain unapproved; verify exact source and scope."""
from copy import deepcopy
import json
import pytest
from src.data.day5_candidate_chunks import build_candidate,sha
from src.data.day5_review_gate import template
from src.data.day5_baseline import validate_catalog,check_append_only
from src.data.day5_final_corpus import bind_final_corpus
from test_day5_candidate_chunks import scenario,enc
from test_day5_enrichment_rebind import sample
from test_day5_final_corpus import final_case

def _repin(a):
    old,added=validate_catalog(a["active"],a["catalog"],a["notice"])
    pin=check_append_only(a["baseline_raw"],a["final_raw"],a["baseline_pin"],old,added)
    index=json.loads(a["index_manifest_raw"])
    index.update(chunks=sum(pin["by_document"].values()),by_document=pin["by_document"],fingerprint=pin["corpus_fingerprint"])
    a["index_manifest_raw"]=enc(index)
    rt=json.loads(a["runtime_manifest_raw"])
    rt.update(corpus_count=index["chunks"],corpus_fingerprint=index["fingerprint"],index_fingerprint=index["fingerprint"],
        evidence_fingerprint=pin["evidence_fingerprint"],index_sha256=sha(a["index_manifest_raw"]))
    a["runtime_manifest_raw"]=enc(rt);a["expected_final_sha256"]=sha(a["final_raw"])

@pytest.fixture
def dash(final_case):
    a=deepcopy(final_case)
    facts=json.loads(a["facts_raw"]);ledger=json.loads(a["ledger_raw"])
    cell=deepcopy(facts["cells"][0])
    cell.update(candidate_id=cell["candidate_id"]+":dash",notation="symbol",item_path_raw=["Synthetic optional"],value_text_raw="-",
                candidate_note_ids=[],unresolved_note_labels=[])
    facts["cells"].append(cell)
    a["facts_raw"]=enc(facts)
    ledger["draft_sha256"]=sha(a["facts_raw"])
    ledger["reviews"].append({"candidate_id":cell["candidate_id"],"decision":"excluded","reviewer":"test","reason":"synthetic",
        "exclusion_kind":"out_of_scope","exclusion_evidence":"synthetic dash","atoms":[],"note_decisions":{}})
    a["ledger_raw"]=enc(ledger)
    candidate,side=build_candidate(a["facts_raw"],a["ledger_raw"],active=a["active"],draft_catalog=a["catalog"],
        notice=a["notice"],baseline_raw=a["baseline_raw"],manifest_raw=a["manifest_raw"],
        baseline_pin=a["baseline_pin"],expected_count=4)
    assert candidate==a["candidate_raw"]
    side["source_chain"]=json.loads(a["bindings_raw"])["source_chain"]
    side["source_chain"]["facts_sha256"]=sha(a["facts_raw"])
    a["bindings_raw"]=enc(side)
    r=next(json.loads(l) for l in a["enriched_raw"].splitlines() if json.loads(l)["document_id"]==cell["document_id"] and json.loads(l)["pdf_page"]==cell["pdf_page"])
    doc,page,model=cell["document_id"],cell["pdf_page"],cell["model"]
    r.update(chunk_id=f"{doc}#p{page}#02",section="제품 브로슈어 사양표 > '-' 표시 항목",
        text=f"제품 브로슈어 사양표(PDF {page}쪽)에서 {model} 열이 '-'로 표시된 항목:\n- Synthetic optional: '-' ({model} 칸에는 값이 기재되어 있지 않습니다)")
    a["final_raw"]+=enc(r)+b"\n";a["expected_unmarked_count"]=1;_repin(a)
    return a

def test_dash_observation_not_atom(dash):
    out,draft=bind_final_corpus(**dash)
    assert len(draft["records"])==3 and len(draft["edges"])==1
    assert len(out["final_export"]["unmarked_chunk_ids"])==1
    assert out["final_export"]["unmarked_semantic_approval"] is False
    assert all(out["final_export"]["unmarked_chunk_ids"][0] not in r["anchor_chunk_ids"] for r in draft["records"])

@pytest.mark.parametrize("fault",["unapproved_count","wrong_text","wrong_scope","wrong_id"])
def test_dash_fail_closed(dash,fault):
    a=deepcopy(dash)
    if fault=="unapproved_count":a["expected_unmarked_count"]=0
    else:
        r=json.loads(a["final_raw"].splitlines()[-1])
        if fault=="wrong_text":r["text"]+=" unsupported"
        elif fault=="wrong_scope":r["applicable_models"]=["DCP-T830DW"]
        else:r["chunk_id"]="wrong"
        a["final_raw"]=b"\n".join(a["final_raw"].splitlines()[:-1])+b"\n"+enc(r)+b"\n";_repin(a)
    with pytest.raises(ValueError):
        bind_final_corpus(**a)


def test_legacy_observation_requires_explicit_format(dash):
    a=deepcopy(dash)
    row=json.loads(a["final_raw"].splitlines()[-1])
    model=row["applicable_models"][0]
    row["text"]=row["text"].replace(f"'-' ({model} 칸에는 값이 기재되어 있지 않습니다)",
        f"{model} 칸은 '-'로 표시되어 값이 없습니다")
    a["final_raw"]=b"\n".join(a["final_raw"].splitlines()[:-1])+b"\n"+enc(row)+b"\n"
    _repin(a)
    with pytest.raises(ValueError,match="unmarked source observation mismatch"):
        bind_final_corpus(**a)
    out,draft=bind_final_corpus(**a,unmarked_format="legacy_mixed")
    assert out["final_export"]["unmarked_format"]=="legacy_mixed"
    assert not out["final_export"]["unmarked_semantic_approval"]


def test_corrected_observation_rejects_other_model_addition(dash):
    a=deepcopy(dash)
    row=json.loads(a["final_raw"].splitlines()[-1])
    row["text"]+=" (같은 행 OTHER: 123)"
    a["final_raw"]=b"\n".join(a["final_raw"].splitlines()[:-1])+b"\n"+enc(row)+b"\n"
    _repin(a)
    with pytest.raises(ValueError,match="unmarked source observation mismatch"):
        bind_final_corpus(**a)


def test_unknown_format_rejected(dash):
    with pytest.raises(ValueError,match="unknown unmarked observation format"):
        bind_final_corpus(**dash,unmarked_format="auto")
