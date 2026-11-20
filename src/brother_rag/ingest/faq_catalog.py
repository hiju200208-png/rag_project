"""Brother_FAQ_10_Models.xlsx → data/faq/faq_catalog.jsonl (메타데이터만).

사용: python -m brother_rag.ingest.faq_catalog <xlsx 경로>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import openpyxl

COLUMNS = {
    "FAQ ID": "faq_id",
    "작업 분류": "category",
    "공식 목록 제목": "title",
    "형식": "format",
    "목록 범위": "list_scope",
    "목록에서 확인한 모델": "listed_models",
    "상세 범위 상태": "detail_status",
    "대표 공식 상세 URL": "url",
}


def convert(xlsx: Path, out: Path = Path("data/faq/faq_catalog.jsonl")) -> int:
    ws = openpyxl.load_workbook(xlsx, read_only=True)["FAQ 통합 목록"]
    rows = list(ws.iter_rows(values_only=True))
    header_idx = next(i for i, r in enumerate(rows) if r and r[0] == "FAQ ID")
    header = rows[header_idx]
    n = 0
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        for r in rows[header_idx + 1 :]:
            if not r or not r[0]:
                continue
            rec = {COLUMNS[h]: v for h, v in zip(header, r) if h in COLUMNS}
            rec["listed_models"] = [m.strip() for m in str(rec.get("listed_models") or "").split(",") if m.strip()]
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n += 1
    return n


if __name__ == "__main__":
    print(convert(Path(sys.argv[1])), "rows")
