"""Offline per-requirement rehearsal for the existing #106 evidence contract."""
from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from src.common.schemas import Chunk, RequirementEvidence
from src.retrieval.corpus import ChunkStore
from src.retrieval.source_query import SourceQuery
from src.retrieval.source_facets import unreviewed_facets
from src.retrieval.source_specs import EvidencePin, ReviewedSpecBinding, SpecSelection, select_spec
from src.retrieval.structure_loader import Bundle
from src.retrieval.source_reviewed_registry import ReviewedTextBinding, select_reviewed_text


@dataclass(frozen=True)
class OfflineSourceHandoff:
    selections: tuple[SpecSelection, ...]
    search: tuple[RequirementEvidence, ...]
    context: tuple[RequirementEvidence, ...]
    production_enabled: bool = False


def rehearse_source_handoff(analysis: SourceQuery, *,
                            bindings: Mapping[str, ReviewedSpecBinding | ReviewedTextBinding], bundle: Bundle,
                            store: ChunkStore, ready_document_ids: Collection[str],
                            context_chunks: Sequence[Chunk],
                            pin: EvidencePin | None = None) -> OfflineSourceHandoff:
    """Keep independent source groups; check actual context, never activate API.

    This prepares a mock/review consumer handoff only. Actual runtime search,
    context packing, verified bundle loading and generation wiring remain gates.
    """
    ids = [r.requirement.requirement_id for r in analysis.requirements]
    if len(ids) != len(set(ids)) or set(bindings) - set(ids):
        raise ValueError("unexpected or duplicate requirement ID")
    if analysis.legacy_passthrough:
        raise ValueError("legacy query is outside source handoff")
    context_ids = set()
    for chunk in context_chunks:
        cid = chunk.chunk_id
        if cid in context_ids or cid not in store or chunk.model_dump() != store.get(cid).model_dump():
            raise ValueError("context chunk is duplicate, absent or differs from corpus")
        context_ids.add(cid)
    selections, search, context = [], [], []
    for scoped in analysis.requirements:
        rid = scoped.requirement.requirement_id
        b = bindings.get(rid)
        if analysis.reasons:
            sel = SpecSelection(rid, "unresolved", "query_analysis_unresolved",
                missing_facets=tuple(dict.fromkeys((*scoped.unresolved_facets, *unreviewed_facets(scoped.requirement.clause)))))
        elif isinstance(b, ReviewedTextBinding):
            sel = select_reviewed_text(scoped,b,bundle=bundle,store=store,
                                      ready_document_ids=ready_document_ids,pin=pin)
        else:
            sel = select_spec(scoped,b,bundle=bundle,store=store,
                              ready_document_ids=ready_document_ids,pin=pin)
        selections.append(sel)
        if sel.group is None:
            for stage, output in (("search", search), ("context", context)):
                output.append(RequirementEvidence(requirement_id=rid, stage=stage, state=sel.state,
                                                  reason=sel.reason, missing_facets=list(sel.missing_facets)))
            continue
        group = sel.group
        required = list(group.anchor_chunk_ids)
        records = [r.record_id for r in group.records]
        for stage, output, available in (("search", search, required),
                                         ("context", context, [c for c in required if c in context_ids])):
            missing = [c for c in required if c not in available]
            state = "complete" if not missing else "partial" if available else "missing"
            output.append(RequirementEvidence(requirement_id=rid, stage=stage, state=state,
                          candidate_chunk_ids=required, required_chunk_ids=required,
                          available_chunk_ids=available, matched_record_ids=records,
                          missing_facets=[f"anchor:{cid}" for cid in missing],
                          reason="offline_group_available" if not missing else "context_anchor_missing"))
    return OfflineSourceHandoff(tuple(selections), tuple(search), tuple(context))
