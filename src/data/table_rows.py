"""선 없는 표(사양표·설정 테이블)를 행 단위로 복원하고, 칸 안의 모델 목록으로 적용 범위를 나눈다.

PDF의 표는 선이 없어 표 인식(find_tables)이 0개를 찾는다. 대신 글자 크기 9.5(kind="small") 줄의
x 위치가 열마다 일정하다 (2026-11-22 조사).

  레이저 622쪽  항목 56 | 세부 항목 158 | 값 312(글머리표) · 326(내용)
  잉크젯 459쪽  항목 56 | 세부 항목 103·237 | 값 296·369(글머리표) · 311·383(내용)
  잉크젯 431쪽  레벨1 56 | 레벨2 179 | 레벨3 284 | 설명 384   (글머리표 없음)

규칙
- 값 열보다 왼쪽은 머리 칸(항목·세부 항목·레벨). 열마다 칸을 따로 기억하고, 어떤 열에 새 칸이 생기면
  그 열과 오른쪽 열의 칸만 바뀐다 (레벨1 하나 아래 레벨2 여러 개).
- 머리 칸 아래의 모델 목록 줄("(DCP-T830DW/" + "DCP-T835DW)")은 새 행이 아니라 그 칸의 적용 범위다.
- 값 칸 안에서 글머리표(•)로 시작하거나, 글머리표 없이 "(모델 목록)"으로 시작하는 항목이 모델별 값이다. 항목 첫 줄(들)이 모델 목록이면
  ("(HL-L2464DW/…)" 또는 괄호 없는 "DCP-T830DW/DCP-T835DW/") 그 항목만 해당 모델에 적용한다.
  예: 레이저 622쪽 메모리 용량 128 MB(HL-L2464DW 등) / 256 MB(DCP-L2605DW 등), LCD 종류.
"""
from __future__ import annotations

import re

from src.data.spacing import needs_space

MODEL_LIST = re.compile(r"^\(?[\s/]*((DCP|MFC|HL)-[A-Z0-9]+[\s/]*)+\)?$")
MODEL_CODE = re.compile(r"(?:DCP|MFC|HL)-[A-Z0-9]+")
SAME_CELL_GAP = 16  # 같은 칸 안에서 줄이 넘어갈 때의 y 간격 상한 (다음 행은 17 이상)
X_TOL = 6
HEADER_ROW = re.compile(r"^레벨 1\b")  # 설정 테이블의 머리글 행
# 첫 열 머리글이 "적용 가능한 모델"인 표 (레이저 172·176·212·223·230·241·542·630·631쪽):
# 그 아래 모델 목록 줄은 머리 칸의 적용 범위가 아니라 행마다 새 칸이다.
# 예: 223쪽 동보 전송 그룹 — MFC-L2800DW/MFC-L2805DW 20 · 209 | MFC-L2820DW/MFC-L2885DW/… 20 · 199
MODEL_HEADER = "적용 가능한 모델"
# 방향 · 위치 머리글 "상단 (1)" … "오른쪽 (4)" (잉크젯 51 · 67쪽, 레이저 55쪽 인쇄·스캔 불가능 영역).
# 값이 열 위치로만 머리글과 맞물려 있어 "봉투용지 › 12mm › 3mm › 12mm: 3mm"처럼 짝을 잃는다 → 열 이름과 값을 쌍으로 남긴다.
DIRECTION = re.compile(r"^(상단|하단|왼쪽|오른쪽)\s*\(\d\)$")


