"""B08 offline candidate policy; no parsing, API calls or ranking mutation.

A candidate is not proof of answerability. Relations must be verified by the
source-data owner before use. The current pipeline does not invoke this module.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass


def _norm(value: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).casefold()


# These are query-side signals only, not product facts or answer labels.
_QUALIFIERS = (
    "절전", "대기", "전원 off", "단면", "양면", "ADF", "최대", "최소",
    "A4", "Letter", "Legal", "다용도", "수동 급지", "봉투", "광학",
)


@dataclass(frozen=True)
class TableSignal:
    requirement_id: str
    chunk_id: str
    model: str
    document_id: str
    pages: tuple[int, ...]
    matched_qualifiers: tuple[str, ...]


def table_signals(analysis, chunks: Iterable) -> tuple[TableSignal, ...]:
    """Match B03 explicit model and item against existing table-row labels.

    Preserve original chunk identity; never extract or assert a numeric answer.
    Unmatched/ambiguous requirements must continue using baseline retrieval.
    """
    if analysis.fallback_required or not analysis.requested_models:
        return ()
    rows = tuple(c for c in chunks if c.chunk_type == "table_row")
    signals = []
    for req in analysis.requirements:
        if (not req.model or req.model not in analysis.requested_models
                or req.scope_kind not in {"model_specific", "inherited"}
                or not req.item or "spec_table" not in req.expected_evidence_type):
            continue
        item = _norm(req.item)
        qualifiers = tuple(q for q in _QUALIFIERS if _norm(q) in _norm(req.clause))
        for c in rows:
            if req.model not in c.applicable_models:
                continue
            # Only match the label, not an accidental occurrence in a value.
            labels = [line.partition(":")[0] for line in c.text.splitlines()
                      if ":" in line]
            if not any(item in _norm(label) for label in labels):
                continue
            text = _norm(c.text)
            matched = tuple(q for q in qualifiers if _norm(q) in text)
            if len(matched) != len(qualifiers):
                continue
            start = c.pdf_page
            end = c.pdf_page_end or start
            if type(start) is not int or type(end) is not int or not 1 <= start <= end:
                continue
            signals.append(TableSignal(req.requirement_id, c.chunk_id, req.model,
                                       c.document_id, tuple(range(start, end + 1)), matched))
    return tuple(dict.fromkeys(signals))


@dataclass(frozen=True)
class StructureRecord:
    record_id: str
    parent_chunk_id: str
    document_id: str
    content_type: str
    applicable_models: tuple[str, ...]
    item_path: tuple[str, ...]
    source_pages: tuple[int, ...]
    scope_id: str
    linked_record_ids: tuple[str, ...] = ()
    verified: bool = False


@dataclass(frozen=True)
class LinkResult:
    state: str
    records: tuple[StructureRecord, ...] = ()
    reason: str = ""

    @property
    def chunk_ids(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(r.parent_chunk_id for r in self.records))


def _valid(r: StructureRecord) -> bool:
    return bool(r.verified is True and r.record_id and r.parent_chunk_id
                and r.document_id and r.scope_id and r.applicable_models
                and r.item_path and r.source_pages
                and all(type(p) is int and p > 0 for p in r.source_pages))


def resolve_links(records: Iterable[StructureRecord], seed_ids: Iterable[str], *,
                  models: Iterable[str], item_terms: Iterable[str],
                  max_links: int = 8, max_records: int = 20) -> LinkResult:
    """Resolve explicit, verified, one-hop links within document/scope/model.

    On invalid or ambiguous relations return no additions; the caller retains
    its original baseline. No recursive traversal or guessing from proximity.

    max_links bounds outgoing edges examined; max_records bounds the unique
    records returned (seeds + links). Exceeding either falls back, never truncates.
    A linked record must be valid and stay within its root's document, scope and
    applicable models; a valid link whose models do not overlap the request
    (e.g. model B's footnote on a shared A/B row when only A is asked) is skipped.
    """
    wanted = set(models)
    terms = tuple(_norm(t) for t in item_terms if _norm(t))
    if (not wanted or not terms or type(max_links) is not int or max_links < 1
            or type(max_records) is not int or max_records < 1):
        return LinkResult("fallback", reason="unclear_request_or_budget")
    by_id = {}
    for r in records:
        if r.record_id in by_id:
            return LinkResult("fallback", reason="duplicate_record_id")
        by_id[r.record_id] = r
    seeds = tuple(dict.fromkeys(seed_ids))
    if not seeds:
        return LinkResult("fallback", reason="no_seeds")
    chosen = {}
    covered = set()
    edges = 0
    for sid in seeds:
        root = by_id.get(sid)
        if root is None:
            return LinkResult("fallback", reason="missing_seed")
        if root.content_type not in {"table_row", "figure"}:
            continue
        applies = wanted.intersection(root.applicable_models)
        path = tuple(_norm(t) for t in root.item_path)
        if not applies or not all(any(t == p for p in path) for t in terms):
            continue
        if not _valid(root):
            return LinkResult("fallback", reason="unverified_seed")
        chosen[root.record_id] = root
        if len(chosen) > max_records:
            return LinkResult("fallback", reason="record_budget")
        covered.update(applies)
        for lid in dict.fromkeys(root.linked_record_ids):
            edges += 1
            if edges > max_links:
                return LinkResult("fallback", reason="link_budget")
            target = by_id.get(lid)
            expected = "footnote" if root.content_type == "table_row" else "figure"
            if (target is None or not _valid(target) or lid == sid
                    or target.content_type != expected
                    or target.document_id != root.document_id
                    or target.scope_id != root.scope_id
                    or not set(target.applicable_models).issubset(root.applicable_models)
                    or target.linked_record_ids):
                return LinkResult("fallback", reason="invalid_or_nested_link")
            if not applies.intersection(target.applicable_models):
                continue  # valid, but belongs to another model of a shared row
            chosen[target.record_id] = target
            if len(chosen) > max_records:
                return LinkResult("fallback", reason="record_budget")
    if not chosen:
        return LinkResult("unknown", reason="no_matching_record")
    if covered != wanted:
        return LinkResult("fallback", reason="incomplete_model_coverage")
    return LinkResult("candidate", tuple(chosen.values()))
