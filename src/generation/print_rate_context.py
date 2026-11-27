"""Complete model coverage for a per-size print-rate row already in Context."""
from decimal import Decimal
import re

from src.common.model_codes import recognition


_MODEL = r"(?:MFC|HL|DCP)-[A-Z0-9]+"
_SIZE = r"(?:A[3-6]|B[45]|Letter|Legal)"
_REQUEST_SIZE = re.compile(rf"(?<![A-Za-z0-9]){_SIZE}(?![A-Za-z0-9])", re.I)
_ROW = re.compile(rf"(인쇄\s*속도(?:\s+\d+)*)\s*›\s*((단면|양면)\s*인쇄(?:\s+\d+)*)\s*"
                  rf"\(({_MODEL}(?:\s*[,/]\s*{_MODEL})*)\)\s*:\s*(.+)")
_NUM = r"\d{1,4}(?:\.\d{1,3})?"
_RATE = re.compile(rf"(?:분당\s*최대\s*({_NUM})(?:면|페이지)|최대\s*({_NUM})(?:면|페이지)/분)"
                   rf"(?:\(최대\s*({_NUM})매/분\))?\(({_SIZE}(?:\s*(?:또는|/)\s*{_SIZE})*)\s*크기\)", re.I)


def _table_row(chunk, models, mode, size, needs_sheets):
    if (getattr(chunk, "chunk_type", "") != "table_row" or not chunk.document_id.startswith("MAN-")
            or getattr(chunk, "document_type", None) != "pdf" or not chunk.section
            or chunk.pdf_page_end not in (None, chunk.pdf_page)
            or not chunk.chunk_id.startswith(f"{chunk.document_id}#p{chunk.pdf_page}#")):
        return None
    row = _ROW.fullmatch(chunk.text.strip())
    if not row or row[3] != mode:
        return None
    owners = set(re.findall(_MODEL, row[4])) & models
    if not owners or owners != set(chunk.applicable_models) & models:
        return None
    rates = list(_RATE.finditer(row[5]))
    if not rates or _RATE.sub("", row[5]).strip():
        return None
    matched = [r for r in rates if size in {s.casefold() for s in _REQUEST_SIZE.findall(r[4])}]
    if len(matched) != 1:
        return None
    rate = matched[0]
    sides = Decimal(rate[1] or rate[2])
    if sides <= 0 or (needs_sheets and not rate[3]):
        return None
    if rate[3] and (mode != "양면" or sides != 2 * Decimal(rate[3])):
        return None
    return (chunk.document_id, chunk.pdf_page, chunk.section, row[1], row[2]), owners


def include(question, models, chunks, store, cap):
    if len(models or ()) < 2 or len(chunks) > cap or "인쇄" not in question:
        return chunks
    if not re.search(r"속도|분당|/분", question) or re.search(
        r"브로슈어|가이드|복사|스캔|고속|저소음|에코|제외|대신|아닌|말고|흑백|컬러|실측|"
        r"측정\s*조건|각주|방법|용지\s*종류|평량|지원|원인|설정", question
    ):
        return chunks
    modes = set(re.findall("단면|양면", question))
    sizes = {s.casefold() for s in _REQUEST_SIZE.findall(question)}
    rec = recognition(question)
    if len(modes) != 1 or len(sizes) != 1 or not rec.safe_to_apply or list(rec.targets) != list(models):
        return chunks
    owners = set(models)
    mode, size = modes.pop(), sizes.pop()
    needs_sheets = bool(re.search(r"매수|장수|매/분|몇\s*(?:매|장)", question))
    def read(chunk):
        return _table_row(chunk, owners, mode, size, needs_sheets)

    anchors = [entry for c in chunks if (entry := read(c))]
    tables = {key for key, _ in anchors}
    if len(tables) != 1:
        return chunks
    missing = owners - set().union(*(scope for _, scope in anchors))
    if not missing:
        return chunks
    table = tables.pop()
    if store is None:
        from src.retrieval import runtime
        store = runtime.store()
    found = {model: [] for model in missing}
    for c in store.all():
        if (c.document_id, c.pdf_page, c.section) != table[:3]:
            continue
        entry = read(c)
        if entry and entry[0] == table:
            for model in missing & entry[1]:
                found[model].append(c)
    if any(len(rows) != 1 for rows in found.values()):
        return chunks
    additions = {found[m][0].chunk_id: found[m][0] for m in models if m in missing}
    overflow = max(0, len(chunks) + len(additions) - cap)
    # At capacity, only a row with the opposite print mode in this same table
    # can yield its place. Keep any other spec, condition or procedure intact.
    removable = []
    for i, c in reversed(list(enumerate(chunks))):
        if (c.document_id, c.pdf_page, c.section) != table[:3]:
            continue
        row = _ROW.fullmatch(c.text.strip())
        if row and row[1] == table[3] and row[3] != mode and c.chunk_type == "table_row":
            removable.append(i)
    if len(removable) < overflow:
        return chunks
    removed = set(removable[:overflow])
    return [*(c for i, c in enumerate(chunks) if i not in removed), *additions.values()]