def _direction_rows(lines: list[dict]) -> list[dict]:
    """방향 머리글 표 → 행마다 "머리 칸 › 상단 12mm · 왼쪽 3mm …".

    한 열에 머리글이 두 줄이면 ("상단 (1)" 아래 "하단 (3)") 그 열 값은 두 방향 모두에 해당한다 → "상단·하단 3mm".
    값 칸이 여러 줄이면 ("(ADF)" "1.0 mm" "(스캐너 유리)" "3.0 mm") 머리 칸 없는 줄은 앞 행의 같은 열에 잇는다.
    """
    heads = [l for l in lines if DIRECTION.match(l["text"].strip())]
    bottom = max(l["y0"] for l in heads)
    first_dir_x = min(l["x0"] for l in heads)
    dir_cols: dict[float, list[str]] = {}
    for l in sorted(heads, key=lambda l: (l["x0"], l["y0"])):
        x = next((c for c in dir_cols if abs(c - l["x0"]) <= X_TOL), l["x0"])
        dir_cols.setdefault(x, []).append(DIRECTION.match(l["text"].strip()).group(1))
    labels = {x: "·".join(names) for x, names in dir_cols.items()}

    def dir_col(x: float) -> float:
        return min(labels, key=lambda c: abs(c - x))

    body = [l for l in lines if l["y0"] > bottom + 2 and l["kind"] == "small"]
    pieces: list[dict] = []
    path: dict[float, str] = {}  # 머리 칸 열 x → 글
    row: dict | None = None      # {"values": {열: [글]}, "meta"}

    def emit() -> None:
        if row and row["values"]:
            head = " › ".join(path[c] for c in sorted(path))
            vals = " · ".join(f"{labels[c]} {' '.join(row['values'][c])}" for c in sorted(row["values"]))
            pieces.append({"text": f"{head} › {vals}" if head else vals, "scope": None, **row["meta"]})

    for band in _bands(body):
        head_cells = [l for l in band if l["x0"] < first_dir_x - X_TOL]
        value_cells = [l for l in band if l["x0"] >= first_dir_x - X_TOL]
        if head_cells:  # 새 행
            emit()
            for l in head_cells:
                for k in [k for k in path if k >= l["x0"] - X_TOL]:
                    del path[k]
                path[l["x0"]] = l["text"].strip()
            row = {"values": {}, "meta": {"pdf_page": band[0]["pdf_page"], "printed_page": band[0]["printed_page"]}}
        elif row is None:
            continue
        for l in value_cells:
            row["values"].setdefault(dir_col(l["x0"]), []).append(l["text"].strip())
    emit()
    return pieces


def _bands(lines: list[dict]) -> list[list[dict]]:
    """같은 쪽에서 y가 2 이내인 줄끼리 한 줄(띠)로, 왼쪽부터."""
    out: list[list[dict]] = []
    for l in sorted(lines, key=lambda l: (l["pdf_page"], l["y0"], l["x0"])):
        if out and out[-1][0]["pdf_page"] == l["pdf_page"] and abs(l["y0"] - out[-1][0]["y0"]) < 2:
            out[-1].append(l)
        else:
            out.append([l])
    return [sorted(b, key=lambda l: l["x0"]) for b in out]
# 머리 칸 항목 이름 뒤에 붙은 모델 목록: "자동 양면 송신(MFC-L2885DW/…)" (레이저 625쪽). 줄이 넘어가 ")"가 다음 줄에 올 수 있음
HEAD_INLINE_LIST = re.compile(r"\s*\((?=\s*(?:DCP|MFC|HL)-)[^()]*\)?\s*$")
ARROW_GLYPH = re.compile(r"(?<![A-Za-z])uu(?![A-Za-z])")  # PDF의 화살표(→) 글리프가 "uu"로 추출됨


def _columns(lines: list[dict]) -> list[float]:
    xs = sorted(l["x0"] for l in lines if l["kind"] == "small")
    cols: list[float] = []
    for x in xs:
        if not cols or x - cols[-1] > X_TOL:
            cols.append(x)
    return cols


def is_table(lines: list[dict]) -> bool:
    """표 칸 줄(small)의 열이 2개 이상이면 표로 본다 (참고 상자처럼 한 열이면 표가 아님)."""
    cols = _columns(lines)
    return len(cols) >= 2 and cols[-1] - cols[0] > 40


def _reading_order(lines: list[dict]) -> list[dict]:
    """쪽 순서대로, 같은 쪽에서 y가 2 이내인 줄은 한 줄로 보고 왼쪽부터.
    (글머리표 y가 내용보다 0.4쯤 위에 찍혀 있음)"""
    bands: list[list[dict]] = []
    for l in sorted(lines, key=lambda l: (l["pdf_page"], l["y0"])):
        if bands and l["pdf_page"] == bands[-1][0]["pdf_page"] and l["y0"] - bands[-1][0]["y0"] < 2:
            bands[-1].append(l)
        else:
            bands.append([l])
    return [l for band in bands for l in sorted(band, key=lambda l: l["x0"])]


