from types import SimpleNamespace

import pytest

from src.generation import answer as module

MODEL = "DCP-T830DW"
QUESTION = f"{MODEL}에서 길이 300mm 문서를 ADF로 급지할 때 상한까지 여유는 얼마이며 한 번에 몇 장 급지합니까?"


def sources():
    common = {"document_id": "MAN-INKJET-CVT830", "pdf_page": 459,
              "section": "부록 > 사양 › 문서 크기 사양", "applicable_models": [MODEL]}
    return [
        SimpleNamespace(**common, chunk_id="MAN-INKJET-CVT830#p459#08",
                        text=f"문서 크기 › ADF 길이 1 ({MODEL}): 148 - 355.6mm"),
        SimpleNamespace(**common, chunk_id="MAN-INKJET-CVT830#p459#10",
                        text="1 297mm보다 큰 문서는 한 번에 한 페이지만 급지해야 합니다."),
    ]


def reply(chunks, difference="55.6", count="1"):
    cites = " ".join(f"[{c.chunk_id}]" for c in chunks)
    return (f"{MODEL} ADF 문서 길이의 상한 355.6mm에서 질문의 입력 300mm를 빼면 "
            f"여유는 {difference}mm입니다. {cites}\n"
            f"{MODEL} ADF에서 한 번에 {count}장만 급지합니다. {cites}")


def test_question_operand_and_page_to_sheet_count_are_supported():
    chunks = sources()
    assert module._claims_are_grounded(reply(chunks), [MODEL], chunks, question=QUESTION)
    assert not module._claims_are_grounded(reply(chunks), [MODEL], chunks)


def test_other_question_input_recomputes_the_difference():
    chunks = sources()
    answer = reply(chunks, "35.6").replace("입력 300mm", "입력 320mm")
    assert module._claims_are_grounded(
        answer, [MODEL], chunks, question=QUESTION.replace("300mm", "320mm"),
    )


def test_question_number_cannot_replace_the_document_limit():
    chunks = sources()
    answer = f"{MODEL} 문서 길이 상한은 300mm입니다. [{chunks[0].chunk_id}]"
    assert not module._claims_are_grounded(answer, [MODEL], chunks, question=QUESTION)


def test_threshold_condition_does_not_apply_at_equality():
    chunks = sources()
    answer = reply(chunks, "58.6").replace("입력 300mm", "입력 297mm")
    assert not module._claims_are_grounded(
        answer, [MODEL], chunks, question=QUESTION.replace("300mm", "297mm"),
    )


@pytest.mark.parametrize("expression", ["355.6 mm − 300 mm", "355.6 − 300"])
def test_question_input_is_supported_as_subtraction_operand(expression):
    row, _ = sources()
    text = f"최대 길이까지의 여유: **55.6 mm** ({expression}). [{row.chunk_id}]"
    assert module._claims_are_grounded(text, [MODEL], [row], question=QUESTION)
    wrong = text.replace(expression, expression.replace("355.6", "354.6"))
    assert not module._claims_are_grounded(wrong, [MODEL], [row], question=QUESTION)


@pytest.mark.parametrize("word", ["크므로", "길므로"])
def test_question_input_is_supported_in_cited_threshold_comparison(word):
    _, note = sources()
    text = f"300 mm는 297 mm보다 {word} 한 번에 넣을 수 있는 장수는 1장입니다. [{note.chunk_id}]"
    assert module._claims_are_grounded(text, [MODEL], [note], question=QUESTION)
    wrong = text.replace(word, "작으므로")
    assert not module._claims_are_grounded(wrong, [MODEL], [note], question=QUESTION)


def test_batch_total_is_not_mistaken_for_simultaneous_feed_count():
    _, note = sources()
    question = QUESTION.replace("문서를", "문서 원본 4장을")
    text = f"300 mm는 297 mm보다 길므로 원본 4장은 한 장씩 급지합니다. [{note.chunk_id}]"
    assert module._claims_are_grounded(text, [MODEL], [note], question=question)
    wrong = text.replace("4장은 한 장씩", "한 번에 4장씩")
    assert not module._claims_are_grounded(wrong, [MODEL], [note], question=question)


@pytest.mark.parametrize("difference,count", [("54.6", "1"), ("300", "1"), ("55.6", "4")])
def test_wrong_arithmetic_or_batch_count_remains_blocked(difference, count):
    chunks = sources()
    assert not module._claims_are_grounded(
        reply(chunks, difference, count), [MODEL], chunks, question=QUESTION,
    )


@pytest.mark.parametrize("change", ["model", "page", "section", "marker", "missing_note", "wrong_input"])
def test_unrelated_source_or_question_does_not_certify_the_claim(change):
    chunks = sources()
    question = QUESTION
    if change == "model":
        chunks[0].applicable_models = ["DCP-T730DW"]
    elif change == "page":
        chunks[1].pdf_page = 458
    elif change == "section":
        chunks[1].section = "LCD"
    elif change == "marker":
        chunks[1].text = chunks[1].text.replace("1 297", "2 297")
    elif change == "missing_note":
        chunks.pop()
    else:
        question = QUESTION.replace("300mm", "310mm")
    assert not module._claims_are_grounded(reply(chunks), [MODEL], chunks, question=question)
