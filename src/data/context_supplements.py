"""생성 근거 보충 (Day-3 STRUCTURE): 색인·임베딩은 그대로 두고, 청크가 생성 근거로 들어갈 때만 덧붙일 글.

두 갈래.
1. 누락 각주: PDF 쪽 하단 각주 블록이 청크 본문에 없으면(추출 단계에서 떨어짐) 원문 그대로 붙인다.
   예) 레이저 p631 드럼 수명 "약 15,000페이지 ¹"의 각주 "작업당 1페이지 기준 … A4/Letter 단면" — 청크에 없음.
   PDF에서 자동 추출하므로 설명서 문장은 저장소에 넣지 않는다 (data/processed/ 아래 생성, 커밋 금지 정책과 같음).
2. 표 모델 열 누락: PDF 표의 '적용 가능한 모델' 칸이 "MFC L2800DW
- -"처럼 하이픈이 줄로 떨어져
   청크에서 모델 열이 통째로 빠진 행(예: 레이저 p223 "적용 가능한 모델 › 20: 209"). PDF 표를 다시 읽어 모델 칸을 붙인다.
3. 도해 라벨: 크기 도해의 기호(*, **, ***)·화살표 치수가 무엇을 재는지 그림에만 있고 글에는 없다.
   PDF 그림을 사람이 보고 적은 짧은 주석(우리 문장)만 둔다.

실행: python -m src.data.context_supplements   → data/processed/context_supplements.json
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from src.common.config import CHUNKS_PATH, PROCESSED_DIR, RAW_DIR

SUPPLEMENTS_PATH = PROCESSED_DIR / "context_supplements.json"
RAW_FILES = {
    "MAN-INKJET-CVT830": "inkjet_common_ko.pdf",
    "MAN-LASER-CVL2508": "laser_mono_common_ko.pdf",
}
FOOTNOTE_ZONE = 0.80  # 쪽 높이의 아래 20%

# 그림을 보고 적은 라벨 주석 (2026-11-25, PDF 원본 대조). 키: chunk_id
FIGURE_NOTES: dict[str, str] = {
    "MAN-LASER-CVL2508#p623#07": "[도해 라벨] 크기 도해 기호: * = 정면 가로 폭, ** = 높이, *** = 측면 깊이 (단위 mm).",
    "MAN-LASER-CVL2508#p623#08": "[도해 라벨] 크기 도해 기호: * = 정면 가로 폭, ** = 높이, *** = 측면 깊이 (단위 mm).",
    "MAN-INKJET-CVT830#p457#02": (
        "[도해 라벨] 이 줄의 앞쪽 치수(164 mm, 148.5 mm, 390 mm, 343 mm, 592 mm)는 DCP-T530DW/DCP-T535DW/DCP-T536DW "
        "도해이고, '• DCP-T730DW/DCP-T735DW' 뒤 치수(182.5 mm, 390 mm, 343 mm, 592 mm)는 DCP-T730DW/DCP-T735DW 도해다. "
        "각 도해에서 390 mm는 정면 가로 폭, 164·148.5·182.5 mm는 세로(높이) 치수, 343 mm는 측면 깊이, "
        "592 mm는 용지 받침을 펼친 측면 길이다."
    ),
    "MAN-INKJET-CVT830#p458#01": (
        "[도해 라벨] DCP-T830DW/DCP-T835DW/MFC-T930DW/MFC-T935DW 크기 도해: 435 mm는 정면 가로 폭, "
        "309 mm·180 mm는 세로(높이) 치수, 418 mm는 측면 깊이, 628 mm는 용지 받침을 펼친 측면 길이다."
    ),
}


def _norm(text: str) -> str:
    return re.sub(r"[\s•›>]+", "", text or "")


def _marker_re(marker: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![\d.,]){re.escape(marker)}(?![\d.,])")


def missing_footnotes(chunks: list[dict], raw_dir: Path = RAW_DIR) -> dict[str, list[str]]:
    """{chunk_id: [각주 원문, ...]} — 쪽 하단 각주 중 그 쪽(앞뒤 쪽 포함) 청크 어디에도 없는 것."""
    import pymupdf

    by_page: dict[tuple[str, int], list[dict]] = {}
    for c in chunks:
        for p in range(c["pdf_page"], (c.get("pdf_page_end") or c["pdf_page"]) + 1):
            by_page.setdefault((c["document_id"], p), []).append(c)
    page_text = {key: _norm("".join(c["text"] for c in cs)) for key, cs in by_page.items()}
    found: dict[str, list[str]] = {}
    for doc, fname in RAW_FILES.items():
        path = raw_dir / fname
        if not path.exists():
            continue
        with pymupdf.open(path) as pdf:
            for number, page in enumerate(pdf, 1):
                have = "".join(page_text.get((doc, p), "") for p in (number - 1, number, number + 1))
                for block in page.get_text("blocks"):
                    y0, text = block[1], " ".join(str(block[4]).split())
                    match = re.match(r"^(\d{1,2})\s+(\S.{10,})$", text)
                    if y0 < page.rect.height * FOOTNOTE_ZONE or not match:
                        continue
                    marker, body = match.groups()
                    if _norm(body)[:25] in have:
                        continue
                    owners = [c for c in by_page.get((doc, number), []) if _marker_re(marker).search(c["text"])]
                    # 표 행에 각주 기호가 있으면 그 행에만 붙인다 (같은 쪽의 다른 각주 묶음 청크에 잘못 붙지 않게)
                    owners = [c for c in owners if c.get("chunk_type") == "table_row"] or owners
                    owners = owners or by_page.get((doc, number), [])[:1]
                    for owner in owners:
                        found.setdefault(owner["chunk_id"], []).append(f"[각주 {marker}] {body}")
    return found


_SPLIT_CODE_RE = re.compile(r"\b(DCP|MFC|HL)[\s-]+([A-Z]{1,2}\d{3,4}[A-Z]*)")
_CODE_RE = re.compile(r"(?:DCP|MFC|HL)-[A-Z0-9]+")
_NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")


def _clean_cell(cell) -> str:
    lines = [ln.strip() for ln in str(cell or "").splitlines() if ln.strip() and not re.fullmatch(r"[-\s]+", ln.strip())]
    return _SPLIT_CODE_RE.sub(r"\1-\2", " ".join(lines)).replace("/ ", "/")


def table_model_rows(chunks: list[dict], raw_dir: Path = RAW_DIR) -> dict[str, list[str]]:
    """{chunk_id: ["[표 행 원문] 열: 값 | ..."]} — 모델 코드가 없는 표 행 청크에 PDF 표의 같은 행(모델 칸 포함)을 붙인다.
    같은 쪽 표에서 모델 칸이 있고, 그 행의 숫자 값(2자리 이상 1개 이상)이 모두 청크 본문에 있는 행만 짝짓는다."""
    import pymupdf

    rows_by_page: dict[tuple[str, int], list[dict]] = {}
    for c in chunks:
        if c.get("chunk_type") == "table_row" and not _CODE_RE.search(c["text"]):
            rows_by_page.setdefault((c["document_id"], c["pdf_page"]), []).append(c)
    found: dict[str, list[str]] = {}
    for doc, fname in RAW_FILES.items():
        path = raw_dir / fname
        pages = sorted(p for d, p in rows_by_page if d == doc)
        if not path.exists() or not pages:
            continue
        with pymupdf.open(path) as pdf:
            for number in pages:
                try:
                    tables = pdf[number - 1].find_tables().tables
                except Exception:  # noqa: BLE001 - 표 인식 실패 쪽은 건너뛴다
                    continue
                for table in tables:
                    grid = [[_clean_cell(c) for c in row] for row in table.extract()]
                    if len(grid) < 2:
                        continue
                    header = grid[0]
                    for row in grid[1:]:
                        if not any(_CODE_RE.search(cell) for cell in row):
                            continue
                        values = [n for cell in row if not _CODE_RE.search(cell) for n in _NUM_RE.findall(cell)]
                        if not any(len(n.replace(",", "").replace(".", "")) >= 2 for n in values):
                            continue
                        line = " | ".join(f"{h or '-'}: {v}" for h, v in zip(header, row) if v)
                        for c in rows_by_page[(doc, number)]:
                            text_nums = set(_NUM_RE.findall(c["text"]))
                            if all(n in text_nums for n in values):
                                found.setdefault(c["chunk_id"], []).append(f"[표 행 원문] {line}")
    return found


def build(chunks_path: Path = CHUNKS_PATH, out: Path = SUPPLEMENTS_PATH) -> dict[str, str]:
    chunks = [json.loads(line) for line in chunks_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    ids = {c["chunk_id"] for c in chunks}
    result: dict[str, list[str]] = {cid: [note] for cid, note in FIGURE_NOTES.items() if cid in ids}
    for cid, notes in table_model_rows(chunks).items():
        result.setdefault(cid, []).extend(notes)
    for cid, notes in missing_footnotes(chunks).items():
        result.setdefault(cid, []).extend(notes)
    merged = {cid: "\n".join(notes) for cid, notes in sorted(result.items())}
    out.write_text(json.dumps(merged, ensure_ascii=False, indent=1), encoding="utf-8")
    return merged


if __name__ == "__main__":
    built = build()
    print(f"{len(built)} chunks supplemented → {SUPPLEMENTS_PATH}")
    for cid, text in built.items():
        print(f"- {cid}: {text[:90]}")
