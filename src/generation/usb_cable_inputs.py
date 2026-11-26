"""Validate an explicit USB cable length against model-scoped cited limits."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from src.common.model_codes import extract, extract_out_of_scope

_LENGTH = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*m(?![A-Za-z])", re.IGNORECASE)
_LIMIT = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*m\s*이하", re.IGNORECASE)
_MODELS = re.compile(r"(?:DCP|MFC|HL)-[A-Z0-9]+", re.IGNORECASE)


def check(number, unit, claim, question, models, chunks, *, model=None):
    """Only certify a question's length when its cable satisfies cited USB limits."""
    if unit != "m" or not question or len(models or ()) != 1:
        return None
    owner = models[0]
    if (extract(question) != list(models) or extract_out_of_scope(question)
            or (model is not None and model != owner)):
        return None
    if not all(re.search(term, question, re.IGNORECASE) for term in (r"USB", r"케이블")):
        return None
    supplied_values = {Decimal(match[1]) for match in _LENGTH.finditer(question)}
    if len(supplied_values) != 1:
        return None
    supplied = supplied_values.pop()
    # The legacy model segmenter splits the slash in 'type A/B'; the cable
    # noun may consequently be in the next segment. Question and source still
    # have to identify a USB cable explicitly.
    if not re.search(r"USB", claim, re.IGNORECASE):
        return None
    limits = []
    for chunk in chunks:
        if owner not in chunk.applicable_models:
            continue
        for line in chunk.text.splitlines():
            if not re.search(r"USB", line, re.IGNORECASE) or "케이블" not in line:
                continue
            named = {match.upper() for match in _MODELS.findall(line)}
            if named and owner not in named:
                continue
            limits.extend(Decimal(match[1]) for match in _LIMIT.finditer(line))
    if not limits:
        return None
    # Conflicting source limits or an overlong cable do not certify approval.
    if len(set(limits)) != 1 or not 0 < supplied <= limits[0]:
        return False
    limit = limits[0]
    if any(Decimal(match[1]) != limit for match in _LIMIT.finditer(claim)):
        return False
    try:
        value = Decimal(number.replace(",", ""))
    except InvalidOperation:
        return None
    # The input cannot become a manufacturer's maximum merely by being quoted.
    for maximum in re.finditer(r"최대(?:\s*길이)?\s*[:는은]?\s*(\d+(?:\.\d+)?)\s*m", claim):
        if Decimal(maximum[1]) != limit:
            return False
    return value in {supplied, limit}
