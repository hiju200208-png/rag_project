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
    if len(models) < 2 or len(chunks) >= cap or not _AXES.search(clause):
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
    return [*chunks, *missing] if len(chunks) + len(missing) <= cap else chunks
