"""Compute a copy-run allocation from one exact workload and its manual's multiple-copy limit."""
from dataclasses import dataclass
import re

from src.common.config import metadata
from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible


_ROW = re.compile(r"다중 복사:\s*최대 ([1-9]\d*)매 스택/정렬")
_TOTAL = re.compile(r"(?<![\d,.-])([1-9]\d{0,2}(?:,\d{3}){1,2}|[1-9]\d{0,8})\s*부")
_RUNS = re.compile(
    r"최소\s*(?:몇\s*(?:번|회)\s*(?:복사(?:를)?\s*)?시작|(?:복사\s*)?(?:시작|작업|실행)\s*횟수)"
    r"|(?:복사\s*)?(?:시작|작업|실행)(?:\s*횟수)?(?:는|은|을)?\s*최소\s*몇\s*(?:번|회)"
)
_LAST = re.compile(
    r"(?:마지막|최종)\s*(?:복사|작업|회차|차례)?(?:에서는|에는|에서|에|의|은|는)?\s*"
    r"(?:(?:몇\s*부(?:를)?\s*(?:설정|입력)?)|(?:(?:설정|입력)할\s*)?(?:복사\s*)?부수)"
)
_FILL = re.compile(r"(?:(?:다중\s*)?복사\s*)?(?:한도까지|최대\s*(?:부수|매수)(?:까지|만큼|로))\s*"
                   r"(?:(?:먼저|씩)\s*)?(?:설정|입력|채워|복사)")
# After all four operands/intents are consumed, only harmless workload details,
# particles and questions may remain. A second task or condition falls through.
_CONNECTORS = re.compile(
    r"용지\s*보충과\s*출력물\s*수거는\s*수시로\s*한다고\s*가정합니다|"
    r"(?:단면\s*)?(?:원본|원고)\s*(?:한|1)\s*장|복사할\s*때마다|회차마다|매번|매회|기기|"
    r"복사|동일하게|똑같이|모두|총|그리고|각각|얼마|알려\s*주세요|구해\s*주세요|"
    r"하려고|하려면|하려는데|해야|하며|하면|하고|합니다|하나요|합니까|한가요|인가요|입니까|"
    r"입니다|이며|이고|인지|할\s*때|에서|으로|에는|"
    r"은|는|의|을|를|과|와|및|로|이|가|도|[\s.,?？]"
)


@dataclass(frozen=True)
class CopyAllocation:
    lines: tuple[str, ...]


def multiple_copy_limit(chunk):
    lines = [line for line in chunk.text.splitlines() if line.startswith("다중 복사:")]
    if len(lines) == 1 and (cell := _ROW.fullmatch(lines[0])):
        return int(cell[1])
    return None


def certify(question, models, chunks):
    if (len(models) != 1 or "복사" not in question
            or not any(word in question for word in ("마지막", "최종"))):
        return None
    scope = recognition(question)
    if not scope.safe_to_apply or scope.targets != tuple(models):
        return None
    model = models[0]
    query = scope.normalized_query.replace(model, " ")
    counts = _TOTAL.findall(query)
    if len(counts) != 1:
        return None
    total = int(counts[0].replace(",", ""))
    remaining = _TOTAL.sub(" ", query)
    for intent in (_RUNS, _LAST, _FILL):
        remaining, matches = intent.subn(" ", remaining)
        if matches != 1:
            return None
    if _CONNECTORS.sub("", remaining):
        return None

    manuals = {doc["document_id"]: doc for doc in metadata()["documents"]
               if doc["document_id"].startswith("MAN-") and model in doc["target_models"]}
    rows = [c for c in chunks if c.document_id in manuals and _eligible(c, model)
            and c.chunk_type == "table_row" and (c.section or "").endswith("› 복사 사양")
            and any(line.startswith("다중 복사:") for line in c.text.splitlines())]
    if len(rows) != 1:
        return None
    row = rows[0]
    guide = manuals[row.document_id]
    limit = multiple_copy_limit(row)
    if not limit or (row.source_url, row.version) != (guide["source_url"], guide["version"]):
        return None
    # Reserve one copy for the last run so an exact multiple ends with a full run.
    before_last, remainder = divmod(total - 1, limit)
    last = remainder + 1
    if before_last <= 2:
        split = " + ".join([f"{limit}부"] * before_last + [f"{last}부"])
    else:
        split = f"{limit}부 × {before_last}회 + {last}부"
    cite = f"[{row.chunk_id}]"
    return CopyAllocation((
        f"{model}의 1회 다중 복사 한도는 최대 {limit}부입니다. {cite}",
        f"{total}부는 {split}로 배분하므로 복사를 최소 {before_last + 1}회 시작하고 마지막에는 {last}부를 설정합니다. {cite}",
    ))
