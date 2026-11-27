"""Recover complete product-dimension rows for an explicitly scoped comparison."""
import re


_AXES = re.compile(
    r"(?:제품|본체)\s*(?:의\s*)?(?:폭|너비|가로)\s*[·,/×x와과\s]+"
    r"(?:깊이|세로)\s*[·,/×x와과및\s]+높이", re.I,
)
_SIZE_ROW = re.compile(
    r"^(?:제품\s*크기|(?:제품\s*)?크기\s*\(\s*W\s*[x×]\s*D\s*[x×]\s*H\s*\))\s*:"
    r"\s*\d+(?:\.\d+)?\s*(?:mm|cm)?\s*[x×]\s*\d+(?:\.\d+)?\s*(?:mm|cm)?"
    r"\s*[x×]\s*\d+(?:\.\d+)?\s*(?:mm|cm)\b", re.I,
)


def include_dimensions(clause, models, chunks, store, cap):
    if len(models) < 2 or len(chunks) > cap or not _AXES.search(clause):
        return chunks
    if store is None:
        from src.retrieval import runtime
        store = runtime.store()
    rows = [row for row in store.all() if row.document_id.startswith("BRO-")
            and row.chunk_type == "table_row" and _SIZE_ROW.match(row.text)]
    required = {}
    for model in models:
        matches = [row for row in rows if model in row.applicable_models]
        if len(matches) != 1:
            return chunks
        row = matches[0]
        required[row.chunk_id] = row
    present = {row.chunk_id for row in chunks}
    missing = [row for cid, row in required.items() if cid not in present]
    excess = len(chunks) + len(missing) - cap
    if excess <= 0:
        return [*chunks, *missing]
    # Preserve the leading result, other source types, and any linked footnotes.
    replaceable = [i for i in range(len(chunks) - 1, 0, -1)
                   if chunks[i].document_id.startswith("BRO-") and chunks[i].chunk_type == "table_row"
                   and chunks[i].chunk_id not in required]
    if len(replaceable) < excess:
        return chunks
    removed = set(replaceable[:excess])
    return [row for i, row in enumerate(chunks) if i not in removed] + missing
