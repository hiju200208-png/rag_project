"""Resolve a ranked manual message-table continuation using two printed cross-references."""
import re
from collections import defaultdict


_DISPLAY = re.compile(r"\[([^\[\]\n]+)\]")
_HEADER = re.compile(r"^(?:\[[^\[\]\n]+\]\s*)+(?=:)")
_REFERENCE = re.compile(r"→\s*관련 정보:\s*")


def _display_matches(display, header):
    words = re.findall(r"[가-힣]{2,}|[a-zA-Z]{2,}", display.casefold())
    numbers = set(re.findall(r"\d+", display))
    return (any(word in header.casefold() for word in words)
            and numbers <= set(re.findall(r"\d+", header)))


def _title(chunk):
    return (chunk.section or "").partition(" › ")[0].rsplit(" > ", 1)[-1].strip()


def extend(question, models, ranked, chunks, store, cap):
    """Append a unique continuation with the same LCD header and the same linked remedy."""
    displays = _DISPLAY.findall(question)
    if (len(models) != 1 or len(displays) != 1 or not ranked or len(chunks) >= cap
            or not re.search(r"원인|이유", question) or not re.search(r"표시|화면|LCD|뜨|떠|떴", question)):
        return chunks
    model = models[0]
    # References must occur together in one selected diagnosis row, not across
    # different problems in the same chunk. OCR joins the next sentence after a link.
    anchors = [(c.document_id, refs) for c in chunks if c.document_id.startswith("MAN-")
               and c.chunk_type == "table_row" and model in c.applicable_models
               for line in c.text.splitlines() if len(refs := _REFERENCE.split(line)[1:]) >= 2]
    if not anchors:
        return chunks
    corpus = store.all()
    titles = defaultdict(set)
    for c in corpus:
        if model in c.applicable_models and (title := _title(c)):
            titles[c.document_id].add(title)
    references = []
    for doc, refs in anchors:
        resolved = {max((t for t in titles[doc] if r.strip() == t or r.startswith(t + " ")),
                        key=len, default="") for r in refs}
        references.append((doc, resolved - {""}))
    matches = {}
    for seed in ranked[:20]:
        if seed.chunk_type != "table_row" or model not in seed.applicable_models:
            continue
        section = _title(seed)
        if "메시지" not in section:
            continue
        remedies = {ref for doc, refs in references if doc == seed.document_id and section in refs
                    for ref in refs if ref != section}
        if not remedies:
            continue
        headers = {m[0].strip() for line in seed.text.splitlines() if (m := _HEADER.match(line))
                   and _display_matches(displays[0], m[0])}
        if not headers:
            continue
        for row in corpus:
            if (row.document_id != seed.document_id or row.section != seed.section
                    or row.pdf_page != seed.pdf_page + 1 or row.chunk_type != "table_row"
                    or model not in row.applicable_models):
                continue
            for line in row.text.splitlines():
                header = _HEADER.match(line)
                refs = _REFERENCE.split(line)
                if header and header[0].strip() in headers and len(refs) == 2:
                    target = refs[1].strip()
                    if target in remedies:
                        matches[(header[0].strip(), target, row.chunk_id)] = row
    if len(matches) != 1:
        return chunks
    row = next(iter(matches.values()))
    return chunks if any(c.chunk_id == row.chunk_id for c in chunks) else [*chunks, row]
