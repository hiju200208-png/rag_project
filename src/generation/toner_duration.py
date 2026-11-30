"""Estimate cartridge life from a model's paired replacement yields and daily page count."""
import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible

_COUNT = r"(?:[1-9]\d{0,2}(?:,\d{3}){1,2}|[1-9]\d{0,8})"
_DAILY = re.compile(rf"(?:하루(?:에|당)?|매일|일\s*평균|일일|1일당)\s*(?:평균\s*)?"
                    rf"(?:인쇄량|출력량)?\s*(?:이|은|을)?\s*({_COUNT})\s*(?:페이지|쪽|면)")
_ROW = re.compile(rf"(표준|대용량)\s*토너:\s*(TN[\dA-Z-]+)\s+({_COUNT})\s*페이지")
_NOTE = re.compile(r"\[각주 [a-z]+\]\s*ISO/IEC\s*\d+\s*기준\.?")
_TIERS = ("표준", "대용량")
# An unrecognized condition or second task must go through the ordinary answer path.
_SCOPE = re.compile(r"브로셔|브로슈어|카탈로그|소모품|사양표?|표준|대용량|토너|카트리지|수명|출력량|"
                    r"인쇄량|인쇄|출력|사용|예상|기간|계산|비교|차이|기준|조건|가정|각각|같은|일정한|"
                    r"매일|하루|같이|매번|며칠|몇\s*일|얼마나|얼마|오래|페이지|얼마간|"
                    r"알려\s*(?:주세요|줘)|해\s*주세요|됩니다|한다고|된다고|한다면|하면|하고|"
                    r"합니다|하나요|할까요|가는지|가나요|쓸|쓰면|쓴다면|있고|있나요|있습니까|"
                    r"인가요|입니까|인지|나는지|나요|대로|으로|에서|보다|쯤|약|씩|동안|일수|"
                    r"더|양|두|수|과|와|은|는|을|를|에|이|가|로|의|및|도|고|한|할|"
                    r"[\s?.(),·]+")


def _volume(question, models):
    if not question or len(models) != 1 or "토너" not in question:
        return None
    q = unicodedata.normalize("NFKC", question)
    scope = recognition(q)
    if (not scope.safe_to_apply or scope.targets != tuple(models) or not all(tier in q for tier in _TIERS)
            or not re.search(r"며칠|몇\s*일|사용\s*(?:기간|일수)", q)
            or not re.search(r"차이|비교|더\s*오래|며칠\s*더", q)):
        return None
    daily = list(_DAILY.finditer(q))
    if len(daily) != 1:
        return None
    rest = re.sub(re.escape(models[0]), "", _DAILY.sub("", q), flags=re.IGNORECASE)
    rest = re.sub(r"(?<![A-Z0-9])(?:A4|Letter)(?![A-Z0-9])", "", rest, flags=re.IGNORECASE)
    if not _SCOPE.sub("", rest):
        return int(daily[0][1].replace(",", ""))
    return None


def _manual_reference(chunks, model, cells):
    """Check the model and regional product code inside each tier's own manual row."""
    evidence = {}
    for c in chunks:
        if (not c.document_id.startswith("MAN-") or c.chunk_type != "table_row" or not _eligible(c, model)
                or "비품" not in (c.section or "")):
            continue
        for row in re.split(r"(?m)(?=^[^\n›]+› [^\n:›]+토너:)", c.text):
            tier = re.match(r"(?:기타 국가|한국)의 경우 › (표준|대용량) 토너:", row)
            if not tier:
                continue
            _, sku, pages = cells[tier[1]]
            quantity = re.search(rf"›\s*약\s*({_COUNT})\s*페이지(?:\s+\d+)*:\s*([^\n]+)", row)
            if (quantity and model in re.split(r"\s*/\s*", quantity[2].strip())
                    and re.search(rf"\b{re.escape(sku)}\s*\((?:기타 국가|한국)의 경우\)", row)):
                if tier[1] in evidence or int(quantity[1].replace(",", "")) != pages:
                    return ""
                evidence[tier[1]] = c.chunk_id
    if set(evidence) == set(_TIERS) and evidence["표준"] == evidence["대용량"]:
        return f" [{evidence['표준']}]"
    return ""


def _days(pages, daily):
    value = Decimal(pages) / daily
    rounded = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"약 {rounded.normalize():f}일" if rounded else "0.01일 미만"


def certify(question, models, chunks):
    daily = _volume(question, models)
    if daily is None:
        return None
    cells = {}
    for c in chunks:
        if not (c.document_id.startswith("BRO-") and _eligible(c, models[0]) and c.chunk_type == "table_row"):
            continue
        section = (c.section or "").rsplit("›", 1)
        if len(section) != 2 or "소모품" not in section[0] or section[1].strip() not in ("표준 토너", "대용량 토너"):
            continue
        lines = c.text.strip().splitlines()
        row = _ROW.fullmatch(lines[0].strip()) if lines else None
        if (not row or section[1].strip() != f"{row[1]} 토너" or row[1] in cells
                or len(lines) > 2 or (len(lines) == 2 and not _NOTE.fullmatch(lines[1].strip()))):
            return None
        cells[row[1]] = (c, row[2], int(row[3].replace(",", "")))
    if set(cells) != set(_TIERS):
        return None
    standard, large = (cells[tier] for tier in _TIERS)
    if (standard[1] == large[1] or standard[2] >= large[2]
            or (standard[0].document_id, standard[0].version, standard[0].source_url)
            != (large[0].document_id, large[0].version, large[0].source_url)):
        return None
    manual = _manual_reference(chunks, models[0], cells)
    lines = []
    for tier in _TIERS:
        c, sku, pages = cells[tier]
        lines.append(f"{tier} 토너({sku})의 공시 출력량은 {pages:,}페이지입니다. 하루 {daily:,}페이지씩 인쇄할 때 "
                     f"예상 수명은 {_days(pages, daily)}입니다({pages:,} ÷ {daily:,}). [{c.chunk_id}]{manual}")
    lines.append(f"공시 출력량 기준으로 대용량 토너를 {_days(large[2] - standard[2], daily)} 더 사용할 수 있습니다. "
                 f"[{standard[0].chunk_id}] [{large[0].chunk_id}]")
    return "\n".join(lines)
