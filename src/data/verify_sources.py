"""data/raw의 PDF가 data/metadata.json에 기록된 sha256·쪽수와 같은지 확인한다.

사용:
  python -m src.data.verify_sources              # 확인 (불일치면 종료 코드 1)
  python -m src.data.verify_sources --update <이름>  # 해시·쪽수·버전 다시 기록 (자료를 새로 받았을 때만)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from src.common.config import METADATA_PATH, ROOT


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def pdf_info(path: Path) -> dict:
    """쪽수, 판 표기(예: 'KOR 버전 0'), PDF 생성일.
    판 표기는 설명서는 마지막 쪽, 빠른 설정 가이드는 첫 쪽에 있어 마지막 쪽 → 첫 쪽 순서로 찾는다."""
    import pymupdf

    doc = pymupdf.open(path)
    pattern = re.compile(r"([A-Z]{3})\s*\n?\s*버전\s*(\S+)")
    m = pattern.search(doc[doc.page_count - 1].get_text()) or pattern.search(doc[0].get_text())
    c = re.match(r"D:(\d{4})(\d{2})(\d{2})", doc.metadata.get("creationDate", ""))
    return {
        "pages": doc.page_count,
        "version": f"{m.group(1)} 버전 {m.group(2)}" if m else "",
        "pdf_created": f"{c.group(1)}-{c.group(2)}-{c.group(3)}" if c else "",
    }


def _load() -> dict:
    with open(METADATA_PATH, encoding="utf-8") as f:
        return json.load(f)


def verify() -> bool:
    ok = True
    for d in _load()["documents"]:
        path = ROOT / d["local_file"]
        if not path.exists():
            print(f"[없음] {d['document_id']}: {path} — README의 URL에서 받아 넣으세요.")
            ok = False
            continue
        same = sha256(path) == d["sha256"]
        ok &= same
        print(f"[{'일치' if same else '불일치'}] {d['document_id']} ({d['pages']}쪽)")
    return ok


def update(collected_by: str) -> None:
    meta = _load()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for d in meta["documents"]:
        path = ROOT / d["local_file"]
        if not path.exists():
            sys.exit(f"없음: {path}")
        d.update(sha256=sha256(path), collected_at=now, collected_by=collected_by, **pdf_info(path))
        print(f"{d['document_id']}: {d['sha256'][:16]}… {d['pages']}쪽 {d['version']}")
    with open(METADATA_PATH, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
        f.write("\n")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--update", metavar="NAME", help="해시·쪽수·버전 다시 기록")
    args = p.parse_args()
    if args.update:
        update(args.update)
    else:
        sys.exit(0 if verify() else 1)


if __name__ == "__main__":
    main()
