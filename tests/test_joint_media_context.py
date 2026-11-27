"""Explicit cross-document media limits must point to one complete, scoped pair."""
import pytest

from src.common.schemas import Chunk
from src.generation.coverage_context import extend
from src.retrieval.corpus import ChunkStore


MODEL = "DCP-T530DW"
OTHER = "MFC-T930DW"
QUESTION = "책자 제본 속도가 나오지만 카탈로그 및 매뉴얼의 용지 사양에는 Folio 전용이라고 합니다. 허용 용지 크기는?"


def chunk(doc, page, text, section):
    return Chunk(chunk_id=f"{doc}#p{page}#01", document_id=doc, pdf_page=page,
                 source_url="https://example.invalid", title="합성", section=section,
                 version="1", collected_at="2026-01-01", applicable_models=[MODEL],
                 chunk_type="table_row", text=text)


@pytest.fixture
def rows():
    speed = chunk("MAN-TEST", 2, "속도 › 책자 제본: 분당 12장", "부록 › 출력 사양")
    other = chunk("BRO-TEST", 3, "전원: 12V", "제품 사양표")
    restriction = chunk("BRO-TEST", 4, "책자 제본: 자동 책자 제본 지원 (Folio 전용)", "제품 사양표")
    media = chunk("MAN-TEST", 5, "급지 › 자동 책자 제본 › 용지 크기: Folio", "부록 › 인쇄 용지 사양")
    return speed, other, restriction, media


def select(rows, *, question=QUESTION, cap=4, extra=(), models=(MODEL,)):
    speed, other, restriction, media = rows
    store = ChunkStore([*rows, *extra])
    return extend(question, models, [speed, other], ranked=[speed, other, restriction],
                  store=store, fetch=store.get_many, cap=cap)


@pytest.mark.parametrize("question", [
    QUESTION,
    "매뉴얼과 제품 브로슈어에서 책자 제본에 허용하는 용지 크기는 Folio 전용인지 확인해 주세요.",
    "Folio 전용이라는 책자 제본의 용지 크기를 카탈로그, 그리고 온라인 사용자 설명서에서 확인해 주세요.",
])
def test_joint_media_appends_both_sources_in_original_order(rows, question):
    assert select(rows, question=question) == list(rows)


def test_budget_and_model_scope(rows):
    assert select(rows, cap=3) == list(rows[:2])
    assert select(rows, models=(MODEL, OTHER)) == list(rows[:2])


@pytest.mark.parametrize("question", [
    QUESTION.replace("카탈로그 및 매뉴얼", "매뉴얼"),
    QUESTION.replace("나오지만", "나옵니다."),
    QUESTION.replace("용지 크기", "용지 무게"),
    QUESTION.replace("Folio 전용", "Legal 전용"),
    QUESTION.replace("Folio 전용", "Folio 전용 또는 Legal 전용"),
    QUESTION.replace("카탈로그 및 매뉴얼", "카탈로그의 작동 방식과 매뉴얼"),
    QUESTION.replace("허용 용지 크기는", "카탈로그를 제외하고 허용 용지 크기는"),
])
def test_excludes_separate_requests_values_fields_and_sources(rows, question):
    assert select(rows, question=question) == list(rows[:2])


@pytest.mark.parametrize("index,change", [
    (2, {"applicable_models": [OTHER]}),
    (3, {"applicable_models": [OTHER]}),
    (3, {"document_id": "MAN-OTHER"}),
    (3, {"text": "급지 › 수동 책자 제본 › 용지 크기: Folio"}),
    (3, {"text": "급지 › 자동 책자 제본 › 용지 크기: Folio, Legal"}),
    (2, {"text": "책자 제본: Folio도 지원"}),
])
def test_rejects_incompatible_rows(rows, index, change):
    changed = list(rows)
    changed[index] = rows[index].model_copy(update=change)
    assert select(changed) == list(rows[:2])


def test_ambiguous_manual_table_does_not_add_either_row(rows):
    duplicate = rows[3].model_copy(update={"chunk_id": "MAN-TEST#p8#01", "pdf_page": 8})
    assert select(rows, extra=[duplicate]) == list(rows[:2])
