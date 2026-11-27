"""Actual repository adapter orchestration with synthetic private handoff files."""
from copy import deepcopy
import json

import pytest

from src.data.day5_baseline import validate_catalog
from src.data.day5_candidate_chunks import build_candidate,sha
from src.data.day5_reproduce_private import recover_baseline,reproduce
from test_day5_candidate_chunks import scenario,enc
from test_day5_enrichment_rebind import sample
from test_day5_final_corpus import final_case

@pytest.fixture
def handoff(final_case):
    a=deepcopy(final_case)
    layout=b'{"synthetic":true}'
    regions=b'{"synthetic_regions":true}'
    facts=json.loads(a["facts_raw"])
    facts["layout_sha256"]=sha(layout)
    a["facts_raw"]=enc(facts)
    ledger=json.loads(a["ledger_raw"])
    ledger["draft_sha256"]=sha(a["facts_raw"])
    a["ledger_raw"]=enc(ledger)
    raw,side=build_candidate(a["facts_raw"],a["ledger_raw"],active=a["active"],draft_catalog=a["catalog"],
        notice=a["notice"],baseline_raw=a["baseline_raw"],manifest_raw=a["manifest_raw"],
        baseline_pin=a["baseline_pin"],expected_count=4)
    assert raw==a["candidate_raw"]
    side["source_chain"]={"layout_sha256":sha(layout),"regions_sha256":sha(regions),"facts_sha256":sha(a["facts_raw"])}
    a["bindings_raw"]=enc(side)
    report=enc({"state":"baseline_files_verified","production_enabled":False,"baseline":a.pop("baseline_pin")})
    a.pop("baseline_raw")
    a["historical_manifest_raw"]=a.pop("manifest_raw")
    a.update(layout_raw=layout,regions_raw=regions,baseline_report_raw=report,
        expected_baseline_report_sha256=sha(report),expected_index_manifest_sha256=sha(a["index_manifest_raw"]),
        expected_runtime_manifest_sha256=sha(a["runtime_manifest_raw"]),expected_unmarked_count=0)
    return a

def test_reproduce_full_repository_adapter(handoff):
    baseline,side,draft,audit=reproduce(**handoff)
    assert len(baseline.splitlines())==4
    assert audit["final_count"]==8 and audit["records"]==3 and audit["edges"]==1
    assert not audit["semantic_approval"] and not audit["physical_index_verified"]
    assert json.loads(draft)["candidate_bindings_sha256"]==sha(side)
    assert audit["draft_sha256"]==sha(draft)

def test_missing_historical_manifest_is_explicit(handoff):
    a=deepcopy(handoff);a["historical_manifest_raw"]=None
    with pytest.raises(ValueError):reproduce(**a)
    _,_,_,audit=reproduce(**a,allow_missing_manifest=True)
    assert not audit["historical_manifest_verified"]

@pytest.mark.parametrize("field",["candidate_raw","layout_raw","regions_raw","baseline_report_raw",
    "final_raw","index_manifest_raw","runtime_manifest_raw"])
def test_tampering_rejected(handoff,field):
    a=deepcopy(handoff)
    if field=="candidate_raw":a[field]=b" "+a[field]
    else:a[field]+=b" "
    with pytest.raises(ValueError):reproduce(**a)

def test_recover_no_trailing_newline(handoff):
    old,_=validate_catalog(handoff["active"],handoff["catalog"],handoff["notice"])
    pin=json.loads(handoff["baseline_report_raw"])["baseline"]
    raw=recover_baseline(handoff["candidate_raw"],old,pin,expected_count=4)
    pin["chunks_sha256"]=sha(raw[:-1])
    assert recover_baseline(handoff["candidate_raw"],old,pin,expected_count=4)==raw[:-1]
