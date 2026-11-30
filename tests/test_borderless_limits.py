import pytest

from src.api import to_runner
from src.common.config import metadata
from src.common.schemas import Candidate, RetrievalResult, Status
from src.generation import answer, borderless_limits
from src.retrieval import base
from src.retrieval.corpus import ChunkStore
from tests.chunk_index import patch_chunk_index
from tests.test_generation_number_forms import chunk, scripted

MODEL = "DCP-T835DW"
Q = f"{MODEL}에서 양면 출력은 보더리스로 할 수 있나요? 낱장 단면 설정도 알려 주세요."
GUIDE = next(d for d in metadata()["documents"] if d["document_id"] == "MAN-INKJET-CVT830")
PAGE = chunk(GUIDE["document_id"] + "#p19#02", "낱장 용지는 여백 없이 인쇄 기능을 켜서 인쇄합니다.",
             [MODEL]).model_copy(update={"section": "용지 > 인쇄 불가능 영역", "version": GUIDE["version"],
                                         "source_url": GUIDE["source_url"]})
NOTE = PAGE.model_copy(update={"chunk_id": GUIDE["document_id"] + "#p19#05",
                               "text": "여백 없이 인쇄 기능은 양면 인쇄에 사용할 수 없습니다."})
SIMPLEX = f"낱장 용지는 여백 없이 인쇄 기능을 켜서 인쇄합니다. [{PAGE.chunk_id}]"


def run_answer(monkeypatch, draft):
    patch_chunk_index(monkeypatch, [PAGE, NOTE])
    monkeypatch.setattr(base, "retrieve", lambda *a, **kw: RetrievalResult(
        method="B_hybrid", query=Q, filter_models=[MODEL],
        candidates=[Candidate(chunk_id=PAGE.chunk_id, rank=1, score=1)]))
    monkeypatch.setattr(base, "get_chunks", lambda ids: [PAGE] if PAGE.chunk_id in ids else [])
    calls = scripted(monkeypatch, answer.LlmReply(draft, 10, 6))
    result = answer.answer(Q)
    assert len(calls) == 1 and result.metrics.retry_count == 0 and result.status == Status.ANSWERED
    wire = to_runner(result)
    assert not wire.abstained
    assert [(c.document_id, c.pdf_page) for c in wire.evidence] == [(PAGE.document_id, PAGE.pdf_page)]
    return wire.answer


@pytest.mark.parametrize("draft", [
    SIMPLEX,
    SIMPLEX + f"\n양면 보더리스 지원 여부는 근거에서 확인되지 않습니다. [{PAGE.chunk_id}]",
    SIMPLEX + f"\n양면 보더리스 인쇄는 가능합니다. [{PAGE.chunk_id}]",
])
def test_complete_from_same_page_without_changing_other_claims_or_another_generation(monkeypatch, draft):
    assert run_answer(monkeypatch, draft).splitlines() == [SIMPLEX, f"{NOTE.text} [{NOTE.chunk_id}]"]


@pytest.mark.parametrize(("prefix", "separator", "tail"), [
    ("- **양면 안내지도:** 안내는 여백 없이 인쇄 가능한 영역을 낱장 용지로 설명하지만", ",",
     "양면 인쇄의 보더리스 지원 여부는 명시하지 않습니다."),
    ("낱장은 여백 없이 인쇄할 수 있습니다", ".", "양면 보더리스 인쇄는 가능합니다."),
    ("낱장 용지의 여백 없이 인쇄 기능을 설명하지만", "", "양면 보더리스 지원 여부는 확인되지 않습니다."),
    ("낱장 용지의 여백 없이 인쇄", "；", "양면 보더리스 인쇄는 가능합니다."),
])
def test_keep_cut_sheet_clause_and_rebind_its_citation(monkeypatch, prefix, separator, tail):
    draft = f"{prefix}{separator} {tail} [{PAGE.chunk_id}]\n{SIMPLEX}"
    corrected = run_answer(monkeypatch, draft)
    assert prefix in corrected and tail not in corrected
    assert (f"{prefix}. [{PAGE.chunk_id}]" if separator == "." else
            f"{prefix} [{PAGE.chunk_id}]{separator}") in corrected
    assert corrected.endswith(f"{NOTE.text} [{NOTE.chunk_id}]\n{SIMPLEX}")