def _codes(texts: list[str]) -> list[str]:
    return [c for t in texts for c in MODEL_CODE.findall(t)]


def _join(texts: list[str]) -> str:
    """칸 안에서 넘어간 줄을 잇는다. 한글끼리 만나면 띄어쓰기 자리인지 판단 ("용지 입" + "력" → "용지 입력")."""
    out = ""
    for t in texts:
        if out and re.search(r"[가-힣]$", out) and re.match(r"[가-힣]", t) and not needs_space(out, t):
            out += t
        else:
            out = f"{out} {t}" if out else t
    return ARROW_GLYPH.sub("→", out)


def _row_scope(cells: list[dict]) -> str | None:
    scopes = [set(_codes(c["scope"])) for c in cells if c["scope"]]
    return "/".join(sorted(set.intersection(*scopes))) if scopes else None


# --- 문제 해결 장 표: 열 머리글 행이 있고 행마다 가로 괘선이 있다 ---
# 머리글 첫 칸 → 나머지 칸 이름. 글머리표 x로 값 열을 잡으면 왼쪽 열 글머리표("• 진한 농도로 인쇄됨")를 값으로 읽어
# 행이 섞이고(잉크젯 350쪽 · 레이저 482쪽), 쪽 맨 위에 되풀이된 머리글을 행 제목으로 읽는다(잉크젯 353쪽).
HEADER_FIRST = {"문제", "오류 메시지", "원인", "잘못된 인쇄 품질 예", "확인"}
HEADER_REST = {"제안", "원인", "조치", "인터페이스", "권장 사항"}
HEAD_LINE_GAP = 13  # 왼쪽 열에서 줄 간격이 이보다 크면 다른 설명 (칸 안 줄넘김 11.4, 그림 설명 두 개 14.8 — 레이저 477쪽)
ROW_MAX_CHARS = 900  # 한 행이 이보다 길면 글머리표 · 문단 경계에서 나누고 조각마다 행 제목을 다시 붙인다 (chunk.MAX_CHARS)


def _header_band(lines: list[dict]) -> list[dict] | None:
    """lines 맨 위 띠가 문제 해결 표 머리글("문제 | 제안" 등)이면 그 줄들."""
    small = [l for l in lines if l["kind"] == "small"]
    if not small:
        return None
    top = min(small, key=lambda l: (l["pdf_page"], l["y0"]))
    band = sorted((l for l in small if l["pdf_page"] == top["pdf_page"] and abs(l["y0"] - top["y0"]) < 2),
                  key=lambda l: l["x0"])
    texts = [l["text"].strip() for l in band]
    if len(band) >= 2 and texts[0] in HEADER_FIRST and all(t in HEADER_REST for t in texts[1:]):
        return band
    return None


def _split_vcuts(line: dict) -> list[dict]:
    """세로 괘선을 넘는 줄(parse_pdf.line_vcuts)을 칸별 줄로 나눈다.
    예: 잉크젯 298쪽 "스캐너 커버가 제대로 잠기지 않았습니다." (원인) | "스캐너 커버를 들어 올린 다음 다시 닫으" (조치)."""
    cuts = line.get("vcuts") or []
    if not cuts:
        return [line]
    text, out, start, x = line["text"], [], 0, line["x0"]
    for offset, cut_x in [*cuts, [len(line["text"]), None]]:
        piece = text[start:int(offset)].strip()
        if piece:
            out.append({**{k: v for k, v in line.items() if k != "vcuts"}, "text": piece, "x0": x})
        start, x = int(offset), cut_x
    return out


def _is_model_list(l: dict) -> bool:
    return l["kind"] == "small" and MODEL_LIST.match(l["text"].strip()) is not None


def _trailing_list(col_lines: list[dict]) -> bool:
    """칸 글 뒤에 붙고, 그 뒤로 더 글이 없는 모델 목록인가
    (잉크젯 299쪽 원인 칸 "…들어가지 않았습니다." 다음 "(DCP-T530DW/…DCP-T735DW)" → 그 원인 · 조치 쌍 전체의 범위).
    칸 맨 앞이거나 뒤에 글이 이어지면 그 항목의 범위다 (_scoped_items)."""
    idx = [i for i, l in enumerate(col_lines) if _is_model_list(l)]
    if not idx:
        return False
    content = [i for i, l in enumerate(col_lines) if l["kind"] != "bullet" and not _is_model_list(l)]
    return bool(content) and min(content) < idx[0] and max(content) < idx[0]


