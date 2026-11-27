"""Offline source-candidate quarantine for explicitly marked derived observations.

Keep the original indexed export intact. This is not a general semantic detector,
not a rule that all '-' source cells mean unsupported, and not a live switch.
"""
from __future__ import annotations

def is_quarantined_observation(chunk) -> bool:
    # The section is emitted by #118's _unmarked_rows; identify provenance,
    # not a question ID, product code, chunk ID or literal numeric answer.
    return (chunk.document_id.startswith("BRO-")
            and getattr(chunk,"section",None) == "제품 브로슈어 사양표 > '-' 표시 항목")

def quarantined_ids(store, ids):
    return {cid for cid in ids if is_quarantined_observation(store.get(cid))}
