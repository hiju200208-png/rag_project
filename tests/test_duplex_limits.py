import pytest

from src.common.config import metadata
from src.common.schemas import Status
from src.generation import answer, duplex_limits
from tests.test_generation_answer import chunk, patch_retrieval

MODEL = "MFC-L2885DW"
OTHER = "DCP-L2605DW"
QUESTION = (f"{MODEL}에서 112.6g/m² A4 재생 용지로 자동 양면 인쇄하려 합니다. "
            "브로슈어에서 양면 지원이라고 하는데 설명서 기준 허용 평량과 실제 가능 여부는 무엇인가요?")
ROWS = ("양면 › 자동 양면 인쇄 › 용지 유형: 일반 용지, 재생 용지\n"
        "양면 › 자동 양면 인쇄 › 용지 크기: A4\n"
        "양면 › 자동 양면 인쇄 › 용지 무게: 59.5 - 112.5 g/m2")


def source():
    row = chunk("MAN-FIXTURE#p9#01")
    row.document_id = "MAN-FIXTURE"
    row.pdf_page = 9
    row.text = ROWS
    row.chunk_type = "table_row"
    return row


@pytest.mark.parametrize(("amount", "verdict"), [
    ("112.6", "상한 112.5 g/m²를 초과"), ("59.49", "하한 59.5 g/m²에 미달"),
    ("59.5", "범위 안"), ("112.5", "범위 안"),
])
def test_decimal_weight_and_inclusive_boundaries(amount, verdict):
    q = QUESTION.replace("112.6", amount)
    row = source()
    proof = duplex_limits.certify(q, [MODEL], [row])
    assert proof and verdict in proof.line and f"[{row.chunk_id}]" in proof.line
    assert answer._claims_are_grounded(proof.line, [MODEL], [row], question=q)


@pytest.mark.parametrize("q", [
    (f"브로슈어에는 자동 양면 인쇄가 가능하다고 적혀 있습니다. 설명서 기준으로 {MODEL}의 "
     "자동 양면 인쇄에 A4 재생 용지 112.6 g/m²를 사용할 수 있나요? 허용 평량도 알려 주세요."),
    (f"A4 재생 용지(112.6 g/m²)로 {MODEL}에서 자동 양면 인쇄가 가능한가요? "
     "허용 평량은 사용 설명서에 따라 알려 주세요."),
    (f"브로슈어는 양면 인쇄를 지원한다고 안내합니다. {MODEL} 자동 양면 인쇄의 허용 용지 무게는 "
     "얼마인가요? 설명서에서 A4 재생 용지 112.6 g/m²를 쓸 수 있는지 알려 주세요."),
])
def test_source_assignment_is_independent_of_clause_order_and_brochure_wording(q):
    proof = duplex_limits.certify(q, [MODEL], [source()])
    assert proof and "상한 112.5 g/m²를 초과" in proof.line


@pytest.mark.parametrize(("old", "new"), [
    ("g/m²", "kg/m²"), ("112.6", "-112.6"), ("112.6", "113–112.6"),
    ("재생 용지", "코팅한 재생 용지"), ("A4", "Letter"), ("A4", "A4 또는 A5"),
    ("자동 양면", "수동 양면"), ("설명서 기준", "브로슈어 기준"),
    ("설명서 기준", "설명서를 무시하고"), ("112.6g/m²", "112.6g/m² 이상"),
    ("양면 지원이라고", "양면을 지원하지 않는다고"), ("양면 지원이라고", "단면만 지원한다고"),
    ("하려 합니다", "하려 합니다. 예외적으로 다른 평량이 허용됩니다"),
    ("브로슈어에서 양면 지원이라고 하는데 설명서 기준", "설명서에서 양면 지원이라고 하는데 브로슈어 기준"),
    ("하려 합니다", "하려 합니다. 평량 제한은 적용하지 마세요"),
    ("허용 평량", "허용 평량과 4장의 합계"), (MODEL, OTHER), (MODEL, f"{MODEL}와 {OTHER}"),
])
def test_question_must_bind_one_model_medium_size_unit_and_operation(old, new):
    assert duplex_limits.certify(QUESTION.replace(old, new), [MODEL], [source()]) is None


@pytest.mark.parametrize("change", ["owner", "document", "page", "type", "material", "path",
                                    "negative", "unit", "size", "condition", "conflict", "inside_row"])
def test_ambiguous_or_unrelated_rows_cannot_issue_a_verdict(change):
    row = source()
    more = []
    if change == "owner":
        row.applicable_models = [OTHER]
    elif change == "document":
        row.document_id = "BRO-FIXTURE"
    elif change == "page":
        row.pdf_page = 4
    elif change == "type":
        row.chunk_type = "text"
    elif change == "conflict":
        more = [row.model_copy(update={"chunk_id": "MAN-FIXTURE#p9#02", "text": ROWS.replace("112.5", "115")})]
    else:
        before, after = {
            "material": ("재생 용지", "얇은 용지"), "path": ("양면 인쇄 › 용지 무게", "급지 슬롯 › 용지 무게"),
            "negative": ("재생 용지", "재생 용지 제외"), "unit": ("g/m2", "kg/m2"),
            "size": ("A4", "Letter"), "condition": ("g/m2", "g/m2 (표준 모드만)"),
            "inside_row": ("재생 용지", f"재생 용지 ({OTHER})"),
        }[change]
        row.text = ROWS.replace(before, after)
    assert duplex_limits.certify(QUESTION, [MODEL], [row, *more]) is None


