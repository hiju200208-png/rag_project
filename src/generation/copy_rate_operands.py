"""Cited brochure inputs for copy-time or copy-throughput calculations."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal

from src.common.model_codes import recognition
from src.generation import copy_adf_time, copy_stack_time, copy_workload


_SOURCE_RATE = re.compile(r"(?:브로슈어|브로셔|카탈로그)[^.!?。]{0,35}?복사\s*속도", re.I)
_SIZE = re.compile(r"(?<![a-z0-9])(?:A[3-6]|Letter|Legal|LTR)(?![a-z0-9])", re.I)
_COMPUTE = re.compile(r"계산|환산|기준")
_RESULT = re.compile(r"시간|몇\s*(?:매|장|쪽|페이지|분|초)|얼마나|얼마(?:인가|입니)")
_NUMBER = r"([1-9]\d{0,2}(?:\.\d{1,3})?|0\.\d{1,3})"
_ESAT = re.compile(
    r"복사\s*속도\s*\(\s*ESAT\s*/\s*sESAT\s*\)\s*:\s*최대\s*"
    + _NUMBER + r"\s*ipm\s*\((흑백|컬러)\)\s*및\s*"
    + _NUMBER + r"\s*ipm\s*\((흑백|컬러)\)", re.I)
_PAPER = re.compile(
    r"복사\s*속도\s*\(\s*(A4|Letter)\s*/\s*(A4|Letter)\s*\)\s*:\s*최대\s*"
    + _NUMBER + r"\s*/\s*" + _NUMBER + r"\s*cpm", re.I)
_RATE_IN_ANSWER = re.compile(r"(?<![a-z])(?:ipm|cpm|ppm)(?![a-z])|분당|(?:복사|연속)\s*속도", re.I)
_CALCULATED = re.compile(r"\d(?:[\d.,]*)\s*(?:초|분|시간)|"
                         r"\d(?:[\d.,]*)\s*(?:매|장|페이지|쪽)\s*(?:더|차이)|(?:차이|격차).{0,10}\d")
_CITATION = re.compile(r"\[(?:BRO|MAN|QSG)-[^\[\]\n]+#p\d+#\d+\]")
_INLINE_NOTE = re.compile(r"\[각주 ([a-z]+)\]\s*(?:[^.\n]{0,80})ISO/IEC\s*[\d-]+\s*기준\."
                          r"(?:\s*자세한 내용은 [^\n]+)?", re.I)
_LINKED_NOTE = re.compile(r"\[각주 ([a-z]+): 같은 브로슈어 PDF (\d+)쪽, (BRO-[^#\]\s]+)#p(\d+)#\d+\]", re.I)


@dataclass(frozen=True)
class Recovery:
    text: str
    operand_text: str
    conclusion: str
    source_ids: tuple[str, ...]
    complete: bool


def _request(question, models):
    if not question or not models or "복사" not in question:
        return None
    q = unicodedata.normalize("NFKC", question)
    anchors = list(_SOURCE_RATE.finditer(q))
    if len(anchors) != 1 or not _RESULT.search(q):
        return None
    if (re.search(r"설명서|매뉴얼|가이드|아니라|제외|대신|쓰지|사용하지|말고|최저|최소|평균", anchors[0][0])
            or re.search(r"(?:설명서|매뉴얼|가이드)(?:만|에만|에서만)", q)):
        return None
    tail = q[anchors[0].end():].split("?", 1)[0]
    if (not _COMPUTE.search(tail) or re.search(r"보장|실측|보증|측정\s*(?:조건|방식)|각주|인용\s*금지", q)
            or re.search(r"^\s*(?:\([^)]*\))?(?:은|는|을|를)?\s*(?:제외|쓰지|빼|대신|말고)", tail)
            or re.search(r"\d\s*(?:cpm|ipm|ppm)|분당\s*\d", q, re.I)):
        return None
    rec = recognition(q)
    if not rec.safe_to_apply or rec.targets != tuple(models):
        return None
    if len(models) > 1 and (len(models) != 2 or not re.search(r"각각|두\s*(?:모델|기종|제품)", q)):
        return None
    modes = set(re.findall(r"흑백|컬러", q))
    if re.match(r"\s*\(?\s*ESAT\b", tail, re.I | re.ASCII):
        return ("ESAT", modes.pop()) if len(modes) == 1 else None
    sizes = {m[0].lower() for m in _SIZE.finditer(q)}
    if not modes and len(sizes) == 1 and not re.search(r"ESAT|FCOT", tail, re.I):
        size = sizes.pop()
        if size in {"a4", "letter"}:
            return "paper", size
    return None


def _read_cell(first_line, metric, axis):
    if metric == "ESAT":
        row = _ESAT.fullmatch(first_line)
        if row and {row[2], row[4]} == {"흑백", "컬러"}:
            return {row[2]: row[1], row[4]: row[3]}[axis]
    else:
        row = _PAPER.fullmatch(first_line)
        if row and {row[1].lower(), row[2].lower()} == {"a4", "letter"}:
            return {row[1].lower(): row[3], row[2].lower(): row[4]}[axis]
    return None


def _note_label(body, document):
    """Keep the source's footnote label without inventing an unobserved test condition."""
    rest = body.partition("\n")[2].strip()
    if not rest:
        return ""
    inline = _INLINE_NOTE.fullmatch(rest)
    if inline:
        return inline[1]
    link = _LINKED_NOTE.fullmatch(rest)
    if link and link[3] == document and link[2] == link[4]:
        return link[1]
    return None


