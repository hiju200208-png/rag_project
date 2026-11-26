"""Scoring for PDF-reviewed DEV facts. Evaluation-only."""
from __future__ import annotations

import re
import unicodedata

from src.evaluation.metrics import MODEL_CODE_RE

_UNITS = {
    "W": r"w(?![a-z])|와트", "kg": r"kg(?![a-z])|킬로그램",
    "mm": r"mm(?![a-z])|밀리미터", "°C": r"°\s*c(?![a-z])|도",
}
_SPLIT = re.compile(r"[\n;]|(?<=[.!?。])\s+|(?<!\d),|,(?!\d)")
_NEGATIVE = re.compile(r"아니|아님|아닙|않|미지원|지원\s*안|불가|없|\bnot\b")
_NUMBER = r"(?<![\d.,-])(-?\d+(?:\.\d+)?)(?![\d.])"


def compact(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def valid(claims) -> bool:
    if not isinstance(claims, list) or not claims:
        return False
    for claim in claims:
        if not isinstance(claim, dict) or not MODEL_CODE_RE.fullmatch(str(claim.get("model", ""))):
            return False
        for key in ("items", "conditions", "qualifiers"):
            values = claim.get(key, [])
            if (not isinstance(values, list) or (key == "items" and not values)
                    or any(not isinstance(x, str) or not x.strip() for x in values)):
                return False
        if "text" in claim:
            if (not isinstance(claim["text"], list) or not claim["text"]
                    or any(not isinstance(x, str) or not x.strip() for x in claim["text"])):
                return False
            continue
        values = claim.get("values")
        if (claim.get("unit") not in _UNITS or not isinstance(values, list) or len(values) not in (1, 2)
                or any(not isinstance(x, str) or not re.fullmatch(r"-?\d+(?:\.\d+)?", x) for x in values)):
            return False
        if len(values) == 2 and float(values[0]) >= float(values[1]):
            return False
    return True


def _fact_matches(clause: str, claim: dict) -> bool:
    text = compact(clause)
    if _NEGATIVE.search(clause):
        return False
    if not all(compact(x) in text for x in (*claim.get("conditions", []), *claim.get("qualifiers", []))):
        return False
    if "text" in claim:
        return any(compact(x) in text for x in claim["text"])
    unit = _UNITS[claim["unit"]]
    expected = tuple(map(float, claim["values"]))
    if len(expected) == 2:
        ranges = re.findall(rf"{_NUMBER}\s*(?:{unit})?\s*(?:~|∼|–|—|-|부터|에서)\s*"
                            rf"{_NUMBER}\s*(?:{unit})", clause)
        return {tuple(map(float, bounds)) for bounds in ranges} == {expected}
    values = re.findall(rf"{_NUMBER}\s*(?:{unit})", clause)
    return {float(x) for x in values} == set(expected)


def score(answer: str, claims: list[dict]) -> list[bool]:
    """Bind reviewed clauses to their model and item before checking values."""
    models = {c["model"] for c in claims}
    mentioned = set(MODEL_CODE_RE.findall(answer.upper()))
    inherited = next(iter(mentioned or models)) if len(mentioned or models) == 1 and len(models) == 1 else None
    clauses = []
    for clause in _SPLIT.split(unicodedata.normalize("NFKC", answer).casefold()):
        if not clause.strip():
            continue
        scoped = set(MODEL_CODE_RE.findall(clause.upper()))
        if not scoped and inherited:
            scoped.add(inherited)
        clauses.append((next(iter(scoped)) if len(scoped) == 1 else None, clause, compact(clause)))
    hits = []
    for c in claims:
        relevant = [clause for model, clause, text in clauses if model == c["model"] and (
            any(compact(item) in text for item in c["items"])
            or len(claims) == len(clauses) == 1 and not mentioned - models
        )]
        hits.append(bool(relevant) and all(_fact_matches(clause, c) for clause in relevant))
    return hits
