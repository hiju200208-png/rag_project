"""Offline all-or-nothing composition of C04, C05 and C06 over a C08 bundle."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from src.retrieval.structure_figures import resolve_figure_value
from src.retrieval.structure_loader import Bundle, Edge, Record
from src.retrieval.structure_matching import FactRequirement, match_facts
from src.retrieval.structure_relations import resolve_relations


@dataclass(frozen=True)
class EvidenceGroup:
    requirement: FactRequirement
    fact: Record
    records: tuple[Record, ...]
    edges: tuple[Edge, ...]
    anchor_chunk_ids: tuple[str, ...]


@dataclass(frozen=True)
class EngineResult:
    state: str
    reason: str
    baseline_ids: tuple[str, ...]
    groups: tuple[EvidenceGroup, ...] = ()
    anchor_chunk_ids: tuple[str, ...] = ()
    unmet: tuple[str, ...] = ()


def find_structure_evidence(bundle: Bundle, requirements: Sequence[FactRequirement],
                            baseline_ids: Sequence[str], *, max_links: int = 8,
                            max_records: int = 20, max_chunks: int = 20,
                            max_requirements: int = 8) -> EngineResult:
    """Return candidates with exact per-requirement provenance, not final answers.

    Baseline is always preserved separately. The caller must not treat anchor
    IDs as proof that a whole chunk is a verified fact. No ranking or generation.
    Limits apply to unique returned records, edges and anchors across all groups;
    each relation lookup also enforces its own examined-edge limit.
    """
    baseline = tuple(baseline_ids)

    def fallback(reason: str, unmet: tuple[str, ...] = ()) -> EngineResult:
        return EngineResult("fallback", reason, baseline, unmet=unmet)

    budgets = (max_links, max_records, max_chunks, max_requirements)
    if any(type(n) is not int or n < 1 for n in budgets):
        return fallback("invalid_budget")
    if (bundle.state != "validated" or bundle.production_enabled
            or bundle.schema == "v2" or "draft" in bundle.schema.casefold()):
        return fallback("atomic_structure_unavailable")
    reqs = tuple(requirements)
    if len(reqs) > max_requirements:
        return fallback("requirement_budget")
    matches = match_facts(bundle, reqs)
    if matches.state != "candidate":
        return fallback(matches.reason, matches.unmet)
    groups = []
    record_ids = set()
    edges = set()
    anchors = {}
    for match in matches.matches:
        req, fact = match.requirement, match.record
        needs_figure = (
            (fact.content_type == "table_cell" and bool(fact.figure_label))
            or any(r.partition(":")[0] == "label_to_value" for r in fact.required_relations)
            or any(e.relation_type == "label_to_value" and e.to_record_id == fact.record_id
                   and req.model in e.applicable_models for e in bundle.edges)
        )
        if needs_figure:
            result = resolve_figure_value(bundle, req, max_links=max_links, max_records=max_records)
        else:
            result = resolve_relations(bundle, fact.record_id, req.model,
                                       max_links=max_links, max_records=max_records)
        if result.state != "candidate":
            return fallback(result.reason, (req.requirement_id,))
        if fact not in result.records or any(
            not r.anchor_chunk_ids or not r.source_spans or not r.source_pages
            or req.model not in r.applicable_models for r in result.records
        ):
            return fallback("incomplete_group_provenance", (req.requirement_id,))
        group_anchors = tuple(dict.fromkeys(c for r in result.records for c in r.anchor_chunk_ids))
        record_ids.update(r.record_id for r in result.records)
        edges.update(result.edges)
        anchors.update(dict.fromkeys(group_anchors))
        if len(record_ids) > max_records or len(edges) > max_links or len(anchors) > max_chunks:
            return fallback("combined_budget", (req.requirement_id,))
        groups.append(EvidenceGroup(req, fact, result.records, result.edges, group_anchors))
    return EngineResult("candidate", "offline_complete_groups_only", baseline, tuple(groups), tuple(anchors))
