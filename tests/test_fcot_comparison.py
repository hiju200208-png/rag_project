"""FCOT column binding on public brochure cells, independent of archived prompts or replies."""
from decimal import Decimal

import pytest

from src.common.schemas import Candidate, Chunk, RetrievalResult, Status
from src.generation import answer
from src.generation.fcot_comparison import from_rows
from src.retrieval import base
from tests.chunk_index import patch_chunk_index
from tests.test_generation_number_forms import scripted

MODELS = ["DCP-T730DW", "DCP-T830DW"]
DOC = "BRO-INKJET-T830"


def row(model, page, text):
    return Chunk(chunk_id=f"{DOC}#p{page}#01", document_id=DOC, document_type="pdf", pdf_page=page,
                 source_url="https://example.invalid/public.pdf", section="컬러 복사 기능 › 복사 속도(FCOT)",
                 applicable_models=[model], chunk_type="table_row", text=text, title="공개 사양",
                 version="1", collected_at="2026-01-01")


FIRST = row(MODELS[0], 6, "복사 속도 (FCOT): 최대 13.0초(흑백) 및 25.0초(컬러)\n[각주 v] ISO/IEC 24735 부록 D 기준.")
SECOND = row(MODELS[1], 7, "복사 속도(FCOT): 최대 10.5초(흑백) 및 21.0초(컬러)\n"
             "[각주 v: 같은 브로슈어 PDF 6쪽, BRO-INKJET-T830#p6#48]")
ROWS = (FIRST, SECOND)


def test_fcot_reads_values_by_mode_and_requires_same_measurement():
    mono = from_rows(MODELS, "흑백", reversed(ROWS))
    color = from_rows(MODELS, "컬러", ROWS)
    assert [c.value for c in mono.cells] == [Decimal("13.0"), Decimal("10.5")]
    assert [c.value for c in color.cells] == [Decimal("25.0"), Decimal("21.0")]


@pytest.mark.parametrize("changes", [
    {"text": SECOND.text.replace("FCOT", "ESAT")}, {"text": SECOND.text.replace("초(", "ipm(")},
    {"text": SECOND.text.replace("컬러)", "흑백)")}, {"text": SECOND.text.replace("최대", "최소")},
    {"text": SECOND.text.replace("6쪽", "9쪽").replace("#p6#", "#p9#")},
    {"text": SECOND.text.replace("각주 v", "각주 w")},
    {"text": SECOND.text.splitlines()[0] + "\n[각주 v] ISO/IEC 24735 부록 A 기준."},
    {"applicable_models": [MODELS[0]]}, {"document_type": "html"}, {"pdf_page_end": 8},
])
def test_wrong_or_ambiguous_qualifications_not_certified(changes):
    assert from_rows(MODELS, "컬러", [FIRST, SECOND.model_copy(update=changes)]) is None


def test_unknown_paraphrase_remains_available_to_normal_verifier():
    plan = from_rows(MODELS, "컬러", ROWS)
    draft = "\n".join(f"실제 {c.owner}의 컬러 FCOT는 {c.value}초입니다. [{c.chunk_id}]" for c in plan.cells)
    assert plan.repair(draft) == draft


@pytest.mark.parametrize("count", [1, 2])
def test_model_scoped_rating_list_gets_both_times_and_their_comparison(count):
    plan = from_rows(MODELS, "컬러", ROWS)
    draft = "\n".join(f"{c.owner}의 컬러 FCOT 상한은 {c.value}초입니다. [{c.chunk_id}]" for c in plan.cells[:count])
    result = plan.repair(draft)
    assert f"{MODELS[0]}의 컬러 첫 장 복사 시간(FCOT)은 최대 25.0초" in result
    assert f"{MODELS[1]}의 컬러 첫 장 복사 시간(FCOT)은 최대 21.0초" in result
    assert f"{MODELS[1]}가 {MODELS[0]}보다 4초 짧습니다" in result
    swapped = draft.replace(FIRST.chunk_id, SECOND.chunk_id)
    assert plan.repair(swapped) == swapped


def test_partial_model_comparison_is_completed_on_answer_path(monkeypatch):
    question = f"{MODELS[0]}와 {MODELS[1]}의 브로슈어 기준 컬러 FCOT 시간을 비교해 주세요."
    patch_chunk_index(monkeypatch, ROWS)
    monkeypatch.setattr(base, "retrieve", lambda *a, **kw: RetrievalResult(
        method="B_hybrid", query=question, filter_models=MODELS,
        candidates=[Candidate(chunk_id=c.chunk_id,rank=i,score=1/i) for i,c in enumerate(ROWS,1)]))
    monkeypatch.setattr(base, "get_chunks", lambda ids: [c for c in ROWS if c.chunk_id in ids])
    draft = f"{MODELS[1]}의 컬러 FCOT 상한은 21.0초입니다. [{SECOND.chunk_id}]"
    calls = scripted(monkeypatch, answer.LlmReply(draft, 10, 4))
    result = answer.answer(question)
    assert result.status == Status.ANSWERED and f"{MODELS[1]}가 {MODELS[0]}보다 4초 짧습니다" in result.answer
    assert {c.chunk_id for c in result.citations} == {FIRST.chunk_id, SECOND.chunk_id}
    assert len(calls) == 1 and result.metrics.retry_count == 0


@pytest.mark.parametrize("subject, predicate, unchanged", [
    ("DCP-T830DW", "빠릅니다", True),
    ("DCP-T730DW", "느립니다", True),
    ("DCP-T830DW", "느립니다", False),
    ("DCP-T730DW", "빠릅니다", False),
])
def test_comparison_direction_agrees_with_the_named_model(subject, predicate, unchanged):
    plan = from_rows(MODELS, "컬러", ROWS)
    source_values = ", ".join(f"{cell.owner} 최대 {cell.value}초" for cell in plan.cells)
    refs = " ".join(f"[{cell.chunk_id}]" for cell in plan.cells)
    draft = f"컬러 FCOT 사양: {source_values}. {subject}가 4.0초 {predicate}. {refs}"
    result = plan.repair(draft)
    assert (result == draft) is unchanged
    if not unchanged:
        assert "DCP-T830DW가 DCP-T730DW보다 4초 짧습니다." in result
