"""빠른 설정 가이드(QSG) PDF → schemas.Chunk 목록 (Day-2 추가 자료, BROTHER10-PUBLIC-v2).

설명서(MAN)와 달리 목차·경로(Home > …)·"관련 모델:" 줄이 없고, 한 쪽에 단계 여러 개가 단·격자로 놓여 있어
chunk.py의 규칙을 쓰지 않고 PDF에서 바로 줄을 읽어 단계마다 자른다. (2026-11-24 조사, 두 문서 9쪽 전부)

배치 (metadata.json의 "layout")
- columns (QSG-INKJET-CVT830, 516×729): 좌우 2단. 왼쪽 단 → 오른쪽 단 → 다음 쪽 순서로 읽는다
  ("다음 열에서 계속"). 단계 머리는 BrotherNum 글꼴의 "a 제품 포장 풀기 …"(a~m)이고, 바로 아래 13.9pt 줄은
  제목의 둘째 줄이다 ("g 기본 제공 잉크로 잉크 탱크 채" + "우기").
- grid (QSG-LASER-CVL2480, 729×1032): 24pt 단계 번호(1~8) + 14pt 제목이 격자로 놓인다. 줄마다 위·왼쪽에 있는
  단계 머리 중 가장 가까운 것(아래쪽 → 오른쪽 우선)에 붙인다. 번호 없는 14pt 제목("제품 포장 풀기 및 구성품 점검")도
  단계 머리로 본다. 굵은 14pt("설정 완료")는 본문 속 표시라 머리가 아니다.

적용 모델 (applicable_models)
- 단계 제목의 모델 목록: "c 전화선 코드 연결 (MFC-T930DW / MFC-T935DW)", "전화선 연결 (MFC 모델의 경우)"
- 단계 첫머리 문장 "MFC-T930DW / MFC-T935DW 모델만 이 단계를 따르십시오." → 그 단계 전체
- 잉크젯: 모델 코드만 있는 9pt 줄(여러 줄이면 합침)은 그 아래 구간의 적용 모델이다. 다음 모델 줄·다음 단계에서
  바뀌고, 같은 단 안에서 40pt 넘게 떨어지거나 구간 첫 줄보다 10pt 넘게 왼쪽에서 시작하는 줄이 나오면 단계 공통으로
  돌아간다 (잉크젯 5쪽 j "인쇄 품질 점검 시트가 인쇄됩니다.", 7쪽 m "무선 설정에 성공하면 …").
- 레이저: "LCD 모델의 경우:"·"터치스크린 모델의 경우:"·"• LCD DCP 모델의 경우:" 표시 아래(가로 160pt 띠 안,
  세로로 이어진 줄)만 그 모델 갈래다. 갈래별 모델은 metadata의 model_groups (설명서 PDF 622쪽 LCD 행 기준).
- 표지·첫 문단의 모델 목록은 버린다 (범위 밖 모델까지 모두 나열한 목록이라 적용 모델이 아니다).
- 지정 모델과 교집합이 없으면(범위 밖 모델 전용 구간) 청크를 만들지 않는다.

자르는 기준: 단계가 바뀌면, 적용 모델 구간이 바뀌면, 쪽이 바뀌면 (pdf_page를 정확히 대기 위해).
같은 쪽에서 왼쪽 단 끝 → 오른쪽 단 첫머리로 이어지는 단계는 한 청크로 둔다.
"""
from __future__ import annotations

import re

import pymupdf

from src.common.config import ROOT
from src.common.schemas import Chunk
from src.data.model_tagger import models_in
from src.data.spacing import needs_space

