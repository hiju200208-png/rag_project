"""pages.jsonl → data/processed/chunks.jsonl (schemas.Chunk 한 줄씩).

나누는 기준 (v1, 2026-11-21)
- 쪽 제목(title)이 바뀌면 새 주제. 경로(Home > …)는 없는 쪽에서 앞 쪽 값을 이어 받는다.
- "관련 모델:" 줄은 그 주제의 적용 모델로 기억하고 본문에서는 뺀다 (model_tagger.py 참고).
- 모델군 제목(model_heading)이 나오면 새 구간 → 적용 모델이 바뀐다 (예: 잉크젯 320쪽 하단).
- 문단·단계 맨 앞에 "(MFC-T930DW/MFC-T935DW)" 같은 괄호 목록이 있으면 그 문단·단계만 따로 떼어
  해당 모델로 좁힌다. 다음 단계 번호·글머리표·소제목·다른 괄호에서 원래 범위로 돌아간다 (예: 잉크젯 337쪽).
- 소제목(heading)이 나오면 새 청크. "관련 정보"(다른 주제 링크 모음)는 버린다.
- "중요" 경고 상자는 소제목이 아니라 본문 안 표시 "[중요]"로 남기고 청크를 자르지 않는다.
- 쪽이 바뀌면 자른다. 단계마다 실제로 있는 쪽(pdf_page)을 근거로 대기 위해서다.
  (예: 320쪽 하단의 적용 조건과 321쪽의 1단계는 다른 청크. 어느 절인지는 section에 남는다.)
- 한 청크가 MAX_CHARS를 넘으면 단계 번호("3. ")나 글머리표 앞에서 자른다.
- 그림 번호(callout), 쪽 번호, 경로 줄, 쪽 안 이동 링크(">> …")는 본문에 넣지 않는다.

사용:
  python -m src.data.chunk                                  # 청크 만들기 + 요약
  python -m src.data.chunk --page MAN-INKJET-CVT830 321     # 그 쪽에 걸친 청크 보기
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter

from src.common.config import PROCESSED_DIR, metadata
from src.common.schemas import Chunk
from src.data.model_tagger import applicable_models
from src.data.spacing import needs_space

MAX_CHARS = 900
SKIP_HEADINGS = {"관련 정보"}
NOTE_HEADINGS = {"중요"}
STEP = re.compile(r"^\d{1,2}\.(\s|$)")  # "3. 용지함을…" 또는 "2."만 있는 줄
CHUNKS_PATH = PROCESSED_DIR / "chunks.jsonl"
SUBSTEP = re.compile(r"^[a-z]\.(\s|$)")  # "c. 원하는 용지함…" 같은 하위 단계
RELATED = "관련 모델:"
ONLY_MODELS = re.compile(r"^[\s/]*((DCP|MFC|HL)-[A-Z0-9]+[\s/]*)+$")
# 문단·단계 맨 앞의 괄호 모델 목록: "(MFC-T930DW/MFC-T935DW) …", "8. (DCP-T830DW/…) …"
# 목록이 길면 ")" 없이 다음 줄로 넘어간다.
INLINE_SCOPE = re.compile(r"^(?:(?:\d{1,2}|[a-z])\.\s*)?\(\s*((?:DCP|MFC|HL)-[A-Z0-9]+[^)]*)(\))?")
SCOPE_ONLY = re.compile(r"^\(?[\s/]*((DCP|MFC|HL)-[A-Z0-9]+[\s/]*)+\)?$")  # 괄호 목록만 있는 줄 (그림 설명 등)


def first_content_page(toc: list) -> int:
    """표지·목차를 건너뛴 본문 시작 쪽 (목차 다음 항목)."""
    titles = [t for t in toc if t[0] == 2]
    i = next(i for i, t in enumerate(titles) if t[1] == "목차")
    return titles[i + 1][2]


def join_lines(lines: list[dict]) -> str:
    """줄을 문단으로 합친다.

    단계 번호·글머리표로 시작하는 줄은 새 줄로, 나머지는 앞 줄에 이어 붙인다.
    한글끼리 만나는 줄 경계는 낱말 중간("걸" + "린 용지")일 수도, 띄어쓰기 자리("인쇄할 수" + "있습니다")일
    수도 있어서 spacing.needs_space()로 판단한다.
    """
    out: list[str] = []
    pending_bullet = False
    for l in lines:
        text = l["text"]
        if l["kind"] == "bullet":
            out.append("•" if text == "•" else "-")
            pending_bullet = True
            continue
        if pending_bullet:
            out[-1] += " " + text
            pending_bullet = False
        elif not out or STEP.match(text) or l["kind"] == "heading" or out[-1].endswith(":"):
            out.append(text)
        elif out[-1] in {"•", "-"} or re.fullmatch(r"\d{1,2}\.", out[-1]):
            out[-1] += " " + text
        else:
            prev = out[-1]
            hangul_boundary = (re.search(r"[가-힣]$", prev) and re.match(r"[가-힣]", text)
                               and l["kind"] != "small")  # 표 칸(small)은 띄어서 잇는다
            glue = " " if not hangul_boundary or needs_space(prev, text) else ""
            out[-1] = prev + glue + text
    return "\n".join(out).replace("uu ", "→ ")  # uu = PDF의 화살표 글리프


def split_long(lines: list[dict]) -> list[list[dict]]:
    """쪽이 바뀌면 자르고, MAX_CHARS를 넘으면 단계 번호나 글머리표 앞에서 자른다.
    경계가 없이 너무 길어지면(1.5배) 아무 줄에서나 자른다."""
    parts, cur, size = [], [], 0
    for l in lines:
        new_page = cur and l["pdf_page"] != cur[-1]["pdf_page"]
        boundary = STEP.match(l["text"]) or l["kind"] == "bullet"
        too_long = size + len(l["text"]) > MAX_CHARS
        if new_page or (cur and too_long and (boundary or size > MAX_CHARS * 1.5)):
            parts.append(cur)
            cur, size = [], 0
        cur.append(l)
        size += len(l["text"])
    if cur:
        parts.append(cur)
    return parts


def build(doc_meta: dict) -> list[Chunk]:
    doc_id = doc_meta["document_id"]
    prefix = "inkjet" if doc_meta["product_line"] == "inkjet" else "laser"
    doc_dir = PROCESSED_DIR / doc_id
    toc = json.loads((doc_dir / "toc.json").read_text(encoding="utf-8"))
    start = first_content_page(toc)

    chunks: list[Chunk] = []
    state = {"crumb": None, "title": None, "related": None, "model_heading": None, "heading": None,
             "inline": None, "inline_open": False}
    buf: list[dict] = []  # 각 줄에 pdf_page·printed_page를 붙여 담는다
    skipping = False

    def flush() -> None:
        nonlocal buf
        body = [l for l in buf if l["kind"] != "heading"]
        if not any(l["kind"] in ("body", "small") and not SCOPE_ONLY.match(l["text"]) for l in body):
            buf = []
            return
        models = applicable_models(doc_id, state["related"], state["model_heading"], state["inline"])
        if not models:  # 범위 밖 모델 전용 구간
            buf = []
            return
        crumb, title = state["crumb"], state["title"]
        # 경로 끝이 이미 쪽 제목이면 제목을 다시 붙이지 않는다
        section = crumb if crumb and title and crumb.endswith(title) else " > ".join(x for x in [crumb, title] if x)
        if state["model_heading"]:
            section += f" › {state['model_heading']}"
        if state["heading"]:
            section += f" › {state['heading']}"
        for part in split_long(buf):
            text = join_lines(part)
            chunks.append(Chunk(
                chunk_id=f"{prefix}_{len(chunks) + 1:04d}",
                document_id=doc_id,
                applicable_models=models,
                source_url=doc_meta["source_url"],
                title=doc_meta["title"],
                section=section,
                pdf_page=part[0]["pdf_page"],
                pdf_page_end=part[-1]["pdf_page"] if part[-1]["pdf_page"] != part[0]["pdf_page"] else None,
                printed_page=part[0]["printed_page"],
                version=doc_meta["version"],
                collected_at=doc_meta["collected_at"],
                chunk_type="procedure" if any(STEP.match(l["text"]) for l in part) else "text",
                product_line=doc_meta["product_line"],
                text=text,
            ))
        buf = []

    with open(doc_dir / "pages.jsonl", encoding="utf-8") as f:
        for page in map(json.loads, f):
            if page["pdf_page"] < start:
                continue
            for l in page["lines"]:
                kind = l["kind"]
                if kind in ("page_number", "callout"):
                    continue
                if kind == "breadcrumb":
                    state["crumb"] = re.sub(r"\s+", " ", l["text"].removeprefix("Home > ")).strip()
                    continue
                if kind == "title":
                    flush()
                    state.update(title=l["text"], related=None, model_heading=None, heading=None,
                                 inline=None, inline_open=False)
                    skipping = False
                    continue
                if kind == "model_heading":
                    flush()
                    state.update(model_heading=l["text"].rstrip("/"), heading=None, inline=None, inline_open=False)
                    skipping = False
                    continue
                if kind == "heading":
                    if re.fullmatch(r"[a-z]", l["text"]):  # 그림 속 a, b, c 표시
                        continue
                    if state["inline"]:  # 괄호 범위는 소제목·경고 상자 앞에서 끝난다
                        flush()
                        state.update(inline=None, inline_open=False)
                    if l["text"] in NOTE_HEADINGS:  # 경고 상자: 소제목이 아니라 본문 표시로 둔다
                        buf.append({**l, "text": f"[{l['text']}]",
                                    "pdf_page": page["pdf_page"], "printed_page": page["printed_page"]})
                        continue
                    flush()
                    skipping = l["text"] in SKIP_HEADINGS
                    state["heading"] = None if skipping else l["text"]
                    continue
                text = l["text"]
                if text.startswith(RELATED):
                    flush()
                    state.update(related=text.removeprefix(RELATED).strip(), inline=None, inline_open=False)
                    continue
                if state["related"] and state["related"].endswith("/") and ONLY_MODELS.match(text):
                    state["related"] += text  # 두 줄로 넘어간 "관련 모델:" 목록
                    continue
                if text.startswith(">>") or skipping:
                    continue
                if ONLY_MODELS.match(text):  # 이동 링크가 다음 줄로 넘어간 모델 목록
                    continue
                # --- 괄호 모델 범위 (본문만. 표 칸의 괄호는 표 처리에서 다룬다)
                if kind == "body" and state["inline_open"]:  # 앞 줄에서 넘어온 괄호 목록의 나머지
                    rest, closed, _ = text.partition(")")
                    state["inline"] += rest
                    state["inline_open"] = not closed
                scope = INLINE_SCOPE.match(text) if kind == "body" else None
                if scope:
                    carry = []  # 바로 앞의 "[중요]"·글머리표는 새 범위의 일부
                    while buf and buf[-1]["kind"] in ("heading", "bullet"):
                        carry.insert(0, buf.pop())
                    flush()
                    buf.extend(carry)
                    state.update(inline=scope.group(1), inline_open=scope.group(2) is None)
                elif state["inline"] and (STEP.match(text) or SUBSTEP.match(text) or kind == "bullet"):
                    flush()  # 다음 단계·글머리표부터는 원래 범위로 돌아간다
                    state.update(inline=None, inline_open=False)
                buf.append({**l, "pdf_page": page["pdf_page"], "printed_page": page["printed_page"]})
    flush()
    return chunks


def show_page(doc_id: str, pdf_page: int) -> None:
    with open(CHUNKS_PATH, encoding="utf-8") as f:
        for c in map(json.loads, f):
            end = c["pdf_page_end"] or c["pdf_page"]
            if c["document_id"] == doc_id and c["pdf_page"] <= pdf_page <= end:
                print(f"--- {c['chunk_id']} · PDF {c['pdf_page']}~{end} · {c['chunk_type']} · {c['applicable_models']}")
                print(f"    {c['section']}")
                print("    " + c["text"][:200].replace("\n", "\n    "))


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--page", nargs=2, metavar=("DOC_ID", "PDF_PAGE"))
    args = p.parse_args()
    if args.page:
        show_page(args.page[0], int(args.page[1]))
        return
    all_chunks: list[Chunk] = []
    for doc_meta in metadata()["documents"]:
        chunks = build(doc_meta)
        lengths = sorted(len(c.text) for c in chunks)
        types = Counter(c.chunk_type for c in chunks)
        scoped = sum(len(c.applicable_models) < 5 for c in chunks)
        print(f"{doc_meta['document_id']}: 청크 {len(chunks)}개 · 길이 중앙값 {lengths[len(lengths) // 2]}자"
              f" · 최대 {lengths[-1]}자 · {dict(types)} · 일부 모델 전용 {scoped}개")
        all_chunks += chunks
    with open(CHUNKS_PATH, "w", encoding="utf-8") as f:
        for c in all_chunks:
            f.write(c.model_dump_json() + "\n")
    print(f"→ {CHUNKS_PATH.relative_to(PROCESSED_DIR.parent.parent)} ({len(all_chunks)}개)")


if __name__ == "__main__":
    main()