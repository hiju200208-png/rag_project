"""Candidate Context requirements from B03 analysis and explicit manual terminology."""
from __future__ import annotations

import re

from src.retrieval.context_packing import PackRequirement
from src.retrieval.query_understanding import QueryAnalysis

_TERMS = (
    ("프린터 유형", r"프린터\s*(?:유형|종류)|어떤\s*방식의\s*프린터"),
    ("인쇄 방법", r"인쇄\s*(?:방법|방식)(?=은|는|이|가|을|를|\s|\?|$)"),
    ("스캔 너비", r"스캔\s*(?:너비|폭)"),
    ("인쇄 너비", r"인쇄\s*(?:너비|폭)"),
)
_MODES = ("피크", "보관", "저소음", "팩스")


def context_requirements(analysis: QueryAnalysis) -> tuple[PackRequirement, ...]:
    """Keep original scope and prefer explicit row names over generic feature tags."""
    requirements = []
    for req in analysis.requirements:
        clause = req.clause
        compact = "".join(clause.split())
        explicit = tuple(item for item, pattern in _TERMS if re.search(pattern, clause))
        conditions = tuple(dict.fromkeys((*req.conditions, *(word for word in _MODES if word in compact))))
        operations = tuple(word for word in ("인쇄", "복사") if word in compact)
        if "저소음" in conditions and len(operations) == 1:
            conditions = (*conditions, *operations)
        if (req.item == "소음" and "저소음" in compact and "소비전력" in compact
                and any(other.clause == clause and other.model == req.model and other.item == "소비 전력"
                        for other in analysis.requirements)):
            continue
        if explicit and (req.item is None or req.item.startswith("function:")):
            requirements.extend(PackRequirement(req.model, item, conditions) for item in explicit)
        else:
            requirements.append(PackRequirement(req.model, req.item, conditions))
    return tuple(dict.fromkeys(requirements))
