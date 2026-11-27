"""Read-only brochure layout extraction; never a verified fact or live index.

The existing manual parser assumes a different table layout. Preserve ruled
brochure cells, model columns, merged-cell geometry and all text spans instead.
Generated review material must stay local, outside Git.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

import pymupdf

_MODEL = r"(?:DCP|MFC|HL)-[A-Z0-9]+"
_HEADER = re.compile(rf"{_MODEL}(?:\s*/\s*{_MODEL})*")
_TOL = 0.75


def _box(rect):
    return tuple(float(v) for v in rect) if rect is not None else None


def _contains(outer, inner):
    return (outer[0] <= inner[0] + _TOL and outer[1] <= inner[1] + _TOL
            and outer[2] >= inner[2] - _TOL and outer[3] >= inner[3] - _TOL)


def restore_table(rows, boxes, *, target_models, excluded_models):
    """Match physical model-column intervals, not preceding nonempty values.

    Keep unrecognized/ambiguous tables and rows for review, without assigning
    guessed applicability or inferring support from a blank or symbol.
    """
    target, excluded = set(target_models), set(excluded_models)
    if not target or target & excluded:
        raise ValueError("invalid model catalog")
    if len(rows) != len(boxes) or any(len(row) != len(rects) for row, rects in zip(rows, boxes)):
        raise ValueError("table geometry differs from extracted text")
    raw = [{"row": i, "text": row, "boxes_pt": rects} for i, (row, rects) in enumerate(zip(rows, boxes))]
    headers = []
    for i, (row, rects) in enumerate(zip(rows, boxes)):
        if len(row) < 2 or (row[0] or "").strip() or rects[0] is None:
            continue
        if all(v and _HEADER.fullmatch(v.strip()) and rect is not None for v, rect in zip(row[1:], rects[1:])):
            codes = [tuple(re.findall(_MODEL, v)) for v in row[1:]]
            flat = [m for group in codes for m in group]
            if len(flat) == len(set(flat)) and set(flat) <= target | excluded and set(flat) & target:
                headers.append((i, codes))
    output = {"raw_rows": raw, "header_row": None, "columns": [], "rows": [], "state": "unresolved"}
    if len(headers) != 1:
        return output | {"reason": "no_unique_catalog_model_header"}
    header, codes = headers[0]
    hb = boxes[header]
    if any(abs(a[2] - b[0]) > _TOL for a, b in zip(hb, hb[1:])):
        return output | {"reason": "header_intervals_not_contiguous"}
    output["header_row"] = header
    columns = [{"models": list(group), "bbox_pt": rect} for group, rect in zip(codes, hb[1:])]
    output["columns"] = columns
    section = None
    all_ok = True
    for i in range(header + 1, len(rows)):
        row, rects = rows[i], boxes[i]
        label, label_box = row[0], rects[0]
        item = {"row": i, "section": section, "label": label, "label_bbox_pt": label_box,
                "cells": [], "state": "unresolved", "verified": False}
        if (label and label.strip() and label_box and abs(label_box[0]-hb[0][0]) <= _TOL
                and abs(label_box[2]-hb[-1][2]) <= _TOL and all(b is None for b in rects[1:])):
            section = label
            item.update(state="section", section=section)
            output["rows"].append(item)
            continue
        valid = bool(label and label.strip() and label_box and abs(label_box[0]-hb[0][0]) <= _TOL
                     and abs(label_box[2]-hb[0][2]) <= _TOL)
        covered = set()
        if valid:
            for value, rect in zip(row[1:], rects[1:]):
                if rect is None:
                    if value not in (None, ""):
                        valid = False
                    continue
                # Vertical spans are not guessed: match the row's full height.
                if abs(rect[1]-label_box[1]) > _TOL or abs(rect[3]-label_box[3]) > _TOL:
                    valid = False
                    continue
                hit = [j for j, col in enumerate(columns) if _contains(rect,
                       (col["bbox_pt"][0], rect[1], col["bbox_pt"][2], rect[3]))]
                if (not hit or covered.intersection(hit) or hit != list(range(hit[0],hit[-1]+1))
                        or abs(rect[0]-columns[hit[0]]["bbox_pt"][0]) > _TOL
                        or abs(rect[2]-columns[hit[-1]]["bbox_pt"][2]) > _TOL):
                    valid = False
                    continue
                covered.update(hit)
                models = [m for j in hit for m in columns[j]["models"]]
                item["cells"].append({"text": value, "bbox_pt": rect, "header_columns": hit,
                    "header_models": models, "target_models": [m for m in models if m in target],
                    "excluded_models": [m for m in models if m in excluded], "verified": False})
        if valid and covered == set(range(len(columns))):
            item["state"] = "layout_candidate"
        else:
            # Keep raw geometry above, not incomplete model-to-value mappings.
            item["cells"] = []
            all_ok = False
        output["rows"].append(item)
    output["state"] = "layout_candidate" if all_ok and any(r["state"] == "layout_candidate" for r in output["rows"]) else "unresolved"
    return output


def extract_document(path: Path, meta: dict):
    """Hash-check bytes before extracting; retain original page and span metadata."""
    if meta.get("kind") != "brochure" or not meta["document_id"].startswith("BRO-"):
        raise ValueError("only brochure candidates are allowed")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != meta["sha256"] or ("bytes" in meta and len(raw) != meta["bytes"]):
        raise ValueError("source hash or byte length mismatch")
    pages = []
    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        if pdf.page_count != meta["pages"]:
            raise ValueError("source page count mismatch")
        for page in pdf:
            spans = []
            for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]:
                for line in block.get("lines", []):
                    for span in line["spans"]:
                        spans.append({k: span[k] for k in ("text", "bbox", "origin", "size", "font", "flags")})
            tables = []
            for table in page.find_tables().tables:
                rows = table.extract()
                boxes = [[_box(rect) for rect in row.cells] for row in table.rows]
                result = restore_table(rows, boxes, target_models=meta["target_models"],
                                       excluded_models=meta.get("out_of_scope_models", []))
                tables.append(result | {"bbox_pt": _box(table.bbox)})
            pages.append({"pdf_page": page.number+1, "bbox_pt": _box(page.rect), "spans": spans,
                          "tables": tables})
    return {"document_id": meta["document_id"], "source_sha256": meta["sha256"], "pages": pages,
            "verified": False, "production_enabled": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--metadata", type=Path, required=True)
    parser.add_argument("--raw-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="Local private review file; must not exist")
    args = parser.parse_args()
    catalog = json.loads(args.metadata.read_bytes())["documents"]
    docs = [d for d in catalog if d.get("kind") == "brochure"]
    if len(docs) != 2 or len({d["document_id"] for d in docs}) != 2:
        raise ValueError("expected two unique brochure documents")
    result = {"schema": "day5-brochure-layout-draft", "production_enabled": False,
              "documents": [extract_document(args.raw_dir / Path(d["local_file"]).name, d) for d in docs]}
    # Never overwrite a prior review or an existing corpus.
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print(json.dumps({"documents": len(result["documents"]), "state": "layout_candidate_only"}))


if __name__ == "__main__":
    main()
