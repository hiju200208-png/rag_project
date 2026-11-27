"""C08: offline structure validation; no retrieval or generation activation."""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

_SHA = re.compile(r"[0-9a-f]{64}")
_TYPES = {"table_cell", "figure_label", "figure_fact", "footnote", "procedure",
          "procedure_transition", "figure", "caption", "table_header"}
_RELATIONS = {
    "has_footnote": ({"table_cell", "table_row"}, {"footnote"}),
    "label_to_value": ({"figure_label"}, {"table_cell"}),
    "conditional_next_step": ({"procedure_transition"}, {"procedure"}),
    "figure_to_caption": ({"figure", "figure_fact", "figure_label"}, {"caption"}),
    "header_to_cell": ({"table_header"}, {"table_cell"}),
}


@dataclass(frozen=True)
class Span:
    pdf_page: int
    role: str
    locator: str
    bbox_pt: tuple[float, ...] | None = None


@dataclass(frozen=True)
class Record:
    record_id: str
    document_id: str
    scope_id: str
    applicable_models: tuple[str, ...]
    content_type: str
    item_path: tuple[str, ...]
    anchor_chunk_ids: tuple[str, ...]
    source_spans: tuple[Span, ...]
    source_pages: tuple[int, ...]
    evidence_text: str
    evidence_origin: str
    verified: bool
    review_status: str
    value_text: str | None = None
    unit: str | None = None
    condition_text: str | None = None
    figure_label: str | None = None
    footnote_label: str | None = None
    target_step: str | None = None
    required_relations: tuple[str, ...] = ()


@dataclass(frozen=True)
class Edge:
    from_record_id: str
    to_record_id: str
    relation_type: str
    applicable_models: tuple[str, ...]
    source_spans: tuple[Span, ...]
    verified: bool
    review_status: str
    applies_to: str | None = None


@dataclass(frozen=True)
class Bundle:
    state: str  # validated (offline only), disabled, invalid
    reason: str
    schema: str = ""
    corpus_fingerprint: str = ""
    records: tuple[Record, ...] = ()
    edges: tuple[Edge, ...] = ()
    production_enabled: bool = False  # this module never activates production


class _Invalid(ValueError):
    pass


def _require(ok: bool, reason: str) -> None:
    if not ok:
        raise _Invalid(reason)


def _text(value, field: str) -> str:
    _require(isinstance(value, str) and bool(value.strip()), "invalid_" + field)
    return value


def _optional(value, field: str) -> str | None:
    return None if value is None else _text(value, field)


def _strings(value, field: str, *, empty: bool = False) -> tuple[str, ...]:
    _require(isinstance(value, list) and (empty or bool(value)), "invalid_" + field)
    out = tuple(_text(v, field) for v in value)
    _require(len(set(out)) == len(out), "duplicate_" + field)
    return out


def _dict(value, field: str) -> dict:
    _require(isinstance(value, dict), "invalid_" + field)
    return value


def _list(value, field: str) -> list:
    _require(isinstance(value, list), "invalid_" + field)
    return value


def _sha(value, field: str) -> str:
    _require(isinstance(value, str) and bool(_SHA.fullmatch(value)), "invalid_" + field)
    return value


def _flag(value, field: str) -> bool:
    _require(type(value) is bool, "invalid_" + field)
    return value


def _page(value, maximum: int) -> int:
    _require(type(value) is int and 1 <= value <= maximum, "invalid_page")
    return value


def _pages(value, maximum: int) -> tuple[int, ...]:
    pages = tuple(_page(p, maximum) for p in _list(value, "source_pages"))
    _require(bool(pages) and tuple(sorted(set(pages))) == pages, "invalid_source_pages")
    return pages


def _spans(value, maximum: int) -> tuple[Span, ...]:
    out = []
    for raw in _list(value, "source_spans"):
        s = _dict(raw, "span")
        box = s.get("bbox_pt")
        if box is not None:
            _require(isinstance(box, list) and len(box) == 4 and all(
                type(x) in (int, float) and math.isfinite(x) for x in box), "invalid_bbox")
            _require(0 <= box[0] < box[2] and 0 <= box[1] < box[3], "invalid_bbox")
        out.append(Span(_page(s.get("pdf_page"), maximum), _text(s.get("role"), "role"),
                        _text(s.get("locator"), "locator"), None if box is None else tuple(box)))
    _require(bool(out), "missing_spans")
    return tuple(out)


