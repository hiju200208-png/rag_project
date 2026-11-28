"""Route a weight-partitioned A4 job and time only the ADF's continuous copy output."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import re
import unicodedata

from src.common.model_codes import recognition


@dataclass(frozen=True)
class Job:
    copies: int
    groups: tuple[tuple[int, Decimal], ...]
    mode: str


_TOTAL = re.compile(r"(?:원고|원본|문서)\s*([1-9]\d{0,4})\s*(?:장|매)")
_COPIES = re.compile(r"([1-9]\d{0,4})\s*부\s*씩")
_WEIGHT = r"(\d{1,3}(?:\.\d{1,2})?)\s*(?:g\s*/\s*m2|gsm)(?![a-z0-9])"
_PART = r"(?:[가-힣]{1,8}\s+)?[1-9]\d{0,4}\s*(?:장|매)"
_PARTITION = re.compile(
    rf"(?P<parts>{_PART}(?:\s*(?:과|와|및|,)\s*{_PART})*)\s*(?:은|는|이|가)\s*(?:모두\s*)?"
    + _WEIGHT + r"\s*(?:이?고|이며|[,.])\s*[,，]?\s*"
    + r"나머지(?:\s*(?:원고|원본|문서))?(?:는|은|가|이)\s*(?:모두\s*)?" + _WEIGHT, re.I)
_SIZE = re.compile(r"(?<![a-z0-9])(?:A[3-6]|B[45]|Letter|Legal|LTR)(?![a-z0-9])", re.I)
_EXCLUDED = re.compile(
    r"양면|양쪽\s*면|겹친|중복|스테이플|접힌|훼손|코팅|실측|보장|실제\s*(?:시간|소요)|지연|대기|"
    r"첫\s*(?:장|페이지)|FCOT|휴식|멈|합산|합쳐|합친|더하|더해|포함|총\s*(?:작업|소요)\s*시간|전체\s*(?:작업|소요)\s*시간|"
    r"대신|아니|말고|않|불가|초과|미만|이상|이하|적어도|최소|약\s*\d|대략\s*\d|최대\s*\d|"
    r"앞|뒤|처음|마지막|가운데|맨\s*(?:위|아래)|추가|별도|아울러|또한|설명(?!서)|설정|방법|"
    r"비용|요금|가격|보증|해상도|용량|소모품|토너|잉크|카트리지|네트워크|무선|전력|설치|등록|[+~%;；]")
_TIME_QUESTION = re.compile(r"(?:얼마나\s*걸|걸리|걸릴|걸립|몇\s*(?:분|초)|소요\s*시간|예상\s*시간)"
                            r"[가-힣\s]{0,12}(?:알려\s*주세요|계산해\s*주세요)?[.?]?\s*$")
_DOCUMENT_PARTS = {"표지", "간지", "삽지", "속지", "본문", "목차", "부록", "색인"}
_WEIGHT_FIELD = re.compile(r"(?:^|›)\s*(?:용지\s*무게|용지\s*중량|평량)\s*:+", re.I)
_WEIGHT_LINE = re.compile(
    r"(?:문서\s*크기\s*및\s*중량\s*›\s*)?(?:용지\s*무게|용지\s*중량|평량)\s*:+\s*"
    r"(\d+(?:\.\d+)?)\s*[-~–]\s*(\d+(?:\.\d+)?)\s*(?:gsm|g\s*/\s*m2)\s*", re.I)
_GLASS_RULE = re.compile(r"스캐너\s*유리를\s*사용하여\s*한\s*번에\s*한\s*페이지씩\s*"
                          r"(?:팩스\s*전송,\s*)?복사(?:\s*또는\s*스캔)?합니다[.]?(?:\s+지원되는 문서 크기)?")
_SCOPE = re.compile(r"ADF(?:로|에서|가|에)?[^.!?]{0,18}(?:분량|부분|원고만)", re.I)


def job(question, model):
    """Read explicit, disjoint grammage groups and copies per original from the question."""
    q = unicodedata.normalize("NFKC", question)
    info = recognition(q)
    if (not info.safe_to_apply or info.targets != (model,) or not _SCOPE.search(q)
            or not re.search(r"연속\s*복사", q) or not _TIME_QUESTION.search(q)
            or ("?" in q and (q.count("?") != 1 or not q.rstrip().endswith("?")))
            or not re.search(r"브로슈어|브로셔|카탈로그", q) or not re.search(r"\bESAT\b", q, re.I | re.ASCII)
            or _EXCLUDED.search(q) or {m[0].upper() for m in _SIZE.finditer(q)} != {"A4"}):
        return None
    modes = set(re.findall(r"흑백|컬러", q))
    totals, copies, groups = (list(p.finditer(q)) for p in (_TOTAL, _COPIES, _PARTITION))
    if not (len(totals) == len(copies) == len(groups) == len(modes) == 1):
        return None
    groups = groups[0]
    parts = re.split(r"(?:장|매)\s*(?:과|와|및|,)\s*", groups["parts"])
    names = [re.sub(r"\s*\d+.*", "", p).strip() for p in parts]
    if len(parts) > 1 and (not set(names) <= _DOCUMENT_PARTS or len(set(names)) != len(names)):
        return None
    named = sum(int(n) for n in re.findall(r"\d+", groups["parts"]))
    remaining = int(totals[0][1]) - named
    weights = Decimal(groups[2]), Decimal(groups[3])
    if remaining <= 0 or min(weights) <= 0 or weights[0] == weights[1]:
        return None
    # No number can denote a second speed, extra delay, altered count or other unparsed constraint.
    rest = re.sub(re.escape(model), " ", q, flags=re.I)
    for pattern in (_SIZE, _TOTAL, _COPIES, _PARTITION):
        rest = pattern.sub(" ", rest)
    if re.search(r"\d", rest):
        return None
    return Job(int(copies[0][1]), ((named, weights[0]), (remaining, weights[1])), modes.pop())


def _manual_chunk(chunk, model):
    return (model in chunk.applicable_models and chunk.document_id.startswith("MAN-")
            and chunk.document_type == "pdf" and chunk.pdf_page and chunk.pdf_page > 0
            and chunk.pdf_page_end in (None, chunk.pdf_page)
            and re.fullmatch(rf"{re.escape(chunk.document_id)}#p{chunk.pdf_page}#\d+", chunk.chunk_id))


def _weight_lines(chunk):
    if not re.search(r"ADF|자동\s*문서\s*공급", chunk.section or "", re.I):
        return []
    return [s.strip() for s in unicodedata.normalize("NFKC", chunk.text).splitlines() if _WEIGHT_FIELD.search(s)]


def weight_range(chunk, model):
    """Read the inclusive grammage range from a single model-scoped ADF manual field."""
    if chunk.chunk_type != "table_row" or not _manual_chunk(chunk, model):
        return None
    fields = _weight_lines(chunk)
    match = _WEIGHT_LINE.fullmatch(fields[0]) if len(fields) == 1 else None
    if match and 0 < Decimal(match[1]) < Decimal(match[2]):
        return Decimal(match[1]), Decimal(match[2])
    return None


def glass_source(chunk, model):
    return bool(_manual_chunk(chunk, model) and chunk.chunk_type in {"text", "procedure"}
                and "스캐너 유리" in (chunk.section or "") and _GLASS_RULE.fullmatch(chunk.text.strip()))


def complete(question, models, metric, axis, operands, chunks):
    if len(models) != 1 or metric != "ESAT" or len(operands) != 1:
        return None
    model, rate, brochure = operands[0]
    if model != models[0] or rate <= 0:
        return None
    task = job(question, model)
    if not task or task.mode != axis:
        return None
    selected = [c for c in chunks if _manual_chunk(c, model) and _weight_lines(c)]
    if len(selected) != 1 or not (bounds := weight_range(selected[0], model)):
        return None
    weight_id = selected[0].chunk_id
    feeder = [(n, w) for n, w in task.groups if bounds[0] <= w <= bounds[1]]
    other = [(n, w) for n, w in task.groups if not bounds[0] <= w <= bounds[1]]
    if len(feeder) != 1 or len(other) != 1:
        return None
    eligible, eligible_weight = feeder[0]
    excluded, excluded_weight = other[0]
    lines = [
        f"{model}의 ADF 허용 평량은 {bounds[0]}~{bounds[1]} g/m²입니다. "
        f"질문의 A4 원고 중 {eligible_weight} g/m² 원고 {eligible}장은 이 범위에 들어가며, "
        f"{excluded_weight} g/m² 원고 {excluded}장은 범위 밖입니다. [{weight_id}]"
    ]
    sources = [weight_id]
    glass = [c for c in chunks if c.document_id == selected[0].document_id and glass_source(c, model)]
    if len(glass) == 1:
        glass_id = glass[0].chunk_id
        lines.append(f"허용 평량을 벗어난 {excluded}장은 스캐너 유리에서 한 번에 한 장씩 복사합니다. [{weight_id}] [{glass_id}]")
        sources.append(glass_id)
    outputs = eligible * task.copies
    seconds = int((Decimal(outputs * 60) / rate).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    minutes, remainder = divmod(seconds, 60)
    lines.append(f"원고 한 장을 한 면으로 복사하면 ADF 처리분은 {eligible}장 × {task.copies}부 = {outputs}면입니다. "
                 f"브로슈어의 {axis} 최대 연속 속도로 {outputs}면 ÷ {rate:f} ipm × 60초/분을 계산하면 "
                 f"약 {seconds}초({minutes}분 {remainder}초)입니다. 첫 장 출력 지연과 스캐너 유리 작업 시간은 제외합니다. "
                 f"[{weight_id}] [{brochure}]")
    return "\n".join(lines), tuple(sources), len(glass) == 1
