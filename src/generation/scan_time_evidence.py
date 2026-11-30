"""Verify flatbed scan measurements and derived answers against the cited brochure row."""
from decimal import Decimal
from operator import ge, gt, le, lt
import re
import unicodedata

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible, _fmt


_FLAT = r"(?:평판(?:형)?(?:\s*스캐너)?|스캐너\s*유리(?:면|판)?|플랫베드|flatbed)"
_MODE = r"(?:흑백|컬러|칼라|모노크롬|모노|monochrome|colou?r)"
_DPI = re.compile(r"(?<![\d.,×x+\-])([1-9]\d{0,4})\s*dpi\b", re.I | re.ASCII)
_TIME_QUERY = re.compile(r"(?:몇\s*(?:초|분)|얼마나\s*(?:더\s*)?(?:걸|느|빠|오래)|"
                         r"(?:소요\s*시간|스캔\s*시간|시간\s*(?:합계|차이|단축|증가)|장당\s*시간|"
                         r"(?:전체|예상|총)\s*시간)(?:은|는|이|가|을|를|으로|과|와|\s|[?？,.]|$))")
_OTHER_MEASURE = re.compile(r"전력|전기|전압|요금|비용|가격|단가|보증|보장|최[대소장단]|상한|하한|"
                            r"판정|충족|이내|이상|이하|미만|초과|분당|초당|배율|확률|"
                            r"(?<![A-Za-z0-9-])(?:\d+(?:\.\d+)?\s*)?[kM]?Wh?\b|\b(?:ppm|ipm|bps)\b|%", re.I | re.ASCII)
_AMOUNT = r"(?<![\d.,+\-])(?P<n>[1-9]\d{0,5})\s*(?:장|매|페이지|쪽)"
_AMOUNTS = re.compile(_AMOUNT)
_MODE_AMOUNT = re.compile(rf"(?P<m>{_MODE})(?:\s*모드)?(?:으로|로|의|은|는)?\s*"
                          rf"(?:(?:원고|문서|원본)\s*)?{_AMOUNT}", re.I)
_COMPARED_BATCH = re.compile(rf"(?P<scan>{_MODE})(?:\s*모드)?(?:으로|로)\s*스캔[^.,!?\d]{{0,12}}?"
                             rf"(?P<ref>{_MODE})(?:\s*모드)?보다\s*{_AMOUNT}\s*(?:합계|총\s*시간|전체\s*시간)", re.I)
_MIXED = re.compile(r"나누|나눠|분할|섞|혼합|나머지|그\s*중|그중|배분")
_DURATION = r"([0-9]{1,3}(?:\.\d{1,4})?)\s*초"
_ROW = re.compile(rf"스캔\s*(?:속도|시간)\s*\(\s*([1-9]\d{{0,4}})\s*dpi\s*(?:기준)?\s*\)"
                  rf"\s*[:：]\s*{_FLAT}\s*[:：]\s*{_DURATION}\s*/\s*{_DURATION}\s*"
                  rf"\(\s*({_MODE})\s*/\s*({_MODE})\s*\)", re.I)


def _mode(word):
    return "컬러" if re.fullmatch(r"컬러|칼라|colou?r", word, re.I) else "흑백"