def _unique_object(pairs):
    out = {}
    for k, v in pairs:
        _require(k not in out, "duplicate_json_key")
        out[k] = v
    return out


def _json(raw: bytes):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)


def _review(raw: dict) -> tuple[bool, str]:
    verified = _flag(raw.get("verified"), "verified")
    status = _text(raw.get("review_status"), "review_status")
    _require(not verified or status == "reviewed", "unreviewed_verified")
    return verified, status


def validate_bundle(raw: bytes, chunks: Sequence, *, corpus_fingerprint: str,
                    chunks_sha256: str, documents: Mapping[str, dict],
                    trusted_structure_sha256: str | None = None,
                    trusted_chunks_sha256: str | None = None,
                    trusted_corpus_fingerprint: str | None = None) -> Bundle:
    """Validate against actual loaded chunks and caller-supplied source metadata.

    All three optional trusted digests must be supplied from an independent
    manifest for v2 or day5-atomic-reviewed-v1 offline candidate eligibility.
    The expected digests must be independently authorized by the caller; they
    are not derived from the input in this loader. Draft G03 remains disabled. Document
    metadata is the trusted input; this function does not read PDF bytes.
    """
    try:
        fp = _sha(corpus_fingerprint, "corpus_fingerprint")
        chunk_sha = _sha(chunks_sha256, "chunks_sha256")
        supplied = (trusted_structure_sha256, trusted_chunks_sha256, trusted_corpus_fingerprint)
        _require(all(x is None for x in supplied) or all(x is not None for x in supplied),
                 "incomplete_trusted_manifest")
        trusted = all(x is not None for x in supplied)
        if trusted:
            _require(_sha(supplied[0], "trusted_structure_sha256") == hashlib.sha256(raw).hexdigest(),
                     "structure_sha256_mismatch")
            _require(_sha(supplied[1], "trusted_chunks_sha256") == chunk_sha, "chunks_sha256_mismatch")
            _require(_sha(supplied[2], "trusted_corpus_fingerprint") == fp, "manifest_fingerprint_mismatch")
        data = _dict(_json(raw), "bundle")
        v2 = type(data.get("version")) is int and data["version"] == 2 and "schema_version" not in data
        draft = data.get("schema_version") == "0.1-draft" and "version" not in data
        atomic = data.get("schema_version") == "day5-atomic-reviewed-v1" and "version" not in data
        _require(v2 or draft or atomic, "unsupported_schema")
        schema = "v2" if v2 else "0.1-draft" if draft else "day5-atomic-reviewed-v1"
        saved = data.get("chunks_fingerprint" if v2 else "corpus_fingerprint")
        _require(_sha(saved, "saved_fingerprint") == fp, "corpus_fingerprint_mismatch")
        if draft or atomic:
            _require(_sha(data.get("chunks_sha256"), "saved_chunks_sha256") == chunk_sha,
                     "chunks_sha256_mismatch")
            _require(not _flag(data.get("production_enabled"), "production_enabled"), "draft_activation_forbidden")
            if atomic:
                _require(data.get("semantic_approval") is True, "independent_review_required")
                _text(data.get("review_reference"), "review_reference")
            declared = _dict(data.get("documents"), "documents")
            _require(set(declared) == set(documents), "document_set_mismatch")
            for doc_id, entry in declared.items():
                entry = _dict(entry, "document")
                expected = documents[doc_id]
                _require(_sha(entry.get("sha256"), "document_sha256") == expected["sha256"]
                         and type(entry.get("pages")) is int and entry["pages"] == expected["pages"],
                         "document_metadata_mismatch")
        else:
            _list(data.get("skipped"), "skipped")
        by_chunk = {c.chunk_id: c for c in chunks}
        _require(bool(by_chunk) and len(by_chunk) == len(chunks), "invalid_chunk_ids")
        records = {}
        v2_links = {}
        for entry in _list(data.get("records"), "records"):
            r = _dict(entry, "record")
            rid = _text(r.get("record_id"), "record_id")
            _require(rid not in records, "duplicate_record_id")
            doc = _text(r.get("document_id"), "document_id")
            _require(doc in documents, "unknown_document")
            metadata = documents[doc]
            maximum = metadata["pages"]
            models = _strings(r.get("applicable_models"), "models")
            _require(set(models) <= set(metadata["target_models"]), "model_outside_document")
            ctype = _text(r.get("content_type"), "content_type")
            allowed_types = {"table_row", "footnote"} if v2 else (_TYPES | {"support_statement"} if atomic else _TYPES)
            _require(ctype in allowed_types, "invalid_content_type")
            pages = _pages(r.get("source_pages"), maximum)
            if v2:
                anchors = (_text(r.get("parent_chunk_id"), "parent_chunk_id"),)
                verified = _flag(r.get("verified"), "verified")
                status = "producer_verified" if verified else "unverified"
                audit = _dict(r.get("audit"), "audit")
                evidence = _text(audit.get("chunk_line" if ctype == "table_row" else "footnote_text"), "audit_text")
                spans = tuple(Span(p, "legacy_record", "producer audit; no bbox") for p in pages)
                origin = "existing_text"
                v2_links[rid] = _strings(r.get("linked_record_ids"), "linked_record_ids", empty=True)
                footnote = str(audit["footnote_no"]) if ctype == "footnote" and type(audit.get("footnote_no")) is int else None
                # v2 lacks independently proven cell value, unit and condition fields.
                required = ()
            else:
                anchors = _strings(r.get("anchor_chunk_ids"), "anchors", empty=True)
                verified, status = _review(r)
                if atomic:
                    _require(verified and status == "reviewed", "atomic_record_unreviewed")
                    _text(r.get("reviewer"), "reviewer")
                    _text(r.get("review_reason"), "review_reason")
                    _require(bool(anchors), "missing_anchor")
                    if ctype in {"table_cell", "figure_fact", "support_statement"}:
                        _text(r.get("value_text"), "value_text")
                spans = _spans(r.get("source_spans"), maximum)
                _require(tuple(sorted({s.pdf_page for s in spans})) == pages, "span_page_mismatch")
                evidence = _text(r.get("evidence_text"), "evidence_text")
                origin = _text(r.get("evidence_origin"), "evidence_origin")
                _require(origin in {"existing_text", "visual_only", "visual_plus_text"}, "invalid_evidence_origin")
                footnote = _optional(r.get("footnote_label"), "footnote_label")
                required = _strings(r.get("required_relations", []), "required_relations", empty=True)
                _require(all(x.partition(":")[0] in _RELATIONS for x in required), "unknown_required_relation")
            for anchor in anchors:
                _require(anchor in by_chunk, "missing_anchor")
                c = by_chunk[anchor]
                _require(c.document_id == doc, "anchor_document_mismatch")
                _require(set(models) <= set(c.applicable_models), "anchor_model_mismatch")
                if v2:
                    end = c.pdf_page_end or c.pdf_page
                    _require(all(c.pdf_page <= p <= end for p in pages), "legacy_anchor_page_mismatch")
            if atomic:
                covered = {p for a in anchors for p in pages
                           if by_chunk[a].pdf_page <= p <= (by_chunk[a].pdf_page_end or by_chunk[a].pdf_page)}
                _require(covered == set(pages), "atomic_anchor_page_mismatch")
            records[rid] = Record(rid, doc, _text(r.get("scope_id"), "scope_id"), models, ctype,
                                  _strings(r.get("item_path"), "item_path"), anchors, spans, pages,
                                  evidence, origin, verified, status,
                                  None if v2 else _optional(r.get("value_text"), "value_text"),
                                  None if v2 else _optional(r.get("unit"), "unit"),
                                  None if v2 else _optional(r.get("condition_text"), "condition_text"),
                                  None if v2 else _optional(r.get("figure_label"), "figure_label"),
                                  footnote, None if v2 else _optional(r.get("target_step"), "target_step"), required)
        edges = []
        seen = set()
        if v2:
            edge_rows = [(src, dst, None) for src, targets in v2_links.items() for dst in targets]
        else:
            edge_rows = []
            for entry in _list(data.get("edges"), "edges"):
                e = _dict(entry, "edge")
                edge_rows.append((_text(e.get("from_record_id"), "from_record_id"),
                                  _text(e.get("to_record_id"), "to_record_id"), e))
        for src, dst, e in edge_rows:
            _require(src != dst and src in records and dst in records, "invalid_edge_endpoint")
            a, b = records[src], records[dst]
            _require(a.document_id == b.document_id and a.scope_id == b.scope_id, "edge_scope_mismatch")
            rel = "has_footnote" if v2 else _text(e.get("relation_type"), "relation_type")
            _require(rel in _RELATIONS, "unknown_relation")
            start, end = _RELATIONS[rel]
            _require(a.content_type in start and b.content_type in end, "edge_type_mismatch")
            intersection = set(a.applicable_models) & set(b.applicable_models)
            if v2:
                models = tuple(sorted(intersection))
                verified = a.verified and b.verified
                status = "producer_verified" if verified else "unverified"
                spans = b.source_spans
            else:
                models = _strings(e.get("applicable_models"), "edge_models")
                verified, status = _review(e)
                if atomic:
                    _require(verified and status == "reviewed", "atomic_edge_unreviewed")
                    _text(e.get("reviewer"), "reviewer")
                    _text(e.get("review_reason"), "review_reason")
                spans = _spans(e.get("source_spans"), documents[a.document_id]["pages"])
                if atomic:
                    _require({s.pdf_page for s in spans} <= set(a.source_pages + b.source_pages),
                             "atomic_edge_page_mismatch")
            _require(bool(models) and set(models) <= intersection, "edge_model_mismatch")
            _require(not verified or (a.verified and b.verified), "edge_endpoint_unverified")
            key = (src, dst, rel, tuple(sorted(models)))
            _require(key not in seen, "duplicate_edge")
            seen.add(key)
            target = None if v2 else _optional(e.get("applies_to"), "applies_to")
            if target is not None:
                _require(rel == "has_footnote" and a.content_type == "table_cell"
                         and a.value_text is not None and target in a.value_text,
                         "invalid_footnote_application_scope")
            edges.append(Edge(src, dst, rel, models, spans, verified, status, target))
        if atomic:
            _require(bool(records), "empty_atomic_bundle")
        if draft or not trusted:
            return Bundle("disabled", "draft_schema" if draft else "trusted_manifest_required", schema, fp)
        # Only the offline engine may consume these. No runtime activation.
        return Bundle("validated", "offline_only", schema, fp, tuple(records.values()), tuple(edges))
    except (_Invalid, UnicodeError, ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        return Bundle("invalid", str(exc) if isinstance(exc, _Invalid) else "malformed_bundle")


def load_structure_bundle(path: Path, chunks_path: Path, *, documents: Mapping[str, dict],
                          trusted_structure_sha256: str | None = None,
                          trusted_chunks_sha256: str | None = None,
                          trusted_corpus_fingerprint: str | None = None) -> Bundle:
    """Read the same chunk bytes used to compute their digest and fingerprint."""
    from src.common.schemas import Chunk
    from src.retrieval.corpus import chunks_fingerprint

    try:
        raw = Path(path).read_bytes()
        chunk_bytes = Path(chunks_path).read_bytes()
        chunks = [Chunk.model_validate_json(line) for line in chunk_bytes.splitlines() if line.strip()]
        return validate_bundle(raw, chunks, corpus_fingerprint=chunks_fingerprint(chunks),
                               chunks_sha256=hashlib.sha256(chunk_bytes).hexdigest(), documents=documents,
                               trusted_structure_sha256=trusted_structure_sha256,
                               trusted_chunks_sha256=trusted_chunks_sha256,
                               trusted_corpus_fingerprint=trusted_corpus_fingerprint)
    except (OSError, ValueError, TypeError):
        return Bundle("invalid", "unreadable_or_invalid_input")
