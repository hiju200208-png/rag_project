"""Ground a copier's percentage setting in a stated range and adjustment step."""
from dataclasses import dataclass
from fractions import Fraction
import re
import unicodedata

from src.common.model_codes import recognition


_SIZE = r"(\d{1,5}(?:\.\d{1,4})?)\s*(mm|cm|인치)"
_LENGTHS = re.compile(rf"{_SIZE}\s*(?:짜리\s*)?(?:선분|직선|선|길이)?\s*(?:을|를|에서)\s*"
                      rf"{_SIZE}\s*(?:으)?로", re.I)
_UNIT = {"mm": Fraction(1), "cm": Fraction(10), "인치": Fraction("25.4")}
_IGNORED = re.compile(r"(?:여백|장치\s*오차|인쇄\s*오차)(?:\s*(?:과|와|및|·)\s*"
                      r"(?:여백|장치\s*오차|인쇄\s*오차))*\s*(?:은|는|을|를)?\s*무시하고")
_BRO = re.compile(r"브로슈어|브로셔|카탈로그")
_MAN = re.compile(r"(?:사용자?\s*)?설명서")
_SCALE = re.compile(r"확대율|축소율|배율")
_WORDS = re.compile(
    r"복사(?:하고\s*싶습니다|하려고\s*합니다|하려면|합니다|할\s*때|할|하면)?|원본|원고|도형|"
    r"필요한|목표|정확(?:히|하게)|그대로|가능(?:한가요|합니까|한)|불가능하면|"
    r"(?:입력|설정)할\s*수\s*(?:있나요|있습니까|없다면)|"
    r"그\s*값|사이에\s*둔|양옆|아래(?:쪽)?|위(?:쪽)?|두|설정값|설정|보세요|알려\s*주세요|"
    r"에서|기준|입니다|인가요|은|는|이|가|을|를|의|만|와|과|및|로|[\s·,.?]+"
)
_LABEL = r"확대\s*/\s*축소(?:\s*비율)?"
_ROW = re.compile(rf"{_LABEL}\s*:\s*(\d{{1,3}})%\s*[-~–]\s*(\d{{1,3}})%\s*"
                  r"\((?:증분\s*단위\s*(\d{1,3})%|(\d{1,3})%\s*단위\s*조정)\)")


@dataclass(frozen=True)
class ZoomSetting:
    lines: tuple[str, ...]


def _range_from_sources(chunks, model, documents):
    found = {}
    for chunk in chunks:
        if (chunk.document_id.split("-", 1)[0] not in documents or model not in chunk.applicable_models
                or chunk.chunk_type != "table_row" or chunk.document_type != "pdf"
                or not re.search(r"복사\s*(?:사양|기능)", chunk.section or "")
                or chunk.pdf_page_end not in (None, chunk.pdf_page)
                or not chunk.chunk_id.startswith(f"{chunk.document_id}#p{chunk.pdf_page}#")):
            continue
        for line in unicodedata.normalize("NFKC", chunk.text).splitlines():
            if not re.search(rf"{_LABEL}\s*:", line):
                continue
            row = _ROW.fullmatch(line.strip())
            if not row or re.search(r"ADF|평판|사용\s*시|경우", chunk.text, re.I):
                return None
            spec = (int(row[1]), int(row[2]), int(row[3] or row[4]))
            # A brochure line may be more precise to cite when both documents agree.
            if spec not in found or chunk.document_id.startswith("BRO-"):
                found[spec] = chunk.chunk_id
    return next(iter(found.items())) if len(found) == 1 else None


def certify(question, models, chunks):
    if len(models or ()) != 1 or "복사" not in (question or "") or not _SCALE.search(question):
        return None
    rec = recognition(unicodedata.normalize("NFKC", question))
    if not rec.safe_to_apply or list(rec.targets) != list(models):
        return None
    q = rec.normalized_query.replace(models[0], "")
    dims = _LENGTHS.findall(q)
    if len(dims) != 1 or not re.search(r"입력할\s*수|설정할\s*수|설정\s*가능|설정값", q):
        return None
    bro, man = bool(_BRO.search(q)), bool(_MAN.search(q))
    if bro and man:
        return None
    remaining = _IGNORED.sub("", _BRO.sub("", _MAN.sub("", _SCALE.sub("", _LENGTHS.sub("", q)))))
    if _WORDS.sub("", remaining):
        return None
    a, ua, b, ub = dims[0]
    src, dst = Fraction(a) * _UNIT[ua.lower()], Fraction(b) * _UNIT[ub.lower()]
    if min(src, dst) <= 0:
        return None
    result = _range_from_sources(chunks, models[0], {"BRO"} if bro else {"MAN"} if man else {"BRO", "MAN"})
    if not result:
        return None
    (low, high, step), cid = result
    target = 100 * dst / src
    if not (0 < low <= target <= high and step > 0 and (high-low) % step == 0):
        return None
    lower = low + ((target-low) // step) * step
    # Only render a finite, exact decimal; never round onto a configuration step.
    if 10000 % target.denominator:
        return None
    percent = f"{target:.4f}".rstrip("0").rstrip(".")
    if lower == target:
        if re.search(r"사이에\s*둔|양옆|아래|위쪽", q) and not re.search(r"없다면|불가능하면", q):
            return None
        conclusion = "이 값을 정확히 설정할 수 있습니다."
    else:
        conclusion = f"정확히 입력할 수 없으며, 바로 아래 설정은 {lower}%, 바로 위 설정은 {lower + step}%입니다."
    return ZoomSetting((f"- {models[0]}의 필요한 복사 배율은 {b}{ub} ÷ {a}{ua} × 100 = {percent}%입니다. "
                        f"복사 배율은 {low}~{high}% 범위에서 {step}% 단위로 조정하므로 {conclusion} [{cid}]",))
