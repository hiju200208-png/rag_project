"""C06 offline figure-label to table-cell evidence, with bounded related notes."""
from __future__ import annotations

from dataclasses import replace

from src.retrieval.structure_loader import Bundle, Edge, Record
from src.retrieval.structure_matching import FactRequirement, match_facts
from src.retrieval.structure_relations import RelationResult, resolve_relations

_KIND = "label_to_value"


def _approved(obj: Record | Edge) -> bool:
    return obj.verified is True and obj.review_status == "reviewed" and bool(obj.source_spans)


def _without_value_obligation(record: Record, counterpart: str) -> Record | None:
    remaining = []
    for obligation in record.required_relations:
        kind, sep, label = obligation.partition(":")
        if kind != _KIND:
            remaining.append(obligation)
        elif sep and label != counterpart:
            return None
    return replace(record, required_relations=tuple(remaining))


def resolve_figure_value(bundle: Bundle, requirement: FactRequirement, *,
                         max_links: int = 8, max_records: int = 20) -> RelationResult:
    """Require a unique exact cell and a unique explicit reviewed diagram label.

    Preserve direction, model, scope, symbol and source spans. Resolve the label's
    caption and the cell's headers/notes using C05 only after checking the bridge.
    Any ambiguity, unsupported further obligation or total budget violation falls
    back atomically. No inferred symbols, measurements or production activation.
    """
    def fallback(reason: str) -> RelationResult:
        return RelationResult("fallback", reason)

    if bundle.state != "validated" or bundle.production_enabled or bundle.schema == "v2":
        return fallback("structure_unavailable")
    if type(max_links) is not int or max_links < 1 or type(max_records) is not int or max_records < 1:
        return fallback("invalid_budget")
    match = match_facts(bundle, (requirement,))
    if match.state != "candidate":
        return fallback(match.reason)
    cell = match.matches[0].record
    if cell.content_type != "table_cell" or not cell.figure_label or not _approved(cell):
        return fallback("not_figure_linked_cell")
    by_id = {r.record_id: r for r in bundle.records}
    incoming = tuple(e for e in bundle.edges if e.relation_type == _KIND and e.to_record_id == cell.record_id)
    applicable = tuple(e for e in incoming if requirement.model in e.applicable_models)
    if len(applicable) != 1:
        return fallback("missing_or_ambiguous_figure_link")
    bridge = applicable[0]
    label = by_id.get(bridge.from_record_id)
    if label is None or label.content_type != "figure_label" or not _approved(label):
        return fallback("invalid_figure_label")
    if (label.figure_label != cell.figure_label or label.item_path != cell.item_path
            or (label.condition_text is not None and label.condition_text != cell.condition_text)):
        return fallback("figure_symbol_or_item_mismatch")
    outgoing = tuple(
        e for e in bundle.edges if e.relation_type == _KIND and e.from_record_id == label.record_id
    )
    if tuple(e for e in outgoing if requirement.model in e.applicable_models) != (bridge,):
        return fallback("ambiguous_figure_target")
    removed = (*incoming, *(e for e in outgoing if e not in incoming))
    if len(set(removed)) != len(removed):
        return fallback("duplicate_figure_link")
    for e in removed:
        a, b = by_id.get(e.from_record_id), by_id.get(e.to_record_id)
        if (a is None or b is None or a.content_type != "figure_label" or b.content_type != "table_cell"
                or a.document_id != b.document_id or a.scope_id != b.scope_id
                or not e.applicable_models
                or not set(e.applicable_models) <= set(a.applicable_models) & set(b.applicable_models)):
            return fallback("invalid_figure_link")
    if not _approved(bridge):
        return fallback("unverified_figure_link")
    label_root = _without_value_obligation(label, cell.record_id)
    cell_root = _without_value_obligation(cell, label.record_id)
    if label_root is None or cell_root is None:
        return fallback("missing_required_figure_link")
    remaining = tuple(e for e in bundle.edges if e not in removed)
    roots = {label.record_id: label_root, cell.record_id: cell_root}
    # Count all examined edges (including other-model edges), not only accepted ones.
    examined = len(removed) + sum(
        (e.to_record_id if e.relation_type == "header_to_cell" else e.from_record_id) in roots
        for e in remaining
    )
    if examined > max_links:
        return fallback("link_budget")
    projected = replace(
        bundle, records=tuple(roots.get(r.record_id, r) for r in bundle.records), edges=remaining
    )
    results = tuple(resolve_relations(projected, root, requirement.model,
                                      max_links=max_links, max_records=max_records)
                    for root in (label.record_id, cell.record_id))
    for result in results:
        if result.state != "candidate":
            return fallback(result.reason)
    ids = tuple(dict.fromkeys(r.record_id for result in results for r in result.records))
    edges = tuple(dict.fromkeys((bridge, *(e for result in results for e in result.edges))))
    if len(ids) > max_records or len(edges) > max_links:
        return fallback("combined_budget")
    # Return original records, including all original obligations and evidence spans.
    return RelationResult("candidate", "offline_figure_value_only", tuple(by_id[rid] for rid in ids), edges)
