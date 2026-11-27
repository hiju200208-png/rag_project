"""Offline brochure cell/footnote review material, not approved atomic facts."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

_MARK = re.compile(r"^\s*(\([ivx]+\)|[ivx]+(?=\s|$)|\*{1,2}|[#^+])(?=\s|$|\()", re.I)
_ROMAN = re.compile(r"\(([ivx]+)\)", re.I)
_UNIT = re.compile(r"(?<=\d)\s*(?:g/m[²2]|g/㎡|ipm|ppm|cpm|dpi|kbps|bps|GHz|MHz|MB|GB|mm|cm|kg|dB(?:\(A\))?|W|V|초|매|페이지|%)(?![A-Za-z0-9])", re.I)
_QUAL = re.compile(r"최대|최소|약\s*(?=\d)|권장|미만|이상|이하|전용|일부|추정|보증|지원하지 않음|미지원")


def _label(text):
    return text.strip().strip("()").casefold()


def _inside(point, rect):
    return rect[0] <= point[0] < rect[2] and rect[1] <= point[1] < rect[3]


def _span_ids(page, rect):
    if not rect:
        return []
    return [i for i, s in enumerate(page["spans"])
            if _inside(((s["bbox"][0]+s["bbox"][2])/2, (s["bbox"][1]+s["bbox"][3])/2), rect)]


def _source(page, ids):
    return [{"pdf_page": page["pdf_page"], "span_index": i, "bbox_pt": page["spans"][i]["bbox"],
             "text": page["spans"][i]["text"]} for i in ids]


def extract_notes(page, region):
    """Explicitly selected footnote column; preserve all continuation spans.

    The local reviewer chooses the region and scope, not the answer or value.
    Baseline grouping handles smaller raised markers and same-line fragments.
    Duplicate/empty definitions, overlapping or unassigned text fail closed.
    """
    rect = region["bbox_pt"]
    if len(rect) != 4 or not rect[0] < rect[2] or not rect[1] < rect[3]:
        raise ValueError("invalid note region")
    spans = page["spans"]
    ids = [i for i, s in enumerate(spans) if _inside(s["origin"], rect)]
    ids.sort(key=lambda i: (spans[i]["origin"][1], spans[i]["origin"][0], i))
    markers = [(i, _MARK.match(spans[i]["text"])) for i in ids
               if abs(spans[i]["origin"][0]-region["marker_x"]) <= 1.5]
    markers = [(i, m) for i, m in markers if m]
    if not markers or len({_label(m[1]) for _, m in markers}) != len(markers):
        raise ValueError("missing or duplicate note markers")
    notes = []
    buckets = {i: [] for i, _ in markers}
    marker_ids = set(buckets)
    for i in ids:
        if i in marker_ids:
            buckets[i].append(i)
            continue
        possible = [j for j, _ in markers if spans[j]["origin"][1] <= spans[i]["origin"][1]+0.5]
        if not possible:
            if spans[i]["text"].strip():
                raise ValueError("unassigned text before first note")
            continue
        buckets[possible[-1]].append(i)
    for i, m in markers:
        lines = []
        current_y = None
        for j in buckets[i]:
            s = spans[j]
            text = s["text"][m.end():] if j == i else s["text"]
            if j == i and not text.strip():
                continue
            y = s["origin"][1]
            if current_y is None or abs(y-current_y) > 0.8:
                lines.append(text)
                current_y = y
            else:
                lines[-1] += text
        body = "\n".join(line.strip() for line in lines if line.strip())
        if not body:
            raise ValueError("empty footnote definition")
        notes.append({"label": _label(m[1]), "text": body, "pdf_page": page["pdf_page"],
                      "source_spans": _source(page, buckets[i]), "verified": False})
    return notes


def _references(page, ids, raw):
    spans = page["spans"]
    biggest = max((spans[i]["size"] for i in ids), default=0)
    markers = []
    for i in ids:
        s = spans[i]
        m = _MARK.fullmatch(s["text"].strip())
        if m and s["size"] < biggest * 0.85:
            markers.append(_label(m[1]))
    # Parenthesized roman tokens are explicit textual references, not inferred
    # from a number or unit exponent. Association still needs review.
    return list(dict.fromkeys([*markers, *(_label(x) for x in _ROMAN.findall(raw))]))


def build_draft(layout, regions):
    """One review entry per target model/cell, not one verified fact per value."""
    if layout.get("schema") != "day5-brochure-layout-draft" or layout.get("production_enabled") is not False:
        raise ValueError("expected inactive layout draft")
    documents = layout["documents"]
    if len({d["document_id"] for d in documents}) != len(documents):
        raise ValueError("duplicate document")
    if set(regions) - {d["document_id"] for d in documents}:
        raise ValueError("unknown region document")
    notes, cells, coverage_gaps = [], [], []
    for doc in documents:
        did = doc["document_id"]
        pages = {p["pdf_page"]: p for p in doc["pages"]}
        scopes, seen_spans = {}, set()
        for region in regions.get(did, []):
            scope = region["scope"]
            table_pages = tuple(region["table_pages"])
            if not set(table_pages) <= set(pages):
                raise ValueError("unknown scope page")
            old = scopes.setdefault(scope, {"pages": table_pages, "notes": {}})
            if old["pages"] != table_pages:
                raise ValueError("inconsistent note scope")
            for note in extract_notes(pages[region["pdf_page"]], region):
                label = note["label"]
                spans = {(s["pdf_page"],s["span_index"]) for s in note["source_spans"]}
                if label in old["notes"] or spans & seen_spans:
                    raise ValueError("duplicate definition or overlapping note regions")
                seen_spans.update(spans)
                nid = f"{did}:{scope}:note:{label}"
                old["notes"][label] = nid
                notes.append(note | {"note_id": nid, "document_id": did, "scope": scope})
        for page in pages.values():
            pno = page["pdf_page"]
            matching = [s for s in scopes.values() if pno in s["pages"]]
            if len(matching)>1:
                raise ValueError("ambiguous table note scope")
            note_ids = matching[0]["notes"] if matching else {}
            for ti, table in enumerate(page["tables"]):
                # A uniquely mapped header may contain both valid and failed rows.
                # Keep valid rows for review, but explicitly enumerate gaps.
                if table["state"] != "layout_candidate" and not table.get("columns"):
                    continue
                for row in table["rows"]:
                    if row["state"] == "unresolved":
                        coverage_gaps.append({"gap_id": f"{did}:p{pno}:t{ti}:r{row['row']}",
                                              "document_id": did, "pdf_page": pno,
                                              "row": row["row"], "reason": "unresolved_geometry"})
                        continue
                    if row["state"] != "layout_candidate":
                        continue
                    label = row["label"] or ""
                    lids = _span_ids(page,row["label_bbox_pt"])
                    for ci, cell in enumerate(row["cells"]):
                        raw = cell["text"] or ""
                        vids = _span_ids(page,cell["bbox_pt"])
                        refs = list(dict.fromkeys([*_references(page,lids,label), *_references(page,vids,raw)]))
                        gaps = [r for r in refs if r not in note_ids]
                        for model in cell["target_models"]:
                            cells.append({"candidate_id": f"{did}:p{pno}:t{ti}:r{row['row']}:c{ci}:{model}",
                                "document_id": did, "pdf_page": pno, "model": model,
                                "item_path_raw": [x for x in (row["section"],label) if x],
                                "value_text_raw": cell["text"], "header_models": cell["header_models"],
                                "unit_hints": list(dict.fromkeys(m.group().strip() for m in _UNIT.finditer(raw))),
                                "qualifier_hints": list(dict.fromkeys(m.group().strip() for m in _QUAL.finditer(label+" "+raw))),
                                "notation": "blank" if not raw.strip() else "symbol" if raw.strip() in {"-","–","—","X","O","✓","×"} else "text",
                                "source_spans": _source(page,list(dict.fromkeys([*lids,*vids]))),
                                "note_labels": refs, "candidate_note_ids": [note_ids[r] for r in refs if r in note_ids],
                                "unresolved_note_labels": gaps, "review_status": "pending",
                                "verified": False, "production_enabled": False})
    if len({c["candidate_id"] for c in cells}) != len(cells):
        raise ValueError("duplicate cell candidate")
    return {"schema":"day5-brochure-fact-review-draft", "production_enabled":False,
            "source_hashes": {d["document_id"]:d["source_sha256"] for d in documents},
            "notes":notes,"cells":cells,"coverage_gaps":coverage_gaps}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--layout",type=Path,required=True)
    p.add_argument("--regions",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    raw=args.layout.read_bytes()
    result=build_draft(json.loads(raw),json.loads(args.regions.read_bytes()))
    result["layout_sha256"]=hashlib.sha256(raw).hexdigest()
    with args.output.open("x",encoding="utf-8") as f:
        json.dump(result,f,ensure_ascii=False,indent=2)
    print(json.dumps({"cells":len(result["cells"]),"notes":len(result["notes"]),
                      "pending":len(result["cells"]),"production_enabled":False}))


if __name__ == "__main__":
    main()
