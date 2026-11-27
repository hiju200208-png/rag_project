from types import SimpleNamespace

import pytest

from src.generation import coverage_context, print_rate_context
from tests.test_generation_answer import chunk


A, B = "DCP-L2605DW", "MFC-L2805DW"
Q = f"{A}와 {B}의 설명서에서 A4 양면 인쇄 속도와 실제 용지 매수는 각각 얼마인가요?"


def row(n, model, speed, sheets, sizes="A4"):
    c = chunk(f"MAN-X#p8#{n:02}")
    c.document_id, c.pdf_page, c.section = "MAN-X", 8, "사양 › 프린터 사양"
    c.chunk_type, c.applicable_models = "table_row", [model]
    c.text = (f"인쇄 속도 1 2 › 양면 인쇄 ({model}): "
              f"최대 {speed}페이지/분(최대 {sheets}매/분)({sizes} 크기)")
    return c


def test_scope_and_exact_same_table_fill_missing_model_at_capacity():
    anchor = row(1, A, 13, 6.5, "Letter 또는 A4")
    missing = row(2, B, 18, 9)
    missing.text += " 최대 19페이지/분(최대 9.5매/분)(Letter 크기)"
    simplex = row(3, B, 36, 18)
    simplex.text = f"인쇄 속도 1 2 › 단면 인쇄 3 ({B}): 분당 최대 36페이지(A4 크기)"
    note = anchor.model_copy(update={"chunk_id": "MAN-X#p8#04", "chunk_type": "footnote", "text": "측정 조건"})
    store = SimpleNamespace(all=lambda: [anchor, simplex, missing, note])
    original = [simplex, anchor, note]
    result = coverage_context.extend(Q, [A, B], original, store=store, cap=3)
    assert result == [anchor, note, missing] and original == [simplex, anchor, note]
    assert print_rate_context.include(Q, [A, B], [anchor], store, 2) == [anchor, missing]
    assert print_rate_context.include(Q, [A, B], [anchor, note], store, 2) == [anchor, note]


def test_letter_simplex_per_minute_uses_a_different_question_and_two_printed_sizes():
    q = f"설명서 기준으로 {A}와 {B}가 Letter에 단면 인쇄할 때 분당 몇 페이지를 출력하나요?"
    anchor, other = row(1, A, 13, 6.5), row(2, B, 20, 10)
    for c, model, a4, letter in [(anchor, A, 25, 27), (other, B, 28, 31)]:
        c.text = (f"인쇄 속도 7 › 단면 인쇄 4 ({model}): "
                  f"분당 최대 {a4}페이지(A4 크기) 분당 최대 {letter}페이지(Letter 크기)")
    assert print_rate_context.include(q, [A, B], [anchor], SimpleNamespace(all=lambda: [other]), 2) == [anchor, other]
    other.text = other.text.partition(" 분당 최대 31페이지")[0]
    assert print_rate_context.include(q, [A, B], [anchor], SimpleNamespace(all=lambda: [other]), 2) == [anchor]


@pytest.mark.parametrize("fault", [
    "wrong_mode", "label", "wrong_size", "swapped_owner", "metadata", "area", "page", "document",
    "malformed_units", "contradictory", "conflict", "sizes", "negation", "extra_task", "wrong_document",
])
def test_wrong_scope_operation_size_condition_and_conflicts_leave_context_intact(fault):
    q = Q
    anchor, candidate = row(1, A, 12, 6), row(2, B, 16, 8)
    extras = []
    if fault in {"wrong_mode", "label", "wrong_size", "swapped_owner", "malformed_units", "contradictory"}:
        old, new = {"wrong_mode": ("양면", "단면"), "label": ("속도 1 2", "속도 1 3"),
                    "wrong_size": ("A4", "Letter"), "swapped_owner": (B, A),
                    "malformed_units": ("8매/분", "8매/시간"), "contradictory": ("8매/분", "7매/분")}[fault]
        candidate.text = candidate.text.replace(old, new)
    elif fault == "metadata":
        candidate.applicable_models = [A]
    elif fault == "area":
        candidate.section += " › 에코 모드 전용"
    elif fault == "page":
        candidate.pdf_page += 1
    elif fault == "document":
        candidate.document_id = "MAN-Y"
    elif fault == "conflict":
        extras = [row(3, B, 14, 7)]
    else:
        q = {"sizes": q.replace("A4", "A4와 Letter"), "negation": q.replace("양면", "양면 대신 단면"),
             "extra_task": q + " 측정 조건도 알려 주세요.", "wrong_document": q.replace("설명서", "브로슈어")}[fault]
    store = SimpleNamespace(all=lambda: [anchor, candidate, *extras])
    assert print_rate_context.include(q, [A, B], [anchor], store, 2) == [anchor]
