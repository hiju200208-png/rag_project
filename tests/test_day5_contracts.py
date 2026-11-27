"""Day 5 계약 후보: 합성 자료만 사용하며 운영 코드·외부 API를 호출하지 않는다."""
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.common.schemas import RequirementEvidence, RequirementSource, RetrievalResult

FIXTURE = Path(__file__).parent / "fixtures" / "day5_contract_fixture.json"


def test_fixture_roundtrip():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert data["synthetic"]
    requirements = [RequirementSource.model_validate(x) for x in data["requirements"]]
    search = [RequirementEvidence.model_validate(x) for x in data["search"]]
    context = [RequirementEvidence.model_validate(x) for x in data["context"]]
    assert [r.requirement_id for r in requirements] == ["R1", "R2"]
    assert [r.allowed_document_ids for r in requirements] == [
        ["BRO-INKJET-T830"], ["MAN-INKJET-CVT830"]]
    assert [r.state for r in search] == ["complete", "missing"]
    assert [r.state for r in context] == ["partial", "missing"]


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