MAX_CHARS = 900
MIN_LETTERS = 4
GUIDE = "빠른 설정 가이드"
STEP = re.compile(r"^\d{1,2}\.(\s|$)")
MODEL_ONLY = re.compile(r"^[\s/]*((DCP|MFC|HL)-[A-Z0-9]+[\s/]*)+$")
ONLY_THIS_STEP = re.compile(r"^((?:(?:DCP|MFC|HL)-[A-Z0-9]+[\s/]*)+)모델만")  # "MFC-T930DW / MFC-T935DW 모델만 이 단계를…"
FAMILY_SCOPE = re.compile(r"\((DCP|MFC|HL) 모델의 경우\)")
GROUP_LABEL = re.compile(r"^[•\s]*(LCD|터치스크린)(?:\s+(DCP|MFC|HL))?\s*모델의 경우:?$")
INK_STEP = re.compile(r"^([a-z])\s+(\S.*)$")
PUA = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ue000-\uf8ff«»]")  # 아이콘 글리프 (Wingdings의 \x84 등)
ICON_FONTS = ("Wingdings", "ITCZapfDingbat")
NOISE = re.compile(r"^(다음 열에서 계속|KO|KOR|버전 \S+|D0[0-9A-Z]{7}-\d{2}|\d{1,2}|\d-[A-Z]|©.*)$")
ROW_GAP = 16  # 같은 높이의 조각을 한 줄로 합치는 가로 간격 (pt). 레이저 5쪽 LCD·터치스크린 두 갈래 사이는 20
SCOPE_GAP = 40  # 잉크젯 모델 구간이 끝나는 세로 간격 (pt)
BAND = 160  # 레이저 모델 갈래 표시의 가로 띠 폭 (pt). 8단계 오른쪽 공통 열은 165 떨어져 있다
BAND_GAP = 30  # 레이저 갈래 띠 안에서 세로로 이어진다고 보는 간격 (pt)
COLUMN_STEP = 20  # 레이저 단계 안에서 같은 세로 열로 보는 왼쪽 끝 간격 (pt)


def _is_bold(font: str) -> bool:
    return ",B" in font or "Bo" in font or "Bold" in font


def page_rows(page: pymupdf.Page, split_x: float | None = None) -> list[dict]:
    """쪽의 줄 조각을 읽고, 같은 높이에서 가로로 붙은 조각("2." + "또는 을 눌러 …")은 한 줄로 합친다.
    split_x가 있으면(2단) 단 경계를 넘어 합치지 않는다 (잉크젯 6쪽: 왼쪽 단 끝과 오른쪽 "m 수동 무선 설정")."""
    frags = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if not s["font"].startswith(ICON_FONTS)]  # 띄어쓰기 조각은 남긴다
            text = re.sub(r"\s+", " ", PUA.sub("", "".join(s["text"] for s in spans))).strip()
            spans = [s for s in spans if PUA.sub("", s["text"]).strip()]
            if not text or not spans:
                continue
            x0, y0, x1, y1 = line["bbox"]
            frags.append({"x0": x0, "y0": y0, "x1": x1, "y1": y1, "size": round(spans[0]["size"], 1),
                          "font": spans[0]["font"], "text": text})
    frags.sort(key=lambda f: (round(f["y0"]), f["x0"]))
    rows: list[dict] = []
    for f in frags:
        for r in rows:
            gap = max(f["x0"] - r["x1"], r["x0"] - f["x1"])
            cross = split_x is not None and (r["x0"] < split_x) != (f["x0"] < split_x)
            if (abs(r["y0"] - f["y0"]) <= 3.5 and -1 <= gap <= ROW_GAP and r["size"] < 20 and f["size"] < 20
                    and not cross):
                left, right = (r, f) if f["x0"] >= r["x0"] else (f, r)
                if STEP.match(right["text"]):  # 오른쪽 조각이 단계 번호로 시작하면 옆 갈래의 다른 절차다
                    continue
                r.update(text=f"{left['text']} {right['text']}", x0=min(r["x0"], f["x0"]), x1=max(r["x1"], f["x1"]),
                         size=left["size"], font=left["font"])
                break
        else:
            rows.append(dict(f))
    return rows


