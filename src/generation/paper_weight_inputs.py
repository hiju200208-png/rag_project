"""Verify a supplied paper weight against the model's cited tray or duplex interval."""
from __future__ import annotations

import re
import unicodedata
from decimal import Decimal

_NUMBER = r"\d+(?:\.\d+)?"
_UNIT = r"g\s*/\s*m2"
_WEIGHT = re.compile(rf"(?<![\w.+-])({_NUMBER})\s*{_UNIT}(?![A-Za-z0-9])", re.I)
_RANGE = re.compile(rf"(?<![\w.+-])({_NUMBER})\s*(?:{_UNIT})?\s*[-~–]\s*({_NUMBER})\s*{_UNIT}(?![A-Za-z0-9])", re.I)
_MODEL = re.compile(r"(?:DCP|MFC|HL)-[A-Z0-9]+", re.I)
_PATHS = (r"수동\s*(?:급지|공급)\s*(?:슬롯|대)", r"다[목용]적?\s*용지함",
          r"(?:표준|기본)\s*용지함|용지함\s*\(표준\)", r"자동\s*양면\s*인쇄")
_MEDIA = (r"광택지|광택\s*용지|glossy", r"일반\s*(?:용지|종이)|plain\s*paper|일반(?=\s*[,，])",
          r"재생지|재생\s*(?:용지|종이)", r"얇은\s*(?:용지|종이)", r"봉투")
# Only certify an explicit arithmetic conclusion. General capability claims still
# go through the ordinary grounding path.
_VERDICT = re.compile(
    r"^\s*(?:광택지|광택\s*용지|일반\s*용지|용지|종이)?(?:은|는|이|가)?\s*"
    r"(?:허용\s*|평량\s*|무게\s*)*범위\s*"
    r"(?:(?P<above>를\s*초과합니다)|(?P<in>에\s*들어갑니다|에\s*포함됩니다|(?:안|내|이내)입니다|(?:안|내)에\s*있습니다)"
    r"|를\s*벗어납니다|(?:밖|외)입니다|밖에\s*있습니다)\s*[.!]?\s*$")


def _matches(patterns, text):
    return {i for i, pattern in enumerate(patterns) if re.search(pattern, text, re.I)}


def _bounds(match):
    return Decimal(match[1]), Decimal(match[2])


def numeric_claim(claim, question, models, cited):
    """Mask only two proven endpoints and the input in an explicit range judgement.

    Unrecognized wording keeps the normal validator. An explicit range comparison
    with an unverified source, scope or direction fails closed.
    """
    if not question or not models or ("/" not in claim and "㎡" not in claim):
        return claim
    normalized = unicodedata.normalize("NFKC", claim).replace("*", "")
    query = unicodedata.normalize("NFKC", question)
    ranges = list(_RANGE.finditer(normalized))
    if len(ranges) != 1:
        return claim
    interval = ranges[0]
    inputs = [v for v in _WEIGHT.finditer(normalized) if not interval.start() <= v.start() < interval.end()]
    if len(inputs) != 1 or not (verdict := _VERDICT.fullmatch(normalized[inputs[0].end():])):
        return claim
    given = _WEIGHT.findall(query)
    if len(given) != 1 or Decimal(given[0]) != Decimal(inputs[0][1]):
        return None
    named = {m.upper() for m in _MODEL.findall(normalized)}
    owners = named or set(models)
    paths = _matches(_PATHS, normalized)
    asked_paths = _matches(_PATHS, query)
    allowed_paths = asked_paths or ({0, 1} if re.search(r"보조\s*(?:급지|용지함)", query) else set())
    if (len(owners) != 1 or not owners <= set(models) or len(paths) != 1 or not paths <= allowed_paths
            or not owners <= {m.upper() for m in _MODEL.findall(query)}):
        return None
    owner = next(iter(owners))
    media = _matches(_MEDIA, query) | _matches(_MEDIA, normalized)
    bounds = set()
    requests = (query, normalized)
    needs_brochure = any("브로슈어" in s and "설명서" not in s for s in requests)
    needs_manual = any("설명서" in s and "브로슈어" not in s for s in requests)
    for chunk in cited:
        if (owner not in chunk.applicable_models or getattr(chunk, "chunk_type", "") != "table_row"
                or (needs_brochure and not chunk.document_id.startswith("BRO-"))
                or (needs_manual and not chunk.document_id.startswith("MAN-"))):
            continue
        lines = unicodedata.normalize("NFKC", chunk.text).splitlines()
        for line in lines:
            source = _RANGE.search(line)
            if not source or len(_RANGE.findall(line)) != 1 or _matches(_PATHS, line) != paths:
                continue
            named_row = {m.upper() for m in _MODEL.findall(line)}
            if (named_row and owner not in named_row) or re.search(r"불가|금지|미지원|제외|않|마십시오", line):
                continue
            if re.match(r"사용\s*가능\s*용지\s*종류\s*\(", line):
                row_media = _matches(_MEDIA, line)
            elif re.search(r"›\s*용지\s*무게\s*:", line):
                prefix = line.split("› 용지 무게", 1)[0]
                row_media = set().union(*(_matches(_MEDIA, row) for row in lines
                                          if row.startswith(prefix + "› 용지 유형:")))
            else:
                continue
            if media <= row_media:
                bounds.add(_bounds(source))
    low, high = _bounds(interval)
    supplied = Decimal(given[0])
    if (bounds != {(low, high)} or low <= 0 or high < low or supplied <= 0
            or bool(verdict["in"]) != (low <= supplied <= high)
            or (verdict["above"] and supplied <= high)):
        return None
    # The verifier still sees all other numbers, model names and attributes.
    masked = normalized
    for hit in sorted([interval, inputs[0]], key=lambda m:m.start(), reverse=True):
        masked = masked[:hit.start()] + "평량" + masked[hit.end():]
    return masked
