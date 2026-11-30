import pytest

from src.common.schemas import Chunk
from src.generation.coverage_context import _include_copy_mode_steps
from src.retrieval.corpus import ChunkStore


MODEL = "DCP-T530DW"
QUESTION = "카탈로그에 나온 Stack/Sort 옵션을 매뉴얼의 어느 메뉴에서 바꾸나요?"


def row(doc, page, kind, text, section):
    return Chunk(chunk_id=f"{doc}#p{page}#01", document_id=doc, pdf_page=page,
                 source_url="https://example.invalid", title="합성", section=section,
                 version="1", collected_at="2026-01-01", applicable_models=[MODEL],
                 chunk_type=kind, text=text)


@pytest.fixture
def rows():
    return (
        row("BRO-TEST", 1, "table_row", "복사 모드: Sort/Stack", "사양"),
        row("MAN-TEST", 6, "text", "여러 부를 한꺼번에 복사합니다.", "복사 순서"),
        row("MAN-TEST", 7, "procedure", "버튼으로 [정렬/스택]을 선택합니다.", "복사 순서 › 기종별 방법"),
    )


def select(rows, *, prompt=QUESTION, extra=(), cap=3):
    brochure, anchor, steps = rows
    return _include_copy_mode_steps(prompt, [MODEL], [anchor], [brochure],
                                    ChunkStore([*rows, *extra]), cap)


def test_links_selected_brochure_to_scoped_manual_sibling(rows):
    assert select(rows) == [rows[0], rows[2]]


def test_includes_ranked_definition_when_budget_allows(rows):
    brochure, anchor, steps = rows
    intro = anchor.model_copy(update={"pdf_page": 7, "chunk_id": "MAN-TEST#p7#00",
                                      "text": "정렬 기능이 복사본을 원고의 순서에 맞춥니다."})
    assert select((brochure, intro, steps)) == [brochure, steps, intro]
    assert select((brochure, intro, steps), cap=2) == [brochure, steps]


@pytest.mark.parametrize("changes", [
    {"applicable_models": ["MFC-T930DW"]}, {"text": "[정렬]을 선택합니다."},
    {"pdf_page": 12}, {"document_id": "MAN-OTHER"}, {"section": "팩스"},
])
def test_requires_consistent_model_menu_and_section(rows, changes):
    brochure, anchor, steps = rows
    assert select((brochure, anchor, steps.model_copy(update=changes))) == [brochure]


def test_exclusions_budget_and_ambiguous_procedures(rows):
    duplicate = rows[2].model_copy(update={"chunk_id": "MAN-TEST#p7#02"})
    assert select(rows, extra=[duplicate]) == [rows[0]]
    assert select(rows, prompt=QUESTION + " 매뉴얼은 제외하세요.") == [rows[0]]
    assert select(rows, cap=1) == [rows[0]]