def _common_count(question):
    """Bind an equal, separate workload to each mode; retain rates alone if ambiguous."""
    amounts = list(_AMOUNTS.finditer(question))
    if not amounts or _MIXED.search(question):
        return None
    if any(re.match(r"\s*(?:이상|이하|미만|초과|까지|내외|정도)", question[m.end():]) for m in amounts):
        return None
    # A total declared across both modes is not a per-mode workload.
    if any(re.search(r"(?:총|전체|도합)\s*$", question[:m.start()]) for m in amounts):
        return None
    counts = {int(m["n"]) for m in amounts}
    if len(counts) != 1:
        return None
    pairs = list(_MODE_AMOUNT.finditer(question))
    named = {m.start("n"): _mode(m["m"]) for m in pairs}
    # In a same-stack comparison the count may follow the comparator ("보다")
    # and qualify the batch time. Require the scanned mode to own a count too.
    for m in _COMPARED_BATCH.finditer(question):
        scan, ref = _mode(m["scan"]), _mode(m["ref"])
        if scan != ref and scan in named.values():
            named[m.start("n")] = ref
    if len(named) == 2 and set(named.values()) == {"흑백", "컬러"}:
        # A leading reference to the same original stack is redundant. Any
        # other unbound quantity could describe a different job or subtotal.
        others = [m for m in amounts if m.start("n") not in named]
        if not others or (len(others) == 1 and others[0].end() <= min(named)
                          and re.search(r"(?:원고|문서|원본)\s*$", question[:others[0].start()])):
            return counts.pop()
    if (len(amounts) == 1
            and re.search(r"(?:각\s*모드(?:에서|로|마다)|(?:두|각)\s*모드(?:에)?\s*각각)\s*"
                          + _AMOUNT, question)):
        return counts.pop()
    return None


def _source_rates(chunks, model, dpi):
    """Read the values in the colour-column order printed in the source."""
    rows = []
    for chunk in chunks:
        if (not chunk.document_id.startswith("BRO-") or chunk.chunk_type != "table_row"
                or not chunk.pdf_page or chunk.pdf_page < 1 or not _eligible(chunk, model)
                or "스캔" not in (chunk.section or "")):
            continue
        raw = unicodedata.normalize("NFKC", chunk.text).strip()
        m = _ROW.fullmatch(raw)
        if not m:
            if (re.match(r"스캔\s*(?:속도|시간)", raw) and dpi in _DPI.findall(raw)
                    and re.search(_FLAT, raw, re.I)):
                return None
            continue
        if m[1] != dpi or _mode(m[4]) == _mode(m[5]):
            continue
        rates = {_mode(m[4]): Decimal(m[2]), _mode(m[5]): Decimal(m[3])}
        if min(rates.values()) > 0:
            rows.append((chunk.chunk_id, rates))
    return rows[0] if len(rows) == 1 else None


_THRESHOLD = re.compile(r"(?<![\d.,+-])" + _DURATION + r"\s*(미만|이하|초과|이상)")
_SELECT = re.compile(r"\s*(?:인|일\s*때|이면)?\s*(?:(?:색상\s*)?모드|항목|칸|경우)?[’”'\"\s]*"
                     r"(?:에만|만|를|을|에)?\s*체크(?:하려|하세|해|합니|한다|할|하는|[.?!]|$)")
_DECISION = re.compile(r"\s*[-–—:,]?\s*체크\s*(?:(?P<no>안\s*함|하지\s*않음)|함)?[.\s]*$")
_MEASUREMENT_WORDS = re.compile(r"(?:스캔|스캐너|시간|속도|기준|장당|입니다|은|는|이|가|의|[\s():,*·.\-])+")
_COMPARE = {"미만": lt, "이하": le, "초과": gt, "이상": ge}
_OTHER_SCAN_SCOPE = re.compile(r"ADF|자동\s*(?:문서|원고)\s*공급|양면|복사|Letter|Legal|레터|리갈|"
                               r"(?:두|세|네|여러|여덟|열)\s*(?:장|매)|총\s*시간|합계|전체\s*시간|"
                               r"대신|말고|아니라|아닌|제외|않|반대로|체크\s*안", re.I)