def _join(rows: list[dict]) -> str:
    out: list[str] = []
    for r in rows:
        t = r["text"]
        if not out or STEP.match(t) or t.startswith("•") or r["size"] >= 13 or out[-1].endswith(":") or t == "참고":
            out.append(f"[{t}]" if t == "참고" else t)
            continue
        prev = out[-1]
        hangul = re.search(r"[가-힣]$", prev) and re.match(r"[가-힣]", t)
        out[-1] = prev + ("" if hangul and not needs_space(prev, t) else " ") + t
    return "\n".join(out)


def _title_join(a: str, b: str) -> str:
    hangul = re.search(r"[가-힣]$", a) and re.match(r"[가-힣]", b)
    return a + ("" if hangul and not needs_space(a, b) else " ") + b


def _scope_of_title(title: str, targets: list[str]) -> set[str] | None:
    codes = models_in(title)
    if codes:
        return set(codes)
    fam = FAMILY_SCOPE.search(title)
    if fam:
        return {c for c in targets if c.startswith(fam.group(1) + "-")}
    return None


# ---------------------------------------------------------------- 읽는 순서 → [(단계, 줄들)]
def _steps_columns(pdf: pymupdf.Document) -> tuple[list[dict], dict[int, str]]:
    """잉크젯: 왼쪽 단 → 오른쪽 단 → 다음 쪽. 단계 머리에서 새 단계."""
    printed: dict[int, str] = {}
    seq: list[dict] = []
    for page in pdf:
        no, half, height = page.number + 1, page.rect.width / 2, page.rect.height
        for r in page_rows(page, split_x=half):
            if r["size"] == 10.0 and r["text"].isdigit() and r["y0"] > height - 40:
                printed[no] = r["text"]
                continue
            seq.append({**r, "pdf_page": no, "col": 0 if r["x0"] < half else 1})
    seq.sort(key=lambda r: (r["pdf_page"], r["col"], round(r["y0"]), r["x0"]))

    steps = [{"title": None, "rows": []}]  # 첫 단계 머리 전 = 머리말
    last_title_row = None
    for r in seq:
        m = INK_STEP.match(r["text"]) if r["font"].startswith("BrotherNum") and r["size"] >= 7 else None
        if m:
            steps.append({"title": r["text"], "rows": []})
            last_title_row = r
            continue
        h = last_title_row
        if (h and r["size"] >= 13 and r["pdf_page"] == h["pdf_page"] and r["col"] == h["col"]
                and 10 <= r["x0"] - h["x0"] <= 35 and 0 < r["y0"] - h["y0"] < 22):
            steps[-1]["title"] = _title_join(steps[-1]["title"], r["text"])
            last_title_row = {**h, "y0": r["y0"]}
            continue
        last_title_row = None
        steps[-1]["rows"].append(r)
    return steps, printed


def _steps_grid(pdf: pymupdf.Document) -> tuple[list[dict], dict[int, str]]:
    """레이저: 줄마다 위·왼쪽의 가장 가까운 단계 머리에 붙인다."""
    steps = [{"title": None, "rows": []}]
    for page in pdf:
        no = page.number + 1
        rows = page_rows(page)
        heads: list[dict] = []
        used: set[int] = set()
        for i, r in enumerate(rows):
            if r["size"] >= 20 and r["text"].isdigit():
                t = next((j for j, s in enumerate(rows) if j not in used and 13 <= s["size"] <= 15
                          and 0 <= s["x0"] - r["x1"] <= 30 and abs(s["y0"] - r["y0"]) < 12), None)
                if t is None:
                    continue
                used |= {i, t}
                title, ty = rows[t]["text"], rows[t]["y0"]
                for j, s in sorted(enumerate(rows), key=lambda p: p[1]["y0"]):  # 제목 둘째 줄
                    if (j not in used and 13 <= s["size"] <= 15 and abs(s["x0"] - rows[t]["x0"]) <= 3
                            and 0 < s["y0"] - ty < 20):
                        title, ty = _title_join(title, s["text"]), s["y0"]
                        used.add(j)
                heads.append({"x0": r["x0"], "y0": r["y0"], "title": f"{r['text']} {title}", "rows": []})
        for i, r in enumerate(rows):
            if i not in used and 13 <= r["size"] <= 15 and not _is_bold(r["font"]) and not NOISE.match(r["text"]):
                used.add(i)
                heads.append({"x0": r["x0"], "y0": r["y0"], "title": r["text"], "rows": []})
        for i, r in enumerate(rows):
            if i in used:
                continue
            above = [h for h in heads if h["y0"] <= r["y0"] + 3 and h["x0"] <= r["x0"] + 35]
            target = max(above, key=lambda h: (h["y0"], h["x0"])) if above else (steps[-1] if no > 1 else steps[0])
            target["rows"].append({**r, "pdf_page": no})
        steps += sorted(heads, key=lambda h: (h["y0"], h["x0"]))
    for s in steps:
        s["rows"] = _column_order(s["rows"])
    return steps, {}


