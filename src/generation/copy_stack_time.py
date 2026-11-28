"""Conditional single-job duration from the manual's copy-stack limit and the rated paper speed."""
from decimal import Decimal, ROUND_HALF_UP
import re
import unicodedata

from src.common.model_codes import recognition


_SINGLE_ORIGINAL = re.compile(
    r"(?:한|1)\s*(?:장|페이지)(?:짜리|의)?\s*(?:A4|Letter|레터|용지|원고|원본|문서|종이)"
    r"|(?:한|1)\s*(?:장|페이지)짜리\s+[가-힣 ]{1,16}(?:A4|Letter|레터)\s*용지"
    r"|(?:원고|원본|문서|종이|용지)\s*(?:한|1)\s*(?:장|페이지)(?![가-힣]*당)", re.I)
_LIMIT = re.compile(r"복사본\s*스택\s*:\s*최대\s*([1-9]\d{0,3})\s*페이지")
_RATE = re.compile(r"복사\s*속도\s*\(\s*(A4|Letter)\s*/\s*(A4|Letter)\s*\)\s*:\s*최대\s*"
                   r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)\s*cpm", re.I)
_FIRST_WAIT = re.compile(
    r"(?:첫\s*(?:장|페이지|복사본)|FCOT)[^.!?()\n]{0,32}대기(?:\s*(?:시간|지연))?"
    r"[^.!?()\n]{0,8}(?:무시|제외|생략|빼고)", re.I)
_OTHER_TASK = re.compile(
    r"포함|보장|보증|실측|측정해|실제|(?:무시|제외|생략)\s*하지|빼지|대신|아니라|"
    r"인쇄\s*속도|스캔|양면|다른\s*(?:원본|원고)|여러\s*(?:원본|원고|작업)|두\s*장|두\s*부|"
    r"휴식|정지|중단|예열|휴지|합산|더하|요금|비용|전력|축소|확대|평량|무게|평균|"
    r"차이|여유|이상|미만|적어도|최소|분당\s*\d|%|[;；]")
_SIZE = re.compile(r"(?<![a-z0-9])(?:A[3-6]|Letter|Legal|LTR)(?![a-z0-9])", re.I)


def _has_job_constraints(question, model, axis):
    info = recognition(question)
    if not info.safe_to_apply or info.targets != (model,):
        return False
    q = re.sub(re.escape(model), " ", unicodedata.normalize("NFKC", question), flags=re.I)
    if ({m[0].casefold() for m in _SIZE.finditer(q)} != {axis}
            or not _SINGLE_ORIGINAL.search(q) or _OTHER_TASK.search(q)
            or not _FIRST_WAIT.search(q)):
        return False
    # Further numbers can specify a separate batch, delay, or overriding speed.
    without_size_or_count = _SINGLE_ORIGINAL.sub(" ", q)
    if re.search(r"\d", _SIZE.sub(" ", without_size_or_count)):
        return False
    return (bool(re.search(r"복사본\s*스택", q)) and "최대" in q
            and bool(re.search(r"한\s*번에|단일\s*작업|한\s*작업", q))
            and bool(re.search(r"시간|몇\s*(?:분|초)", q)))


def _selected_operands(chunks, model, axis):
    bounds, rates = [], []
    for c in chunks:
        if model not in c.applicable_models or c.chunk_type != "table_row":
            continue
        lines = unicodedata.normalize("NFKC", c.text).strip().splitlines()
        if not lines:
            continue
        if c.document_id.startswith("MAN-"):
            rules = [line.strip() for line in lines if re.match(r"\s*복사본\s*스택\s*:", line)]
            if not rules:
                continue
            match = _LIMIT.fullmatch(rules[0])
            if len(rules) != 1 or not match:
                return None
            bounds.append((int(match[1]), c.chunk_id))
        elif c.document_id.startswith("BRO-") and re.match(r"복사\s*속도\s*\(\s*(?:A4|Letter)\s*/", lines[0], re.I):
            match = _RATE.fullmatch(lines[0].strip())
            if len(lines) != 1 or not match or {match[1].casefold(), match[2].casefold()} != {"a4", "letter"}:
                return None
            val = match[3] if match[1].casefold() == axis else match[4]
            rates.append((Decimal(val), c.chunk_id))
        else:
            continue
        if (c.document_type != "pdf" or not c.pdf_page or c.pdf_page_end not in (None, c.pdf_page)
                or "복사" not in (c.section or "")
                or not re.fullmatch(rf"{re.escape(c.document_id)}#p{c.pdf_page}#\d+", c.chunk_id)):
            return None
    if len(bounds) == 1 and len(rates) == 1:
        return bounds[0], rates[0]
    return None


def complete(question, models, metric, axis, operands, chunks):
    """Return the conditional calculation and its manual row, using only selected cited operands."""
    if metric != "paper" or axis not in {"a4", "letter"} or len(models) != 1 or len(operands) != 1:
        return None
    model = models[0]
    if operands[0][0] != model or not _has_job_constraints(question, model, axis):
        return None
    selected = _selected_operands(chunks, model, axis)
    if not selected:
        return None
    (limit, manual_id), (rate, brochure_id) = selected
    if rate <= 0 or (rate, brochure_id) != tuple(operands[0][1:]):
        return None
    seconds = (Decimal(limit) * 60 / rate).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    paper = "A4" if axis == "a4" else "Letter"
    text = (f"설명서에서 {model}의 복사본 스택은 최대 {limit}페이지입니다. [{manual_id}]\n"
            f"한 장 원본으로 이 상한까지 {limit}부를 복사한다고 가정하면, {paper} 공시 최대 속도에서 "
            f"첫 장 출력 지연과 대기를 제외한 이론 시간은 {limit}부 ÷ {rate:f} cpm × 60초/분으로 "
            f"약 {seconds}초입니다. [{manual_id}] [{brochure_id}]")
    return text, manual_id
