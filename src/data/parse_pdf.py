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


def _is_superscript(span: dict, base_size: float) -> bool:
    """표 칸 이름 뒤 각주 번호("인쇄 속도 ¹ ²"): 본 글자보다 작은 숫자만 있는 span."""
    return span["size"] < base_size * 0.9 and re.fullmatch(r"[\s\d]+", span["text"]) is not None


CELL_GAP = 3.0  # 표 칸(9.5pt) 안 글자 사이가 이만큼 벌어지면 다른 칸 (실측 6.2pt, 띄어쓰기는 공백 글자라 0)
INLINE_MODELS = re.compile(r"^\(\s*(DCP|MFC|HL)-")


def raw_spans(line: dict) -> list[dict]:
    """rawdict 줄의 span을 dict 형식(text 포함)으로 바꾸고, 표 칸 크기(9.5pt) span은 글자 간격으로 칸을 나눈다.

    잉크젯 462쪽 "자동 양면 인쇄용지 종류일반 용지, 재생 용지", 레이저 625쪽 "최대 용지 용량일반 용지(80 g/m2)
    최대 250매"는 항목 이름 칸과 값 칸이 span 하나로 나온다. 칸 경계에만 6.2pt 간격이 있어서 그 자리에서 자르고,
    뒤 조각에 cell_start 표시를 붙인다 (split_cells가 새 칸으로 나눔). 두 설명서 24줄 (2026-11-24 조사).
    글자 x는 _xs에 남긴다 (line_vcuts가 세로 괘선 자리를 찾을 때 씀).
    """
    out = []
    for s in line["spans"]:
        chars = s["chars"]
        pieces: list[list[dict]] = [[]]
        for i, c in enumerate(chars):
            prev = chars[i - 1] if i else None
            if (prev is not None and round(s["size"], 1) == 9.5 and c["c"].strip() and prev["c"].strip()
                    and c["bbox"][0] - prev["bbox"][2] >= CELL_GAP):
                pieces.append([])
            pieces[-1].append(c)
        # 머리 칸 뒤 괄호 모델 목록("자동 양면 송신" + "(MFC-L2885DW/…)")은 같은 칸으로 둔다 (table_rows가 행 범위로 씀)
        for j in range(len(pieces) - 1, 0, -1):
            if INLINE_MODELS.match("".join(c["c"] for c in pieces[j])):
                pieces[j - 1] += pieces.pop(j)
        for j, p in enumerate(pieces):
            if not p:
                continue
            bbox = s["bbox"] if len(pieces) == 1 else (p[0]["bbox"][0], s["bbox"][1], p[-1]["bbox"][2], s["bbox"][3])
            out.append({**{k: v for k, v in s.items() if k != "chars"}, "bbox": bbox,
                        "text": "".join(c["c"] for c in p), "cell_start": j > 0,
                        "_xs": [c["bbox"][0] for c in p]})
    return out


def line_vcuts(spans: list[dict], vrules: list[tuple[float, float, float]]) -> list[list[float]]:
    """한 줄 안에서 세로 괘선을 넘어 새 칸이 시작되는 자리 [[글자 위치(strip한 text 기준), x], …].

    잉크젯 298쪽 「오류 메시지」 표 "스캐너 커버가 제대로 잠기지 않았습니다. 스캐너 커버를 들어 올린 다음 다시 닫으"는
    원인 칸과 조치 칸이 한 줄로 나온다 (칸 사이가 띄어쓰기 글자라 CELL_GAP으로는 못 나눔). 줄은 그대로 두고 자리만
    기록한다 — 나누는 건 문제 해결 표를 읽는 table_rows만 한다 (설정 메뉴 표 등 다른 표의 행 복원은 그대로).
    표 칸 글자(9.5pt)에서 띄어쓰기 바로 뒤만 본다 (그림 속 선이 본문 낱말 사이를 지나가는 경우 제외).
    """
    chars: list[tuple[str, float, float, float]] = []  # (글자, x, y 가운데, 크기)
    for s in spans:
        mid = (s["bbox"][1] + s["bbox"][3]) / 2
        chars += [(ch, x, mid, round(s["size"], 1)) for ch, x in zip(s["text"], s.get("_xs") or [], strict=False)]
    text = "".join(c[0] for c in chars)
    lead = len(text) - len(text.lstrip())
    cuts: list[list[float]] = []
    last_ink: float | None = None  # 바로 앞 글자(공백 제외)의 x
    for i, (ch, x, mid, size) in enumerate(chars):
        if not ch.strip():
            continue
        if (last_ink is not None and size == 9.5 and not chars[i - 1][0].strip()
                and any(last_ink < vx - 0.5 <= x and y0 <= mid <= y1 for vx, y0, y1 in vrules)):
            cuts.append([i - lead, round(x, 1)])  # 괘선이 앞 글자와 이 글자 사이(띄어쓰기 자리)를 지나감
        last_ink = x
    return cuts


