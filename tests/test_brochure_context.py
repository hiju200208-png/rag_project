"""실제 BM25와 합성 표를 사용한 모델별 브로슈어 Context 회귀 검사."""
import pytest

from src.common.schemas import Chunk
from src.generation.brochure_context import include_rows
from src.retrieval.bm25 import BM25Index
from src.retrieval.corpus import ChunkStore


A, B = "DCP-T830DW", "MFC-T930DW"


def row(doc, n, text, models, kind):
    return Chunk(chunk_id=f"{doc}#p1#{n:02d}", document_id=doc, pdf_page=1,
                 source_url="https://example.invalid", title="합성", section="시험",
                 version="시험", collected_at="2026-01-01",
                 applicable_models=models, chunk_type=kind, text=text)


def test_dimension_comparison_preserves_guide_and_requires_unique_rows():
    guide = row("QSG-TEST", 1, "설치 단계", [A, B], "text")
    a = row("BRO-TEST", 2, "제품 크기: 215mm x 240mm x 125.5mm", [A], "table_row")
    b = row("BRO-TEST", 3, "크기 (W X D X H): 216 × 243 × 123 mm", [B], "table_row")
    paper = row("BRO-TEST", 4, "용지 크기: 210 × 297 × 1 mm", [A, B], "table_row")
    question = f"{A}와 {B}의 브로슈어에서 본체의 가로, 세로, 높이를 비교해 주세요."
    def resolve(query, corpus, cap=4):
        return include_rows(query, [A, B], [guide], [guide], cap=cap, store=ChunkStore(corpus))
    assert resolve(question, [a, b, paper]) == [guide, a, b]
    assert resolve(question, [a, b, paper], cap=2) == [guide]
    extra = row("BRO-TEST", 6, "용지함: 2개", [A, B], "table_row")
    bounded = include_rows(question, [A, B], [guide], [guide, paper, extra],
                           cap=3, store=ChunkStore([a, b, paper, extra]))
    assert bounded == [guide, a, b]
    assert resolve(question, [a, paper]) == [guide]
    shared = row("BRO-TEST", 5, "제품 크기: 30 x 42 x 12 cm", [A, B], "table_row")
    assert resolve(question, [shared]) == [guide, shared]
    assert resolve(question, [shared, b]) == [guide]
    assert resolve("브로슈어의 용지 종류와 설명서의 제품 폭·깊이·높이는?", [a, b]) == [guide]
    assert resolve("브로슈어를 제외하고 본체의 가로, 세로, 높이를 비교해 주세요.", [a, b]) == [guide]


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


def test_measurement_uses_linked_note_for_exact_model_scope(data):
    manual, _, _, _, _ = data
    note = row("BRO-SYN", 4, "(x) 합성 시편으로 시험", [A], "footnote")
    single = row("BRO-SYN", 3, f"압축 강도: 77\n[각주 x: 같은 브로슈어 PDF 1쪽, {note.chunk_id}]", [A], "table_row")
    wrong = note.model_copy(update={"applicable_models": [B]})
    chosen = [single, manual[0]]
    question = f"{A} 브로슈어에 적힌 압축 강도의 측정 조건은?"
    assert include_rows(question, [A], chosen, chosen, cap=2, store=ChunkStore([single, note])) == [single, note]
    assert include_rows(question, [A], chosen, chosen, cap=2, store=ChunkStore([single, wrong])) == chosen
    assert include_rows(f"{A} 브로슈어에서 압축 강도는?", [A], chosen, chosen,
                        cap=2, store=ChunkStore([single, note])) == chosen


def test_list_items_recover_unique_peer_rows_for_all_models(data):
    manual, _, _, _, _ = data
    cloth_a = row("BRO-SYN", 1, "원단: 비단, 면직", [A], "table_row")
    cloth_b = row("BRO-SYN", 2, "원단: 면직", [B], "table_row")
    ink_a = row("BRO-SYN", 3, "안료: 군청", [A], "table_row")
    ink_b = row("BRO-SYN", 4, "안료: 군청, 주홍", [B], "table_row")
    ambiguous = row("BRO-SYN", 5, "안료: 청색", [B], "table_row")
    rows = [cloth_a, cloth_b, ink_a, ink_b]
    ranked = [manual[0], cloth_a]
    index = BM25Index.build([*manual, *rows])
    question = f"브로슈어에서 {A}와 {B}의 비단, 주홍 지원 여부를 비교해 주세요."
    kept = include_rows(question, [A, B], ranked, ranked, cap=5, bm25=index, store=ChunkStore(rows))
    assert kept == [manual[0], *rows]
    for bad_case in ([*rows, ambiguous], [cloth_a, ink_a, ink_b]):
        assert include_rows(question, [A, B], ranked, ranked, cap=5, bm25=index, store=ChunkStore(bad_case)) == ranked
    assert include_rows(question, [A, B], ranked, ranked, cap=3, bm25=index, store=ChunkStore(rows)) == ranked
