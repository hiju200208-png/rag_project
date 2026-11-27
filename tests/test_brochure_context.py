"""실제 BM25와 합성 표를 사용한 모델별 브로슈어 Context 회귀 검사."""
import pytest

from src.common.schemas import Chunk
from src.generation.brochure_context import include_rows
from src.retrieval.bm25 import BM25Index


A, B = "DCP-T830DW", "MFC-T930DW"


def row(doc, n, text, models, kind):
    return Chunk(chunk_id=f"{doc}#p1#{n:02d}", document_id=doc, pdf_page=1,
                 source_url="https://example.invalid", title="합성", section="시험",
                 version="시험", collected_at="2026-01-01",
                 applicable_models=models, chunk_type=kind, text=text)


@pytest.fixture
def data():
    manuals = [row("MAN-SYN", i, f"시험실 제작 안내문 {i}", [A, B], "text")
               for i in range(1, 21)]
    a = row("BRO-SYN", 1, "밀봉 레버: 녹색", [A], "table_row")
    b = row("BRO-SYN", 2, "밀봉 레버: 자주색", [B], "table_row")
    note = row("BRO-SYN", 3, "밀봉 레버 조건", [B], "footnote")
    bm25 = BM25Index.build([*manuals, a, b, note])
    return manuals, a, b, note, bm25


def test_single_model_mixed_sources_append_only_matching_table(data):
    manual, a, b, note, index = data
    ranked = [*manual[:5], b, note, a]
    question = f"{A} 사용 설명서의 연결 방법과 브로슈어의 밀봉 레버 색상은?"
    assert include_rows(question, [A], ranked, manual[:5], bm25=index) == [*manual[:5], a]
    assert include_rows(question, [A], ranked, manual[:5], cap=5, bm25=index) == manual[:5]
    assert include_rows(question, [A], [*manual, a], manual[:5], bm25=index) == manual[:5]


def test_brochure_only_comparison_protects_first_row_and_notes(data):
    manual, a, b, note, index = data
    ranked = [*manual[:7], a, note, b]
    kept = [manual[0], note, a, manual[1]]
    question = f"브로슈어에서 {A}와 {B}의 밀봉 레버 색상을 비교해 주세요."
    assert include_rows(question, [A, B], ranked, kept, cap=4, bm25=index) == [manual[0], note, a, b]


@pytest.mark.parametrize("question", [
    "사용 설명서에서 밀봉 레버를 고르는 방법은?",
    "브로슈어를 제외하고 밀봉 레버를 고르는 방법은?",
    "브로슈어를 인용하지 말고 밀봉 레버를 고르는 방법은?",
    "브로슈어의 규격과 설명서에 나온 밀봉 레버는?",
])
def test_implicit_excluded_and_other_source_do_not_add_rows(question, data):
    manual, a, b, note, index = data
    assert include_rows(question, [A], [a, b, note], manual[:5], bm25=index) == manual[:5]


def test_indistinguishable_rows_do_not_choose_by_serial(data):
    manual, a, _, _, _ = data
    other = a.model_copy(update={"chunk_id": "BRO-SYN#p2#01", "pdf_page": 2})
    index = BM25Index.build([*manual, a, other])
    assert include_rows("브로슈어의 밀봉 레버는?", [A], [a, other], manual[:5], bm25=index) == manual[:5]
