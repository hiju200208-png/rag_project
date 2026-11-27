"""Condition-specific ranking queries for Day 5. No facts or answers inferred."""
from __future__ import annotations

import re

from src.retrieval.source_query import ScopedRequirement, _conditions, _MEASURE


def query_for_requirement(scoped: ScopedRequirement) -> str:
    """For a split measurement axis, remove only its competing labels.

    Keep the original clause and its other qualifiers. A ranking query is not
    verified evidence; the exact structure matcher is still required.
    """
    req = scoped.requirement
    original = req.clause
    if not {"spec", "numeric_range"}.intersection(getattr(req, "intents", ())):
        return original
    axes = _conditions(original)
    alternatives = [axis for axis, values in axes.items() if len(values) > 1]
    if len(alternatives) != 1:
        return original
    axis = alternatives[0]
    selected = set(axes[axis]).intersection(req.conditions)
    if len(selected) != 1:
        return original  # ambiguous scopes should already have been blocked
    text = original
    for kind, canonical, pattern in _MEASURE:
        if kind != axis:
            continue
        def keep_selected(match):
            label = canonical or " ".join(match.group().upper().split())
            return match.group() if label in selected else " "
        text = re.sub(pattern, keep_selected, text, flags=re.I)
    return " ".join(text.split())
