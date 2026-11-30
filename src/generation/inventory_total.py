"""Certify installed-memory totals from explicit inventory counts and scoped spec rows."""
from __future__ import annotations

import re
from dataclasses import dataclass

from src.common.model_codes import recognition
from src.generation import claim_recovery


@dataclass(frozen=True)
class Proof:
    lines: tuple[str, ...]


_NATIVE = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8,
           "아홉": 9, "열": 10}
_COUNT = "(?:" + "|".join(_NATIVE) + r"|[1-9][0-9]{0,3})"
_SUM = r"(?:합산|합계|총합|총용량|합(?=은|을|이|도|\s|[?.]))"
_MEMORY = r"표준\s*메모리(?:\s*용량)?"
_AGGREGATE = re.compile(_MEMORY + r"(?:을|를|의|는|은)?\s*(?:모두\s*)?" + _SUM)
_ACTION = (r"(?:합산(?:하려고\s*합니다|해\s*(?:주세요|줘)|합니다)|"
           r"(?:합계|총합|총용량|합)(?:은|는|이|가|을|를)?\s*"
           r"(?:(?:몇\s*)?(?:MB|GB)(?:로|인가요|입니까)?\s*)?"
           r"(?:얼마(?:인가요|입니까)?|알려\s*(?:주세요|줘)|적어\s*(?:주세요|줘)|"
           r"구해\s*(?:주세요|줘)|계산해\s*(?:주세요|줘))?)")
_NOMINAL = re.compile(_MEMORY + r"(?:을|를|의|는|은)?\s*(?:모두\s*)?" + _ACTION)
_TOTAL_DETAIL = re.compile(
    r"(?:(?:모델별|각\s*모델(?:의|별)?)\s*(?:(?:한|1)\s*대(?:당|의)?\s*)?"
    r"(?:표준\s*메모리(?:\s*용량)?|용량)(?:과|와|및|,|도)\s*)?"
    rf"(?:(?P<count>{_COUNT})\s*대(?:의)?\s*|전체\s*)?" + _ACTION)
_FREE = re.compile(
    r"(?:이|그|위|해당)?\s*(?:합계|총합|표준\s*메모리(?:\s*용량)?)"
    r"(?:만(?:으로(?:도)?|\s*가지고)|로)\s*(?:지금|현재)?\s*"
    rf"(?:(?P<count>{_COUNT})\s*(?:기기|장비|대)(?:에|의)?\s*)?"
    r"(?:남은\s*)?(?:여유|가용)\s*메모리(?:의|\s*용량)?\s*(?:합계|총합|합|용량)?"
    r"(?:을|를|이|가|은|는|도)?\s*(?:알|계산할|확인할)\s*수\s*(?:있나요|있습니까)")


def _count(text: str) -> int:
    return _NATIVE[text] if text in _NATIVE else int(text)


def _request(question, models):
    if not _AGGREGATE.search(question):
        return None
    info = recognition(question)
    if not info.safe_to_apply or tuple(models) != info.targets or len(models) > 5:
        return None
    q = info.normalized_query.strip()
    codes = "|".join(map(re.escape, sorted(info.targets, key=len, reverse=True)))
    assets = list(re.finditer(rf"({codes})\s*({_COUNT})\s*대", q))
    if tuple(m[1] for m in assets) != info.targets:
        return None
    if any(not re.fullmatch(r"\s*(?:와|과|및|그리고|,|·)\s*", q[a.end():b.start()])
           for a, b in zip(assets, assets[1:])):
        return None
    prefix = q[:assets[0].start()].strip()
    if prefix and not re.fullmatch(r"(?:자산\s*대장|사무실|사업장|목록|인벤토리)(?:에|에는|에서)?", prefix):
        return None
    counts = {m[1]: _count(m[2]) for m in assets}
    tail = re.sub(r"^\s*의?\s*", "", q[assets[-1].end():])
    sentences = re.split(r"\s*[.?!。？]\s*", tail.rstrip(".?!。？ "))
    if not sentences or not _NOMINAL.fullmatch(sentences[0]):
        return None
    free = False
    for index, sentence in enumerate(sentences[1:], 1):
        detail = _TOTAL_DETAIL.fullmatch(sentence)
        if not detail:
            detail = _FREE.fullmatch(sentence)
            if not detail or index != len(sentences) - 1:
                return None
            free = True
        if detail["count"] and _count(detail["count"]) != sum(counts.values()):
            return None
    units = set(re.findall(r"(?:MB|GB)", tail))
    return counts, units, free


def certify(question: str, models, chunks) -> Proof | None:
    request = _request(question, models)
    if request is None:
        return None
    counts, units, free = request
    rows_by_model = {}
    identities = {}
    for chunk in chunks:
        if chunk.chunk_id in identities and identities[chunk.chunk_id] != chunk:
            return None
        identities[chunk.chunk_id] = chunk
        if chunk.chunk_type != "table_row" or not claim_recovery._mentions_item(chunk, "메모리 용량"):
            continue
        owners = set(counts).intersection(chunk.applicable_models)
        printed = set(re.findall(claim_recovery._MODEL, chunk.text, flags=re.I))
        if owners != printed.intersection(counts):
            # A model-specific subtotal requires explicit, matching row ownership.
            return None
        if not owners:
            continue
        if chunk.pdf_page < 1:
            return None
        rows = [r for r in claim_recovery._parse_rows(chunk) if r.item == "메모리 용량"]
        if not rows:
            return None
        for row in rows:
            unit = row.display.split()[-1]
            if (row.qualifier != "›표준" or row.approximate or row.value <= 0
                    or unit not in {"MB", "GB"} or (units and units != {unit})):
                return None
            for model in owners & row.models:
                previous = rows_by_model.setdefault(model, row)
                if previous.signature != row.signature:
                    return None
    if set(rows_by_model) != set(counts) or len({r.unit for r in rows_by_model.values()}) != 1:
        return None
    expressions = []
    total = 0
    for model, count in counts.items():
        row = rows_by_model[model]
        total += count * row.value
        expressions.append(f"{model} {count}대 × 대당 {row.display}")
    unit = next(iter(rows_by_model.values())).unit.upper()
    cites = " ".join(f"[{cid}]" for cid in dict.fromkeys(rows_by_model[m].chunk_id for m in counts))
    lines = [f"표준 메모리 합계는 {' + '.join(expressions)} = {total:f} {unit}입니다. {cites}"]
    if free:
        lines.append(f"표준 메모리 합계만으로는 현재 남은 여유 메모리의 합계를 알 수 없습니다. {cites}")
    return Proof(tuple(lines))