def _starts_item(l: dict, prev: dict) -> bool:
    """괄호 모델 목록이 새 문단을 여는가 (앞 줄과 문단 간격만큼 떨어져 있음, 잉크젯 360쪽 "(MFC-T930DW/…)")."""
    return l["text"].lstrip().startswith("(") and l["y0"] - prev["y0"] > SAME_CELL_GAP - 2


def _scoped_items(lines: list[dict]) -> tuple[list[dict], list[list[dict]]]:
    """한 칸의 줄 → (첫 항목 앞 줄들, 항목들). 항목은 글머리표 또는 새 문단을 여는 괄호 모델 목록에서 시작한다."""
    rest: list[dict] = []
    items: list[list[dict]] = []
    for i, l in enumerate(lines):
        bullet = l["kind"] == "bullet" and l["text"].strip() == "•"
        opens = _is_model_list(l) and l["text"].lstrip().startswith("(") and (
            i == 0 or _starts_item(l, lines[i - 1])) and not (items and all(o["kind"] == "bullet" for o in items[-1]))
        if bullet or opens:
            items.append([l])
        elif items:
            items[-1].append(l)
        else:
            rest.append(l)
    return rest, items


def _lead_only(item: list[dict], lead: list[dict]) -> bool:
    """모델 목록 줄이 항목 맨 앞(글머리표 다음)에만 있는가."""
    body = [l for l in item if l["kind"] != "bullet"]
    return body[:len(lead)] == lead