def _column_order(rows: list[dict]) -> list[dict]:
    """격자 단계 안의 줄을 세로 열(왼쪽 끝이 COLUMN_STEP 안에서 이어지는 줄들)마다 위→아래로 읽는다.
    그림 속 이름표("토너 카트리지 및 드럼 유니트")가 옆 참고 상자 문장 사이에 끼지 않게 한다."""
    out: list[dict] = []
    for page in sorted({r["pdf_page"] for r in rows}):
        mine = sorted((r for r in rows if r["pdf_page"] == page), key=lambda r: r["x0"])
        cols: list[list[dict]] = []
        for r in mine:
            if cols and r["x0"] - cols[-1][-1]["x0"] <= COLUMN_STEP:
                cols[-1].append(r)
            else:
                cols.append([r])
        for c in cols:
            out += sorted(c, key=lambda r: (round(r["y0"]), r["x0"]))
    return out


# ---------------------------------------------------------------- 단계 안의 적용 모델 구간
def _blocks_columns(rows: list[dict]) -> list[tuple[str | None, set[str] | None, list[dict]]]:
    """잉크젯: 모델 코드만 있는 9pt 줄부터 다음 구간까지. [(구간 이름, 모델, 줄들)]"""
    blocks: list[tuple[str | None, set[str] | None, list[dict]]] = [(None, None, [])]
    marker: dict | None = None  # 지금 구간의 모델 줄
    for r in rows:
        if MODEL_ONLY.match(r["text"]) and r["size"] >= 8.5:
            name, _, cur = blocks[-1]
            if marker and not cur and abs(r["x0"] - marker["x0"]) <= 3 and 0 < r["y0"] - marker["y1"] < 15:
                name = f"{name} / {r['text']}"  # 여러 줄 모델 목록
                blocks[-1] = (name, set(models_in(name)), cur)
            else:
                blocks.append((r["text"], set(models_in(r["text"])), []))
            marker = {**r, "first_x": None}
            continue
        cur = blocks[-1][2]
        if marker and cur:
            last = cur[-1]
            same_col = last["pdf_page"] == r["pdf_page"] and last["col"] == r["col"]
            if not same_col:  # 다음 단·쪽으로 넘어간 구간: 왼쪽 끝 기준을 새 단에서 다시 잡는다
                marker["first_x"] = None
            elif r["y0"] - last["y1"] > SCOPE_GAP or r["x0"] < marker["first_x"] - 10:
                blocks.append((None, None, []))
                marker = None
        if marker and marker["first_x"] is None:
            marker["first_x"] = r["x0"]
        blocks[-1][2].append(r)
    return [b for b in blocks if b[2]]