def checked_measurement(claim, question, models, chunks):
    """Bind one measured value to its printed colour and evaluate the user's checkbox rule."""
    if not question or "체크" not in claim or "체크" not in question or not re.search(_FLAT, question, re.I):
        return None
    q = unicodedata.normalize("NFKC", question)
    bounds = list(_THRESHOLD.finditer(q))
    if not bounds or not re.search(_MODE, claim, re.I):
        return None
    scope = recognition(q)
    if (len(models or ()) != 1 or not scope.safe_to_apply or scope.targets != tuple(models)
            or len(bounds) != 1 or not _SELECT.match(q, bounds[0].end()) or _OTHER_SCAN_SCOPE.search(q)):
        return False
    q = scope.normalized_query
    dpis = _DPI.findall(q)
    owner = models[0]
    # An extra numeric condition (e.g. another DPI, format or workload)
    # changes the question; one row and one checkbox cannot establish it.
    if len(dpis) != 1 or re.search(r"\d", _THRESHOLD.sub("", _DPI.sub("", q.replace(owner, "")))):
        return False
    line = unicodedata.normalize("NFKC", claim)
    decision = _DECISION.search(line)
    if not decision:
        return False
    measurement = line[:decision.start()].replace(owner, " ")
    modes = re.findall(_MODE, measurement, re.I)
    seconds = re.findall(_DURATION, measurement)
    if (len(modes) != 1 or len(seconds) != 1 or re.search(r"[+−-]\s*\d", measurement)
            or any(d != dpis[0] for d in _DPI.findall(measurement))):
        return False
    # Only the measurement and its axes have been verified. Never license
    # another unit, model, paper condition, negation or unrelated conclusion.
    residual = _DPI.sub(" ", measurement)
    for pattern in (_DURATION, _FLAT, _MODE):
        residual = re.sub(pattern, " ", residual, flags=re.I)
    if residual.strip() and not _MEASUREMENT_WORDS.fullmatch(residual):
        return False
    source = _source_rates(chunks, owner, dpis[0])
    if not source:
        return False
    value = source[1][_mode(modes[0])]
    threshold, comparator = bounds[0].groups()
    selected = _COMPARE[comparator](value, Decimal(threshold))
    return Decimal(seconds[0]) == value and selected == (decision["no"] is None)


def certify(question, models, chunks):
    if (not question or len(models or ()) != 1 or "스캔" not in question
            or not _TIME_QUERY.search(question) or _OTHER_MEASURE.search(question)):
        return None
    q = unicodedata.normalize("NFKC", question)
    info = recognition(q)
    if not info.safe_to_apply or info.targets != tuple(models):
        return None
    if (not re.search(_FLAT, q, re.I) or not re.search(r"브로슈어|브로셔|카탈로그", q)
            or re.search(r"ADF|자동\s*(?:문서|원고)\s*공급|양면|매뉴얼|설명서", q, re.I)
            or re.search(r"대신|말고|아니라|제외한\s*모드|사용하지\s*않", q)
            or re.search(r"\d[\d.,]*\s*[×xX*~–-]\s*\d[\d.,]*\s*dpi", q, re.I)):
        return None
    dpis = set(_DPI.findall(q))
    if len(dpis) != 1 or {_mode(m[0]) for m in re.finditer(_MODE, q, re.I)} != {"흑백", "컬러"}:
        return None
    dpi = dpis.pop()
    row = _source_rates(chunks, models[0], dpi)
    if row is None:
        return None
    source, rates = row
    mono, color = rates["흑백"], rates["컬러"]
    parts = [f"{models[0]}의 브로슈어에 기재된 {dpi} dpi 평판 스캔 시간은 "
             f"장당 흑백 {_fmt(mono)}초, 컬러 {_fmt(color)}초입니다."]
    count = _common_count(q)
    if count:
        parts.append(f"각 모드로 {count}장을 한 장씩 스캔하고 교체·대기 시간을 제외하면 "
                     f"흑백은 {count} × {_fmt(mono)}초 = {_fmt(count*mono)}초, "
                     f"컬러는 {count} × {_fmt(color)}초 = {_fmt(count*color)}초입니다.")
        difference = count * (color - mono)
        if difference:
            parts.append(f"{'컬러' if difference > 0 else '흑백'}가 {_fmt(abs(difference))}초 더 걸립니다.")
        else:
            parts.append("두 모드의 예상 시간은 같습니다.")
    else:
        parts.append("각 모드의 예상 합계는 해당 모드로 스캔할 장수에 그 장당 시간을 곱해 구합니다.")
    parts.append("이 속도 표에는 측정 용지 크기가 기재되지 않아 특정 크기의 용지에서 실측한 시간은 별도 확인이 필요합니다.")
    return " ".join(parts) + f" [{source}]"
