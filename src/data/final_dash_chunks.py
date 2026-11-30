"""FINAL 제출본(D)의 브로슈어 '-' 표시 청크를 표준 청크(2,015)에 덧붙인다 — append-only.

배경 (2026-11-30 FINAL):
- 표준 준비 경로(`prepare_server` → `parse_pdf` → `chunk`)는 2,015청크를 만든다. #118의 2,049 세트에 있던
  "DCP-T830DW 칸은 '-'로 표시"라는 사실 청크는 이 경로에 연결되지 않아 11/27 재배포 때 빠졌다.
- 이 청크가 없으면 "브로슈어 사양표에서 이 칸은 어떤 표시인가" 같은 질문을 2회 모두 보류한다.
  공식 8세트 중 '-' 표시 9문항: 0점 → 88.9점 (새 API 2회 실측).
- FINAL 제출 서버(D, c99419a)는 2,015 + 이 청크 1개 = 2,016청크, fingerprint cb5d7d8d7f49로 평가받았다.

이 모듈:
- 청크 글자는 `day5_brochure_marketing._unmarked_rows`가 검토 장부(비공개)와 사양표 사실(비공개)에서 만든다.
  저장소에는 PDF 파생 글자를 넣지 않는다.
- chunk_id는 FINAL 제출본과 같게 고정한다 (2,049 세트 기준 쪽 번호 #81). 같은 ID가 이미 있으면 아무것도 하지 않는다.
- collected_at 등 문서 공통 필드는 data/metadata.json 값을 쓴다 (fingerprint에는 영향 없음).

사용 (prepare_server 다음, build_index 전에):
    python -m src.data.final_dash_chunks --facts <비공개>/facts_review.json --ledger <비공개>/review_ledger.json
    python -m src.data.build_index
    python -m src.data.build_index --check   # 청크 2016개, fingerprint cb5d7d8d7f49
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from src.common.config import CHUNKS_PATH, metadata
from src.data.day5_brochure_marketing import _unmarked_rows

# FINAL 제출본(D)과 같은 chunk_id를 쓰도록 쪽별 시작 번호를 고정한다 (#81 = 80 + 1).
SEQ_START = {("BRO-INKJET-T830", 7): 80}


def build(chunk_lines: list[str], facts: dict, ledger: dict) -> list[str]:
    """기존 청크 줄 + 없는 '-' 표시 청크 줄. 기존 줄은 바이트 그대로 둔다."""
    chunks = [json.loads(line) for line in chunk_lines]
    existing = {c["chunk_id"] for c in chunks}
    collected = {d["document_id"]: d.get("collected_at") for d in metadata()["documents"]}
    template = {}
    for c in chunks:
        if c["document_id"].startswith("BRO-") and c["document_id"] not in template:
            base = dict(c)
            if collected.get(c["document_id"]):
                base["collected_at"] = collected[c["document_id"]]
            template[c["document_id"]] = base
    seq = dict(SEQ_START)
    added = [line for line in _unmarked_rows(facts, ledger, template, seq)
             if json.loads(line)["chunk_id"] not in existing]
    return [line.rstrip("\n") for line in chunk_lines] + added


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--chunks", type=Path, default=CHUNKS_PATH)
    p.add_argument("--facts", type=Path, required=True, help="비공개 사양표 사실 (facts_review.json)")
    p.add_argument("--ledger", type=Path, required=True, help="비공개 검토 장부 (review_ledger.json)")
    p.add_argument("--output", type=Path, help="기본: --chunks 파일을 그대로 덮어씀")
    a = p.parse_args()
    lines = a.chunks.read_text(encoding="utf-8").splitlines()
    facts = json.loads(a.facts.read_text(encoding="utf-8"))
    ledger = json.loads(a.ledger.read_text(encoding="utf-8"))
    out = build(lines, facts, ledger)
    (a.output or a.chunks).write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")
    print(f"청크 {len(lines)} → {len(out)} (새 '-' 표시 청크 {len(out) - len(lines)}개) → {a.output or a.chunks}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