def _blocks_grid(rows: list[dict], groups: dict[str, list[str]]):
    """레이저: 갈래 표시("LCD 모델의 경우:") 아래 가로 띠 안의 줄만 그 갈래. 나머지는 단계 공통."""
    labels = [r for r in rows if GROUP_LABEL.match(r["text"])]
    taken: dict[int, int] = {}  # 줄 id → 갈래 표시 번호
    for li, lab in enumerate(labels):
        last_y = lab["y1"]
        nxt = min((o["y0"] for o in labels if o is not lab and abs(o["x0"] - lab["x0"]) <= 10
                   and o["pdf_page"] == lab["pdf_page"] and o["y0"] > lab["y0"]), default=1e9)
        for r in rows:
            if (r is lab or id(r) in taken or r["pdf_page"] != lab["pdf_page"] or r in labels
                    or not (lab["x0"] - 5 <= r["x0"] < lab["x0"] + BAND) or not (lab["y0"] < r["y0"] < nxt)):
                continue
            if r["y0"] - last_y > BAND_GAP:
                break
            taken[id(r)] = li
            last_y = r["y1"]
    common = [r for r in rows if id(r) not in taken and r not in labels]
    out: list[tuple[str | None, set[str] | None, list[dict]]] = [(None, None, common)] if common else []
    for li, lab in enumerate(labels):
        g = GROUP_LABEL.match(lab["text"])
        models = {c for c in groups[g.group(1)] if not g.group(2) or c.startswith(g.group(2) + "-")}
        mine = [r for r in rows if taken.get(id(r)) == li]
        if mine:
            out.append((lab["text"].lstrip("• ").rstrip(":"), models, mine))
    return out


# ---------------------------------------------------------------- 청크
def build(doc_meta: dict) -> list[Chunk]:
    doc_id, targets = doc_meta["document_id"], doc_meta["target_models"]
    pdf = pymupdf.open(ROOT / doc_meta["local_file"])
    grid = doc_meta.get("layout") == "grid"
    steps, printed = _steps_grid(pdf) if grid else _steps_columns(pdf)
    per_page: dict[int, int] = {}
    chunks: list[Chunk] = []

    def add(rows: list[dict], models: list[str], section: str) -> None:
        text = _join(rows)
        if len(re.sub(r"[\W\d_]", "", text)) < MIN_LETTERS:
            return
        page = rows[0]["pdf_page"]
        per_page[page] = per_page.get(page, 0) + 1
        chunks.append(Chunk(
            chunk_id=f"{doc_id}#p{page}#{per_page[page]:02d}", document_id=doc_id, applicable_models=models,
            source_url=doc_meta["source_url"], title=doc_meta["title"], section=section, pdf_page=page,
            printed_page=printed.get(page), version=doc_meta["version"], collected_at=doc_meta["collected_at"],
            chunk_type="procedure" if any(STEP.match(r["text"]) for r in rows) else "text",
            product_line=doc_meta["product_line"], text=text,
        ))

    for step in steps:
        rows = [r for r in step["rows"] if not NOISE.match(r["text"])]
        if step["title"] is None:  # 표지·머리말: 표지의 모델 목록(범위 밖 모델 포함)은 버린다
            rows = [r for r in rows if not MODEL_ONLY.match(r["text"]) and r["size"] < 20]
        step_scope = _scope_of_title(step["title"] or "", targets)
        only = next((ONLY_THIS_STEP.match(r["text"]) for r in rows if ONLY_THIS_STEP.match(r["text"])), None)
        if only:
            step_scope = (step_scope or set(targets)) & set(models_in(only.group(1)))
        blocks = _blocks_grid(rows, doc_meta.get("model_groups", {})) if grid else _blocks_columns(rows)
        for name, scope, block_rows in blocks:
            allowed = set(targets)
            for s in (step_scope, scope):
                if s is not None:
                    allowed &= s
            models = [c for c in targets if c in allowed]
            if not models:  # 범위 밖 모델 전용 구간
                continue
            section = " > ".join(x for x in (GUIDE, step["title"]) if x) + (f" › {name}" if name else "")
            part: list[dict] = []
            for r in block_rows:  # 쪽이 바뀌거나 너무 길면 자른다
                if part and (r["pdf_page"] != part[-1]["pdf_page"]
                             or sum(len(p["text"]) for p in part) + len(r["text"]) > MAX_CHARS):
                    add(part, models, section)
                    part = []
                part.append(r)
            if part:
                add(part, models, section)
    return chunks