def page_vrules(page: pymupdf.Page) -> list[tuple[float, float, float]]:
    """쪽의 세로 괘선 (x, y0, y1). 표 칸 경계."""
    found: set[tuple[float, float, float]] = set()
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] == "l":
                a, b = item[1], item[2]
                if abs(a.x - b.x) < 0.5 and abs(a.y - b.y) > 8:
                    found.add((round(a.x, 1), round(min(a.y, b.y), 1), round(max(a.y, b.y), 1)))
            elif item[0] == "re":
                r = item[1]
                if r.width < 1.5 and r.height > 8:
                    found.add((round((r.x0 + r.x1) / 2, 1), round(r.y0, 1), round(r.y1, 1)))
    return sorted(found)


def split_cells(spans: list[dict]) -> list[list[dict]]:
    """한 줄로 추출됐지만 실제로는 표의 다른 칸에 있는 span들을 칸별로 나눈다.

    레이저 627쪽: "인쇄 속도 ¹ ²" | "단면 인쇄 ³" | "•" 가 한 줄(55.9~175.2)로 나와,
    머리 칸·세부 항목 칸·값 칸 글머리표가 붙고 줄 y도 글머리표 높이로 올라가 위 행(Resolution)과 합쳐졌다.
    본문 문장도 공백 span으로 나뉘어 있는 경우가 많아서, 칸 경계는 아래 두 경우로만 좁힌다.
    - 줄 중간·끝의 글머리표 "•" (값 칸의 새 항목)
    - 각주 번호(작은 숫자) 뒤 공백 span 다음에 본 글자가 다시 시작 (다음 칸의 항목 이름)
    """
    base = max(s["size"] for s in spans)
    groups: list[list[dict]] = [[]]
    gap = False  # 앞에 공백만 있는 span이 있었음
    last_ink: dict | None = None  # 같은 칸에서 마지막으로 본 글자 span
    for s in spans:
        if not s["text"].strip():  # 공백 span은 글자 사이 띄어쓰기일 수 있으니 그대로 둔다
            gap = gap or last_ink is not None
            groups[-1].append(s)
            continue
        bullet = s["text"].strip() == "•" and last_ink is not None
        after_note = (gap and last_ink is not None and _is_superscript(last_ink, base)
                      and not _is_superscript(s, base))
        if bullet or after_note or (s.get("cell_start") and last_ink is not None):
            groups.append([])
        groups[-1].append(s)
        gap, last_ink = False, s
    return [g for g in groups if any(s["text"].strip() for s in g)]


def page_lines(page: pymupdf.Page) -> list[dict]:
    lines = []
    vrules = page_vrules(page)
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            spans = raw_spans(line)
            groups = split_cells(spans) if spans else []
            whole = len(groups) == 1
            for spans in groups:
                text = "".join(s["text"] for s in spans).strip()
                if not text:
                    continue
                # 한 칸뿐이면 기존과 같은 줄 bbox, 나눴으면 그 칸 span들의 bbox
                ink = [s for s in spans if s["text"].strip()]  # 공백 span은 높이가 달라 y를 흐린다
                bbox = line["bbox"] if whole else (min(s["bbox"][0] for s in ink), min(s["bbox"][1] for s in ink),
                                                   max(s["bbox"][2] for s in ink), max(s["bbox"][3] for s in ink))
                x0, y0, x1, y1 = (round(v, 1) for v in bbox)
                size = round(spans[0]["size"], 1)
                font = spans[0]["font"]
                record = {"x0": x0, "y0": y0, "x1": x1, "y1": y1, "size": size,
                          "font": font, "text": text, "kind": classify(text, size, font, y0)}
                cuts = line_vcuts(spans, vrules)
                if cuts:
                    record["vcuts"] = cuts
                lines.append(record)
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


RULE_MIN_WIDTH = 40  # 표 괘선으로 볼 가로선 최소 길이 (가장 좁은 칸: 레이저 480쪽 「수신 전화 처리」 왼쪽 열 52pt)


def page_rules(page: pymupdf.Page) -> list[list[float]]:
    """쪽의 가로 괘선 [[y, x0, x1], …] (위에서 아래로).

    문제 해결 장 표(「문제 | 제안」, 「오류 메시지 | 원인 | 조치」, 「잘못된 인쇄 품질 예 | 권장 사항」)는
    행 경계마다 가로선이 있다. 왼쪽 열을 가로지르는 선이 행 경계이고, 오른쪽 열에만 있는 선은 한 행 안의 칸 구분이다
    (잉크젯 350쪽 207.1 · 236.1 = 행 경계, 280.4 = 제안 칸 안 구분). table_rows가 행을 나눌 때 쓴다.
    """
    found: set[tuple[float, float, float]] = set()
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] == "l":
                a, b = item[1], item[2]
                if abs(a.y - b.y) < 0.5 and abs(a.x - b.x) > RULE_MIN_WIDTH:
                    found.add((round(a.y, 1), round(min(a.x, b.x), 1), round(max(a.x, b.x), 1)))
            elif item[0] == "re":
                r = item[1]
                if r.height < 1.5 and r.width > RULE_MIN_WIDTH:
                    found.add((round(r.y0, 1), round(r.x0, 1), round(r.x1, 1)))
    return [list(r) for r in sorted(found)]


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
                "rules": page_rules(page),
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