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
    if not rows or len({maximum for _, _, maximum in rows}) != 1:
        return None
    try:
        value = Decimal(number.replace(",", ""))
    except InvalidOperation:
        return None
    if unit == "mm" and re.search(r"차이|여유|짧|작|남", claim):
        # Do not certify an inverted comparison, or an input mistaken for a limit.
        if re.search(r"초과|더\s*길|더\s*크", claim):
            return False
        expected = rows[0][2] - supplied
        result_position = re.search(
            rf"(?:차이|여유|남)[^\d]*{re.escape(number)}(?![\d.])", claim,
        )
        if result_position:
            return value == expected
        if value == expected:
            return True
    if unit == "mm" and value == supplied and (
        re.search(r"질문|입력|주어진", claim)
        or re.search(rf"{re.escape(number)}\s*mm\s*(?:길이의\s*)?(?:문서|원고)", claim)
    ):
        return True
    if unit not in {"장", "매", "페이지"} or not re.search(r"급지|한\s*번|한\s*장씩", claim):
        return None
    for row, marker, _ in rows:
        for note in chunks:
            if (owner not in note.applicable_models or note.document_id != row.document_id
                    or note.pdf_page != row.pdf_page or note.section != row.section):
                continue
            for line in note.text.splitlines():
                match = _NOTE.fullmatch(line)
                if match and match[1] == marker and supplied > Decimal(match[2]):
                    return value == 1
    return False
