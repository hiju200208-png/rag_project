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
            if (root is None or document not in source_hashes
                    or entry["pdf_sha256"] != source_hashes[document]
                    or root["audit"]["problems"] != _UNCERTAIN_CONTINUATION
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
