"""data/raw의 PDF sha256·쪽수·버전을 data/sources.csv에 기록하거나 검증한다.

사용:
  python -m brother_rag.ingest.register_sources --by <이름>   # 기록(갱신)
  python -m brother_rag.ingest.register_sources --verify       # 내 파일이 기록된 해시와 같은지 확인
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from ..config import ROOT, load

SOURCES_CSV = ROOT / "data" / "sources.csv"
FIELDS = [
    "document_id", "file_name", "source_url", "version", "pdf_created", "sha256",
    "pages", "collected_at", "collected_by", "note",
]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def pdf_info(path: Path) -> dict:
    """쪽수, 마지막 쪽의 판 표기(예: 'KOR 버전 0'), PDF 생성일."""
    import pymupdf

    doc = pymupdf.open(path)
    last = doc[doc.page_count - 1].get_text()
    m = re.search(r"([A-Z]{3})\s*\n?\s*버전\s*(\S+)", last)
    created = doc.metadata.get("creationDate", "")  # D:20241126173915+09'00'
    c = re.match(r"D:(\d{4})(\d{2})(\d{2})", created)
    return {
        "pages": doc.page_count,
        "version": f"{m.group(1)} 버전 {m.group(2)}" if m else "",
        "pdf_created": f"{c.group(1)}-{c.group(2)}-{c.group(3)}" if c else "",
    }


def read_rows() -> dict[str, dict]:
    if not SOURCES_CSV.exists():
        return {}
    with open(SOURCES_CSV, encoding="utf-8", newline="") as f:
        return {r["document_id"]: r for r in csv.DictReader(f)}


def register(collected_by: str) -> None:
    rows = read_rows()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for doc_id, d in load("models")["documents"].items():
        path = ROOT / d["local_file"]
        if not path.exists():
            sys.exit(f"없음: {path} — README의 URL에서 받아 넣으세요.")
        row = rows.get(doc_id, {})
        row.update(
            document_id=doc_id,
            file_name=path.name,
            source_url=d["source_url"],
            sha256=sha256(path),
            collected_at=now,
            collected_by=collected_by,
            **pdf_info(path),
        )
        rows[doc_id] = row
        print(f"{doc_id}: {row['sha256'][:16]}… {row['pages']}쪽 {row['version']}")
    with open(SOURCES_CSV, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows.values())


def verify() -> bool:
    ok = True
    for doc_id, row in read_rows().items():
        path = ROOT / "data" / "raw" / row["file_name"]
        if not path.exists():
            print(f"[없음] {doc_id}: {path}")
            ok = False
            continue
        actual = sha256(path)
        same = actual == row["sha256"]
        ok &= same
        print(f"[{'일치' if same else '불일치'}] {doc_id}: {actual[:16]}…")
    return ok


def main() -> None:
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--by", help="수집자 이름 (기록 모드)")
    g.add_argument("--verify", action="store_true", help="기록된 해시와 비교")
    args = p.parse_args()
    if args.verify:
        sys.exit(0 if verify() else 1)
    register(args.by)


if __name__ == "__main__":
    main()
