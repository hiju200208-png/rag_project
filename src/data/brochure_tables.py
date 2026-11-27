"""Read model-column tables and their footnotes from the verified Day-5 PDFs."""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from src.common.config import DATA_DIR
from src.common.schemas import Chunk
from src.data.day5_brochure_marketing import regions


@dataclass(frozen=True)
class Span:
    x: float
    y: float
    text: str
    size: float


MARKER = re.compile(r"\(?([ivxlcdm]+)\)?|([#^+*])")


def _marker(text):
    m = MARKER.fullmatch(text)
    return next((g for g in m.groups() if g), None) if m else None


def _join(spans):
    # Korean and Latin fonts have different bounding box tops but share a baseline.
    if not spans:
        return ""
    normal = [s for s in spans if s.size >= .8 * max(w.size for w in spans)]
    arranged = []
    for s in spans:
        parent = min(normal, key=lambda w: abs(w.y - s.y))
        if s not in normal and s.text.isdecimal() and 0 < parent.y - s.y < parent.size * .6:
            arranged.append((round(parent.y, 1), s.x, s.text.translate(str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹"))))
        else:
            arranged.append((round(s.y, 1), s.x, s.text))
    return re.sub(r"\s+([⁰¹²³⁴⁵⁶⁷⁸⁹])", r"\1", " ".join(text for _, _, text in sorted(arranged)))


def _spans(page):
    return [Span(*s["origin"], s["text"].strip(), s["size"]) for b in page.get_text("dict")["blocks"]
            for line in b.get("lines", ()) for s in line["spans"] if s["text"].strip()]


def _table(page, model_names):
    """Accept grids whose PDF drawing lines and printed model headers agree."""
    spans = _spans(page)
    header = defaultdict(list)
    for s in spans:
        labels = [m for m in model_names if m in s.text.upper()]
        if labels and all(t in model_names for t in s.text.upper().split("/")):
            header[round(s.y)].append((s.x, labels))
    header = [(y, sorted(cells)) for y, cells in header.items() if len(cells) >= 2]
    if len(header) != 1:
        return None
    header_y, heads = header[0]
    horizontal = defaultdict(list)
    vertical = []
    for d in page.get_drawings():
        if d["type"] != "s" or len(d["items"]) != 1 or d["items"][0][0] != "l":
            continue
        box = d["rect"]
        if box.height < .1 and box.width > 4:
            horizontal[round(box.y0, 1)].append((box.x0, box.x1))
        elif box.width < .1 and box.height > 1:
            vertical.append((box.x0, box.y0, box.y1))
    width = len(heads) + 1
    rows = {}
    for y, lines in horizontal.items():
        xs = sorted({round(x) for line in lines for x in line})
        if len(xs) == width + 1 and all(
            xs[i + 1] - xs[i] > 5 for i in range(width)
        ) and all(xs[i + 1] <= x < xs[i + 2] for i, (x, _) in enumerate(heads)):
            rows[y] = tuple(xs)
    if len(rows) < 3:
        return None
    grid, _ = Counter(rows.values()).most_common(1)[0]
    lines = sorted(y for y, xs in rows.items() if xs == grid and y > header_y - .5)
    if len(lines) < 3 or lines[0] - header_y > 12:
        return None
    material = []
    section = ""
    for top, bottom in zip(lines, lines[1:]):
        mid = (top + bottom) / 2
        barriers = [grid[0]] + [x for x in grid[1:-1] if any(
            abs(x - vx) <= 1 and y0 <= mid <= y1 for vx, y0, y1 in vertical)] + [grid[-1]]
        content = [s for s in spans if top < s.y <= bottom and grid[0] - .5 <= s.x < grid[-1]]
        if len(barriers) == 2:
            section = _join(content)
            continue
        if barriers[1] != grid[1]:
            continue
        label = [s for s in content if s.x < grid[1]]
        if not label:
            continue
        for left, right in zip(barriers[1:], barriers[2:]):
            values = [s for s in content if left <= s.x < right]
            models = [m for x, group in heads if left <= x < right for m in group]
            if values and models:
                material.append((section, label, values, models))
    return material, [s for s in spans if s.y > lines[-1]]


def _notes(spans):
    labels = [s for s in spans if _marker(s.text)]
    out = {}
    for s in labels:
        # Each column begins with a small marker at its own left margin.
        right = min((m.x for m in labels if m.x > s.x + 12), default=float("inf"))
        end = min((m.y for m in labels if abs(m.x - s.x) < 9 and m.y > s.y + 3), default=float("inf"))
        parts = [w for w in spans if w not in labels and s.x < w.x < right
                 and s.y - 2 <= w.y < end - 2]
        if parts:
            out[_marker(s.text)] = _join(parts)
    return out


def read_pdf(folder: Path, doc: dict) -> tuple[list[Chunk], dict[str, list[str]]]:
    import pymupdf

    path = folder / doc["file"]
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != doc["sha256"]:
        raise ValueError(f"{doc['document_id']}: unexpected PDF SHA-256")
    allowed = set(doc["models"])
    known = allowed | set(doc.get("out_of_scope_models_in_doc", ()))
    rows, notes = {}, {}
    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        if len(pdf) != doc["pages"]:
            raise ValueError(f"{doc['document_id']}: unexpected PDF page count")
        for page in pdf:
            table = _table(page, known)
            if table:
                page_no = page.number + 1
                rows[page_no], tail = table
                notes[page_no] = _notes(tail)
        marketing = list(regions(pdf, doc["document_id"], notes))
    if not rows:
        raise ValueError(f"{doc['document_id']}: no verified model table")
    chunks, links = [], {}
    serial = Counter()

    def new(page, models, section, text, kind):
        serial[page] += 1
        chunk = Chunk(chunk_id=f"{doc['document_id']}#p{page}#{serial[page]:02d}",
                      document_id=doc["document_id"], applicable_models=sorted(models), source_url=doc["url"],
                      title=doc["version"], section=section, pdf_page=page, version=doc["version"],
                      collected_at=doc["added"], chunk_type=kind, product_line=doc["product_line"], text=text)
        chunks.append(chunk)
        return chunk.chunk_id

    note_ids = {}
    def add_source(page, scope, section, text, kind, matched):
        references = []
        for p, mark, body in matched:
            key = (p, mark, tuple(sorted(scope)))
            if key not in note_ids:
                note_ids[key] = new(p, scope, f"제품 브로슈어 각주 ({mark})",
                                    f"({mark}) {body}", "footnote")
            references.append(note_ids[key])
            if p == page:
                text += f"\n[각주 {mark}] {body}"
            else:
                text += f"\n[각주 {mark}: 같은 브로슈어 PDF {p}쪽, {note_ids[key]}]"
        cid = new(page, scope, section, text, kind)
        links[cid] = references

    for page, table in rows.items():
        for section, labels, values, models in table:
            scope = allowed.intersection(models)
            if not scope:
                continue
            label = _join([s for s in labels if not _marker(s.text)])
            refs = list(dict.fromkeys(_marker(s.text) for s in labels + values if _marker(s.text)))
            matched = []
            for mark in refs:
                hits = [(p, group[mark]) for p, group in notes.items() if mark in group]
                if mark in notes[page]:
                    matched.append((page, mark, notes[page][mark]))
                elif len(hits) == 1 and abs(page - hits[0][0]) == 1:
                    matched.append((hits[0][0], mark, hits[0][1]))
            if len(matched) != len(refs) or not label:
                continue
            value = _join([s for s in values if not _marker(s.text)])
            if not value:
                continue
            # 표의 대시에는 기능의 지원 여부가 명시되지 않는다. 다음 행의 페이지 ID는 보존한다.
            if value.strip() in {"-", "–", "—"}:
                serial[page] += 1
                continue
            add_source(page, scope, "제품 브로슈어 사양표 > " + f"{section} › {label}".strip(" ›"),
                       f"{label}: {value}", "table_row", matched)
    for page, models, section, text, matched in marketing:
        if not set(models) <= allowed:
            raise ValueError(f"공식 모델 범위 불일치: {doc['document_id']}")
        add_source(page, models, section, text, "text", matched)
    if not any(c.chunk_type == "table_row" for c in chunks):
        raise ValueError(f"{doc['document_id']}: no attributable specifications")
    return chunks, links


def read_tables(folder):
    catalog = json.loads((DATA_DIR / "ops/documents.json").read_text(encoding="utf-8"))
    chunks, links = [], {}
    for doc in catalog["documents"]:
        if doc["document_id"].startswith("BRO-") and doc["allowed"]:
            items, edges = read_pdf(Path(folder), doc)
            chunks.extend(items)
            links.update(edges)
    return chunks, links

