"""Conservative prompt-budget observations, not a provider token meter."""
from __future__ import annotations

def measure(prompt, chunk_count, *, target=4000, phase="prepared", actual=None):
    # UTF-8 bytes are always available and conservative for BPE text, but
    # neither bytes nor an approximate tokenizer measures provider overhead.
    # Avoid downloads or lazy tokenizer initialization in the request path.
    byte_count = len(prompt.encode("utf-8"))
    return {"phase": phase, "chunk_count": chunk_count, "target_tokens": target,
            "utf8_bytes": byte_count, "estimated_tokens": None,
            "actual_sdk_tokens": actual, "budget_status": ("unmeasured" if actual is None else
                "within_target" if actual <= target else "over_target"),
            "byte_proxy_above_target": byte_count > target}


def deduplicate(chunks):
    seen = set(); result = []
    for c in chunks:
        key = (c.document_id, c.pdf_page, c.pdf_page_end, c.section, c.source_url,
               tuple(sorted(c.applicable_models)), c.chunk_type, c.text, c.version)
        if key not in seen:
            seen.add(key); result.append(c)
    return tuple(result)
