"""Day-5 브로슈어 홍보 페이지(사양표 밖) 문단 청크 — append-only.

사양표는 `day5_candidate_chunks`(검토 장부) → `day5_brochure_enrich`가 만든다. 이 모듈은 사양표가 아닌
소개 · 기능 · 연결 · 안내 페이지의 문단을 원문 영역(좌표) 단위로 잘라 덧붙인다.

- 이 파일에는 좌표와 모델 범위만 있다. 글자는 실행할 때 해시를 확인한 원본 PDF에서 뽑는다 (원문 재배포 금지).
- 모델 범위는 영역이 소개하는 대상 모델만 (대상 밖 모델만 다룬 잉크젯 p2는 넣지 않음).
- 본문의 각주 표시(#, ^, +)는 같은 브로슈어 사양표 쪽 각주 목록의 정의를 "[각주 x] …"로 붙인다.
  레이저 p2 · p4의 *, ** 정의는 각 영역 안에 원문이 같이 들어 있다.
- 기존 청크(설명서 · QSG · 사양표)는 바이트 그대로 두고, 새 청크만 끝에 붙인다.

    python -m src.data.day5_brochure_marketing --chunks <dir>/chunks.enriched.jsonl \
        --facts <private>/facts_review.json --ledger <private>/review_ledger.json --raw-dir data/raw         --output <dir>/chunks.v3.jsonl
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

import pymupdf

from src.common.config import metadata

INK = ("DCP-T730DW", "DCP-T830DW", "MFC-T930DW")
SECTION = "제품 브로슈어 소개"

# (문서, 쪽, 영역 [x0, y0, x1, y1] pt, 적용 모델, 절 이름)
REGIONS = [
    ("BRO-INKJET-T830", 1, (150, 60, 560, 780), ("DCP-T730DW",), "표지"),
    ("BRO-INKJET-T830", 3, (35, 20, 250, 100), INK, "잉크 세트"),
    ("BRO-INKJET-T830", 3, (365, 335, 560, 430), INK, "콤팩트한 사이즈"),
    ("BRO-INKJET-T830", 3, (365, 419, 560, 512), INK, "무선 인쇄"),
    ("BRO-INKJET-T830", 3, (15, 597, 200, 740), INK, "가정용 기능"),
    ("BRO-INKJET-T830", 4, (5, 655, 192, 802), ("DCP-T730DW",), "비즈니스용 모델 특징"),
    ("BRO-INKJET-T830", 4, (195, 655, 352, 805), ("DCP-T830DW",), "비즈니스용 모델 특징"),
    ("BRO-INKJET-T830", 4, (388, 655, 562, 805), ("MFC-T930DW",), "비즈니스용 모델 특징"),
    ("BRO-INKJET-T830", 5, (65, 480, 335, 575), INK, "인쇄 비용"),
    ("BRO-INKJET-T830", 5, (325, 38, 560, 156), INK, "출력 크기"),
    ("BRO-INKJET-T830", 5, (325, 160, 562, 322), INK, "업무 효율"),
    ("BRO-INKJET-T830", 5, (325, 325, 560, 442), INK, "모바일 · 이메일 인쇄"),
    ("BRO-INKJET-T830", 8, (418, 740, 556, 792), INK, "정품 소모품 안내"),
    ("BRO-LASER-L2805", 2, (40, 20, 320, 236), ("MFC-L2805DW",), "소개"),
    ("BRO-LASER-L2805", 2, (105, 505, 245, 588), ("MFC-L2805DW",), "자원 절감 · 자동 양면 인쇄"),
    ("BRO-LASER-L2805", 2, (375, 505, 525, 580), ("MFC-L2805DW",), "자원 절감 · 저소음 모드"),
    ("BRO-LASER-L2805", 2, (105, 588, 262, 665), ("MFC-L2805DW",), "자원 절감 · 토너 절약"),
    ("BRO-LASER-L2805", 2, (375, 588, 525, 665), ("MFC-L2805DW",), "자원 절감 · N-in-1 인쇄"),
    ("BRO-LASER-L2805", 2, (105, 715, 265, 795), ("MFC-L2805DW",), "생산성 · 빠른 인쇄 속도"),
    ("BRO-LASER-L2805", 2, (375, 715, 560, 806), ("MFC-L2805DW",), "생산성 · 간편한 연결 · 무선 대역"),
    ("BRO-LASER-L2805", 3, (50, 235, 345, 390), ("MFC-L2805DW",), "시장 순위"),
    ("BRO-LASER-L2805", 4, (30, 0, 580, 430), ("MFC-L2805DW",), "간편한 연결 · 모바일 앱"),
    ("BRO-LASER-L2805", 4, (30, 440, 580, 800), ("MFC-L2805DW",), "주요 사양 아이콘"),
    ("BRO-LASER-L2805", 6, (425, 714, 556, 765), ("MFC-L2805DW",), "정품 소모품 안내"),
]
_MARK = re.compile(r"[#^+]")
_STAR = re.compile(r"(?<=[^\s*])(\*{1,2})(?!\*)")


def _text(page, rect) -> str:
    """영역 안(블록 중심 기준) 글 블록을 위→아래, 왼→오른 순서로. 블록 안 줄은 한 문단으로 잇는다.
    `sort=True` 줄 단위 정렬은 여러 단 · 겹친 제목 글자를 섞어서 쓰지 않는다."""
    x0, y0, x1, y1 = rect
    blocks = [b for b in page.get_text("blocks") if b[6] == 0
              and x0 <= (b[0] + b[2]) / 2 <= x1 and y0 <= (b[1] + b[3]) / 2 <= y1]
    blocks.sort(key=lambda b: (round(b[1] / 6), b[0]))
    out = []
    for b in blocks:
        t = re.sub(r"\s+", " ", b[4]).strip()
        if t and not re.fullmatch(r"0\d", t):  # 쪽 번호(03 · 04 · 05) 제외
            out.append(t)
    return "\n".join(out)


def build(chunk_lines: list[str], facts: dict, raw_dir: Path, ledger: dict | None = None) -> list[str]:
    docs = {d["document_id"]: d for d in metadata()["documents"]}
    existing = [json.loads(x) for x in chunk_lines]
    template = {c["document_id"]: c for c in existing if c["document_id"].startswith("BRO-")}
    seq: dict[tuple[str, int], int] = {}
    for c in existing:
        m = re.search(r"#p(\d+)#(\d+)$", c["chunk_id"])
        if m:
            key = (c["document_id"], int(m.group(1)))
            seq[key] = max(seq.get(key, 0), int(m.group(2)))
    notes = {n["label"]: n["text"].replace("\n", " ") for n in facts["notes"]
             if n["document_id"] == "BRO-INKJET-T830" and n["label"] in {"#", "^", "+"}}
    star_notes: dict[int, dict[str, str]] = {}
    for n in facts["notes"]:
        if n["document_id"] == "BRO-LASER-L2805" and n["scope"] in {"p2", "p4"}:
            star_notes.setdefault(n["pdf_page"], {})[n["label"]] = n["text"].replace("\n", " ")
    out = list(chunk_lines)
    opened = {}
    for doc_id, page_no, rect, models, title in REGIONS:
        meta = docs[doc_id]
        if doc_id not in opened:
            raw = (raw_dir / Path(meta["local_file"]).name).read_bytes()
            if hashlib.sha256(raw).hexdigest() != meta["sha256"]:
                raise ValueError(f"source hash mismatch: {doc_id}")
            opened[doc_id] = pymupdf.open(stream=raw, filetype="pdf")
        text = _text(opened[doc_id][page_no - 1], rect)
        if len(text) < 8:
            raise ValueError(f"empty region: {doc_id} p{page_no} {title}")
        if doc_id == "BRO-INKJET-T830":
            marks = list(dict.fromkeys(_MARK.findall(text)))
            text += "".join(f"\n[각주 {m}] {notes[m]}" for m in marks if m in notes)
        else:
            # 레이저 p2 · p4: 그 쪽 하단 각주 목록(*, **)의 정의 (각주 영역 scope = p2 · p4)
            page_notes = star_notes.get(page_no, {})
            marks = list(dict.fromkeys(_STAR.findall(text)))
            text += "".join(f"\n[각주 {m}] {page_notes[m]}" for m in marks if m in page_notes)
        key = (doc_id, page_no)
        seq[key] = seq.get(key, 0) + 1
        base = template[doc_id]
        chunk = {k: base[k] for k in base if k not in {"chunk_id", "text", "section", "pdf_page", "pdf_page_end",
                                                       "printed_page", "applicable_models", "chunk_type"}}
        chunk.update(chunk_id=f"{doc_id}#p{page_no}#{seq[key]:02d}", applicable_models=list(models),
                     chunk_type="text", section=f"{SECTION} > {title}", pdf_page=page_no, pdf_page_end=None,
                     printed_page=None, text=text)
        out.append(json.dumps(chunk, ensure_ascii=False))
    if ledger is not None:
        out += _unmarked_rows(facts, ledger, template, seq)
    return out


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _unmarked_rows(facts: dict, ledger: dict, template: dict, seq: dict) -> list[str]:
    """사양표에서 대상 모델 칸이 '-'로 표시돼 검토 장부에서 제외(out_of_scope)된 셀을 모델 · 쪽별 청크로.

    값 사실이 아니라 '표에 -로 표시됨'이라는 원문 상태를 그대로 적고, 근거를 대조할 수 있게
    같은 행의 다른 대상 모델 값과 같은 표의 '기능' 행 값을 원문 그대로 나란히 둔다 (해석 문장 없음)."""
    cells = {c["candidate_id"]: c for c in facts["cells"]}
    excluded = [cells[r["candidate_id"]] for r in ledger["reviews"]
                if r["decision"] == "excluded" and cells[r["candidate_id"]]["value_text_raw"].strip() in {"-", "–", "—"}]
    groups: dict[tuple[str, int, str], list[dict]] = {}
    for c in excluded:
        groups.setdefault((c["document_id"], c["pdf_page"], c["model"]), []).append(c)

    def row_key(c):
        return c["candidate_id"].rsplit(":c", 1)[0]

    out = []
    for (doc_id, page, model), rows in groups.items():
        lines = [f"제품 브로슈어 사양표(PDF {page}쪽)에서 {model} 열이 '-'로 표시된 항목:"]
        func = [c for c in facts["cells"] if c["document_id"] == doc_id and c["pdf_page"] == page
                and [_clean(x) for x in c["item_path_raw"]] == ["기능"]]
        for c in rows:
            others = [o for o in facts["cells"] if row_key(o) == row_key(c) and o["model"] != model]
            other = " / ".join(f"{o['model']}: {_clean(o['value_text_raw'])}" for o in others)
            # 원문 상태 그대로: 칸은 '-'이고 값이 없다 (생성 검증기가 부정 결론의 근거 줄로 읽을 수 있게 문장으로)
            lines.append(f"- {' > '.join(_clean(x) for x in c['item_path_raw'])}: {model} 칸은 '-'로 표시되어 값이 없습니다"
                         + (f" (같은 행 {other})" if other else ""))
        if func:
            lines.append("같은 표 '기능' 행: " + " / ".join(f"{f['model']}: {_clean(f['value_text_raw'])}" for f in func))
        key = (doc_id, page)
        seq[key] = seq.get(key, 0) + 1
        base = template[doc_id]
        chunk = {k: base[k] for k in base if k not in {"chunk_id", "text", "section", "pdf_page", "pdf_page_end",
                                                       "printed_page", "applicable_models", "chunk_type"}}
        chunk.update(chunk_id=f"{doc_id}#p{page}#{seq[key]:02d}", applicable_models=[model], chunk_type="table_row",
                     section="제품 브로슈어 사양표 > '-' 표시 항목", pdf_page=page, pdf_page_end=None,
                     printed_page=None, text="\n".join(lines))
        out.append(json.dumps(chunk, ensure_ascii=False))
    return out


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--chunks", type=Path, required=True)
    p.add_argument("--facts", type=Path, required=True)
    p.add_argument("--raw-dir", type=Path, required=True)
    p.add_argument("--ledger", type=Path, required=True, help="검토 장부 ('-' 셀 제외 판정)")
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    lines = [x for x in a.chunks.read_text(encoding="utf-8").splitlines() if x.strip()]
    out = build(lines, json.loads(a.facts.read_text(encoding="utf-8")), a.raw_dir,
                json.loads(a.ledger.read_text(encoding="utf-8")))
    if out[:len(lines)] != lines:
        raise ValueError("existing chunks changed")
    ids = [json.loads(x)["chunk_id"] for x in out]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate chunk id")
    with a.output.open("x", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out) + "\n")
    print(json.dumps({"chunks": len(out), "added": len(out) - len(lines), "existing_unchanged": len(lines)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
