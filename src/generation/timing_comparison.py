"""Recover first-print and first-copy ratings only when both manual rows and their notes agree."""
import re
import unicodedata
from decimal import Decimal

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible

_NUMBER = r"\d+(?:\.\d+)?"
_PRINT = r"첫\s*(?:장|페이지)\s*인쇄"
_COPY = r"첫\s*(?:복사본(?:\s*출력)?|장\s*복사)"
_ALLOWED = re.compile(
    rf"{_PRINT}|{_COPY}|A4|설명서|기준값?|사양|표기|각각|두|공통|측정값?|조건|시간|"
    r"동일|같은지|같은|같나|같|다른지|다른|다르|차이|비교|이라고|봐도|되나요|인가요|"
    r"입니까|알려|주세요|주십시오|어떻게|얼마|있나요|해주세요|해|하는지|한|한가요|가요|나요|"
    r"과|와|이|가|의|에|서|은|는|을|를|도|요|[\s?.!,·()]"
)


def _reading(chunks, model, heading, label):
    found = []
    for c in chunks:
        if (not c.document_id.startswith("MAN-") or not _eligible(c, model) or c.chunk_type != "table_row"
                or not (c.section or "").endswith(" › " + heading)):
            continue
        for line in c.text.splitlines():
            m = re.fullmatch(rf"{label}\s+(\d+):\s*({_NUMBER})\s*°C\s*에서\s*({_NUMBER})\s*초\s*미만", line)
            if m and Decimal(m[3]) > 0:
                found.append((c, *m.groups()))
    if len(found) != 1:
        return None
    row, marker, temperature, seconds = found[0]
    notes = [c for c in chunks if c.chunk_type in {"text", "footnote"} and _eligible(c, model)
             and (c.document_id, c.pdf_page, c.section, c.version, c.source_url)
             == (row.document_id, row.pdf_page, row.section, row.version, row.source_url)
             and re.search(rf"(?:^|\s){marker}\s+대기 모드 및 표준 용지함에서\.(?=\s*\d+\s|\s*$)", c.text)]
    if len(notes) == 1:
        return seconds, temperature, row, notes[0]


def repair(question, models, text, chunks):
    if (len(models) != 1 or not models[0].startswith(("MFC-", "DCP-")) or not text
            or not re.search(_PRINT, question) or not re.search(_COPY, question)):
        return None
    model = models[0]
    q = unicodedata.normalize("NFKC", question)
    scope = recognition(q)
    if (not scope.safe_to_apply or scope.targets != tuple(models) or not re.search("같|동일|비교|다른지", q)
            or not re.search("공통|측정", q) or "조건" not in q or _ALLOWED.sub("", q.replace(model, ""))):
        return None
    if any(marker in text and text.strip() != marker for marker in (
            "INSUFFICIENT_EVIDENCE", "제공된 공식 설명서에서는 질문에 답할 근거를 확인할 수 없습니다.", "[보류]")):
        return None
    printer = _reading(chunks, model, "프린터 사양", _PRINT + r"\s*시간")
    copier = _reading(chunks, model, "복사 사양", r"첫\s*복사본\s*출력\s*시간")
    if not printer or not copier:
        return None
    p, pt, pr, pn = printer
    c, ct, cr, cn = copier
    if (Decimal(pt) != Decimal(ct) or (pr.document_id, pr.version, pr.source_url)
            != (cr.document_id, cr.version, cr.source_url)):
        return None
    equal = Decimal(p) == Decimal(c)
    plain = " ".join(text.replace("**", "").split())
    # Leave the complete, properly qualified draft to ordinary grounding.
    if (re.search(_PRINT + rf"[^.\n]{{0,20}}?(?<![\d.,+-]){re.escape(p)}\s*초\s*미만", plain)
            and re.search(_COPY + rf"[^.\n]{{0,20}}?(?<![\d.,+-]){re.escape(c)}\s*초\s*미만", plain)
            and re.search(r"상한.{0,10}같" if equal else r"서로\s*다르|상한.{0,10}다[릅르]", plain)
            and re.search(rf"{re.escape(pt)}\s*°C", plain) and "대기 모드" in plain and "표준 용지함" in plain
            and all(f"[{s.chunk_id}]" in text for s in (pr,pn,cr,cn))):
        return None
    relation = "같습니다" if equal else "다릅니다"
    lines = [f"설명서 기준 첫 장 인쇄 시간은 {p}초 미만입니다. [{pr.chunk_id}]",
             f"첫 복사본 출력 시간은 {c}초 미만입니다. [{cr.chunk_id}]",
             f"두 사양의 시간 상한은 {relation}. [{pr.chunk_id}] [{cr.chunk_id}]",
             (f"공통 측정 조건은 {pt} °C, 대기 모드 및 표준 용지함입니다. "
              f"[{pr.chunk_id}] [{pn.chunk_id}] [{cr.chunk_id}] [{cn.chunk_id}]")]
    if "A4" in q:
        lines.append(f"두 시간 항목은 A4 용지에 대한 별도 시간을 구분하지 않습니다. [{pr.chunk_id}] [{cr.chunk_id}]")
    return "\n".join(lines)
