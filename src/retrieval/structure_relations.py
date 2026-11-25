"""C05 offline one-hop relation lookup. Never activates runtime retrieval."""
from __future__ import annotations

from dataclasses import dataclass

from src.retrieval.structure_loader import Bundle, Edge, Record


@dataclass(frozen=True)
class RelationResult:
    state: str
    reason: str
    records: tuple[Record, ...] = ()
    edges: tuple[Edge, ...] = ()


# A header points to a cell; the cell needs its incoming header evidence.
_TYPES = {
    "has_footnote": ({"table_cell", "table_row"}, {"footnote"}),
    "figure_to_caption": ({"figure", "figure_fact", "figure_label"}, {"caption"}),
    "header_to_cell": ({"table_header"}, {"table_cell"}),
}


def _approved(record: Record | Edge, schema: str) -> bool:
    status = "producer_verified" if schema == "v2" else "reviewed"
    return record.verified is True and record.review_status == status and bool(record.source_spans)


def _label(record: Record, relation: str) -> str | None:
    if relation == "has_footnote":
        return record.footnote_label
    return record.record_id


def resolve_relations(bundle: Bundle, root_id: str, model: str, *, max_links: int = 8,
                      max_records: int = 20) -> RelationResult:
    """Protect explicit model-scoped links; no inferred proximity or recursion.

    Bare required relation names select all applicable explicit links. A suffix
    specifies a footnote label, or the exact linked record ID for other types.
    A link for another model is never added. Unsupported required relations,
    ambiguous labels, incomplete targets and budgets fail closed. C06 extends
    the supported directions; a candidate here is not proof of answerability.
    """
    def fallback(reason: str) -> RelationResult:
        return RelationResult("fallback", reason)

    if bundle.state != "validated" or bundle.production_enabled:
        return fallback("structure_unavailable")
    if (type(max_links) is not int or max_links < 1 or type(max_records) is not int
            or max_records < 1 or not isinstance(model, str) or not model.strip()):
        return fallback("invalid_request_or_budget")
    by_id = {r.record_id: r for r in bundle.records}
    if len(by_id) != len(bundle.records):
        return fallback("duplicate_record_id")
    root = by_id.get(root_id)
    if root is None or model not in root.applicable_models or not _approved(root, bundle.schema):
        return fallback("invalid_root")
    if root.content_type not in {"table_row", "table_cell", "figure", "figure_fact", "figure_label"}:
        return fallback("unsupported_root")
    relevant = []
    for edge in bundle.edges:
        incoming = edge.relation_type == "header_to_cell"
        if (edge.to_record_id if incoming else edge.from_record_id) == root_id:
            relevant.append((edge, incoming))
    if len(relevant) > max_links:
        return fallback("link_budget")
    chosen = {}
    edges = []
    labels = {}
    seen = set()
    for edge, incoming in relevant:
        a, b = by_id.get(edge.from_record_id), by_id.get(edge.to_record_id)
        types = _TYPES.get(edge.relation_type)
        if (a is None or b is None or a.record_id == b.record_id
                or a.document_id != b.document_id or a.scope_id != b.scope_id
                or not edge.applicable_models
                or not set(edge.applicable_models) <= set(a.applicable_models) & set(b.applicable_models)):
            return fallback("invalid_relation")
        if model not in edge.applicable_models:
            continue
        if types is None or a.content_type not in types[0] or b.content_type not in types[1]:
            return fallback("unsupported_or_invalid_relation")
        target = a if incoming else b
        if not _approved(edge, bundle.schema) or not _approved(target, bundle.schema):
            return fallback("unverified_relation")
        # C05 is one hop only: unresolved obligations on a linked record are not safe.
        if target.required_relations or any(
            e.from_record_id == target.record_id and e.relation_type != "header_to_cell"
            and model in e.applicable_models for e in bundle.edges if e != edge
        ):
            return fallback("nested_relation")
        key = (edge.relation_type, target.record_id)
        if key in seen:
            return fallback("duplicate_relation")
        seen.add(key)
        label = _label(target, edge.relation_type)
        if edge.relation_type == "has_footnote" and not label:
            return fallback("missing_footnote_label")
        if label is not None:
            label_key = (edge.relation_type, label)
            if label_key in labels and labels[label_key] != target.record_id:
                return fallback("ambiguous_relation_label")
            labels[label_key] = target.record_id
        chosen[target.record_id] = target
        edges.append(edge)
    for required in root.required_relations:
        kind, separator, label = required.partition(":")
        if kind not in _TYPES:
            return fallback("unsupported_required_relation")
        if separator:
            if not label or (kind, label) not in labels:
                return fallback("missing_required_relation")
        elif not any(e.relation_type == kind for e in edges):
            return fallback("missing_required_relation")
    # Legacy rows represent explicit producer links, not full cell-level facts.
    if bundle.schema == "v2" and not edges:
        return fallback("no_verified_legacy_relation")
    if 1 + len(chosen) > max_records:
        return fallback("record_budget")
    return RelationResult("candidate", "offline_relations_only", (root, *(
        chosen[rid] for rid in sorted(chosen))), tuple(sorted(edges, key=lambda e: (
            e.relation_type, e.from_record_id, e.to_record_id, e.applicable_models))))
