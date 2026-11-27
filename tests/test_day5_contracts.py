"""Day 5 계약 후보: 합성 자료만 사용하며 운영 코드·외부 API를 호출하지 않는다."""
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.common.schemas import RequirementEvidence, RequirementSource, RetrievalResult

FIXTURE = Path(__file__).parent / "fixtures" / "day5_contract_fixture.json"


def assert_fixture_contract(data):
    assert data["synthetic"]
    requirements = [RequirementSource.model_validate(x) for x in data["requirements"]]
    assert [r.requirement_id for r in requirements] == ["R1", "R2"]
    assert [r.allowed_document_ids for r in requirements] == [
        ["BRO-INKJET-T830"], ["MAN-INKJET-CVT830"]]
    expected_ids = {r.requirement_id for r in requirements}

    def by_requirement(stage):
        records = [RequirementEvidence.model_validate(x) for x in data[stage]]
        ids = [r.requirement_id for r in records]
        assert all(r.stage == stage for r in records), f"{stage}: wrong stage"
        assert len(ids) == len(set(ids)), f"{stage}: duplicate requirement ID"
        assert set(ids) == expected_ids, f"{stage}: requirement IDs mismatch"
        return {r.requirement_id: r for r in records}

    search, context = by_requirement("search"), by_requirement("context")
    s, c = search["R1"], context["R1"]
    assert (s.state, c.state) == ("complete", "partial")
    required = {"mock-bro-value", "mock-bro-note"}
    assert set(s.required_chunk_ids) == set(c.required_chunk_ids) == required
    assert set(s.available_chunk_ids) == required
    assert set(c.available_chunk_ids) == {"mock-bro-value"}
    assert set(s.available_chunk_ids) - set(c.available_chunk_ids) == {"mock-bro-note"}
    assert not s.missing_facets and c.missing_facets == ["footnote"]
    assert c.reason == "required_chunk_not_in_context"
    for r in (search["R2"], context["R2"]):
        assert r.state == "missing" and not r.available_chunk_ids
        assert r.missing_facets == ["procedure"]


def test_fixture_roundtrip():
    assert_fixture_contract(json.loads(FIXTURE.read_text(encoding="utf-8")))


@pytest.mark.parametrize("stage,index,field,value", [
    ("context", 0, "requirement_id", "R2"),
    ("search", 0, "requirement_id", "R2"),
    ("context", 0, "requirement_id", "R3"),
    ("search", 0, "requirement_id", "R3"),
    ("context", 0, "stage", "search"),
    ("search", 0, "stage", "context"),
    ("context", 0, "available_chunk_ids", ["mock-bro-note"]),
    ("context", 0, "available_chunk_ids", ["mock-bro-value", "mock-bro-note"]),
    ("context", 0, "required_chunk_ids", ["mock-bro-value"]),
    ("context", 0, "missing_facets", ["value"]),
])
def test_fixture_rejects_mislinked_or_wrong_loss(stage, index, field, value):
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    data[stage][index][field] = value
    with pytest.raises(AssertionError):
        assert_fixture_contract(data)


@pytest.mark.parametrize("stage", ["search", "context"])
def test_fixture_rejects_missing_requirement(stage):
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    data[stage].pop()
    with pytest.raises(AssertionError, match="requirement IDs mismatch"):
        assert_fixture_contract(data)


@pytest.mark.parametrize("stage", ["search", "context"])
@pytest.mark.parametrize("required,available", [
    (["v"], ["v"]), (["v", "f"], ["v"]), (["v", "f"], ["v", "f"]),
])
def test_missing_rejects_available_evidence(stage, required, available):
    with pytest.raises(ValidationError, match="missing requires empty available_chunk_ids"):
        RequirementEvidence(requirement_id="R1", stage=stage, state="missing",
                            candidate_chunk_ids=required, required_chunk_ids=required,
                            available_chunk_ids=available, reason="mock")


@pytest.mark.parametrize("stage", ["search", "context"])
def test_missing_allows_candidates_but_no_available_evidence(stage):
    result = RequirementEvidence(requirement_id="R1", stage=stage, state="missing",
                                 candidate_chunk_ids=["v"], required_chunk_ids=["v"],
                                 available_chunk_ids=[], reason="mock")
    assert result.available_chunk_ids == []


def test_explicit_empty_is_not_unrestricted():
    r = RequirementSource(requirement_id="R1", source_kind="brochure",
                          source_policy="explicit", allowed_document_ids=[])
    assert r.allowed_document_ids == []
    assert RequirementSource(requirement_id="R1", source_policy="any").allowed_document_ids is None


@pytest.mark.parametrize("fields", [
    {"source_policy": "explicit", "source_kind": "manual"},
    {"source_policy": "unresolved", "allowed_document_ids": ["MAN-INKJET-CVT830"]},
    {"source_policy": "any", "source_kind": "brochure"},
    {"source_policy": "any", "allowed_document_ids": ["x", "x"]},
])
def test_bad_source(fields):
    with pytest.raises(ValidationError):
        RequirementSource(requirement_id="R1", **fields)


@pytest.mark.parametrize("fields", [
    {"state": "complete"},
    {"state": "complete", "required_chunk_ids": ["v", "f"], "available_chunk_ids": ["v"]},
    {"state": "complete", "required_chunk_ids": ["v"], "available_chunk_ids": ["v"],
     "missing_facets": ["footnote"]},
    {"state": "partial", "available_chunk_ids": ["v"]},
    {"state": "not_ready", "available_chunk_ids": ["v"]},
    {"state": "not_applicable", "available_chunk_ids": ["v"]},
    {"state": "missing", "available_chunk_ids": ["outside"]},
])
def test_bad_coverage(fields):
    with pytest.raises(ValidationError):
        RequirementEvidence(requirement_id="R1", stage="context", reason="mock",
                            candidate_chunk_ids=["v", "f"], **fields)


@pytest.mark.parametrize("state", ["missing", "not_ready", "not_applicable", "unresolved"])
def test_distinct_missing_states(state):
    assert RequirementEvidence(requirement_id="R1", stage="search",
                               state=state, reason="mock").state == state


def test_legacy_retrieval_result_unchanged():
    r = RetrievalResult(method="B_hybrid", query="mock")
    assert r.candidates == []
    assert "requirement_evidence" not in r.model_dump()
