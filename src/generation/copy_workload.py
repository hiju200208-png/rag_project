"""Calculate model-specific output counts for one shared, fixed copy interval."""
from decimal import Decimal
import re

from src.common.model_codes import recognition


_INTERVAL = re.compile(r"(?<![\d.,+\-])([1-9]\d{0,4})\s*분\s*(?:동안|간)")
_SHEETS = re.compile(r"몇\s*(?:장|매)(?!뉴얼)|장수|매수|낱장")
_IMAGES = re.compile(r"페이지|몇\s*(?:쪽|면)|(?:인쇄|복사)\s*면\s*수")
_EXPLICIT_SIMPLEX = re.compile(r"단면(?:으로|\s*모드로|\s*복사로|\s*기준으로|\s*복사를\s*할\s*(?:경우|때))")
_UNCERTAIN_SIMPLEX = re.compile(r"단면[^.!?]{0,18}(?:여부|불명|모르|미정|몰라|아니|아닌|않|제외)")
_OTHER_CONDITIONS = re.compile(
    r"준비|대기|중단|휴식|첫\s*(?:장|쪽|페이지)|예열|워밍업|교체|실측|실제|보장|양면|"
    r"비율|백분율|퍼센트|비용|요금|전력|스캔|절약|"
    r"초과|미만|이상|이하|적어도|최소|교대|번갈|나누|순차|"
    r"모아서|합산|합계|원인|이유|제외|말고|대신|가격|해상도|카트리지|잉크|토너|"
    r"용지함|용량|규격|평량|무게|소음|설치|방법|지원\s*여부|추가로|별도로|[;；]", re.I)


def requires_sheet_assumption(question: str) -> bool:
    return bool(_SHEETS.search(question)) and (
        _EXPLICIT_SIMPLEX.search(question) is None or bool(_UNCERTAIN_SIMPLEX.search(question))
    )


def complete(question: str, models: tuple[str, ...], metric: str, axis: str,
             operands: tuple[tuple[str, Decimal, str], ...]) -> str | None:
    """A verified source rate for each model, multiplied by the common interval in minutes."""
    if metric != "ESAT" or len(models) != 2 or len(operands) != 2 or axis not in {"흑백", "컬러"}:
        return None
    if tuple(op[0] for op in operands) != tuple(models) or len(set(models)) != 2:
        return None
    if (any(rate <= 0 for _, rate, _ in operands) or _OTHER_CONDITIONS.search(question)
            or len(re.findall(r"[?？]", question)) > 1):
        return None
    info = recognition(question)
    if not info.safe_to_apply or tuple(models) != info.targets:
        return None
    wording = question
    for model in models:
        if wording.upper().count(model) != 1:
            return None
        wording = re.sub(re.escape(model), " ", wording, flags=re.I)
    if (not re.search(r"각각|두\s*(?:모델|기종|제품)", wording)
            or not re.search(r"어느|어떤|비교", wording)
            or not re.search(r"더|차이", wording)
            or not (_SHEETS.search(wording) or _IMAGES.search(wording))
            or re.search(r"\b(?:FCOT|ADF)\b", wording, re.I)):
        return None
    intervals = list(_INTERVAL.finditer(wording))
    if len(intervals) != 1 or re.search(r"\d|몇\s*(?:분|초|시간)|시간당|분\s*이내", _INTERVAL.sub("", wording)):
        return None
    minutes = int(intervals[0][1])
    totals = [rate * minutes for _, rate, _ in operands]
    if any(value != value.to_integral_value() for value in totals):
        return None
    # ipm measures images. Sheet counts additionally require one printed side per sheet.
    lines = []
    for (model, rate, cid), total in zip(operands, totals):
        lines.append(f"공시 최대 속도로 {minutes}분간 연속 복사할 때 {model}의 이론 복사량은 "
                     f"{rate:f} ipm × {minutes}분 = {int(total)}면입니다. [{cid}]")
    diff = int(totals[0] - totals[1])
    comparison = (f"이 조건에서는 {models[0] if diff > 0 else models[1]}의 복사량이 {abs(diff)}면 더 많습니다."
                  if diff else "두 모델의 예상 복사량은 같습니다.")
    if _SHEETS.search(wording):
        counts = ", ".join(f"{model} {int(value)}매" for model, value in zip(models, totals))
        comparison += f" 단면으로 복사해 1면에 1매를 쓴다는 조건에서 {counts}로, 차이는 {abs(diff)}매입니다."
    cites = " ".join(dict.fromkeys(f"[{cid}]" for _, _, cid in operands))
    return "\n".join([*lines, f"{comparison} {cites}"])
