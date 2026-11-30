"""Render a numeric specification as a sentence when its cited table cell agrees."""
import re
from decimal import Decimal

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible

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


_PER_MINUTE = re.compile(r"분당|(?:1|한)\s*분에|ipm|속도", re.I)
# Consume the whole single-rate request. Other media, time intervals, modes,
# units, measurements and additional tasks cannot inherit the catalog maximum.
_PRINT_TERMS = re.compile(
    r"(?:\s|[?.？(),]|브로슈어|사양(?:표)?|기준|ESAT|IPM|A4|문서|용지|"
    r"흑백|컬러|인쇄|출력|속도|분당|(?:한|1)\s*분에|페이지|최대|정도|몇|장|매|면|"
    r"알려\s*(?:주세요|줘)|얼마(?:나|인가요|입니까|예요)?|무엇인가요|"
    r"하(?:면|나요|는)|할\s*때|되(?:나요|는지)|됩니까|인가요|입니까|"
    r"으로|에서|에는|로|의|에|을|를|은|는|이|가)+", re.I
)
_ESAT_NOTE = re.compile(
    r"\[각주 [ivxlcdm]+\]\s*ISO/IEC 24734 기준\.(?: 자세한 내용은 \S+를 참조하세요\.)?"
    r"|\[각주 [ivxlcdm]+: 같은 브로슈어 PDF \d+쪽, BRO-[\w-]+#p\d+#\d+\]"
)


def brochure_print_rate(question, models, chunks):
    """Recover a declined nominal mono/color print rate from its model column."""
    if len(models) != 1 or not _PER_MINUTE.search(question) or not re.search("인쇄|출력", question):
        return None
    scope = recognition(question)
    if not scope.safe_to_apply or scope.targets != tuple(models):
        return None
    request = (scope.normalized_query or question).replace(models[0], "", 1)
    modes = set(re.findall(_MODE, request))
    if len(modes) != 1 or not _PRINT_TERMS.fullmatch(request):
        return None
    mode = modes.pop()
    sources = []
    for chunk in chunks:
        if (chunk.chunk_type != "table_row" or not chunk.document_id.startswith("BRO-")
                or not _eligible(chunk, models[0])):
            continue
        lines = chunk.text.strip().splitlines()
        if not lines or any(not _ESAT_NOTE.fullmatch(line.strip()) for line in lines[1:]):
            continue
        row = _PAIR.fullmatch(lines[0].strip())
        if (not row or _key(row["field"]) != "인쇄속도" or _key(row["condition"]) != "esat"
                or row["limit"] != "최대"):
            continue
        cells = [_RATE.fullmatch(row[k]).groups() for k in ("first", "second")]
        if {label for _, _, label in cells} != {"흑백", "컬러"} or any(unit.lower() != "ipm" for _, unit, _ in cells):
            return None
        value = next(number for number, _, label in cells if label == mode)
        sources.append((chunk, value))
    if not sources or len({Decimal(value) for _, value in sources}) != 1:
        return None
    chunk, value = sources[0]
    return f"{models[0]}의 {mode} 인쇄 속도는 ESAT 기준 최대 {value} ipm입니다. [{chunk.chunk_id}]", (chunk,)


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
