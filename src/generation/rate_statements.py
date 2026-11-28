"""Render a numeric specification as a sentence when its cited table cell agrees."""
import re
from decimal import Decimal

_NUMBER = r"[0-9]{1,5}(?:\.[0-9]{1,4})?"
_FIELD = r"(?P<field>[가-힣 ]{2,30})\s*\(\s*(?P<condition>[가-힣A-Za-z0-9 ]{1,30})\s*\)"
_MODE = r"흑백|컬러"
_UNIT = r"ppm|ipm|cpm"
_CELL = rf"({_NUMBER})\s*({_UNIT})\s*\(({_MODE})\)"
_PAIR = re.compile(rf"{_FIELD}\s*:\s*(?P<limit>최대|최소)\s+"
                   rf"(?P<first>{_CELL})\s*(?:및|/)\s*(?P<second>{_CELL})", re.I)
_RATE = re.compile(_CELL, re.I)
_LINE = re.compile(rf"(?P<bullet>\s*(?:[-*•]\s*)?){_FIELD}\s*:\s*(?P<mode>{_MODE})\s+"
                   rf"(?P<limit>최대|최소)\s*(?P<num>{_NUMBER})\s*(?P<unit>{_UNIT})\s+"
                   r"(?P<citation>\[(?P<id>[^\[\]\s]+)\])\s*", re.I)
_FREQUENCY = (rf"(?P<field>[가-힣][가-힣 ]{{0,28}}[가-힣])\s*:\s*"
              rf"(?:(?P<limit>최대|최소)\s*)?(?P<num>{_NUMBER})\s*(?P<unit>[kMG]?Hz)")
_FREQUENCY_ROW = re.compile(_FREQUENCY)
_FREQUENCY_LINE = re.compile(rf"(?P<bullet>\s*(?:[-*•]\s*)?){_FREQUENCY}\.?\s+"
                             r"(?P<citation>\[(?P<id>[^\[\]\s]+)\])\s*")


def _key(text):
    return "".join(text.casefold().split())


def as_sentences(text, chunks, models):
    if len(models or ()) != 1 or ":" not in text:
        return text
    by_id = {c.chunk_id: c for c in chunks}
    lines = text.split("\n")
    for i, line in enumerate(lines):
        claim = _LINE.fullmatch(line)
        if not claim:
            claim = _FREQUENCY_LINE.fullmatch(line)
        if not claim:
            continue
        source = by_id.get(claim["id"])
        if (source is None or source.chunk_type != "table_row" or not source.document_id.startswith("BRO-")
                or models[0] not in source.applicable_models):
            continue
        if claim.re is _FREQUENCY_LINE:
            row = _FREQUENCY_ROW.fullmatch(source.text.strip())
            if (not row or _key(row["field"]) != _key(claim["field"])
                    or row["limit"] != claim["limit"] or row["unit"] != claim["unit"]
                    or Decimal(row["num"]) != Decimal(claim["num"])):
                continue
            field = claim["field"]
            particle = "은" if (ord(field[-1]) - ord("가")) % 28 else "는"
            limit = f"{claim['limit']} " if claim["limit"] else ""
            lines[i] = (f"{claim['bullet']}{field}{particle} {limit}{claim['num']} {claim['unit']}입니다. "
                        f"{claim['citation']}")
            continue
        row = _PAIR.fullmatch(source.text.strip())
        if not row or any(_key(row[k]) != _key(claim[k]) for k in ("field", "condition", "limit")):
            continue
        cells = [_RATE.fullmatch(row[k]).groups() for k in ("first", "second")]
        if len({mode for _, _, mode in cells}) != 2 or len({unit.lower() for _,unit,_ in cells}) != 1:
            continue
        if not any(mode == claim["mode"] and unit.lower() == claim["unit"].lower()
                   and Decimal(value) == Decimal(claim["num"]) for value, unit, mode in cells):
            continue
        field = claim["field"].strip()
        particle = "은" if (ord(field[-1]) - ord("가")) % 28 else "는"
        lines[i] = (f"{claim['bullet']}{claim['condition'].strip()}에서 {claim['mode']} {field}{particle} "
                    f"{claim['limit']} {claim['num']} {claim['unit']}입니다. {claim['citation']}")
    return "\n".join(lines)
