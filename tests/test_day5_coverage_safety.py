"""Coverage safety regressions; synthetic facts, not product answers."""
from dataclasses import replace

import pytest

from src.retrieval.source_facets import explicit_support, qualifier_gaps, unreviewed_facets
from src.retrieval.source_handoff import rehearse_source_handoff
from src.retrieval.source_query import ScopedRequirement
from src.retrieval.source_specs import select_spec
from src.retrieval.source_consumer import prepare_source_consumer_candidate
from test_day5_source_connection import (prepared, analyze, a4_letter, binding, select,
                                        synthetic_pin, MAN, BRO)


@pytest.mark.parametrize("phrase,kind", [
    ("정확히 5m 떨어진 좌석", "distance"), ("제조사 보증값", "guarantee"),
    ("광택지에서", "media"), ("회의실 환경", "environment"),
    ("드럼 반납 운송비", "policy"), ("최소 마찰계수", "custom_measurement"),
])
def test_literal_risk_spans(phrase, kind):
    assert any(x.startswith(kind+":") for x in unreviewed_facets(phrase))


def test_unscoped_risk_cannot_disappear_into_legacy():
    a = analyze("MFC-L2805DW의 저소음 모드에서 정확히 5m 떨어진 회의실의 제조사 보증 소음값")
    assert not a.legacy_passthrough
    assert any(f.startswith("guarantee:") for r in a.requirements for f in r.unresolved_facets)


def test_unreviewed_conditions_cannot_be_completed_even_with_matching_pin(prepared):
    r = a4_letter().requirements[0]
    b = binding(r)
    changed = replace(r, requirement=replace(r.requirement, clause=r.requirement.clause+" 광택지에서 보장"))
    result = select(changed,b,prepared)
    assert result.state == "unresolved"
    assert any(x.startswith("guarantee:") for x in result.missing_facets)


def test_missing_facets_survive_consumer(prepared):
    store,bundle = prepared
    a = a4_letter()
    r = replace(a.requirements[0], unresolved_facets=("guarantee:보증",))
    a = replace(a, requirements=(r,))
    result = prepare_source_consumer_candidate(a, bindings={r.requirement.requirement_id:binding(r)},
             bundle=bundle, store=store, ready_document_ids=[MAN,BRO], bm25=None, vector=None,
             embed=lambda _: pytest.fail("no unsupported search"), max_chunks=3, pin=synthetic_pin(store,bundle))
    assert result.context[0].state == "unresolved"
    assert result.context[0].missing_facets == ["guarantee:보증"]
    assert not result.chunks


@pytest.mark.parametrize("q,v,gap", [
    ("최대 인쇄 속도", "30 ppm", "qualifier:maximum"),
    ("정확히 몇 장", "약 30장", "qualifier:exact_not_estimate_or_bound"),
    ("권장 사용량", "최대 30장", "qualifier:recommended"),
])
def test_qualifier_not_invented(q,v,gap):
    assert gap in qualifier_gaps(q,v)


def test_matching_qualifier_is_not_overblocked():
    assert not qualifier_gaps("최대 속도", "최대 30 ppm")
    assert not qualifier_gaps("인쇄 속도", "약 30 ppm")


def support_fixture(prepared, value, condition="ADF 양면 자동 송신"):
    store,bundle = prepared
    scoped = a4_letter().requirements[0]
    req = replace(scoped.requirement,item="function:fax",answer_type="yes_no",
                  intents=("support",),conditions=("ADF","양면","자동","송신"),
                  clause="모델별 ADF 양면 자동 팩스 송신 지원 여부")
    scoped = ScopedRequirement(req, scoped.source.model_copy(update={"requested_unit":None}))
    root = replace(bundle.records[0],value_text=value,unit=None,condition_text=condition)
    changed = replace(bundle,records=(root,*bundle.records[1:]))
    b = binding(scoped,unit=None,condition=condition)
    return scoped,b,(store,changed)


@pytest.mark.parametrize("value,expected", [("지원","supported"),("미지원","unsupported"),
                                           ("Yes","supported"),("No","unsupported")])
def test_explicit_support_and_non_support_are_evidence(prepared,value,expected):
    r,b,p = support_fixture(prepared,value)
    out = select(r,b,p)
    assert out.state == "candidate"
    assert explicit_support(out.group.fact.value_text) == expected


@pytest.mark.parametrize("value", ["-", "✓", "X", "정보 없음", ""])
def test_unknown_symbols_are_not_unsupported(prepared,value):
    r,b,p = support_fixture(prepared,value)
    assert select(r,b,p).state == "missing"
    assert explicit_support(value) is None


def test_wrong_support_direction_never_matches(prepared):
    r,b,p = support_fixture(prepared,"지원","ADF 양면 자동 수신")
    assert select(r,b,p).state == "unresolved"
