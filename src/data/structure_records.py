"""B08(#60) 구조 레코드 만들기: 표 행 → 각주 연결을 PDF 원문에서 추출하고 원문 대조로 검증한다.

입구: python -m src.data.structure_records          → data/structure/footnote_records.json
      python -m src.data.structure_records --check  → 저장된 레코드가 현재 청크와 맞는지만 확인 (파일을 쓰지 않음)

원문 근거 (추정하지 않는 것):
- 표 칸 안 각주 표시는 PyMuPDF 글자 조각의 **위첨자 플래그**(flags & 1)인 숫자만 쓴다. 값 뒤 숫자를 짐작하지 않는다.
- 각주 목록은 표 아래 왼쪽 여백(x < 60)의 작은 번호(6~7pt) + 같은 줄 본문(8pt)이다.
- 표 행은 그 행 **뒤에 처음 나오는 각주 목록**(같은 쪽, 없으면 바로 다음 쪽 첫 목록)에 연결한다. 쪽·번호 인접만으로 다른 표의 각주를 붙이지 않는다.
- verified=True 조건: 위첨자 확인 · 각주 번호가 그 목록에 있음 · 표 칸 글자가 청크의 표 행 한 줄에 순서대로 유일하게 대응 · 각주 글이 각주 청크에 있음.
  하나라도 어긋나면 verified=False와 사유(reason)를 남긴다 (#60 resolve_links는 미검증 레코드를 쓰지 않고 기존 검색으로 돌아간다).
- 각주가 "MFC-T930DW/MFC-T935DW만 해당"처럼 모델을 좁히면 그 모델만 적용 모델로 둔다 (행의 적용 모델과 교집합).

레코드 필드는 #60 src/retrieval/structure.py의 StructureRecord와 같다. audit 필드는 사람 확인용 (원문 칸 글자 · 각주 글 · 위치).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

from src.common.config import CHUNKS_PATH, ROOT, metadata
from src.data.model_tagger import models_in

OUT_PATH = ROOT / "data" / "structure" / "footnote_records.json"
FOOT_NUM_MAX_X = 60     # 각주 번호는 왼쪽 여백 (표 칸은 x ≥ 56이지만 각주 번호 글자는 6~7pt)
FOOT_NUM_SIZE = (5.5, 7.2)
SUP_SIZE_MAX = 8.5
ONLY_RE = re.compile(r"(?:만\s*해당|전용)")


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def _page_items(page) -> tuple[list[dict], list[dict]]:
    """(위첨자 표시가 붙은 표 칸 줄, 각주 목록 줄) — 둘 다 y 순서."""
    marked, notes = [], []
    lines = []
    for block in page.get_text("dict")["blocks"]:
        for ln in block.get("lines", []):
            spans = [s for s in ln["spans"] if s["text"].strip()]
            if spans:
                lines.append(spans)
    for spans in lines:
        sup = [s for s in spans if s["flags"] & 1 and s["size"] <= SUP_SIZE_MAX and re.fullmatch(r"[\d\s,]+", s["text"])]
        if sup:
            body = "".join(s["text"] for s in spans if s not in sup).strip()
            nums = [int(n) for s in sup for n in re.findall(r"\d+", s["text"])]
            if body:
                marked.append({"y": spans[0]["bbox"][1], "x": spans[0]["bbox"][0], "cell": body, "markers": nums})
            continue
        first = spans[0]
        if (first["bbox"][0] < FOOT_NUM_MAX_X and FOOT_NUM_SIZE[0] <= first["size"] <= FOOT_NUM_SIZE[1]
                and re.fullmatch(r"\d+", first["text"].strip())):
            notes.append({"y": first["bbox"][1], "n": int(first["text"].strip()),
                          "text": "".join(s["text"] for s in spans[1:]).strip()})
    # 번호와 본문이 다른 줄로 잡힌 경우: 같은 y(±3)의 8pt 본문을 붙인다
    for spans in lines:
        s0 = spans[0]
        if 7.5 <= s0["size"] <= 8.6 and s0["bbox"][0] >= FOOT_NUM_MAX_X:
            for n in notes:
                if not n["text"] and abs(n["y"] - s0["bbox"][1]) < 3:
                    n["text"] = "".join(s["text"] for s in spans).strip()
    # 여러 줄 각주: 다음 번호 전까지 같은 x의 8pt 줄을 이어 붙인다
    notes.sort(key=lambda n: n["y"])
    for spans in lines:
        s0 = spans[0]
        if not (7.5 <= s0["size"] <= 8.6 and s0["bbox"][0] >= FOOT_NUM_MAX_X):
            continue
        y = s0["bbox"][1]
        prev = [n for n in notes if n["y"] < y - 3]
        if prev and all(abs(n["y"] - y) >= 3 for n in notes):
            nxt = [n for n in notes if n["y"] > y]
            if not nxt or nxt[0]["y"] > y:
                cand = prev[-1]
                if y - cand["y"] < 40 and (not nxt or y < nxt[0]["y"]):
                    cand["text"] = (cand["text"] + " " + "".join(s["text"] for s in spans).strip()).strip()
    return sorted(marked, key=lambda m: m["y"]), notes


def _blocks(notes: list[dict]) -> list[list[dict]]:
    """각주 목록 묶음: 번호가 1부터 다시 시작하면 새 목록."""
    out: list[list[dict]] = []
    for n in notes:
        if not out or n["n"] == 1 or n["y"] - out[-1][-1]["y"] > 30:
            out.append([n])
        else:
            out[-1].append(n)
    return out


def _row_lines(chunk: dict) -> list[str]:
    return [ln for ln in chunk["text"].split("\n") if ln.strip()]


def _item_path(section: str, line: str) -> tuple[str, ...]:
    label = line.partition(":")[0]
    parts = [p.strip() for p in label.split("›") if p.strip()]
    sec = section.split("›")[-1].split(">")[-1].strip()
    return tuple(dict.fromkeys([sec, *parts]))


def build() -> dict:
    import pymupdf

    chunks = [json.loads(x) for x in CHUNKS_PATH.read_text(encoding="utf-8").splitlines() if x.strip()]
    by_page: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for c in chunks:
        for p in range(c["pdf_page"], (c.get("pdf_page_end") or c["pdf_page"]) + 1):
            by_page[(c["document_id"], p)].append(c)

    records: list[dict] = []
    skipped: list[dict] = []
    for doc in metadata()["documents"]:
        if not doc["document_id"].startswith("MAN-"):
            continue
        doc_id = doc["document_id"]
        pdf = pymupdf.open(ROOT / doc["local_file"])
        pages = {}
        for i in range(len(pdf)):
            marked, notes = _page_items(pdf[i])
            if marked or notes:
                pages[i + 1] = (marked, _blocks(notes))
        # 행 → 뒤에 처음 나오는 각주 목록 (같은 쪽 → 바로 다음 쪽)
        groups: dict[tuple[int, int], list[dict]] = defaultdict(list)
        for pno, (marked, blocks) in sorted(pages.items()):
            for m in marked:
                target = next(((pno, k) for k, b in enumerate(blocks) if b[0]["y"] > m["y"]), None)
                if target is None and pno + 1 in pages and pages[pno + 1][1]:
                    nxt_marked = pages[pno + 1][0]
                    first_block = pages[pno + 1][1][0]
                    # 다음 쪽 첫 목록 앞에 그 쪽 표시 행이 있어도 같은 표가 이어진 것 (p630 → p631)
                    target = (pno + 1, 0) if first_block else None
                    del nxt_marked
                if target is None:
                    skipped.append({"document_id": doc_id, "page": pno, "cell": m["cell"], "reason": "no_footnote_block"})
                    continue
                groups[target].append({**m, "page": pno})

        # 표 칸 글자 → 청크 표 행 줄: 쪽 전체에서 같은 글자는 위치(y) 순서대로 k번째 ↔ k번째 줄.
        # PDF 위첨자 행 수와 청크 줄 수가 다르면 대응을 확정하지 않는다 (unique=False → 미검증).
        assign: dict[tuple[int, float], tuple] = {}
        for pno, (marked, _blocks_unused) in pages.items():
            seen_cnt: dict[str, int] = defaultdict(int)
            total = defaultdict(int)
            for m in marked:
                total[_norm(m["cell"])] += 1
            for m in sorted(marked, key=lambda r: r["y"]):
                key = _norm(m["cell"])
                cand = [(c, li, line) for c in by_page[(doc_id, pno)] if c["chunk_type"] == "table_row"
                        for li, line in enumerate(_row_lines(c)) if key and key in _norm(line)]
                assign[(pno, m["y"])] = (cand, seen_cnt[key], len(cand) == total[key])
                seen_cnt[key] += 1

        for (fpage, k), rows in sorted(groups.items()):
            block = pages[fpage][1][k]
            notes = {n["n"]: n for n in block}
            scope_id = f"{doc_id}#p{fpage}#fn{k + 1}"
            foot_chunks = [c for c in by_page[(doc_id, fpage)] if c["chunk_type"] != "table_row"]
            for m in sorted(rows, key=lambda r: (r["page"], r["y"])):
                cand, idx, unique = assign[(m["page"], m["y"])]
                reason = ""
                if not cand:
                    reason = "no_table_row_line"
                elif idx >= len(cand):
                    reason = "occurrence_mismatch"
                if reason:
                    skipped.append({"document_id": doc_id, "page": m["page"], "cell": m["cell"], "reason": reason})
                    continue
                chunk, li, line = cand[idx]
                row_id = f"{chunk['chunk_id']}/L{li + 1}"
                path = _item_path(chunk["section"], line)
                links, problems = [], []
                if len(_norm(m["cell"])) <= 2:  # "예" 같은 칸: 행렬표에서 어느 열의 표시인지 특정할 수 없음
                    problems.append("generic_cell_text")
                for n in sorted(set(m["markers"])):
                    note = notes.get(n)
                    if note is None:
                        problems.append(f"fn{n}_not_in_block")
                        continue
                    if len(_norm(note["text"])) < 4:
                        problems.append(f"fn{n}_text_empty")
                        continue
                    fchunk = next((c for c in foot_chunks if _norm(note["text"])[:20] in _norm(c["text"])), None)
                    if fchunk is None:
                        problems.append(f"fn{n}_text_not_in_chunk")
                        continue
                    named = [x for x in models_in(note["text"]) if x in chunk["applicable_models"]]
                    fmodels = named if (named and ONLY_RE.search(note["text"])) else list(chunk["applicable_models"])
                    if not fmodels:
                        problems.append(f"fn{n}_no_model_overlap")
                        continue
                    fid = f"{row_id}/fn{n}"
                    links.append(fid)
                    records.append({
                        "record_id": fid, "parent_chunk_id": fchunk["chunk_id"], "document_id": doc_id,
                        "content_type": "footnote", "applicable_models": fmodels,
                        "item_path": [*path, f"각주 {n}"], "source_pages": [fpage], "scope_id": scope_id,
                        "linked_record_ids": [], "verified": True,
                        "audit": {"footnote_no": n, "footnote_text": note["text"], "y": round(note["y"], 1)},
                    })
                verified = unique and not problems
                records.append({
                    "record_id": row_id, "parent_chunk_id": chunk["chunk_id"], "document_id": doc_id,
                    "content_type": "table_row", "applicable_models": list(chunk["applicable_models"]),
                    "item_path": list(path), "source_pages": [m["page"]], "scope_id": scope_id,
                    "linked_record_ids": links, "verified": verified,
                    "audit": {"pdf_cell": m["cell"], "markers": m["markers"], "y": round(m["y"], 1),
                              "chunk_line": line, "problems": problems,
                              **({} if unique else {"note": "same cell text count differs between PDF and chunk"})},
                })
    # 같은 표 행 줄이 여러 위첨자 줄에서 나오면 (한 행에 표시가 둘) 레코드를 합친다
    merged: dict[str, dict] = {}
    for r in records:
        if r["record_id"] in merged and r["content_type"] == "table_row":
            m = merged[r["record_id"]]
            m["linked_record_ids"] = list(dict.fromkeys(m["linked_record_ids"] + r["linked_record_ids"]))
            m["verified"] = m["verified"] and r["verified"]
            m["audit"]["markers"] = sorted(set(m["audit"]["markers"]) | set(r["audit"]["markers"]))
        else:
            merged.setdefault(r["record_id"], r)
    from src.retrieval.corpus import chunks_fingerprint, load_chunks
    return {
        "version": 1,
        "chunks_fingerprint": chunks_fingerprint(load_chunks())[:12],
        "source": "PyMuPDF superscript spans + footnote lists in data/raw PDFs",
        "records": list(merged.values()),
        "skipped": skipped,
    }


def check(path: Path = OUT_PATH) -> int:
    data = json.loads(path.read_text(encoding="utf-8"))
    chunks = {json.loads(x)["chunk_id"]: json.loads(x)
              for x in CHUNKS_PATH.read_text(encoding="utf-8").splitlines() if x.strip()}
    ids = {r["record_id"] for r in data["records"]}
    bad = []
    for r in data["records"]:
        c = chunks.get(r["parent_chunk_id"])
        if c is None:
            bad.append((r["record_id"], "missing_chunk"))
        elif not set(r["applicable_models"]) <= set(c["applicable_models"]):
            bad.append((r["record_id"], "models_outside_chunk"))
        for lid in r["linked_record_ids"]:
            if lid not in ids:
                bad.append((r["record_id"], f"dangling_link {lid}"))
    print(f"레코드 {len(data['records'])}개 · 문제 {len(bad)}개 · 청크 fingerprint {data['chunks_fingerprint']}")
    for b in bad[:20]:
        print("  ", *b)
    return 1 if bad else 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    if args.check:
        return check()
    data = build()
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    rows = [r for r in data["records"] if r["content_type"] == "table_row"]
    print(f"표 행 {len(rows)}개 (검증 {sum(r['verified'] for r in rows)}) · 각주 연결 "
          f"{sum(r['content_type'] == 'footnote' for r in data['records'])}개 · 건너뜀 {len(data['skipped'])}개 → {OUT_PATH}")
    return check()


if __name__ == "__main__":
    raise SystemExit(main())
