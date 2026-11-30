"""Keep model-specific LCD table evidence for explicit troubleshooting requests."""
import re
from collections import defaultdict


_DISPLAY = re.compile(r"\[([^\[\]\n]+)\]")
_HEADER = re.compile(r"^(?:\[[^\[\]\n]+\]\s*)+(?=:)")
_REFERENCE = re.compile(r"→\s*관련 정보:\s*")
_QUOTED = re.compile(r'''\[([^\[\]\n]+)\]|"([^"\n]+)"|'([^'\n]+)'|“([^”\n]+)”|‘([^’\n]+)’''')
_PRINTED_HEAD = re.compile(r"^((?:\[[^\[\]\n]+\]\s*)+)\s*[:›]")


def _label_key(text):
    return "".join(text.casefold().split()).rstrip(".!?")


def _printed_labels(line):
    header = _PRINTED_HEAD.match(line)
    if not header:
        return
    for label in _DISPLAY.findall(header[1]):
        yield _label_key(label)
        bilingual = re.fullmatch(r"([^()]+?)\s*\(([^()]+)\)", label)
        if bilingual:
            yield from (_label_key(part) for part in bilingual.groups())


def _excerpt_named_rows(chunk, labels):
    """Project a complete, independently labelled error table onto its quoted display."""
    lines = chunk.text.splitlines()
    if (len(lines) < 3 or not lines[0].startswith("오류 메시지")
            or not all(_PRINTED_HEAD.match(line) for line in lines[1:])):
        return chunk
    selected = [line for line in lines[1:] if labels.intersection(_printed_labels(line))]
    if (not selected or len(selected) == len(lines) - 1
            or any(re.search(r"위와 같|위의 (?:행|항목)|상동|앞의 (?:행|항목)", line) for line in selected)):
        return chunk
    return chunk.model_copy(update={"text": "\n".join([lines[0], *selected])})


def _include_named_message(question, models, ranked, chunks, cap):
    """Retain a ranked table row when the user quotes its actual display label."""
    if (len(models) != 1 or len(chunks) >= cap
            or not re.search(r"메시지|메세지|오류|에러|화면|표시|액정|LCD|경고", question, re.I)
            or re.search(r"아니라|말고|제외|무관|아닌", question)):
        return chunks
    labels = {_label_key(m[m.lastindex]) for m in _QUOTED.finditer(question)}
    if len(labels) != 1:
        return chunks
    matches = {
        c.chunk_id: c for c in ranked[:20]
        if (c.document_id.startswith("MAN-") and c.chunk_type == "table_row"
            and models[0] in c.applicable_models and "오류" in (c.section or "") and "메시지" in (c.section or "")
            and any(label in labels for line in c.text.splitlines() for label in _printed_labels(line)))
    }
    if len(matches) != 1 or any(c.chunk_id in matches for c in chunks):
        return chunks
    return [*chunks, _excerpt_named_rows(next(iter(matches.values())), labels)]


def _display_matches(display, header):
    words = re.findall(r"[가-힣]{2,}|[a-zA-Z]{2,}", display.casefold())
    numbers = set(re.findall(r"\d+", display))
    return (any(word in header.casefold() for word in words)
            and numbers <= set(re.findall(r"\d+", header)))


def _title(chunk):
    return (chunk.section or "").partition(" › ")[0].rsplit(" > ", 1)[-1].strip()


def extend(question, models, ranked, chunks, store, cap):
    chunks = _include_continuation(question, models, ranked, chunks, store, cap)
    return _include_named_message(question, models, ranked, chunks, cap)


def _include_continuation(question, models, ranked, chunks, store, cap):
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