def test_normal_answer_entry_preserves_other_facts_and_requires_cited_range(monkeypatch):
    row = source()
    other = row.model_copy(update={"chunk_id": "MAN-FIXTURE#p9#02", "text": "후면 덮개를 닫으세요."})
    cited = f"- 자동 양면 인쇄의 용지 크기는 A4이며 허용 평량은 59.5–112.5 g/m²입니다. [{row.chunk_id}]"
    side_fact = f"- 후면 덮개를 닫으세요. [{other.chunk_id}]"
    draft = f"{cited}\n{side_fact}"
    patch_retrieval(monkeypatch, [row.chunk_id, other.chunk_id], [row, other])
    monkeypatch.setattr(answer, "_call_llm", lambda p: answer.LlmReply(draft, 30, 10))
    result = answer.answer(QUESTION, config="B_hybrid")
    proof = duplex_limits.certify(QUESTION, [MODEL], [row, other])
    assert result.status == Status.ANSWERED and result.metrics.retry_count == 0
    assert result.answer == f"{draft}\n{proof.line}"
    assert duplex_limits.complete(proof, result.answer) == result.answer
    for unqualified in (side_fact, cited.replace(row.chunk_id, other.chunk_id),
                        cited.replace("112.5", "115.5"), cited + " 112.6 g/m²가 허용됩니다."):
        assert duplex_limits.complete(proof, unqualified) == unqualified
    assert not answer._claims_are_grounded(proof.line + "\n999 mm입니다.", [MODEL], [row], question=QUESTION)


def brochure_fixture():
    docs = {d["document_id"]: d for d in metadata()["documents"]}
    model = docs["BRO-LASER-L2805"]["target_models"][0]
    def row(document, page, section, text):
        doc = docs[document]
        return source().model_copy(update={
            "chunk_id": f"{document}#p{page}#01", "document_id": document, "pdf_page": page,
            "section": section, "text": text, "applicable_models": [model],
            "version": doc["version"], "source_url": doc["source_url"],
        })
    manual = row("MAN-LASER-CVL2508", 20, "부록 > 사양 › 인쇄 용지 사양", ROWS)
    brochure = row("BRO-LASER-L2805", 7, "제품 브로슈어 사양표 > 양면 인쇄", "양면 인쇄: 자동 양면 인쇄 지원 (A4 전용 )")
    return model, manual, brochure


@pytest.mark.parametrize(("amount", "decision"), [
    ("59.5", "사용할 수 있습니다"), ("112.5", "사용할 수 있습니다"),
    ("59.49", "하한 59.5 g/m²에 미달"), ("112.6", "상한 112.5 g/m²를 초과"),
])
def test_brochure_and_manual_verdict_restores_both_sources_from_partial_drafts(monkeypatch, amount, decision):
    model, manual, brochure = brochure_fixture()
    question = QUESTION.replace(MODEL, model).replace("112.6", amount)
    patch_retrieval(monkeypatch, [manual.chunk_id, brochure.chunk_id], [manual, brochure])
    specs = f"표준 용지함은 60–163 g/m²이고 자동 양면 인쇄는 59.5–112.5 g/m²입니다. [{manual.chunk_id}]"
    limit = f"자동 양면 인쇄 허용 평량은 59.5–112.5 g/m²입니다. [{manual.chunk_id}]"
    for draft in (specs, limit):
        monkeypatch.setattr(answer, "_call_llm", lambda payload, reply=draft: answer.LlmReply(reply, 10, 7))
        result = answer.answer(question)
        assert result.status == Status.ANSWERED and result.metrics.retry_count == 0
        assert f"A4 전용입니다. [{brochure.chunk_id}]" in result.answer
        assert f"59.5–112.5 g/m²입니다. [{manual.chunk_id}]" in result.answer
        assert f"{amount} g/m²" in result.answer and decision in result.answer
        assert {source.chunk_id for source in result.citations} == {manual.chunk_id, brochure.chunk_id}


def test_brochure_verdict_needs_agreeing_printed_conditions_and_model_edition():
    model, manual, brochure = brochure_fixture()
    question = QUESTION.replace(MODEL, model)
    for updates in (
        {"text": brochure.text.replace("A4", "A5")}, {"text": "양면 인쇄: 수동 양면 인쇄 지원 (A4 전용)"},
        {"applicable_models": [OTHER]}, {"version": "다른 판본"}, {"source_url": "https://example.invalid/"},
        {"section": "제품 브로슈어 사양표 > 복사"}, {"pdf_page_end": brochure.pdf_page + 1},
    ):
        assert duplex_limits.brochure_answer(question, [model], [manual, brochure.model_copy(update=updates)]) is None
    for updates in ({"text": ROWS.replace("크기: A4", "크기: A4, A5")}, {"version": "다른 판본"}):
        assert duplex_limits.brochure_answer(question, [model], [manual.model_copy(update=updates), brochure]) is None
    for extra in (" 팩스도 되나요?", " 수동 급지 슬롯으로 쓸 수 있나요?"):
        assert duplex_limits.brochure_answer(question + extra, [model], [manual, brochure]) is None