def test_keep_borderless_subject_when_duplex_clause_omits_it(monkeypatch):
    first = "설명서는 여백 없이 인쇄의 조건을 낱장 용지에 대해 설명하며"
    answer = run_answer(monkeypatch, f"{first}, 자동 양면 인쇄 지원 여부는 확인되지 않습니다. [{PAGE.chunk_id}]")
    assert answer == f"{first} [{PAGE.chunk_id}], {NOTE.text} [{NOTE.chunk_id}]"


def test_duplex_uncertainty_before_cited_cut_sheet_explanation(monkeypatch):
    other = f"이 근거는 여백 없이 인쇄 기능을 낱장 용지에 대해 설명합니다. [{PAGE.chunk_id}]"
    answer = run_answer(monkeypatch, f"양면 안내지도는 보더리스 인쇄 지원 여부를 확인할 수 없습니다. {other}")
    assert answer == f"{NOTE.text} [{NOTE.chunk_id}] {other}"


def test_add_printable_area_restriction_to_available_context_slot_only():
    chunks = [PAGE]
    store = ChunkStore([PAGE, NOTE])
    assert borderless_limits.include_restriction(Q, [MODEL], chunks, store, 2) == [PAGE, NOTE]
    assert borderless_limits.include_restriction(Q, [MODEL], chunks, store, 1) == chunks
    assert borderless_limits.include_restriction(Q.replace("양면", "단면"), [MODEL], chunks, store, 2) == chunks
    assert borderless_limits.include_restriction(Q, [MODEL], [PAGE, NOTE], store, 3) == [PAGE, NOTE]


@pytest.mark.parametrize("change", [
    {"applicable_models": ["MFC-T930DW"]}, {"pdf_page": 18}, {"pdf_page_end": 20},
    {"version": "other"}, {"section": "용지 > 다른 절"}, {"source_url": "other"},
    {"text": "여백 없이 인쇄 기능은 봉투용지에 사용할 수 없습니다."},
    {"text": "여백 없이 인쇄 기능은 양면 인쇄에 사용할 수 있습니다."},
])
def test_restriction_requires_an_explicit_in_scope_note_on_the_cited_page(change):
    assert borderless_limits.repair(Q, [MODEL], SIMPLEX, [PAGE], ChunkStore([PAGE, NOTE.model_copy(update=change)])) is None


def test_ambiguous_missing_anchor_complete_claim_and_unrelated_clause_are_preserved():
    store = ChunkStore([PAGE, NOTE])
    for q, text in (
        (Q.replace("양면", "단면"), SIMPLEX),
        (Q, SIMPLEX.replace(PAGE.chunk_id, "MAN-OTHER#p4#02")),
        (Q, SIMPLEX + f"\n양면 보더리스 인쇄는 불가능합니다. [{NOTE.chunk_id}]"),
        (Q, SIMPLEX + f"\n양면 보더리스는 불가능하며 스캔은 지원합니다. [{PAGE.chunk_id}]"),
        (Q, f"자동 급지는 지원하지만, 양면 보더리스는 가능합니다. [{PAGE.chunk_id}]"),
        (Q, f"낱장과 양면 모두 보더리스가 가능하지만, 양면 보더리스 지원 여부는 명시하지 않습니다. [{PAGE.chunk_id}]"),
        (Q, f"낱장에서는 여백 없이 인쇄할 수 있지만, 양면 보더리스와 스캔은 가능합니다. [{PAGE.chunk_id}]"),
    ):
        assert borderless_limits.repair(q, [MODEL], text, [PAGE, NOTE], store) is None
    conflict = NOTE.model_copy(update={"chunk_id": GUIDE["document_id"] + "#p19#06",
                                       "text": "양면에서도 보더리스 인쇄가 가능합니다."})
    assert borderless_limits.repair(Q, [MODEL], SIMPLEX, [PAGE], ChunkStore([PAGE, NOTE, conflict])) is None
