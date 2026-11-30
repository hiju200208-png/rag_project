"""Compute per-model color nozzle totals from the named model groups in a manual's head specification."""
import re
from dataclasses import dataclass

from src.common.config import metadata
from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible

_BLACK_EXCLUSION = re.compile(r"흑백\s*(?:(?:프린트\s*)?헤드|노즐)?(?:은|는|을|를)?\s*(?:빼고|제외하고|제외)")
_COLORS = re.compile(r"(?P<n>[1-9]\d?|두|세|네)\s*(?:가지\s*)?색(?:상)?")
_COUNT_WORDS = {"두": 2, "세": 3, "네": 4}
_WORDS = re.compile(
    r"컬러|칼라|프린트\s*헤드|노즐|사양|사용되는|사용된|각각|각|모델별|모델|기종|제품|두|색상|"
    r"비교하려고\s*합니다|비교|합하면|합한|합산|합계|총합|총|차이|계산|몇|개|수|얼마|"
    r"인가요|입니까|인지|이고|이며|알려|주세요|구해|해|에서|"
    r"의|를|을|는|은|와|과|도|에|이|가|로|및|[\s,.?·()]"
)
_COLOR_ROW = re.compile(r"프린트\s*헤드\s*›\s*컬러\s*:\s*(.+)")
_MODEL = r"(?:DCP|MFC|HL)-[A-Z0-9]+"
_PRODUCT = re.compile(
    rf"피에조,\s*([1-9]\d*)\s*노즐\s*[x×]\s*([1-9]\d*)\s*포함\s*"
    rf"\(\s*({_MODEL}(?:\s*/\s*{_MODEL})*)\s*\)\s*"
)


@dataclass(frozen=True)
class NozzleComparison:
    lines: tuple[str, ...]


def certify(question, models, chunks):
    if not question or len(models) != 2 or "노즐" not in question or "차이" not in question:
        return None
    scope = recognition(question)
    if not scope.safe_to_apply or scope.targets != tuple(models):
        return None
    q = _BLACK_EXCLUSION.sub("", scope.normalized_query)
    for model in models:
        q = q.replace(model, "")
    if not re.search(r"컬러|칼라", q) or _WORDS.sub("", _COLORS.sub("", q)):
        return None
    if re.search(r"합|총", q) and not re.search(r"각|모델별", q):
        return None
    specified = {int(n) if n.isdigit() else _COUNT_WORDS[n] for n in _COLORS.findall(q)}
    guides = {d["document_id"]: d for d in metadata()["documents"]
              if d["document_id"].startswith("MAN-") and set(models) <= set(d["target_models"])}
    rows = [(c, line) for c in chunks if c.document_id in guides and c.chunk_type == "table_row"
            and (c.section or "").endswith("› 일반 사양")
            for line in c.text.splitlines() if re.match(r"프린트\s*헤드\s*›\s*컬러", line)]
    if len(rows) != 1:
        return None
    row, line = rows[0]
    guide = guides[row.document_id]
    if (not all(_eligible(row, m) for m in models)
            or (row.source_url, row.version) != (guide["source_url"], guide["version"])):
        return None
    cell = _COLOR_ROW.fullmatch(line)
    if not cell or _PRODUCT.sub("", cell[1]).strip():
        return None
    operands = {}
    for count, groups, owners in _PRODUCT.findall(cell[1]):
        for owner in re.split(r"\s*/\s*", owners):
            if owner in operands:
                return None
            operands[owner] = (int(count), int(groups))
    if any(m not in operands or (specified and specified != {operands[m][1]}) for m in models):
        return None
    cite = f"[{row.chunk_id}]"
    totals = {}
    lines = []
    for model in models:
        per_color, groups = operands[model]
        totals[model] = per_color * groups
        lines.append(f"{model}의 컬러 노즐은 색당 {per_color}개 × {groups}색 = 총 {totals[model]}개입니다. {cite}")
    low, high = sorted(models, key=totals.get)
    difference = totals[high] - totals[low]
    if difference:
        lines.append(f"{high}의 컬러 노즐이 {low}보다 {difference}개 더 많습니다. {cite}")
    else:
        lines.append(f"두 모델의 컬러 노즐 수는 같으며 차이는 0개입니다. {cite}")
    return NozzleComparison(tuple(lines))
