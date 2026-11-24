"""PDF → 쪽별 줄 목록 (data/processed/<document_id>/pages.jsonl) + 목차 (toc.json).

청킹(chunk.py)이 쓸 재료만 만든다. 여기서는 글자를 고치거나 합치지 않고,
줄마다 위치(x, y)·글자 크기·종류(kind)를 붙여 둔다.

- pdf_page   : PDF 파일 첫 장부터 1로 센 쪽 (채점 기준)
- printed_page: 쪽 아래에 인쇄된 번호 (화면 보조)
- kind       : 아래 classify() 참고. 특히 model_heading은 "DCP-T830DW/DCP-T835DW"처럼
               모델군이 바뀌는 지점이라, 한 쪽 안에서 구간을 나누는 기준이 된다.

사용:
  python -m src.data.parse_pdf                 # 두 문서 모두
  python -m src.data.parse_pdf --show MAN-INKJET-CVT830 320   # 한 쪽을 화면에 출력해 확인
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter

import pymupdf

from src.common.config import PROCESSED_DIR, ROOT, metadata

# 설명서 글자 크기 규칙 (두 PDF 공통, 2026-11-21 조사)
#   14.0~15.0 쪽 제목 / 12.5 모델군 제목 또는 표 제목 / 12.0 소제목
#   10.0 본문 / 9.5 표 칸·참고 상자 / 10.5 맨 위 경로(Home > …)
MODEL_LIST = re.compile(r"^((DCP|MFC|HL)-[A-Z0-9]+)(\s*/\s*(DCP|MFC|HL)-[A-Z0-9]+)*\s*/?$")
PAGE_TOP = 55  # 이 위쪽은 경로(breadcrumb)
PAGE_BOTTOM = 790  # 이 아래쪽은 인쇄 쪽 번호


def classify(text: str, size: float, font: str, y0: float) -> str:
    if y0 < PAGE_TOP and text.startswith("Home >"):
        return "breadcrumb"
    if y0 > PAGE_BOTTOM and text.isdigit():
        return "page_number"
    if re.fullmatch(r"\d{1,2}", text) and font.startswith("Arial") and size != 10.0:
        return "callout"  # 그림 안의 번호 (1), (2) — 본문이 아님
    if text in {"•", "-"}:
        return "bullet"
    if 14.0 <= size <= 15.0:
        return "title"
    if size == 12.5 and MODEL_LIST.match(text):
        return "model_heading"
    if size in (12.0, 12.5):
        return "heading"
    if size == 9.5:
        return "small"
    return "body"


def page_lines(page: pymupdf.Page) -> list[dict]:
    lines = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            spans = line["spans"]
            text = "".join(s["text"] for s in spans).strip()
            if not text:
                continue
            x0, y0, x1, y1 = (round(v, 1) for v in line["bbox"])
            size = round(spans[0]["size"], 1)
            font = spans[0]["font"]
            lines.append({"x0": x0, "y0": y0, "x1": x1, "y1": y1, "size": size,
                          "font": font, "text": text, "kind": classify(text, size, font, y0)})
    lines.sort(key=lambda l: (l["y0"], l["x0"]))
    return merge_wrapped_model_headings(lines)


def merge_wrapped_model_headings(lines: list[dict]) -> list[dict]:
    """모델군 제목이 두 줄로 넘어가면("…/MFC-L2880DW/" + "MFC-L2880DWXL/…") 한 줄로 합친다."""
    out: list[dict] = []
    for l in lines:
        prev = out[-1] if out else None
        if (prev and prev["kind"] == "model_heading" and prev["text"].endswith("/")
                and l["size"] == 12.5 and MODEL_LIST.match(l["text"])):
            prev["text"] += l["text"]
            prev["y1"] = l["y1"]
            continue
        out.append(l)
    return out


def models_in(text: str) -> list[str]:
    return re.findall(r"(?:DCP|MFC|HL)-[A-Z0-9]+", text)


def parse(doc_meta: dict) -> dict:
    doc_id = doc_meta["document_id"]
    pdf = pymupdf.open(ROOT / doc_meta["local_file"])
    out_dir = PROCESSED_DIR / doc_id
    out_dir.mkdir(parents=True, exist_ok=True)

    kinds: Counter = Counter()
    with open(out_dir / "pages.jsonl", "w", encoding="utf-8") as f:
        for page in pdf:
            lines = page_lines(page)
            kinds.update(l["kind"] for l in lines)
            record = {
                "document_id": doc_id,
                "pdf_page": page.number + 1,
                "printed_page": next((l["text"] for l in lines if l["kind"] == "page_number"), None),
                "breadcrumb": next((l["text"] for l in lines if l["kind"] == "breadcrumb"), None),
                "lines": lines,
            }
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    # 목차: [수준, 제목, pdf_page] — 청크의 section 경로를 만들 때 쓴다
    with open(out_dir / "toc.json", "w", encoding="utf-8") as f:
        json.dump(pdf.get_toc(), f, ensure_ascii=False, indent=1)

    return {"document_id": doc_id, "pages": pdf.page_count, "toc": len(pdf.get_toc()), **kinds}


def show(doc_id: str, pdf_page: int) -> None:
    """한 쪽의 줄을 위에서 아래로 출력. 모델군 제목에는 적용 모델을 함께 표시."""
    with open(PROCESSED_DIR / doc_id / "pages.jsonl", encoding="utf-8") as f:
        record = next(r for r in map(json.loads, f) if r["pdf_page"] == pdf_page)
    print(f"{doc_id} · PDF {pdf_page}쪽 · 인쇄 {record['printed_page']}쪽 · {record['breadcrumb']}")
    for l in record["lines"]:
        extra = f"  ← {models_in(l['text'])}" if l["kind"] == "model_heading" else ""
        print(f"y={l['y0']:>5}  {l['kind']:<13} {l['text'][:60]}{extra}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--show", nargs=2, metavar=("DOC_ID", "PDF_PAGE"))
    args = p.parse_args()
    if args.show:
        show(args.show[0], int(args.show[1]))
        return
    for doc_meta in metadata()["documents"]:
        if doc_meta.get("kind") == "qsg":  # 빠른 설정 가이드는 chunk_qsg.py가 PDF를 직접 읽는다
            continue
        print(parse(doc_meta))


if __name__ == "__main__":
    main()