"""Check ADF length calculations using an explicit question input and cited rows."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from src.common.model_codes import extract, extract_out_of_scope

_LENGTH = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*mm\b", re.IGNORECASE)
_ROW = re.compile(
    r"문서\s*크기\s*›\s*ADF\s*길이\s*(\d+)\s*(?:\([^\n]*\))?\s*:\s*"
    r"(\d+(?:\.\d+)?)\s*[-~–]\s*(\d+(?:\.\d+)?)\s*mm\s*$", re.IGNORECASE,
)
_NOTE = re.compile(
    r"\s*(\d+)\s+(\d+(?:\.\d+)?)\s*mm보다\s*큰\s*문서는\s*"
    r"한\s*번에\s*한\s*페이지\s*만\s*급지해야\s*합니다[.]?\s*$", re.IGNORECASE,
)


def check(number, unit, claim, question, models, chunks, *, model=None):
    """Return a verdict only for a clearly scoped length/count claim; otherwise None."""
    if not question or len(models or ()) != 1 or extract(question) != list(models):
        return None
    owner = models[0]
    if extract_out_of_scope(question) or (model is not None and model != owner):
        return None
    if not re.search(r"ADF|자동\s*문서\s*공급", question, re.IGNORECASE):
        return None
    if not re.search(r"문서|원고", question) or not re.search(r"길이|긴|여유|상한", question):
        return None
    inputs = {Decimal(m[1]) for m in _LENGTH.finditer(question)}
    if len(inputs) != 1:
        return None
    supplied = inputs.pop()
    rows = []
    for chunk in chunks:
        if owner not in chunk.applicable_models:
            continue
        for line in chunk.text.splitlines():
            match = _ROW.fullmatch(line.strip())
            named = re.findall(r"(?:DCP|MFC|HL)-[A-Z0-9]+", line, re.IGNORECASE)
            if named and owner not in {name.upper() for name in named}:
                continue
            if match and Decimal(match[2]) <= supplied <= Decimal(match[3]):
                rows.append((chunk, match[1], Decimal(match[3])))
    maxima = {maximum for _, _, maximum in rows}
    maximum = next(iter(maxima)) if len(maxima) == 1 else None
    try:
        value = Decimal(number.replace(",", ""))
    except InvalidOperation:
        return None
    plain = re.sub(r"[*`_]", "", claim)
    notes = []
    for note in chunks:
        if owner not in note.applicable_models:
            continue
        for line in note.text.splitlines():
            match = _NOTE.fullmatch(line)
            if not match:
                continue
            # A standalone direct citation certifies its explicit condition.
            # If a row is cited alongside it, its footnote relation must agree.
            if rows and not any(
                note.document_id == row.document_id and note.pdf_page == row.pdf_page
                and note.section == row.section and match[1] == marker
                for row, marker, _ in rows
            ):
                continue
            notes.append(Decimal(match[2]))
    thresholds = set(notes)
    threshold = next(iter(thresholds)) if len(thresholds) == 1 else None

    comparison = re.search(
        r"(\d+(?:\.\d+)?)\s*mm(?:는|가|이|은)?\s*"
        r"(\d+(?:\.\d+)?)\s*mm보다\s*(크|길|작|짧)", plain,
    )
    if comparison and threshold is not None:
        left, right = Decimal(comparison[1]), Decimal(comparison[2])
        valid = (left == supplied and right == threshold and (
            left > right if comparison[3] in {"크", "길"} else left < right
        ))
        if not valid:
            return False
        if unit == "mm" and value in {left, right}:
            return True

    # Explicit subtraction is checked as an expression, including unitless operands.
    expression = re.search(
        r"(\d+(?:\.\d+)?)\s*(?:mm)?\s*[−-]\s*(\d+(?:\.\d+)?)\s*(?:mm)?", plain,
    )
    arithmetic = bool(expression and maximum is not None
                      and Decimal(expression[1]) == maximum and Decimal(expression[2]) == supplied)
    if expression and maximum is not None and not arithmetic:
        return False
    if arithmetic and unit in {"", "mm"} and value in {maximum, supplied}:
        return True
    if maximum is not None and unit == "mm" and re.search(r"차이|여유|짧|작|남", plain):
        if re.search(r"초과|더\s*길|더\s*크", plain):
            return False
        expected = maximum - supplied
        result_position = re.search(
            rf"(?:차이|여유|남)[^\d]*{re.escape(number)}(?![\d.])", plain,
        )
        if result_position:
            return value == expected
        if value == expected:
            return True
    if maximum is not None and unit == "mm" and value == supplied and (
        re.search(r"질문|입력|주어진", plain)
        or re.search(rf"{re.escape(number)}\s*mm\s*(?:길이의\s*)?(?:문서|원고|원본)", plain)
    ):
        return True
    if unit not in {"장", "매", "페이지"} or not re.search(r"급지|한\s*번|한\s*장씩", plain):
        return None
    if threshold is None or supplied <= threshold:
        return False
    totals = {Decimal(x) for x in re.findall(r"(?:원본|문서|원고)\s*(\d+)\s*장", question)}
    if value in totals and re.search(
        rf"{re.escape(number)}\s*장(?:은|을|는)\s*한\s*장씩", plain,
    ):
        return True
    return value == 1
