"""Complete a selected measurement row or its numbered note using the original PDF relation."""
from __future__ import annotations

import json
import re
from functools import lru_cache

from src.common.config import DATA_DIR
from src.retrieval.corpus import ChunkStore, chunks_fingerprint
from src.retrieval.lexical_coverage import _valid
from src.retrieval.reviewed_structure import verified_same_page_footnote
from src.retrieval.tokenizer import tokenize


_PATH = DATA_DIR / "structure" / "footnote_records.json"
_CONDITION = re.compile(r"조건|측정|각주|시험")


@lru_cache(maxsize=2)
def _pairs(store, path):
    try:
        data = json.loads(path.read_bytes())
        if data["version"] != 2 or data["chunks_fingerprint"] != chunks_fingerprint(store.all()):
            return ()
        records = {r["record_id"]: r for r in data["records"]}
        if len(records) != len(data["records"]):
            return ()
        pairs = []
        for root in records.values():
            if not verified_same_page_footnote(root, records) or len(root["linked_record_ids"]) != 1:
                continue
            linked = records[root["linked_record_ids"][0]]
            row_id, note_id = root["parent_chunk_id"], linked["parent_chunk_id"]
            if row_id not in store or note_id not in store:
                continue
            row, note = store.get(row_id), store.get(note_id)
            owners = set(root["applicable_models"])
            marker = linked["audit"]["footnote_no"]
            body = linked["audit"]["footnote_text"]
            line = root["audit"]["chunk_line"]
            if (not row.document_id.startswith("MAN-") or root["document_id"] != row.document_id
                    or note.document_id != row.document_id or note.chunk_type not in {"text", "footnote"}
                    or row.pdf_page != note.pdf_page or [row.pdf_page] != root["source_pages"]
                    or row.chunk_type != "table_row" or row.section != note.section
                    or not owners <= set(row.applicable_models) & set(note.applicable_models)
                    or line not in row.text.splitlines() or f"{marker} {body}" not in note.text):
                continue
            path_parts = root.get("item_path")
            if not isinstance(path_parts, list) or not path_parts or not isinstance(path_parts[-1], str):
                continue
            label = path_parts[-1]
            terms = frozenset(t for t in tokenize(label) if _valid(t))
            if len(terms) >= 2:
                pairs.append((row, note, owners, terms, line, body))
        return tuple(pairs)
    except (OSError, KeyError, TypeError, ValueError, AttributeError, IndexError):
        return ()


def note_for_line(store, model, row, line):
    """Return the verified printed note for this exact model, edition and table line."""
    if not isinstance(store, ChunkStore):
        return None
    matches = [(note, body) for source, note, owners, _, source_line, body in _pairs(store, _PATH)
               if source == row and model in owners and line == source_line
               and (note.version, note.source_url) == (row.version, row.source_url)]
    return matches[0] if len(matches) == 1 else None


def extend(question, models, chunks, *, store, cap):
    if (len(chunks) >= cap or not models or not _CONDITION.search(question)
            or not isinstance(store, ChunkStore)):
        return chunks
    terms = set(tokenize(question))
    present = {c.chunk_id for c in chunks}
    wanted = set(models)
    additions = {}
    for row, note, owners, label, _, _ in _pairs(store, _PATH):
        if wanted <= owners and label <= terms and (row.chunk_id in present or note.chunk_id in present):
            for other in (row, note):
                if other.chunk_id not in present:
                    additions[other.chunk_id] = other
    if not additions or len(chunks) + len(additions) > cap:
        return chunks
    return [*chunks, *additions.values()]
