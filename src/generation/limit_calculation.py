"""질문의 실제 입력량과 인용된 한도 행으로부터 확인 가능한 비교만 복원한다."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import re
import unicodedata

from src.common.model_codes import recognition

_N = r"[0-9]{1,8}(?:\.[0-9]{1,6})?"
_UNIT = r"g/m2|mm|cm|kg|MB|GB"
_QUANTITY = re.compile(rf"(?<![.\w+-])({_N})\s*({_UNIT})(?![A-Za-z0-9])", re.I)
_RANGES = re.compile(
    rf"(?P<label>[^:()]+)\(\s*(?P<a>[^/()]+)\s*/\s*(?P<b>[^/()]+)\s*\)\s*:\s*"
    rf"({_N})\s*[-~–]\s*({_N})\s*({_UNIT})\s*/\s*({_N})\s*[-~–]\s*({_N})\s*({_UNIT})", re.I,
)
_FILE_INPUT = re.compile(rf"({_N})\s*(MB|GB)\s*(?:짜리|크기의)\s*(?:[A-Za-z0-9]+\s*)?(?:파일|문서)?\s*([0-9]{{1,6}})\s*개", re.I)
_FILE_LIMIT = re.compile(rf"최대\s*([0-9]+)개의?\s*(?:문서|파일)\s*\(총\s*({_N})\s*(MB|GB)\)\s*[을를]?\s*(?:이메일|전자\s*메일)에\s*첨부", re.I)
_CITE = re.compile(r"\[((?:BRO|MAN|QSG)-[^\[\]\s]+#p\d+#\d+)\]")
_MODEL = r"(?:DCP|MFC|HL)-[A-Z0-9]+"
_RATIO_REQUEST = re.compile(rf"({_MODEL})(?:의)?\s+([가-힣A-Za-z ]{{1,24}}?)(?:은|는|이|가)\s+({_MODEL})(?:의|에\s*비해)\s*몇\s*배", re.I)
_FACTOR = re.compile(rf"(?<![\w.])([+-]?{_N})\s*배(?=$|[ .,)]|입니|이다|이며|예요|로|가|를|에)")
_SCALAR = re.compile(rf"([^:()]+):\s*({_N})\s*(MB|GB|kg|mm|cm|ppm|ipm|[kmg]?bps)", re.I)


def _normalize(text):
    return re.sub(r"g\s*/\s*m\s*2", "g/m2", unicodedata.normalize("NFKC", text), flags=re.I)


def _fmt(value):
    return format(value.normalize(), "f")


@dataclass(frozen=True)
class Calculation:
    source: str
    statements: tuple[str, ...]

    @property
    def lines(self):
        return tuple(f"- {line} [{self.source}]" for line in self.statements)


def _range_statements(question, row, amount, unit):
    match = _RANGES.fullmatch(row)
    if not match or set(u.lower() for u in (match[6], match[9])) != {unit.lower()}:
        return ()
    labels = [match["a"].strip(), match["b"].strip()]
    if labels[0] == labels[1] or not all(label in question for label in labels):
        return ()
    ranges = [(Decimal(match[4]), Decimal(match[5])), (Decimal(match[7]), Decimal(match[8]))]
    if any(low > high for low, high in ranges):
        return ()
    display = "g/㎡" if unit.lower() == "g/m2" else unit
    lines = []
    for label, (low, high) in zip(labels, ranges):
        difference = high - amount
        fit = "범위 안입니다" if low <= amount <= high else "범위 밖입니다"
        margin = (f"상한보다 {_fmt(-difference)} {display} 큽니다" if difference < 0
                  else f"상한까지 {_fmt(difference)} {display} 남습니다")
        lines.append(f"{label}의 범위는 {_fmt(low)}~{_fmt(high)} {display}입니다. "
                     f"질문의 {_fmt(amount)} {display}는 {fit}. {margin}.")
    inside = [label for label, (lo, hi) in zip(labels, ranges) if lo <= amount <= hi]
    if len(inside) == 1:
        lines[-1] += f" 두 항목 중 {inside[0]}만 이 범위 조건을 충족합니다."
    return tuple(lines)


def _file_statements(question, row, amount, unit):
    supplied = _FILE_INPUT.findall(question)
    limit = _FILE_LIMIT.search(row)
    if len(supplied) != 1 or not limit or supplied[0][1].lower() != limit[3].lower():
        return ()
    count = int(supplied[0][2])
    max_count, max_total = int(limit[1]), Decimal(limit[2])
    total = amount * count
    exceed = count > max_count, total > max_total
    if count < 1 or len(re.findall(r"[0-9]+\s*개", question)) != 1:
        return ()
    verdicts = ["초과합니다" if item else "초과하지 않습니다" for item in exceed]
    exceeded = sum(exceed)
    overall = "두 한도를 모두 초과합니다." if exceeded == 2 else f"초과한 한도는 {exceeded}개입니다."
    return (f"첨부 파일 개수 한도는 {max_count}개이며, 질문의 {count}개는 한도를 {verdicts[0]}.",
            f"전체 용량 한도는 {_fmt(max_total)} {unit}입니다. 파일당 {_fmt(amount)} {unit} × {count}개"
            f" = 총 {_fmt(total)} {unit}로 용량 한도를 {verdicts[1]}. {overall}")


def certify(question, models, chunks):
    if not question or len(models) != 1 or not re.search(r"한도|상한", question):
        return None
    rec = recognition(question)
    if not rec.safe_to_apply or list(rec.targets) != list(models):
        return None
    q = _normalize(question)
    inputs = _QUANTITY.findall(q)
    if len(inputs) != 1 or re.search(r"(?:제외|빼고|말고|가정|압축|분할|서로\s*다른)", q):
        return None
    value, unit = inputs[0]
    amount = Decimal(value)
    file_query = bool(re.search(r"첨부", q) and re.search(r"파일|문서", q)
                      and re.search(r"메일", q) and re.search(r"초과|넘", q))
    range_query = bool(re.search(r"상한", q) and re.search(r"얼마|몇|차이|여유|남", q))
    if not file_query and not range_query:
        return None
    candidates = set()
    for chunk in chunks:
        if models[0] not in chunk.applicable_models:
            continue
        if "브로슈어" in q and not chunk.document_id.startswith("BRO-"):
            continue
        for row in chunk.text.splitlines():
            row = _normalize(row).strip()
            if file_query:
                result = _file_statements(q, row, amount, unit)
            elif getattr(chunk, "chunk_type", None) == "table_row":
                result = _range_statements(q, row, amount, unit)
            else:
                continue
            if result:
                candidates.add(Calculation(chunk.chunk_id, result))
    return candidates.pop() if len(candidates) == 1 else None


def repair(calculation, draft):
    """같은 행을 인용한 정량 답에 증명된 계산을 붙인다. 다른 사실은 원래 검증기에 남긴다."""
    if not calculation:
        return draft
    from src.retrieval.tokenizer import tokenize

    def content(line):
        plain = re.sub(_MODEL, "", _CITE.sub("", _normalize(line)), flags=re.I)
        return set(tokenize(re.sub(r"[0-9]+(?:\.[0-9]+)?", " ", plain)))

    # Wording determines whether an existing line can safely be omitted as
    # redundant. It cannot invalidate a calculation proved from the source.
    arithmetic = content(" ".join(calculation.statements))
    lines = []
    for line in draft.splitlines():
        # A single trailing citation already scopes the entire source line.
        # Separate sentences so an unsupported calculation cannot also remove
        # an independent, directly sourced instruction or format constraint.
        refs = list(_CITE.finditer(line))
        if len(refs) == 1 and refs[0][1] == calculation.source and not line[refs[0].end():].strip():
            body = line[:refs[0].start()].strip()
            clauses = re.split(r"(?<=[.!?])\s+(?=\S)", body)
            if len(clauses) > 1:
                lines.extend(f"{clause} [{calculation.source}]" for clause in clauses)
                continue
        lines.append(line)
    numeric = [i for i, line in enumerate(lines) if set(_CITE.findall(line)) == {calculation.source}
               and re.search(r"\d", re.sub(_MODEL, "", _CITE.sub("", line), flags=re.I))]
    if not numeric:
        return draft
    redundant = {i for i in numeric if content(lines[i]) <= arithmetic}
    return "\n".join([*lines[:numeric[0]], *calculation.lines,
                      *(line for i, line in enumerate(lines) if i >= numeric[0] and i not in redundant)])


@dataclass(frozen=True)
class Ratio:
    sources: tuple[str, str]
    line: str


def ratio_request(question, models):
    if len(models or ()) != 2 or not question:
        return None
    matches = list(_RATIO_REQUEST.finditer(question))
    if len(matches) == 1 and {matches[0][1].upper(), matches[0][3].upper()} == set(models):
        return matches[0]
    return None


def ratio_claim(line):
    return _FACTOR.search(line.replace("**", "")) is not None


def certify_ratio(question, models, chunks):
    request = ratio_request(question, models)
    if not request:
        return None
    numerator, label, denominator = request.groups()
    owners = (numerator.upper(), denominator.upper())
    rec = recognition(question)
    if not rec.safe_to_apply or set(rec.targets) != set(owners):
        return None
    kinds = [prefix for marker, prefix in (("브로슈어", "BRO-"), ("설명서", "MAN-"),
                                           ("빠른 설정 가이드", "QSG-")) if marker in question]
    if len(kinds) > 1:
        return None
    sources, values, units = [], [], []
    for owner in owners:
        found = []
        for chunk in chunks:
            if getattr(chunk, "chunk_type", None) != "table_row" or (kinds and not chunk.document_id.startswith(kinds[0])):
                continue
            text = chunk.text.strip()
            if text.partition(":")[0].replace(" ", "") != label.replace(" ", ""):
                continue
            applicable = set(chunk.applicable_models).intersection(owners)
            if owner not in applicable:
                continue
            row = _SCALAR.fullmatch(text)
            if not row or row[3] not in {"MB","GB","kg","mm","cm","ppm","ipm","bps","kbps","Mbps","Gbps"}:
                return None
            if applicable == {owner}:
                found.append((chunk.chunk_id, Decimal(row[2]), row[3]))
            elif owner in applicable:
                return None
        if len(found) != 1:
            return None
        source, value, unit = found[0]
        sources.append(source)
        values.append(value)
        units.append(unit)
    a, b = values
    if units[0] != units[1] or not b:
        return None
    factor = a / b
    if not re.fullmatch(_N, _fmt(factor)) or factor * b != a:
        return None
    line = (f"- {owners[0]} {label} {_fmt(a)} {units[0]} ÷ {owners[1]} {label} {_fmt(b)} {units[1]}"
            f" = {_fmt(factor)}배입니다. [{sources[0]}] [{sources[1]}]")
    return Ratio(tuple(sources), line)


def repair_ratio(proof, draft):
    """두 원행을 인용한 부분만 질문 방향으로 다시 계산하며 다른 인용은 보존한다."""
    if not proof:
        return draft
    needed = set(proof.sources)
    result = []
    applied = False
    for line in draft.splitlines():
        ids = set(_CITE.findall(line))
        if ids == needed:
            applied = True
            if proof.line not in result:
                result.append(proof.line)
        elif needed < ids:
            # Multiple separately cited assertions can share one physical line.
            # Only replace a segment whose citation group is exactly this pair.
            segments, start, changed = [], 0, False
            for group in re.finditer(rf"(?:{_CITE.pattern}[ \t]*)+", line):
                excerpt = line[start:group.end()].strip()
                if set(_CITE.findall(group[0])) == needed:
                    segments.append(proof.line)
                    changed = True
                else:
                    segments.append(excerpt)
                start = group.end()
            if changed:
                applied = True
                if line[start:].strip(" .,;"):
                    segments.append(line[start:].strip())
                result.extend(t for t in segments if t != proof.line or proof.line not in result)
            else:
                result.append(line)
        else:
            result.append(line)
    return "\n".join(result) if applied else draft
