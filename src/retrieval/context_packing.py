"""B10 Context Packing — protect verified required evidence groups (independent policy).

Not wired into generation. The caller (D07, generation owner) passes the existing
baseline selection and gets either an improved packing or the baseline unchanged.

Inputs are existing contracts only: ranked chunk ids, the baseline Context
(answer._select_context output), the requested models, a B08 LinkResult and a
chunk-count budget. Nothing is inferred from proximity or text similarity:
only verified B08 links (row -> footnote, figure -> figure) form a required group.

Safety rules
- No verified structure (None / not "candidate") -> baseline, state "fallback".
- A required group must be complete. If a member chunk is unknown, the groups do
  not fit the budget, or a requested model has no group -> baseline unchanged.
  A truncated group is never reported as success.
- Protected chunks are never removed by deduplication. Non-protected duplicates
  are removed only when text, models, document and page range are all equal.
- Order follows the existing rank; linked chunks are placed right after their
  root. Each chunk keeps its own document and PDF page range (no merging).
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from src.retrieval.structure import LinkResult, StructureRecord


@dataclass(frozen=True)
class RequiredGroup:
    root_chunk_id: str
    member_chunk_ids: tuple[str, ...]   # root first, then linked chunks
    models: tuple[str, ...]             # requested models this group answers


@dataclass(frozen=True)
class SourcePage:
    chunk_id: str
    document_id: str
    pdf_page: int
    pdf_page_end: int | None


@dataclass(frozen=True)
class PackResult:
    state: str                              # "packed" | "fallback"
    chunk_ids: tuple[str, ...]
    protected_ids: tuple[str, ...] = ()
    unmet: tuple[str, ...] = ()             # e.g. "model:MODEL-B"
    reason: str = ""
    sources: tuple[SourcePage, ...] = ()
    context_chars: int = 0
    baseline_chars: int = 0


def groups_from_link(link: LinkResult | None, models: Sequence[str]) -> tuple[RequiredGroup, ...]:
    """Root record (table_row/figure) + the linked records B08 returned with it."""
    if link is None or link.state != "candidate":
        return ()
    wanted = set(models)
    records: dict[str, StructureRecord] = {r.record_id: r for r in link.records}
    linked = {lid for r in link.records for lid in r.linked_record_ids}
    groups = []
    for r in link.records:
        if r.record_id in linked:
            continue  # a link target, not a root
        members = [r.parent_chunk_id]
        for lid in r.linked_record_ids:
            t = records.get(lid)
            if t is not None:
                members.append(t.parent_chunk_id)
        applies = tuple(m for m in r.applicable_models if m in wanted)
        groups.append(RequiredGroup(r.parent_chunk_id, tuple(dict.fromkeys(members)), applies))
    return tuple(groups)


def _key(chunk) -> tuple:
    return (re.sub(r"\s+", "", chunk.text), tuple(chunk.applicable_models or ()),
            chunk.document_id, chunk.pdf_page, getattr(chunk, "pdf_page_end", None))


def _chars(ids, lookup) -> int:
    return sum(len(lookup[c].text) for c in ids)


def _sources(ids, lookup) -> tuple[SourcePage, ...]:
    return tuple(SourcePage(c, lookup[c].document_id, lookup[c].pdf_page,
                            getattr(lookup[c], "pdf_page_end", None)) for c in ids)


def pack_context(ranked_ids: Sequence[str], baseline_ids: Sequence[str],
                 lookup: Mapping[str, object], *, models: Sequence[str],
                 link: LinkResult | None, limit: int) -> PackResult:
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be a positive int")
    baseline = tuple(dict.fromkeys(baseline_ids))
    base_ok = all(c in lookup for c in baseline)
    base_chars = _chars(baseline, lookup) if base_ok else 0

    def fallback(reason: str, unmet: tuple[str, ...] = ()) -> PackResult:
        return PackResult("fallback", baseline, (), unmet, reason,
                          _sources(baseline, lookup) if base_ok else (), base_chars, base_chars)

    groups = groups_from_link(link, models)
    if not groups:
        return fallback("no_verified_structure" if link is None or link.state != "candidate"
                        else "no_groups")
    if not base_ok:
        return fallback("missing_baseline_chunk")
    rank = {cid: i for i, cid in enumerate(dict.fromkeys(ranked_ids))}
    inf = len(rank) + 1
    # Deterministic: groups ordered by root rank, then id (record input order ignored).
    groups = tuple(sorted(groups, key=lambda g: (rank.get(g.root_chunk_id, inf), g.root_chunk_id)))
    if any(m not in lookup for g in groups for m in g.member_chunk_ids):
        return fallback("missing_group_chunk")
    covered = {m for g in groups for m in g.models}
    unmet = tuple(f"model:{m}" for m in dict.fromkeys(models) if m not in covered)
    if unmet:
        return fallback("incomplete_model_coverage", unmet)
    protected = tuple(dict.fromkeys(m for g in groups for m in g.member_chunk_ids))
    if len(protected) > limit:
        return fallback("required_over_budget")

    # Fill remaining slots in baseline order; protected chunks are never dropped.
    keys = {_key(lookup[c]) for c in protected}
    fill = []
    for cid in baseline:
        if len(protected) + len(fill) >= limit:
            break
        if cid in protected:
            continue
        k = _key(lookup[cid])
        if k in keys:
            continue  # exact duplicate: same text, models, document and pages
        keys.add(k)
        fill.append(cid)

    # Order by rank; each root is followed by its linked chunks.
    members = {g.root_chunk_id: g.member_chunk_ids[1:] for g in groups}
    attached = {m for ms in members.values() for m in ms}
    heads = sorted((c for c in (*protected, *fill) if c not in attached or c in members),
                   key=lambda c: (rank.get(c, inf), c))
    order: list[str] = []
    for c in heads:
        if c not in order:
            order.append(c)
        for m in members.get(c, ()):
            if m not in order:
                order.append(m)
    out = tuple(order)
    return PackResult("packed", out, protected, (), "required_groups_protected",
                      _sources(out, lookup), _chars(out, lookup), base_chars)
