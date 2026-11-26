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
- A linked chunk is protected only for the (model, item) pairs it actually serves:
  pairs of its root record restricted to the target's own models. A footnote of an
  unrequested model or item on a shared parent chunk is never promoted to required
  evidence (it may still enter through the baseline fill like any other chunk).
- Every record used as evidence must agree with its real chunk: chunk_id, document_id,
  PDF page range (pdf_page..pdf_page_end) containing all source_pages, and record
  models within the chunk's applicable_models. Any disagreement -> baseline, reason
  "structure_chunk_mismatch", details in PackResult.mismatches.
- Protected chunks are never removed by deduplication. Non-protected duplicates are
  removed only when the text is identical (only line endings and leading/trailing
  whitespace normalised) and models, document and page range are all equal.
- The final list must contain every protected id, else fallback (defensive).
- Order follows the existing rank; linked chunks are placed right after their
  root. Each chunk keeps its own document and PDF page range (no merging).
- Optional token estimates are supplied by the caller using its own Context renderer.
  Fallback does not certify that the baseline meets either budget.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from src.retrieval.structure import LinkResult, StructureRecord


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
    # Per linked chunk: the verified pairs it serves (root pairs x target models).
    member_pairs: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = ()
    # Records behind the root pairs / member_pairs, as (record_id, pairs served).
    record_pairs: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = ()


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
    mismatches: tuple[str, ...] = ()        # e.g. "record:a|chunk:ra|applicable_models"
    estimated_tokens: int | None = None


def _norm(term: str) -> str:
    return re.sub(r"\s+", " ", term).strip().casefold()


def groups_from_link(link: LinkResult | None, models: Sequence[str]) -> tuple[RequiredGroup, ...]:
    """Root records (table_row/figure) + their linked records; merged per parent chunk.

    A linked chunk joins a group only if it serves at least one requested pair:
    (model, item) of its root record whose model is requested and also in the
    target record's applicable models.
    """
    if link is None or link.state != "candidate":
        return ()
    wanted = set(models)
    records = {r.record_id: r for r in link.records}
    linked = {lid for r in link.records for lid in r.linked_record_ids}
    merged: dict[str, tuple[dict, set, set, set, dict]] = {}
    for r in link.records:
        if r.record_id in linked:
            continue  # a link target, not a root
        mem, mods, items, pairs, rec = merged.setdefault(
            r.parent_chunk_id, ({}, set(), set(), set(), {}))
        own_models = [m for m in r.applicable_models if m in wanted]
        own_items = [_norm(p) for p in r.item_path if _norm(p)]
        own_pairs = {(m, i) for m in own_models for i in own_items}
        mods.update(own_models)
        items.update(own_items)
        pairs.update(own_pairs)
        if own_pairs:
            rec.setdefault(r.record_id, set()).update(own_pairs)
        for lid in r.linked_record_ids:
            t = records.get(lid)
            if t is None or t.parent_chunk_id == r.parent_chunk_id:
                continue
            served = {(m, i) for (m, i) in own_pairs if m in t.applicable_models}
            if served:  # an unrequested model's link is not part of the group
                mem.setdefault(t.parent_chunk_id, set()).update(served)
                rec.setdefault(t.record_id, set()).update(served)
    return tuple(
        RequiredGroup(root, (root, *sorted(mem)), tuple(sorted(mods)), tuple(sorted(items)),
                      tuple(sorted(pairs)),
                      tuple((c, tuple(sorted(mem[c]))) for c in sorted(mem)),
                      tuple((rid, tuple(sorted(rec[rid]))) for rid in sorted(rec)))
        for root, (mem, mods, items, pairs, rec) in sorted(merged.items()))


def _record_mismatch(rec: StructureRecord, lookup: Mapping[str, object]) -> str | None:
    """First field in which a structure record disagrees with its real chunk, else None."""
    chunk = lookup.get(rec.parent_chunk_id)
    if chunk is None:
        return "missing_chunk"
    if getattr(chunk, "chunk_id", rec.parent_chunk_id) != rec.parent_chunk_id:
        return "chunk_id"
    if getattr(chunk, "document_id", None) != rec.document_id:
        return "document_id"
    start = getattr(chunk, "pdf_page", None)
    end = getattr(chunk, "pdf_page_end", None) or start
    if (type(start) is not int or type(end) is not int or not 1 <= start <= end
            or not rec.source_pages
            or not all(type(p) is int and start <= p <= end for p in rec.source_pages)):
        return "pdf_page"
    chunk_models = set(getattr(chunk, "applicable_models", None) or ())
    if not rec.applicable_models or not set(rec.applicable_models) <= chunk_models:
        return "applicable_models"
    return None


