"""Offline approval of specific source relations, independent of evaluation labels."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import fields

from src.retrieval.context_packing import PackRequirement
from src.retrieval.structure import LinkResult, StructureRecord, resolve_links

_FIELDS = {f.name for f in fields(StructureRecord)}
_UNCERTAIN_CONTINUATION = ["next_page_not_continuation"]


def record_digest(record: dict) -> str:
    encoded = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def _reviewable_verified_footnote(root: dict, rows: dict) -> bool:
    """Only explicitly reviewed, same-page, complete producer-verified notes.

    An automatic producer verdict is not an approval. This narrow rule is used
    only for an independently pinned review entry with exact record digests.
    """
    audit = root.get("audit", {})
    markers = audit.get("markers", [])
    links = root.get("linked_record_ids", [])
    models = set(root.get("applicable_models", []))
    if (root.get("content_type") != "table_row" or root.get("verified") is not True
            or audit.get("problems") != [] or not models or not markers or not links
            or not all(type(n) is int and n > 0 for n in markers)
            or len(set(links)) != len(links) or len(root.get("source_pages", [])) != 1):
        return False
    numbers = []
    for lid in links:
        target = rows.get(lid, {})
        number = target.get("audit", {}).get("footnote_no")
        if (target.get("content_type") != "footnote" or target.get("verified") is not True
                or target.get("document_id") != root.get("document_id")
                or not root.get("scope_id") or target.get("scope_id") != root.get("scope_id")
                or set(target.get("applicable_models", [])) != models
                or target.get("source_pages") != root.get("source_pages")
                or target.get("linked_record_ids") != []
                or type(number) is not int or number not in markers
                or not target.get("audit", {}).get("footnote_text")):
            return False
        numbers.append(number)
    return len(numbers) == len(set(numbers)) and set(numbers) == set(markers)


def reviewed_records(data: dict, review: dict | None, source_hashes: dict) -> tuple[StructureRecord, ...]:
    rows = {r["record_id"]: r for r in data["records"]}
    if len(rows) != len(data["records"]):
        raise ValueError("duplicate Structure Record ID")
    approved = set()
    if review is not None:
        if (review.get("version") != 1
                or review.get("corpus_fingerprint") != data["chunks_fingerprint"]):
            raise ValueError("review is for a different corpus")
        for entry in review["relations"]:
            root = rows.get(entry["root"])
            document = root["document_id"] if root else None
            kind = entry.get("kind", "manual_continuation")
            eligible = bool(root and (
                (kind == "manual_continuation" and root["audit"]["problems"] == _UNCERTAIN_CONTINUATION)
                or (kind == "verified_same_page_footnote" and isinstance(entry.get("review"), str)
                    and entry["review"].strip() and _reviewable_verified_footnote(root, rows))))
            if (not eligible or document not in source_hashes
                    or entry["pdf_sha256"] != source_hashes[document]
                    or not root["linked_record_ids"]
                    or set(entry["records"]) != {root["record_id"], *root["linked_record_ids"]}
                    or any(cid not in rows or record_digest(rows[cid]) != digest
                           for cid, digest in entry["records"].items())):
                raise ValueError("reviewed relation provenance mismatch")
            approved.add(root["record_id"])
    return tuple(StructureRecord(**({k: v for k, v in row.items() if k in _FIELDS}
                                    | {"verified": row["verified"] or rid in approved}))
                 for rid, row in rows.items())


def _compact(text: str) -> str:
    return "".join(text.casefold().split())


def _condition_path(requirement: PackRequirement, path: tuple[str, ...]) -> str | None:
    """Bind an item and every specific condition within the same reviewed row path."""
    item = _compact(requirement.item or "")
    exact = next((segment for segment in path if _compact(segment) == item), None)
    if not requirement.conditions:
        return exact
    conditions = tuple(_compact(c) for c in requirement.conditions if c not in {"때", "때는", "때에"})
    if not conditions:
        return None
    if "저소음" in conditions and not (set(conditions) & {"인쇄", "복사"}):
        return None
    base = next((segment for segment in path
                 if _compact(re.sub(r"\s*\([^()]+\)\s*$", "", segment)) == item), None)
    if not base:
        return None
    # Row qualifiers are delimited in the PDF table; a fragment of an unrelated
    # term does not establish applicability.
    qualifiers = " ".join(segment for segment in path[path.index(base):] if segment != base)
    words = set(re.findall(r"[가-힣]+|[A-Za-z0-9]+", qualifiers.casefold()))
    return base if set(conditions) <= words else None


def resolve_conditional(requirements, records, ranked, reviewed_root_ids, *,
                        max_external_chunks: int = 0) -> tuple[LinkResult, tuple[PackRequirement, ...]]:
    """Resolve unique in-pool roots; explicit reviewed links may opt into bounded expansion.

    Default is unchanged. An external target is not a retrieval hit and must be
    checked against the trusted corpus by the caller before packing.
    """
    if type(max_external_chunks) is not int or max_external_chunks < 0:
        raise ValueError("invalid external evidence budget")
    ranked = set(ranked)
    external = set()
    selected = {}
    proved = []
    for req in requirements:
        matches = [(row, term) for row in records
                   if row.content_type == "table_row" and row.parent_chunk_id in ranked
                   and req.model in row.applicable_models
                   and (term := _condition_path(req, tuple(row.item_path)))]
        if len(matches) != 1:
            return LinkResult("fallback", reason="condition_or_item_unverified"), ()
        root, term = matches[0]
        if root.record_id not in reviewed_root_ids:
            return LinkResult("fallback", reason="condition_relation_not_reviewed"), ()
        linked = resolve_links(records, (root.record_id,), models=(req.model,), item_terms=(term,))
        if linked.state != "candidate":
            return linked, ()
        external.update(set(linked.chunk_ids) - ranked)
        if len(external) > max_external_chunks:
            return LinkResult("fallback", reason="required_group_incomplete_in_pool" if not max_external_chunks
                              else "external_evidence_budget"), ()
        selected.update((row.record_id, row) for row in linked.records)
        if len(selected) > 20:
            return LinkResult("fallback", reason="combined_record_budget"), ()
        proved.append(PackRequirement(req.model, term))
    return LinkResult("candidate", tuple(selected.values())), tuple(proved)