def _preserve_stack_claim(prior, conclusion, manual_id):
    """Avoid duplicating a supported stack limit or combining one with a contrary prior statement."""
    first, _, calculation = conclusion.partition("\n")
    expected = re.search(r"최대\s*([1-9]\d*)\s*페이지", first)
    existing = [line for line in prior.splitlines() if re.search(r"복사본\s*스택", line)]
    if not existing:
        return conclusion
    if expected and len(existing) == 1 and f"[{manual_id}]" in existing[0]:
        limit = re.findall(r"최대\s*([1-9]\d*)\s*페이지", existing[0])
        if limit == [expected[1]] and not re.search(r"아니|않|미만|넘|초과|이상|최소", existing[0]):
            return calculation
    return None


def supplement(question, models, chunks, prior=""):
    """Preserve existing claims and expose exactly which operands came from selected rows."""
    request = _request(question, models)
    if request is None:
        return None
    metric, axis = request
    plain = _CITATION.sub("", prior)
    prior_has_rate = bool(_RATE_IN_ANSWER.search(plain))
    if prior_has_rate and (metric != "ESAT" or len(models) != 1 or not copy_adf_time.job(question, models[0])):
        return None
    if (prior and (_CALCULATED.search(plain)
                   or re.search(r"(?:확인|찾|알|계산|판단).{0,12}(?:수\s*없|못)|근거.{0,8}없", plain))):
        return None
    lines = []
    operands = []
    for model in models:
        rows = []
        for c in chunks:
            if (not c.document_id.startswith("BRO-") or c.chunk_type != "table_row" or c.document_type != "pdf"
                    or model not in c.applicable_models or not c.pdf_page or c.pdf_page < 1 or c.pdf_page_end not in (None, c.pdf_page)
                    or not re.fullmatch(rf"{re.escape(c.document_id)}#p{c.pdf_page}#\d+", c.chunk_id)):
                continue
            raw = unicodedata.normalize("NFKC", c.text)
            head = raw.partition("\n")[0].strip()
            value = _read_cell(head, metric, axis)
            if value is None:
                # A malformed, conflicting or dash-valued row for the same
                # field forbids certifying that field from its neighbor.
                label = r"ESAT" if metric == "ESAT" else r"(?:A4|Letter)\s*/"
                if re.match(r"복사\s*속도\s*\(\s*" + label, head, re.I):
                    return None
                continue
            note = _note_label(raw, c.document_id)
            if "복사" not in (c.section or "") or Decimal(value) <= 0 or note is None:
                return None
            rows.append((c.chunk_id, Decimal(value), note))
        if len(rows) != 1:
            return None
        source, value, note = rows[0]
        operands.append((model, value, source))
        if metric == "ESAT":
            label, unit = f"{axis} 복사 속도(ESAT/sESAT)", "ipm"
        else:
            label, unit = f"{'A4' if axis == 'a4' else 'Letter'} 용지 복사 속도", "cpm"
        display = format(value.normalize(), "f")
        measurement = f"브로슈어 표(각주 {note})" if note else "브로슈어 표"
        lines.append(f"{model}의 계산에 쓰는 {label}는 {measurement}의 측정 조건에서 최대 {display} {unit}입니다. [{source}]")
    # Only supplement our own source-bound, rate-only response. Leave all other existing rates alone.
    rate_text = "\n".join(lines)
    if prior_has_rate and prior != rate_text:
        return None
    operand_text = "\n".join([prior, rate_text]) if prior and not prior_has_rate else rate_text
    sources = tuple(source for _, _, source in operands)
    args = unicodedata.normalize("NFKC", question), tuple(models), metric, axis, tuple(operands)
    conclusion = copy_workload.complete(*args) or ""
    fully_answered = bool(conclusion) and not copy_workload.requires_sheet_assumption(question)
    if metric == "paper" and (stack := copy_stack_time.complete(*args, chunks)):
        conclusion, manual_id = stack
        conclusion = _preserve_stack_claim(prior, conclusion, manual_id)
        if conclusion is None:
            return None
        sources = (*sources, manual_id)
        fully_answered = False
    if (metric == "ESAT" and len(models) == 1 and (not prior or prior_has_rate)
            and (adf := copy_adf_time.complete(*args, chunks))):
        conclusion, manual_ids, fully_answered = adf
        sources = (*sources, *manual_ids)
    if prior_has_rate and not conclusion:
        return None
    if conclusion:
        # Every calculation cites exactly its authenticated input rows.
        refs = {m[0][1:-1] for m in _CITATION.finditer(conclusion)}
        if refs != set(sources) or any(not _CITATION.search(line) for line in conclusion.splitlines() if line.strip()):
            conclusion = ""
    return Recovery(operand_text + ("\n" + conclusion if conclusion else ""), operand_text, conclusion, sources,
                    fully_answered and bool(conclusion))


def verify_conclusion(proof, question, models, chunks, prior):
    """Verify only our exact rendered calculation, rebinding its operands to the current rows."""
    if (not proof.conclusion or proof.text != proof.operand_text + "\n" + proof.conclusion
            or {m[0][1:-1] for m in _CITATION.finditer(proof.conclusion)} != set(proof.source_ids)):
        return False
    return proof == supplement(question, models, chunks, prior)