def _header_table_rows(lines: list[dict], header: list[dict], rules: dict[int, list] | None) -> list[dict]:
    """머리글 행이 있는 표 → 행마다 "행 제목: 값" 조각.

    - 열은 머리글 칸의 x로 나눈다 (글머리표 위치와 무관).
    - 행 경계는 왼쪽 열을 가로지르는 가로 괘선(parse_pdf.page_rules). 괘선이 없는 쪽이면 왼쪽 열 글이
      SAME_CELL_GAP보다 벌어질 때 새 행.
    - 쪽마다 맨 위에 되풀이된 머리글 행은 뺀다. 왼쪽 열이 빈 행(쪽을 넘겨 이어지는 행)은 앞 행 제목을 이어받는다.
    - 왼쪽 열의 글머리표 · 그림 설명이 여러 개면 " / "로 이어 한 행 제목으로 (예: "진한 농도로 인쇄됨 / 가로 줄무늬 / …").
    - 값 열 안의 글머리표 · 번호 줄은 y 순서대로 앞 글에 잇는다. 값 열이 둘 이상이면("원인 | 조치") 열 이름을 붙인다.
    """
    lines = [p for l in lines for p in _split_vcuts(l)]
    head_texts = [l["text"].strip() for l in header]
    labels = head_texts[1:]
    col_xs = [l["x0"] for l in header]

    def col_of(x: float) -> int:
        return max([i for i, cx in enumerate(col_xs) if x >= cx - X_TOL] or [0])

    def is_header_line(l: dict) -> bool:  # 쪽 맨 위에 되풀이된 머리글 (x가 쪽마다 조금 다를 수 있다)
        same = [o for o in lines if o["pdf_page"] == l["pdf_page"] and abs(o["y0"] - l["y0"]) < 2
                and o["kind"] == "small"]
        return sorted(o["text"].strip() for o in same) == sorted(head_texts)

    body = [l for l in lines if not (l["kind"] == "small" and is_header_line(l))]

    def row_bounds(page: int) -> list[float]:
        page_rules = (rules or {}).get(page) or []
        left = col_xs[0]
        return sorted(r[0] for r in page_rules if r[1] <= left + 2 and r[2] >= col_xs[1] - 10)

    # 행 나누기: (쪽, 행 번호) → 줄들
    grouped: dict[tuple[int, int], list[dict]] = {}
    for page in sorted({l["pdf_page"] for l in body}):
        page_lines = sorted((l for l in body if l["pdf_page"] == page), key=lambda l: (l["y0"], l["x0"]))
        bounds = row_bounds(page)
        if bounds:
            for l in page_lines:
                grouped.setdefault((page, sum(b <= l["y0"] + 1 for b in bounds)), []).append(l)
            continue
        row_no, last_head_y = 0, None
        for l in page_lines:  # 괘선 없음: 왼쪽 열 글이 벌어지면 새 행
            if col_of(l["x0"]) == 0 and l["kind"] != "bullet":
                if last_head_y is not None and l["y0"] - last_head_y > SAME_CELL_GAP:
                    row_no += 1
                last_head_y = l["y0"]
            grouped.setdefault((page, row_no), []).append(l)

    def units(col_lines: list[dict], gap: float = SAME_CELL_GAP) -> list[str]:
        """칸 안의 글을 글머리표 · 문단(gap 넘는 간격) 단위로 묶는다."""
        out: list[list[str]] = []
        bullet, last_y = None, None
        for l in col_lines:
            if l["kind"] == "bullet":
                bullet = l["text"].strip()
                continue
            if bullet is not None or not out or (last_y is not None and l["y0"] - last_y > gap):
                out.append([f"{bullet} {l['text']}" if bullet else l["text"]])
            else:
                out[-1].append(l["text"])
            bullet, last_y = None, l["y0"]
        return [_join(u) for u in out]

    def sub_bounds(page: int) -> list[float]:
        """값 열을 모두 가로지르지만 왼쪽 열은 비켜 가는 괘선 = 한 행 안의 하위 행 경계 (원인 · 조치 쌍).
        원인 칸에만 있는 선(레이저 444쪽 630.0, 조치 칸은 두 원인에 걸친 한 칸)은 하위 행 경계가 아니다."""
        page_rules = (rules or {}).get(page) or []
        bounds = row_bounds(page)  # 표 오른쪽 끝 = 행 경계와 같은 높이 괘선들의 끝 (칸마다 끊겨 있을 수 있다)
        right = max((r[2] for r in page_rules if any(abs(r[0] - b) < 1 for b in bounds)), default=0.0)
        out = []
        for r in page_rules:
            if col_xs[1] - 25 <= r[1] <= col_xs[1] + 2:
                same_y = [o[2] for o in page_rules if abs(o[0] - r[0]) < 1]
                if max(same_y) >= right - 5:
                    out.append(r[0])
        return sorted(set(out))

    def emit(head: str, value_lines: list[dict], scope: str | None) -> None:
        cols: dict[int, list[dict]] = {}
        for l in sorted(value_lines, key=lambda l: (l["pdf_page"], l["y0"], l["x0"])):
            cols.setdefault(col_of(l["x0"]), []).append(l)
        col_units = {c: units(ls) for c, ls in sorted(cols.items()) if 0 < c <= len(labels)}
        if not any(col_units.values()):
            return
        meta = {"pdf_page": value_lines[0]["pdf_page"], "printed_page": value_lines[0]["printed_page"]}
        # 값 조각: 열마다 단위를 이어 붙이되, ROW_MAX_CHARS를 넘으면 나눈다 (조각마다 행 제목)
        parts: list[str] = []
        for c, us in col_units.items():
            label = f"{labels[c - 1]}: " if len(labels) > 1 else ""
            cur = ""
            for u in us:
                if cur and len(head) + len(cur) + len(u) > ROW_MAX_CHARS:
                    parts.append(cur)
                    cur = label + u
                else:
                    cur = f"{cur} {u}" if cur else label + u
            if cur:
                parts.append(cur)
        if len(labels) > 1:  # 열이 여럿이면 짧은 열끼리는 한 조각으로 (원인 / 조치)
            merged: list[str] = []
            for p in parts:
                if merged and len(head) + len(merged[-1]) + len(p) <= ROW_MAX_CHARS:
                    merged[-1] += f" / {p}"
                else:
                    merged.append(p)
            parts = merged
        for p in parts:
            pieces.append({"text": f"{head}: {p}" if head else p, "scope": scope, **meta})

    pieces: list[dict] = []
    prev_head = ""
    carry: dict[int, str] = {}  # 열 → 쪽 끝에서 열린 모델 전용 항목의 범위
    for key in sorted(grouped):
        row_lines = grouped[key]
        head_lines = [l for l in row_lines if col_of(l["x0"]) == 0]
        value_lines = [l for l in row_lines if col_of(l["x0"]) > 0]
        head_units = [u.removeprefix("• ").removeprefix("- ").strip() for u in units(head_lines, HEAD_LINE_GAP)]
        head = " / ".join(u for u in head_units if u) or prev_head
        prev_head = head
        # 하위 행 안에 모델 목록 줄("(DCP-T530DW/…" "DCP-T735DW)")이 있으면 그 하위 행만 해당 모델 전용 조각으로
        # (잉크젯 299쪽 [No Paper Fed]: 수동 급지 슬롯 원인 · 조치는 DCP-T530DW/T730DW 계열만)
        subs = sub_bounds(key[0])
        by_sub: dict[int, list[dict]] = {}
        for l in value_lines:
            by_sub.setdefault(sum(b <= l["y0"] + 1 for b in subs), []).append(l)
        scoped: list[tuple[str, list[dict]]] = []
        common: list[dict] = []
        new_carry: dict[int, str] = {}
        for _, sub_lines in sorted(by_sub.items()):
            by_col: dict[int, list[dict]] = {}
            for l in sorted(sub_lines, key=lambda l: (l["y0"], l["x0"])):
                by_col.setdefault(col_of(l["x0"]), []).append(l)
            listed = [l for l in sub_lines if _is_model_list(l)]
            if listed and any(_trailing_list(ls) for ls in by_col.values()):
                # 칸 글 뒤에 붙은 모델 목록 → 하위 행 전체가 그 모델 전용
                scoped.append(("/".join(_codes([l["text"] for l in listed])), [l for l in sub_lines if l not in listed]))
                continue
            # 칸 맨 앞(글머리표 · 문단 첫 줄)의 모델 목록 → 그 항목만 해당 모델
            # (레이저 495쪽 "• HL-L2464DW/…" WLAN 복구 절차, 잉크젯 360쪽 "(DCP-T530DW/…)" · "(MFC-T930DW/…)" 문단)
            for c, ls in by_col.items():
                rest, items = _scoped_items(ls)
                if rest and carry.get(c) and not head_lines:  # 앞 쪽에서 넘어온 항목의 나머지 (레이저 443 → 444쪽)
                    scoped.append((carry[c], rest))
                    rest = []
                common.extend(rest)
                for i, item in enumerate(items):
                    lead = [l for l in item if _is_model_list(l)]
                    codes = _codes([l["text"] for l in lead])
                    if codes and _lead_only(item, lead):
                        scoped.append(("/".join(codes), [l for l in item if l not in lead]))
                        if i == len(items) - 1:
                            new_carry[c] = "/".join(codes)
                    else:
                        common.extend(item)
        carry = new_carry
        if common and len(labels) > 1:  # 원인 | 조치: 하위 행마다 한 줄 (원인과 조치의 짝을 지킨다)
            keep = {id(l) for l in common}
            for _, sub_lines in sorted(by_sub.items()):
                if any(id(l) in keep for l in sub_lines):
                    emit(head, [l for l in sub_lines if id(l) in keep], None)
        elif common:  # 문제 | 제안: 제안 칸 안의 구분선은 같은 행의 이어지는 제안
            emit(head, common, None)
        for scope, sub_lines in scoped:
            note = f" ({', '.join(scope.split('/'))})"
            if sub_lines:
                emit(f"{head}{note}", sub_lines, scope)
    return pieces


