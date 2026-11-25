"""Offline checks for explicitly typed cited facts and existing derived claims.

Callers must bind fields to a reviewed source row. Free-text interpretation and
runtime disposition are deliberately outside this interface.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

Verdict = Literal["supported", "unsupported", "unmeasured"]


@dataclass(frozen=True)
class Scope:
    models: frozenset[str]
    item: str
    conditions: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Fact:
    scope: Scope
    kind: Literal["value", "polarity", "procedure"]
    value: Decimal | bool | tuple[str, ...]
    unit: str | None = None


@dataclass(frozen=True)
class CitedFact:
    source_id: str
    fact: Fact


@dataclass(frozen=True)
class DerivedClaim:
    operation: Literal["sum", "absolute_difference"]
    result: Decimal
    unit: str
    operands: tuple[Fact, Fact]


def _applies(claim: Scope, source: Scope) -> bool:
    return bool(claim.models and claim.models <= source.models and claim.item == source.item
                and claim.conditions == source.conditions)


def check_fact(claim: Fact, cited: tuple[CitedFact, ...]) -> Verdict:
    """Verify a complete claim against cited rows with the requested scope."""
    if not cited or not claim.scope.models or not claim.scope.item:
        return "unmeasured"
    applicable = [entry.fact for entry in cited
                  if _applies(claim.scope, entry.fact.scope) and entry.fact.kind == claim.kind]
    if not applicable:
        return "unsupported"
    results = {(fact.value, fact.unit) for fact in applicable}
    if len(results) != 1:
        return "unmeasured"
    return "supported" if (claim.value, claim.unit) in results else "unsupported"


def check_derived(claim: DerivedClaim, cited: tuple[CitedFact, ...]) -> Verdict:
    """Check the claimed operation on its stated source operands, without searching other pairs."""
    if not cited:
        return "unmeasured"
    left, right = claim.operands
    if (not claim.unit or left.kind != "value" or right.kind != "value"
            or not all(isinstance(f.value, Decimal) and f.value.is_finite() and f.unit == claim.unit
                       for f in (left, right))
            or left.scope.item != right.scope.item or left.scope.conditions != right.scope.conditions
            or left.scope == right.scope or not claim.result.is_finite()):
        return "unsupported"
    for operand in claim.operands:
        verdict = check_fact(operand, cited)
        if verdict != "supported":
            return verdict
    sources = [{e.source_id for e in cited if _applies(f.scope, e.fact.scope)
                and (f.kind, f.value, f.unit) == (e.fact.kind, e.fact.value, e.fact.unit)}
               for f in claim.operands]
    if len(sources[0] | sources[1]) < 2:
        return "unsupported"
    if claim.operation == "sum":
        actual = left.value + right.value
    elif claim.operation == "absolute_difference":
        actual = abs(left.value - right.value)
    else:
        return "unmeasured"
    return "supported" if actual == claim.result else "unsupported"
