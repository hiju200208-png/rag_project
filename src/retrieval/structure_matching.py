"""C04 offline exact fact matching. No ranking or production activation."""
from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from src.retrieval.structure_loader import Bundle, Record


@dataclass(frozen=True)
class FactRequirement:
    requirement_id: str
    model: str
    item_path: tuple[str, ...]
    condition_text: str | None = None
    unit: str | None = None
    document_id: str | None = None
    scope_id: str | None = None


@dataclass(frozen=True)
class FactMatch:
    requirement: FactRequirement
    record: Record


@dataclass(frozen=True)
class MatchResult:
    state: str
    reason: str
    matches: tuple[FactMatch, ...] = ()
    unmet: tuple[str, ...] = ()


def _norm(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).split()).casefold()


def _same_optional(left: str | None, right: str | None) -> bool:
    if left is None or right is None:
        return left is right
    return _norm(left) == _norm(right)


def _valid_requirement(req: FactRequirement) -> bool:
    required = (req.requirement_id, req.model, *req.item_path)
    optional = (req.condition_text, req.unit, req.document_id, req.scope_id)
    return bool(req.item_path) and all(isinstance(x, str) and x.strip() for x in required) and all(
        x is None or (isinstance(x, str) and x.strip()) for x in optional
    )


def _matches(req: FactRequirement, record: Record) -> bool:
    # Each atomic fact retains its own model, path, condition and unit.
    # No independent unions, substring matching or inferred condition/unit.
    return (
        record.verified is True
        and record.review_status == "reviewed"
        and record.content_type in {"table_cell", "figure_fact"}
        and bool(record.value_text and record.value_text.strip())
        and req.model in record.applicable_models
        and tuple(map(_norm, req.item_path)) == tuple(map(_norm, record.item_path))
        and _same_optional(req.condition_text, record.condition_text)
        and (req.unit is None or (record.unit is not None and req.unit.strip() == record.unit.strip()))
        and (req.document_id is None or req.document_id == record.document_id)
        and (req.scope_id is None or req.scope_id == record.scope_id)
    )


def match_facts(bundle: Bundle, requirements: Sequence[FactRequirement]) -> MatchResult:
    """Return atomic candidate matches only if every requirement is unambiguous.

    Full item paths must be supplied by a reviewed query adapter. Generic B03
    labels are not expanded here. A missing condition is not a wildcard.
    A matched cell still needs its required relation checks before packing.
    C08 currently validates legacy v2 only; no cell activation is permitted from
    that format or from G03 draft. Reviewed atomic fixtures exercise this future
    contract offline. Never use this result as proof of answerability.
    """
    if bundle.state != "validated" or bundle.production_enabled:
        return MatchResult("fallback", "structure_unavailable")
    reqs = tuple(requirements)
    if not reqs or not all(_valid_requirement(r) for r in reqs):
        return MatchResult("fallback", "invalid_requirements")
    if len({r.requirement_id for r in reqs}) != len(reqs):
        return MatchResult("fallback", "duplicate_requirement_id")
    if len({r.record_id for r in bundle.records}) != len(bundle.records):
        return MatchResult("fallback", "duplicate_record_id")
    found = []
    unmet = []
    for req in reqs:
        candidates = [r for r in bundle.records if _matches(req, r)]
        if len(candidates) != 1:
            unmet.append(req.requirement_id)
        else:
            found.append(FactMatch(req, candidates[0]))
    if unmet:
        return MatchResult("fallback", "missing_or_ambiguous_fact", unmet=tuple(unmet))
    return MatchResult("candidate", "atomic_matches_require_relation_check", tuple(found))
