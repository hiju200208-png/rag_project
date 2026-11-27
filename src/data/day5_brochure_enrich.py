"""Day-5 브로슈어 후보 청크 보강 (검색 · 생성용, append-only).

`src.data.day5_candidate_chunks`가 만든 후보 청크(기존 1,836개 + 브로슈어 칸 · 각주)를 받아
브로슈어 청크만 바꾼다. 기존 설명서 · QSG 청크는 바이트 그대로 둔다.

- 사양 칸 청크: 검토 장부에서 '적용'으로 확인된 각주 본문을 칸 본문 끝에 붙인다.
  측정 조건(ISO/IEC 기준, ITU-T 기준 등)이 칸과 따로 떨어져 생성 근거에 안 들어오는 문제를 막는다.
- 절 경로 앞에 "제품 브로슈어 사양표"를 붙여, 질문이 브로슈어를 지목할 때 설명서 행과 구분되게 한다.
- 각주 청크: 각주 표시(i, ii, #, * …)를 본문 앞에 남긴다.
- 청크 ID를 포털 API 예시 형식 "문서#p쪽#순번"(예: BRO-INKJET-T830#p6#01)으로 다시 매긴다.
  후보 생성기의 원래 ID(bro-cell-…, bro-note-…)와의 대응표는 --id-map 파일로 남긴다.

입력은 모두 비공개 폴더의 파일이고(PDF 파생 데이터, git 제외), 출력도 그 폴더에만 쓴다.

    python -m src.data.day5_brochure_enrich --chunks <dir>/chunks.candidate.jsonl \
        --bindings <dir>/atom_bindings.candidate.json --facts <private>/facts_review.json \
        --output <dir>/chunks.enriched.jsonl
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

SECTION_PREFIX = "제품 브로슈어 사양표"


def _notes(facts: dict) -> dict[str, dict]:
    return {n["note_id"]: n for n in facts["notes"]}


def enrich(chunk_lines: list[str], bindings: dict, facts: dict) -> list[str]:
    notes = _notes(facts)
    by_chunk: dict[str, list[str]] = {}
    for b in bindings["atom_bindings"]:
        ids = by_chunk.setdefault(b["anchor_chunk_id"], [])
        for nid in b["atom"]["note_ids"]:
            if nid not in ids:
                ids.append(nid)
    out = []
    seq: dict[tuple[str, int], int] = {}
    id_map: dict[str, str] = {}
    for line in chunk_lines:
        c = json.loads(line)
        if not c["document_id"].startswith("BRO-"):
            out.append(line)  # 기존 청크는 바이트 그대로
            continue
        section = c.get("section") or ""
        if c["chunk_type"] == "table_row":
            extra = [f"[각주 {notes[n]['label']}] {notes[n]['text'].replace(chr(10), ' ')}"
                     for n in by_chunk.get(c["chunk_id"], [])]
            if extra:
                c["text"] = c["text"].rstrip() + "\n" + "\n".join(extra)
            c["section"] = f"{SECTION_PREFIX} > {section}" if section else SECTION_PREFIX
        elif c["chunk_type"] == "footnote":
            label = next((n["label"] for n in notes.values()
                          if n["document_id"] == c["document_id"] and n["pdf_page"] == c["pdf_page"]
                          and n["text"].strip() == c["text"].strip()), None)
            if label:
                c["text"] = f"[각주 {label}] {c['text']}"
            c["section"] = f"{SECTION_PREFIX} > {section}" if section else SECTION_PREFIX
        key = (c["document_id"], c["pdf_page"])
        seq[key] = seq.get(key, 0) + 1
        new_id = f"{c['document_id']}#p{c['pdf_page']}#{seq[key]:02d}"
        id_map[c["chunk_id"]] = new_id
        c["chunk_id"] = new_id
        out.append(json.dumps(c, ensure_ascii=False))
    enrich.id_map = id_map
    return out


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--chunks", type=Path, required=True)
    p.add_argument("--bindings", type=Path, required=True)
    p.add_argument("--facts", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--id-map", type=Path, required=True, help="원래 후보 ID → 새 ID 대응표 (출력)")
    a = p.parse_args()
    lines = [x for x in a.chunks.read_text(encoding="utf-8").splitlines() if x.strip()]
    bindings = json.loads(a.bindings.read_text(encoding="utf-8"))
    if bindings.get("source_chain", {}).get("facts_sha256") not in (None, hashlib.sha256(a.facts.read_bytes()).hexdigest()):
        raise ValueError("facts file differs from the one used for the candidate")
    out = enrich(lines, bindings, json.loads(a.facts.read_text(encoding="utf-8")))
    old = [x for x in lines if not json.loads(x)["document_id"].startswith("BRO-")]
    kept = [x for x in out if not json.loads(x)["document_id"].startswith("BRO-")]
    if old != kept:
        raise ValueError("existing chunks changed")
    with a.output.open("x", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out) + "\n")
    with a.id_map.open("x", encoding="utf-8") as f:
        json.dump(enrich.id_map, f, ensure_ascii=False, indent=1)
    changed = sum(1 for x, y in zip(lines, out) if x != y)
    print(json.dumps({"chunks": len(out), "brochure_changed": changed, "existing_unchanged": len(old)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
