"""Synthetic independent registry and mixed manual/brochure integration."""
from dataclasses import replace
import hashlib
import json

import pytest

from src.retrieval.source_reviewed_registry import resolve_reviewed_bindings, signature
from src.retrieval.source_consumer import prepare_source_consumer_candidate
from src.retrieval.source_query import analyze_independent_sources
from src.retrieval.source_search import ScopedSearch
from src.retrieval import source_consumer
from test_day5_source_connection import prepared, two_sources, synthetic_pin, MAN, BRO, MODEL, DOCS, PATH
from test_day5_source_consumer import render_candidate


def setup(prepared):
    store, bundle = prepared
    a = two_sources()
    proc = replace(a.requirements[0].requirement, item="function:print",
                   intents=("how_to",), answer_type="steps", attributes=("steps",),
                   features=("function:print",),conditions=(),clause=f"{MODEL} 인쇄 설정 방법")
    a = replace(a,requirements=(replace(a.requirements[0],requirement=proc,
                    source=a.requirements[0].source.model_copy(update={"requested_unit":None})),a.requirements[1]))
    record=replace(bundle.records[0],content_type="procedure",condition_text=None,
                   value_text=None,unit=None,evidence_text=store.get("a4").text)
    b=replace(bundle,schema="day5-atomic-reviewed-v1",records=(record,*bundle.records[1:]))
    pin=synthetic_pin(store,b)
    base={"review_status":"reviewed","reviewer":"test","review_reason":"synthetic"}
    registry={"schema":"day5-reviewed-mapping-v1","production_enabled":False,
              "evidence_fingerprint":pin.expected_fingerprint,"mappings":[
                  base|{"kind":"text","signature":signature(a.requirements[0]),"document_id":MAN,"record_ids":["r-a4"]},
                  base|{"kind":"spec","signature":signature(a.requirements[1]),"document_id":BRO,
                        "item_path":list(PATH),"condition_text":"A4 양면","unit":"ipm"}]}
    return a,store,b,pin,registry


def mapping(a,store,b,pin,registry):
    raw=json.dumps(registry).encode()
    return resolve_reviewed_bindings(a,raw,expected_sha256=hashlib.sha256(raw).hexdigest(),
                                     bundle=b,store=store,pin=pin)


def run(prepared,monkeypatch,*,unready=False):
    a,store,b,pin,reg=setup(prepared)
    bindings=mapping(a,store,b,pin,reg)
    assert len(bindings)==2
    def rank(scoped,**kw):
        cid="a4" if scoped.requirement.requirement_id=="R1" else "bro"
        return ScopedSearch(scoped.requirement.requirement_id,"candidates","ranked",((cid,1.),))
    monkeypatch.setattr(source_consumer,"search_requirement_with",rank)
    return prepare_source_consumer_candidate(a,bindings=bindings,bundle=b,store=store,
        ready_document_ids=[MAN] if unready else [MAN,BRO],bm25=None,vector=None,
        embed=lambda _:pytest.fail("unexpected embedding"),max_chunks=3,pin=pin)


def test_mixed_procedure_and_spec_keep_complete_groups(prepared,monkeypatch):
    out=run(prepared,monkeypatch)
    assert [e.state for e in out.context]==["complete","complete"]
    assert [c.chunk_id for c in out.chunks]==["a4","bro","note"]
    assert render_candidate(out).citation_keys==((MAN,10),(BRO,2),(BRO,1))


def test_mixed_missing_brochure_preserves_procedure(prepared,monkeypatch):
    out=run(prepared,monkeypatch,unready=True)
    assert [e.state for e in out.context]==["complete","not_ready"]
    assert [c.chunk_id for c in out.chunks]==["a4"]


def test_registry_refuses_wrong_digest_and_ambiguous_mapping(prepared):
    a,store,b,pin,reg=setup(prepared)
    raw=json.dumps(reg).encode()
    with pytest.raises(ValueError,match="digest"):
        resolve_reviewed_bindings(a,raw,expected_sha256="0"*64,bundle=b,store=store,pin=pin)
    reg["mappings"].append(reg["mappings"][0])
    assert set(mapping(a,store,b,pin,reg))=={"R2"}


def test_independent_blocked_clause_keeps_other_scope():
    q=f"{MODEL} 브로슈어 기준 A4가 아닌 인쇄 속도; {MODEL} 설명서 기준 인쇄 설정 방법"
    out=analyze_independent_sources(q,documents=DOCS)
    assert not out.reasons
    assert any(r.source.source_policy=="unresolved" for r in out.requirements)
    assert any(r.source.source_kind=="manual" and r.source.source_policy=="explicit" for r in out.requirements)