def rows(lines: list[dict], rules: dict[int, list] | None = None) -> list[dict]:
    """표 줄 → 조각 목록. 조각 = {"text", "scope"("A/B/C" 모델 목록 또는 None), "pdf_page", "printed_page"}.

    scope가 None이면 그 표가 속한 구간의 적용 모델을 그대로 쓴다.
    표가 다음 쪽으로 이어지면 쪽 맨 위에 되풀이된 항목 이름은 건너뛰고, 끊긴 모델 목록은 이어 붙인다
    (예: 잉크젯 459쪽 "수동 급지 슬롯 (DCP-T530DW/…" → 460쪽 "DCP-T730DW/DCP-T735DW)").
    """
    if any(DIRECTION.match(l["text"].strip()) for l in lines):
        return _direction_rows(lines)
    header = _header_band(lines)
    if header:  # 문제 해결 장 표 (rules: 쪽 → 가로 괘선, parse_pdf.page_rules)
        return _header_table_rows(lines, header, rules)
    cols = _columns(lines)
    bullets = [l["x0"] for l in lines if l["kind"] == "bullet" and l["text"] == "•"]  # "-"는 '없음' 표시
    value_x = min(bullets) if bullets else cols[-1]
    head_cols = [c for c in cols if c < value_x - X_TOL]

    def head_col(x: float) -> float:
        return min(head_cols, key=lambda c: abs(c - x))

    pieces: list[dict] = []
    cells: dict[float, dict] = {}  # 열 x → {"texts", "scope", "y"}
    values: list[str] = []
    value_metas: list[dict] = []   # values와 같은 순서: 그 값 줄이 있는 쪽
    items: list[list[str]] = []
    item_metas: list[list[dict]] = []  # items와 같은 모양: 항목 줄마다 쪽
    item_x: float | None = None
    row_meta: dict | None = None  # 행의 첫 값이 있는 쪽 (근거 쪽수)
    last_meta = {"pdf_page": lines[0]["pdf_page"], "printed_page": lines[0]["printed_page"]}
    page = lines[0]["pdf_page"]
    open_scope: dict | None = None  # ")"로 아직 닫히지 않은 머리 칸 모델 목록
    model_labels: dict | None = None  # "적용 가능한 모델" 표의 열 머리글 {"cols": {열 x: 이름}, "value": 값 열 이름}

    def by_page(texts: list[str], metas: list[dict], fallback: dict) -> list[tuple[list[str], dict]]:
        """값 줄을 쪽별로 나눈다. 행이 다음 쪽으로 넘어가면 넘어간 값은 그 쪽을 근거 쪽으로 쓴다
        (예: 잉크젯 456쪽 MFC-T930DW 소비 전력의 "전원 Off 약 0.10W"는 457쪽 맨 위)."""
        groups: list[tuple[list[str], dict]] = []
        for t, m in zip(texts, metas, strict=True):
            m = m or fallback
            if groups and groups[-1][1]["pdf_page"] == m["pdf_page"]:
                groups[-1][0].append(t)
            else:
                groups.append(([t], m))
        return groups

    def emit_row() -> None:
        nonlocal values, value_metas, items, item_metas, item_x, row_meta
        meta = row_meta or last_meta
        head = " › ".join(_join(cells[c]["texts"]) for c in sorted(cells) if cells[c]["texts"])
        if model_labels and cells and cells[min(cells)].get("model_row"):
            # 모델 행: 열 머리글을 값 앞에 붙여 "적용 가능한 모델 A/B › 최대 그룹 수 20 › 그룹 내 최대 개수: 209"
            parts = []
            for c in sorted(cells):
                if cells[c]["texts"]:
                    label = model_labels["cols"].get(min(model_labels["cols"], key=lambda k: abs(k - c)), "")
                    parts.append(f"{label} {_join(cells[c]['texts'])}".strip())
            if model_labels["value"]:
                parts.append(model_labels["value"])
            head = " › ".join(parts)
        # 칸의 모델 목록은 다음 줄로 이어질 수 있어서, 칸을 기억해 두고 표를 다 읽은 뒤 범위를 정한다
        row_cells = [cells[c] for c in sorted(cells)]
        if values and not HEADER_ROW.match(head):
            for part, pmeta in by_page(values, value_metas, meta):
                text = f"{head}: {_join(part)}" if head else _join(part)
                pieces.append({"text": text, "scope": None, "_cells": row_cells, **pmeta})
        for it, metas in zip(items, item_metas, strict=True):
            lead = []
            for t in it:  # 항목 앞쪽의 모델 목록 줄들
                if not MODEL_LIST.match(t):
                    break
                lead.append(t)
            item_codes = _codes(lead)
            note = f" ({', '.join(item_codes)})" if item_codes else ""
            for part, pmeta in by_page(it[len(lead):], metas[len(lead):], meta):
                body = _join(part).strip()
                if not body:
                    continue
                pieces.append({"text": f"{head}{note}: {body}", "scope": "/".join(item_codes) or None,
                               "_cells": None if item_codes else row_cells, **pmeta})
        values, value_metas, items, item_metas, item_x, row_meta = [], [], [], [], None, None

    for l in _reading_order(lines):
        x, y, text = l["x0"], l["y0"], l["text"]
        last_meta = {"pdf_page": l["pdf_page"], "printed_page": l["printed_page"]}
        if l["pdf_page"] != page:  # 다음 쪽으로 넘어감: 앞 쪽 칸과 y를 비교하지 않는다
            page = l["pdf_page"]
            for cell in cells.values():
                cell["y"] = -1000.0
        if open_scope is not None:  # 앞 줄에서 열린 머리 칸 모델 목록이 다음 줄(값 열일 수도 있음)로 이어짐
            if l["kind"] != "bullet" and MODEL_LIST.match(text):
                open_scope["scope"].append(text)
                if text.rstrip().endswith(")"):
                    open_scope = None
                continue
            open_scope = None
        if head_cols and x < value_x - X_TOL:  # 머리 칸
            if l["kind"] == "bullet":
                continue
            inline = None
            m = HEAD_INLINE_LIST.search(text)
            if m and m.start() > 0:  # "항목 이름(모델 목록)" → 이름은 칸 글자, 목록은 칸의 적용 범위
                text, inline = text[:m.start()].rstrip(), m.group().strip()
            c = head_col(x)
            cell = cells.get(c)
            if MODEL_LIST.match(text) and cell and cell["texts"]:
                is_header = _join(cell["texts"]) == MODEL_HEADER
                if (is_header or cell.get("model_row")) and (cell["page"] != page or y - cell["y"] > SAME_CELL_GAP):
                    if is_header:  # 머리글 행의 열 이름을 기억한다
                        model_labels = {"cols": {k: _join(v["texts"]) for k, v in cells.items() if v["texts"]},
                                        "value": _join(values)}
                    emit_row()
                    for k in [k for k in cells if k >= c]:
                        del cells[k]
                    cells[c] = {"texts": [text], "scope": [text], "y": y, "page": page, "model_row": True}
                    continue
                if cell.get("model_row"):  # 모델 행 칸의 모델 목록이 다음 줄로 이어짐
                    cell["texts"].append(text)
                    cell["scope"].append(text)
                    cell["y"] = y
                    continue
            if MODEL_LIST.match(text):  # 칸의 적용 범위
                if cell is None:
                    cell = cells[c] = {"texts": [], "scope": [], "y": y, "page": page}
                cell["scope"].append(text)
                cell["y"] = y
                continue
            if cell and cell["page"] != page and text in cell["texts"]:  # 쪽 맨 위에 되풀이된 항목 이름
                cell["y"] = y
                continue
            if cell and y - cell["y"] <= SAME_CELL_GAP:
                cell["texts"].append(text)
                cell["y"] = y
            else:
                emit_row()
                for k in [k for k in cells if k >= c]:
                    del cells[k]
                cell = cells[c] = {"texts": [text], "scope": [], "y": y, "page": page}
            if inline:
                cell["scope"].append(inline)
                open_scope = None if inline.endswith(")") else cell
        elif l["kind"] == "bullet":  # 값 칸의 글머리표 → 새 항목
            row_meta = row_meta or last_meta
            if text == "•":
                items.append([])
                item_metas.append([])
                item_x = x
        elif (MODEL_LIST.match(text) and text.startswith("(")
              and (not items or any(not MODEL_LIST.match(t) for t in items[-1]))):
            # 글머리표 없이 "(모델 목록) 값"이 이어지는 칸: 앞 항목에 값이 이미 있으면 새 항목
            row_meta = row_meta or last_meta
            items.append([text])
            item_metas.append([last_meta])
            item_x = min(item_x, x - 5) if item_x is not None else x - 5
        elif items and item_x is not None and x > item_x + 4:
            items[-1].append(text)
            item_metas[-1].append(last_meta)
        else:
            row_meta = row_meta or last_meta
            values.append(text)
            value_metas.append(last_meta)
    emit_row()
    for p in pieces:
        cells_of_row = p.pop("_cells")
        if cells_of_row is not None:
            p["scope"] = _row_scope(cells_of_row)
    return pieces