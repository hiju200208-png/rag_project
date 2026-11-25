"""B10 Context Packing — protect verified required evidence groups (independent policy).

Not wired into generation. The caller (D07, generation owner) passes the existing
baseline selection and gets either an improved packing or the baseline unchanged.

Inputs are existing contracts only: ranked chunk ids, the baseline Context
(answer._select_context output), an explicit requirement list, a B08 LinkResult
and a chunk-count budget. Nothing is inferred from proximity or text similarity:
only verified B08 links (row -> footnote, figure -> figure) form a required group.

Requirement contract (model x item x condition)
- The caller passes every requirement of the question as PackRequirement(model, item,
  conditions). Packing is attempted only when EVERY requirement is covered by a
  verified (model, item) pair of ONE record (record's models x its item_path terms).
- Requirements with conditions are not verifiable yet (no condition contract in B08)
  -> fallback. A requirement without model or item -> fallback. No requirements -> fallback.
  Consequence: compound / conditional questions stay on the baseline until a
  condition contract exists; only fully verified model x item questions are packed.

Safety rules
- No verified structure (None / not "candidate") -> baseline, state "fallback".
- A required group must be complete. Unknown member chunk, over budget, or any
  unmet requirement -> baseline unchanged. A truncated group is never success.
- Several records sharing one parent chunk are merged: their linked chunks are kept
  as a union. Groups and members are ordered by (rank, id), independent of record
  and seed input order.
- Protected chunks are never removed by deduplication. Non-protected duplicates are
  removed only when the text is identical (only line endings and leading/trailing
  whitespace normalised) and models, document and page range are all equal.
- The final list must contain every protected id, else fallback (defensive).
- Order follows the existing rank; linked chunks are placed right after their
  root. Each chunk keeps its own document and PDF page range (no merging).
- Budget is a chunk count only. Token/char budget is validated in D07 integration
  (context_chars / baseline_chars are diagnostics, not limits).
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from src.retrieval.structure import LinkResult


@dataclass(frozen=True)
class PackRequirement:
    model: str | None
    item: str | None
    conditions: tuple[str, ...] = ()


@dataclass(frozen=True)
class RequiredGroup:
    root_chunk_id: str
    member_chunk_ids: tuple[str, ...]   # root first, then linked chunks (sorted by id)
    models: tuple[str, ...]             # requested models this group answers (sorted)
    items: tuple[str, ...] = ()         # normalised item_path terms of the root record(s)
    # Verified (model, item) pairs, built per record: a shared parent chunk never
    # combines model A of one record with the item of another record.
    pairs: tuple[tuple[str, str], ...] = ()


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
    unmet: tuple[str, ...] = ()             # e.g. "model:B|item:전력"
    reason: str = ""
    sources: tuple[SourcePage, ...] = ()
    context_chars: int = 0
    baseline_chars: int = 0


def _norm(term: str) -> str:
    return re.sub(r"\s+", " ", term).strip().casefold()


def groups_from_link(link: LinkResult | None, models: Sequence[str]) -> tuple[RequiredGroup, ...]:
    """Root records (table_row/figure) + their linked records; merged per parent chunk."""
    if link is None or link.state != "candidate":
        return ()
    wanted = set(models)
    records = {r.record_id: r for r in link.records}
    linked = {lid for r in link.records for lid in r.linked_record_ids}
    merged: dict[str, tuple[set, set, set, set]] = {}
    for r in link.records:
        if r.record_id in linked:
            continue  # a link target, not a root
        mem, mods, items, pairs = merged.setdefault(r.parent_chunk_id, (set(), set(), set(), set()))
        for lid in r.linked_record_ids:
            t = records.get(lid)
            if t is not None and t.parent_chunk_id != r.parent_chunk_id:
                mem.add(t.parent_chunk_id)
        mods.update(m for m in r.applicable_models if m in wanted)
        own_models = [m for m in r.applicable_models if m in wanted]
        own_items = [_norm(p) for p in r.item_path if _norm(p)]
        items.update(own_items)
        pairs.update((m, i) for m in own_models for i in own_items)
    return tuple(RequiredGroup(root, (root, *sorted(mem)), tuple(sorted(mods)), tuple(sorted(items)),
                               tuple(sorted(pairs)))
                 for root, (mem, mods, items, pairs) in sorted(merged.items()))


def _text_key(text: str) -> str:
    # Conservative: never remove inner whitespace ("1 0W" vs "10W" must stay distinct).
    return text.replace("\r\n", "\n").strip()


def _key(chunk) -> tuple:
    return (_text_key(chunk.text), tuple(chunk.applicable_models or ()),
            chunk.document_id, chunk.pdf_page, getattr(chunk, "pdf_page_end", None))


def _chars(ids, lookup) -> int:
    return sum(len(lookup[c].text) for c in ids)


def _sources(ids, lookup) -> tuple[SourcePage, ...]:
    return tuple(SourcePage(c, lookup[c].document_id, lookup[c].pdf_page,
                            getattr(lookup[c], "pdf_page_end", None)) for c in ids)


def _covers(group: RequiredGroup, req: PackRequirement) -> bool:
    return bool(req.model and req.item) and (req.model, _norm(req.item)) in group.pairs


def _unmet(requirements: Sequence[PackRequirement], groups) -> tuple[str, ...]:
    out = []
    for r in requirements:
        label = f"model:{r.model}|item:{r.item}"
        if not r.model or not r.item:
            out.append(label + "|unspecified")
        elif r.conditions:
            out.append(label + "|condition_unverified")
        elif not any(_covers(g, r) for g in groups):
            out.append(label)
    return tuple(dict.fromkeys(out))


def pack_context(ranked_ids: Sequence[str], baseline_ids: Sequence[str],
                 lookup: Mapping[str, object], *, requirements: Sequence[PackRequirement],
                 link: LinkResult | None, limit: int) -> PackResult:
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be a positive int")
    baseline = tuple(dict.fromkeys(baseline_ids))
    base_ok = all(c in lookup for c in baseline)
    base_chars = _chars(baseline, lookup) if base_ok else 0

    def fallback(reason: str, unmet: tuple[str, ...] = ()) -> PackResult:
        return PackResult("fallback", baseline, (), unmet, reason,
                          _sources(baseline, lookup) if base_ok else (), base_chars, base_chars)

    reqs = tuple(requirements)
    if not reqs:
        return fallback("no_requirement_contract")
    models = tuple(dict.fromkeys(r.model for r in reqs if r.model))
    groups = groups_from_link(link, models)
    if not groups:
        return fallback("no_verified_structure" if link is None or link.state != "candidate"
                        else "no_groups")
    if not base_ok:
        return fallback("missing_baseline_chunk")
    if any(m not in lookup for g in groups for m in g.member_chunk_ids):
        return fallback("missing_group_chunk")
    unmet = _unmet(reqs, groups)
    if unmet:
        return fallback("unmet_requirements", unmet)
    # Only groups that answer a requirement are protected.
    needed = [g for g in groups if any(_covers(g, r) for r in reqs)]
    rank = {cid: i for i, cid in enumerate(dict.fromkeys(ranked_ids))}
    inf = len(rank) + 1
    pos = lambda c: (rank.get(c, inf), c)  # deterministic (rank, id)
    needed.sort(key=lambda g: pos(g.root_chunk_id))
    protected = tuple(dict.fromkeys(m for g in needed for m in g.member_chunk_ids))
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
            continue  # identical text, models, document and pages
        keys.add(k)
        fill.append(cid)

    # Order by rank; each root is followed by its linked chunks (by rank, then id).
    members = {g.root_chunk_id: sorted(g.member_chunk_ids[1:], key=pos) for g in needed}
    attached = {m for ms in members.values() for m in ms}
    heads = sorted((c for c in (*protected, *fill) if c not in attached or c in members), key=pos)
    order: list[str] = []
    for c in heads:
        if c not in order:
            order.append(c)
        for m in members.get(c, ()):
            if m not in order:
                order.append(m)
    out = tuple(order)
    if not set(protected) <= set(out) or len(out) > limit:
        return fallback("protected_not_in_output")
    return PackResult("packed", out, protected, (), "required_groups_protected",
                      _sources(out, lookup), _chars(out, lookup), base_chars)