def _text_key(text: str) -> str:
    # Conservative: never remove inner whitespace ("1 0W" vs "10W" must stay distinct).
    return text.replace("\r\n", "\n").strip()


def _key(chunk) -> tuple:
    return (_text_key(chunk.text), tuple(sorted(chunk.applicable_models or ())),
            chunk.document_id, chunk.pdf_page, getattr(chunk, "pdf_page_end", None),
            getattr(chunk, "section", None), getattr(chunk, "source_url", None),
            getattr(chunk, "version", None))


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
                 link: LinkResult | None, limit: int, token_budget: int | None = None,
                 estimate_tokens: Callable[[tuple[str, ...]], int] | None = None) -> PackResult:
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be a positive int")
    if token_budget is not None and (type(token_budget) is not int or token_budget < 1
                                     or estimate_tokens is None):
        raise ValueError("token_budget requires a positive limit and estimator")
    baseline = tuple(dict.fromkeys(baseline_ids))
    base_ok = all(c in lookup for c in baseline)
    base_chars = _chars(baseline, lookup) if base_ok else 0

    def fallback(reason: str, unmet: tuple[str, ...] = (),
                 mismatches: tuple[str, ...] = ()) -> PackResult:
        return PackResult("fallback", baseline, (), unmet, reason,
                          _sources(baseline, lookup) if base_ok else (), base_chars, base_chars,
                          mismatches)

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
    unmet = _unmet(reqs, groups)
    if unmet:
        return fallback("unmet_requirements", unmet)
    # Only groups that answer a requirement are protected, and within them only the
    # linked chunks / records that serve a requested (model, item) pair.
    req_pairs = {(r.model, _norm(r.item)) for r in reqs}
    needed = [g for g in groups if req_pairs.intersection(g.pairs)]
    rank = {cid: i for i, cid in enumerate(dict.fromkeys(ranked_ids))}
    inf = len(rank) + 1

    def pos(c: str) -> tuple[int, str]:  # deterministic (rank, id)
        return (rank.get(c, inf), c)

    needed.sort(key=lambda g: pos(g.root_chunk_id))
    links_of = {g.root_chunk_id: tuple(c for c, ps in g.member_pairs if req_pairs.intersection(ps))
                for g in needed}
    if any(m not in lookup for root, ms in links_of.items() for m in (root, *ms)):
        return fallback("missing_group_chunk")
    by_id = {r.record_id: r for r in link.records}
    evidence = sorted({rid for g in needed for rid, ps in g.record_pairs
                       if req_pairs.intersection(ps)})
    mismatches = tuple(f"record:{rid}|chunk:{by_id[rid].parent_chunk_id}|{field}"
                       for rid in evidence
                       if (field := _record_mismatch(by_id[rid], lookup)))
    if mismatches:
        return fallback("structure_chunk_mismatch", mismatches=mismatches)
    protected = tuple(dict.fromkeys(m for g in needed
                                    for m in (g.root_chunk_id, *links_of[g.root_chunk_id])))
    if len(protected) > limit:
        return fallback("required_over_budget")

    # Rank groups by existing retrieval order. Every trial is estimated in final order.
    members = {root: sorted(ms, key=pos) for root, ms in links_of.items()}
    attached = {m for ms in members.values() for m in ms}

    def ordered(fill: Sequence[str]) -> tuple[str, ...]:
        heads = sorted((c for c in (*protected, *fill) if c not in attached or c in members), key=pos)
        return tuple(dict.fromkeys(c for head in heads for c in (head, *members.get(head, ()))))

    def estimate(ids: tuple[str, ...]) -> int | None:
        count = estimate_tokens(ids) if estimate_tokens is not None else None
        if estimate_tokens is not None and (type(count) is not int or count < 0):
            raise ValueError("token estimator must return a nonnegative integer")
        return count

    out = ordered(())
    tokens = estimate(out)
    if token_budget is not None and tokens > token_budget:
        return fallback("required_over_token_budget")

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
        trial = ordered((*fill, cid))
        trial_tokens = estimate(trial)
        if token_budget is not None and trial_tokens > token_budget:
            continue
        keys.add(k)
        fill.append(cid)
        out, tokens = trial, trial_tokens
    if not set(protected) <= set(out) or len(out) > limit:
        return fallback("protected_not_in_output")
    return PackResult("packed", out, protected, (), "required_groups_protected",
                      _sources(out, lookup), _chars(out, lookup), base_chars, estimated_tokens=tokens)
