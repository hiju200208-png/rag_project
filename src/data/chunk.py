"""pages.jsonl → data/processed/chunks.jsonl (schemas.Chunk 한 줄씩).

나누는 기준 (v1, 2026-11-21)
- 쪽 제목(title)이 바뀌면 새 주제. 두 줄로 넘어간 제목·경로는 이어 붙인다.
  경로(Home > …)는 없는 쪽에서 앞 쪽 값을 이어 받는다.
- "관련 모델:" 줄은 그 주제의 적용 모델로 기억하고 본문에서는 뺀다 (model_tagger.py 참고).
- 모델군 제목(model_heading)이 나오면 새 구간 → 적용 모델이 바뀐다 (예: 잉크젯 320쪽 하단).
- 문단·단계 맨 앞에 "(MFC-T930DW/MFC-T935DW)" 같은 괄호 목록이 있으면 그 문단·단계만 따로 떼어
  해당 모델로 좁힌다. 다음 단계 번호·글머리표·소제목·다른 괄호에서 원래 범위로 돌아간다 (예: 잉크젯 337쪽).
- 소제목 아래 "이 기능은 …에서 사용할 수 있습니다." 문장은 다음 소제목까지의 적용 모델이다
  (잉크젯 460쪽 "MFC-T930DW/MFC-T935DW", 레이저 625쪽 "MFC 모델" → 팩스 사양).
- 글자 크기 14.5만 쪽 제목이다. 15.0 등의 "참고"·"경고"는 상자 제목이라 "[참고]" 표시로 남기고, 그림 속 글자는 버린다.
- 소제목(heading)이 나오면 새 청크. "관련 정보"(다른 주제 링크 모음)는 버린다.
- "중요"·"참고"·"경고" 상자는 소제목이 아니라 본문 안 표시 "[중요]"로 남기고 청크를 자르지 않는다.
- 쪽이 바뀌면 자른다. 단계마다 실제로 있는 쪽(pdf_page)을 근거로 대기 위해서다.
  (예: 320쪽 하단의 적용 조건과 321쪽의 1단계는 다른 청크. 어느 절인지는 section에 남는다.)
- 한 청크가 MAX_CHARS를 넘으면 단계 번호("3. ")나 글머리표 앞에서 자른다.
- 선 없는 표(글자 크기 9.5 줄이 2개 열 이상)는 table_rows.py로 행을 복원한다. 모델 목록이 없는 행은 묶어서
  하나의 청크로, 칸 안에서 모델별로 값이 다른 항목은 항목마다 청크로 만든다 (chunk_type="table_row").
- 그림 번호(callout), 쪽 번호, 경로 줄, 쪽 안 이동 링크(">> …")는 본문에 넣지 않는다.

사용:
  python -m src.data.chunk                                  # 청크 만들기 + 요약
  python -m src.data.chunk --page MAN-INKJET-CVT830 321     # 그 쪽에 걸친 청크 보기

빠른 설정 가이드(metadata "kind": "qsg")는 목차·경로가 없는 단·격자 배치라 chunk_qsg.py가 PDF에서 바로 자른다.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter

from src.common.config import PROCESSED_DIR, metadata
from src.common.schemas import Chunk
from src.data import chunk_qsg, table_rows
from src.data.model_tagger import applicable_models, document_targets, models_in
from src.data.spacing import needs_space

MAX_CHARS = 900
MIN_LETTERS = 4  # 글자(숫자·기호 제외)가 이보다 적은 청크는 만들지 않는다
SKIP_HEADINGS = {"관련 정보"}
NOTE_HEADINGS = {"중요", "참고", "경고"}
TITLE_SIZE = 14.5  # 진짜 쪽 제목. 15.0·14.8·14.2는 "참고"·"경고" 상자 제목이나 그림 속 글자
STEP = re.compile(r"^\d{1,2}\.(\s|$)")  # "3. 용지함을…" 또는 "2."만 있는 줄
CHUNKS_PATH = PROCESSED_DIR / "chunks.jsonl"
SUBSTEP = re.compile(r"^[a-z]\.(\s|$)")  # "c. 원하는 용지함…" 같은 하위 단계
RELATED = "관련 모델:"
ONLY_MODELS = re.compile(r"^[\s/]*((DCP|MFC|HL)-[A-Z0-9]+[\s/]*)+$")
# 문단·단계 맨 앞의 괄호 모델 목록: "(MFC-T930DW/MFC-T935DW) …", "8. (DCP-T830DW/…) …"
# 목록이 길면 ")" 없이 다음 줄로 넘어간다.
INLINE_SCOPE = re.compile(r"^(?:(?:\d{1,2}|[a-z])\.\s*)?\(\s*((?:DCP|MFC|HL)-[A-Z0-9]+[^)]*)(\))?")
FEATURE_SCOPE = re.compile(r"^이 기능은 (.+?)에서 사용할 수 있습니다")  # 모델 코드 목록 또는 "MFC 모델"
SCOPE_ONLY = re.compile(r"^\(?[\s/]*((DCP|MFC|HL)-[A-Z0-9]+[\s/]*)+\)?$")  # 괄호 목록만 있는 줄 (그림 설명 등)
# 각주 목록의 번호 줄 (왼쪽 여백의 작은 숫자 하나: 잉크젯 459쪽 "4" 6.4pt). 괄호 모델 범위는 그 각주에서 끝난다
FOOTNOTE_NO_MAX_SIZE = 7.2
FOOTNOTE_NO_MAX_X = 60
# 그림 속 예시 글자 (레이저 475~478쪽 「인쇄 품질 개선」 표 왼쪽 열의 "ABCDEFGH" "abcdefghijk", 8.7~9.0pt · 1.5pt).
# 본문으로 두면 표가 그 자리에서 끊겨 행이 두 청크로 나뉘고 뒤 청크가 빈 행 제목(": …")으로 시작한다.
FIGURE_SAMPLE = re.compile(r"[A-Za-z][A-Za-z0-9 .]{3,}")
FIGURE_SAMPLE_MAX_SIZE = 9.3
# 쪽 제목 "수신 팩스 인쇄 (팩스 기능이 있는 모델의 경우)" (잉크젯 350쪽): 팩스는 MFC 모델에만 있다
FAX_ONLY = "팩스 기능이 있는 모델"


def is_figure_sample(line: dict) -> bool:
    return (line["kind"] == "body" and line.get("size", 99) < FIGURE_SAMPLE_MAX_SIZE
            and FIGURE_SAMPLE.fullmatch(line["text"].strip()) is not None)


def is_footnote_number(line: dict) -> bool:
    return (line["kind"] == "body" and re.fullmatch(r"\d{1,2}", line["text"].strip()) is not None
            and line.get("size", 99) <= FOOTNOTE_NO_MAX_SIZE and line.get("x0", 999) < FOOTNOTE_NO_MAX_X)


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


def feature_scope(document_id: str, phrase: str) -> str | None:
    """"MFC-T930DW/MFC-T935DW" → 그대로, "MFC 모델" → 문서의 지정 모델 중 MFC-로 시작하는 것."""
    codes = models_in(phrase)
    if codes:
        return "/".join(codes)
    family = re.fullmatch(r"(DCP|MFC|HL) 모델", phrase.strip())
    if family:
        return "/".join(c for c in document_targets(document_id) if c.startswith(family.group(1) + "-"))
    return None


def _figure_labels(groups: list[list[dict]], i: int) -> bool:
    """절차 단계 사이의 그림 이름표("2 in 1 ID(세로)  2 in 1 ID(가로)")인가.

    작은 글자 2열이라 표처럼 보이지만, 한 줄짜리 · 모델 목록 없음 · 앞뒤가 본문이고 바로 앞 조각에 번호 단계가
    있으면 그림 속 글자로 본다. 표로 떼면 절차가 "1단계 / 이름표 / 나머지"로 쪼개진다 (잉크젯 p155 · 156).
    """
    if i == 0 or i + 1 >= len(groups) or groups[i - 1][0]["_t"] or groups[i + 1][0]["_t"]:
        return False
    if not any(STEP.match(l["text"]) for l in groups[i - 1]):
        return False
    g = groups[i]
    one_row = len({(l["pdf_page"], round(l["y0"])) for l in g}) == 1
    return one_row and not models_in(" ".join(l["text"] for l in g))


REGION_CAPTION = re.compile(r"^\S.{0,18}의 경우$")
TABLE_TITLE_SIZE = (11.0, 13.5)  # 표 바로 위 제목 줄 (본문 10pt보다 크고 쪽 제목 14.5pt보다 작음, 실측 12.7)


def is_table_caption(lines: list[dict], i: int) -> bool:
    """본문 크기(10pt) 짧은 줄 바로 아래(30pt 이내)가 문제 해결 표 머리글("문제 | 제안")이면 그 표의 제목.

    레이저 480~482쪽 「팩스 수신」 「팩스 송신」 「수신한 팩스 인쇄」는 잉크젯(12.5pt 소제목)과 달리 본문 크기라
    section에 남지 않아, 송신 표 행과 수신 표 행을 구분할 단서가 없었다.
    """
    l = lines[i]
    nxt = lines[i + 1] if i + 1 < len(lines) else None
    text = l["text"].strip()
    if l["kind"] != "body" or l.get("size", 0) >= TABLE_TITLE_SIZE[0] or nxt is None:
        return False
    if not text or len(text) > 30 or text.endswith((".", "다", ":")) or text.startswith(("•", "-")):
        return False
    return (nxt["kind"] == "small" and nxt["text"].strip() in table_rows.HEADER_FIRST
            and 0 < nxt["y0"] - l["y0"] < 30)


def _table_title(prev: dict | None, first: dict) -> str | None:
    """표 바로 위(40pt 이내, 같은 쪽)의 짧은 제목 줄. 예: 레이저 52쪽 "지원되는 문서 크기" → 길이 · 너비 · 무게 표.

    제목이 앞 글 청크 끝에만 있으면 표 행에 무엇의 값인지가 남지 않아 검색에서 밀린다 (Day-2 ADF 평량 문항).
    """
    if not prev or prev["kind"] != "body" or not TABLE_TITLE_SIZE[0] <= prev.get("size", 0) <= TABLE_TITLE_SIZE[1]:
        return None
    text = prev["text"].strip()
    if len(text) > 30 or text.endswith((".", "다", ":")) or prev["pdf_page"] != first["pdf_page"]:
        return None
    return text if 0 < first["y0"] - prev["y0"] < 40 else None


def _caption_parts(seg: list[dict]) -> list[tuple[str | None, list[dict]]]:
    """표 안의 국가 · 지역 제목 줄로 표를 나눈다: [(제목 또는 None, 줄들)].

    제목 줄 = 맨 왼쪽 열에 혼자 있는 짧은 "~의 경우" 줄이고, 바로 아래(25pt 이내)에 여러 열짜리 줄(머리 행)이 온다.
    예: 레이저 630쪽 비품 표 "호주 및 뉴질랜드의 경우" / "기타 국가의 경우" — 빠지면 지역 전용 값이 일반 값처럼 보인다.
    """
    left = min((l["x0"] for l in seg), default=0)

    def is_caption(l: dict) -> bool:
        if l["kind"] != "small" or not REGION_CAPTION.match(l["text"].strip()) or l["x0"] > left + 5:
            return False
        same_row = [o for o in seg if o is not l and o["pdf_page"] == l["pdf_page"] and abs(o["y0"] - l["y0"]) < 3]
        below = [o for o in seg if o["pdf_page"] == l["pdf_page"] and 0 < o["y0"] - l["y0"] < 25]
        return not same_row and len({round(o["x0"]) for o in below}) >= 2

    parts: list[tuple[str | None, list[dict]]] = [(None, [])]
    for l in seg:
        if is_caption(l):
            parts.append((l["text"].strip(), []))
        else:
            parts[-1][1].append(l)
    return [p for p in parts if p[1]]


def segments(lines: list[dict]) -> list[tuple[bool, list[dict]]]:
    """줄 목록을 [(표인가, 줄들)]로 나눈다. 표 칸(small)·글머리표가 이어지고 열이 2개 이상이면 표."""
    lines = [l for l in lines if not re.fullmatch(r"\*+", l["text"])]  # 그림 속 *, ** 표시
    groups: list[list[dict]] = []
    for l in lines:
        tableish = l["kind"] in ("small", "bullet")
        if groups and groups[-1][0]["_t"] == tableish:  # 표는 다음 쪽으로 이어질 수 있다
            groups[-1].append({**l, "_t": tableish})
        else:
            groups.append([{**l, "_t": tableish}])
    out: list[tuple[bool, list[dict]]] = []
    for i, g in enumerate(groups):
        is_table = g[0]["_t"] and table_rows.is_table(g) and not _figure_labels(groups, i)
        if out and out[-1][0] == is_table and not is_table:
            out[-1][1].extend(g)  # 표가 아닌 조각은 다시 이어 붙인다
        else:
            out.append((is_table, g))
    return out


def build(doc_meta: dict) -> list[Chunk]:
    doc_id = doc_meta["document_id"]
    per_page: dict[int, int] = {}  # 시작 쪽별 청크 수 → chunk_id 순번

    def chunk_id(document_id: str, pdf_page: int) -> str:
        """포털 API 규격 예시 형식: MAN-LASER-CVL2508#p622#01 (문서·시작 쪽·그 쪽 안 순번)."""
        per_page[pdf_page] = per_page.get(pdf_page, 0) + 1
        return f"{document_id}#p{pdf_page}#{per_page[pdf_page]:02d}"

    doc_dir = PROCESSED_DIR / doc_id
    toc = json.loads((doc_dir / "toc.json").read_text(encoding="utf-8"))
    start = first_content_page(toc)

    chunks: list[Chunk] = []
    rules_by_page: dict[int, list] = {}  # 쪽 → 가로 괘선 (table_rows가 문제 해결 표의 행을 나눌 때 쓴다)
    state = {"crumb": None, "title": None, "related": None, "model_heading": None, "heading": None,
             "inline": None, "inline_open": False, "feature": None}
    buf: list[dict] = []  # 각 줄에 pdf_page·printed_page를 붙여 담는다
    skipping = False
    prev_title_y: float | None = None  # 바로 앞 줄이 쪽 제목이었으면 그 y (두 줄 제목 이어 붙이기)
    crumb_y: float | None = None  # 바로 앞 줄이 경로였으면 그 y (두 줄 경로 이어 붙이기)

    def flush() -> None:
        nonlocal buf
        body = [l for l in buf if l["kind"] != "heading"]
        if not any(l["kind"] in ("body", "small") and not SCOPE_ONLY.match(l["text"]) for l in body):
            buf = []
            return
        models = applicable_models(doc_id, state["related"], state["model_heading"], state["inline"], state["feature"])
        if FAX_ONLY in (state["title"] or "") or FAX_ONLY in (state["heading"] or ""):
            models = [m for m in models if m.startswith("MFC-")]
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

        def add(text: str, chunk_models: list[str], first: dict, last: dict, chunk_type: str) -> None:
            if len(re.sub(r"[\W\d_]", "", text)) < MIN_LETTERS:  # "c.", "1 1 2 2" 같은 조각은 버린다
                return
            chunks.append(Chunk(
                chunk_id=chunk_id(doc_id, first["pdf_page"]),
                document_id=doc_id,
                applicable_models=chunk_models,
                source_url=doc_meta["source_url"],
                title=doc_meta["title"],
                section=section,
                pdf_page=first["pdf_page"],
                pdf_page_end=last["pdf_page"] if last["pdf_page"] != first["pdf_page"] else None,
                printed_page=first["printed_page"],
                version=doc_meta["version"],
                collected_at=doc_meta["collected_at"],
                chunk_type=chunk_type,
                product_line=doc_meta["product_line"],
                text=text,
            ))

        prev_last: dict | None = None  # 바로 앞 본문 조각의 마지막 줄 (표 제목 후보)
        for is_table, seg in segments(buf):
            if not is_table:
                for part in split_long(seg):
                    chunk_type = "procedure" if any(STEP.match(l["text"]) for l in part) else "text"
                    add(join_lines(part), models, part[0], part[-1], chunk_type)
                prev_last = seg[-1] if seg else None
                continue
            # 표 바로 위 제목 줄("지원되는 문서 크기")을 행마다 앞에 붙인다 (제목은 앞 글 청크에도 남는다)
            title = _table_title(prev_last, seg[0])
            prev_last = None
            # 표: 모델 목록이 없는 행은 묶어서 하나로, 모델별 값은 행마다 따로.
            # 국가 · 지역 제목 줄("호주 및 뉴질랜드의 경우")이 있으면 그 아래 행마다 앞에 붙이고 청크도 나눈다
            for caption, part in _caption_parts(seg):
                if not part or not table_rows.is_table(part):
                    continue
                common: list[dict] = []
                prefix = " › ".join(x for x in (title, caption) if x)
                for piece in table_rows.rows(part, rules_by_page) + [None]:
                    if piece is not None and prefix:
                        piece = {**piece, "text": f"{prefix} › {piece['text']}"}
                    if (piece is not None and piece["scope"] is None
                            and sum(len(p["text"]) for p in common) < MAX_CHARS
                            and (not common or common[0]["pdf_page"] == piece["pdf_page"])):
                        common.append(piece)
                        continue
                    if common:
                        add("\n".join(p["text"] for p in common), models, common[0], common[-1], "table_row")
                        common = []
                    if piece is None:
                        break
                    if piece["scope"] is None:
                        common.append(piece)
                        continue
                    scoped = [m for m in models if m in set(models_in(piece["scope"]))]
                    if scoped:  # 범위 밖 모델 전용 값은 버린다
                        add(piece["text"], scoped, piece, piece, "table_row")
        buf = []

    with open(doc_dir / "pages.jsonl", encoding="utf-8") as f:
        for page in map(json.loads, f):
            if page["pdf_page"] < start:
                continue
            rules_by_page[page["pdf_page"]] = page.get("rules") or []
            for i, l in enumerate(page["lines"]):
                kind = l["kind"]
                if kind in ("page_number", "callout") or is_figure_sample(l):
                    continue
                if kind == "breadcrumb":
                    state["crumb"] = re.sub(r"\s+", " ", l["text"].removeprefix("Home > ")).strip()
                    crumb_y = l["y0"]
                    continue
                if kind == "body" and l["size"] == 10.5 and crumb_y is not None and 0 < l["y0"] - crumb_y < 20:
                    glue = "" if not needs_space(state["crumb"], l["text"]) else " "
                    state["crumb"] += glue + l["text"]  # 두 줄로 넘어간 경로 (Home > … 의 둘째 줄)
                    crumb_y = None
                    continue
                crumb_y = None
                if kind == "title" and l["size"] != TITLE_SIZE:
                    if l["text"] in NOTE_HEADINGS:  # "참고"·"경고" 상자 → 본문 안 표시
                        buf.append({**l, "kind": "heading", "text": f"[{l['text']}]",
                                    "pdf_page": page["pdf_page"], "printed_page": page["printed_page"]})
                    continue  # 그림 속 "A B C D", "2 1" 같은 글자는 버린다
                if kind == "title" and prev_title_y is not None and 0 < l["y0"] - prev_title_y < 25:
                    glue = "" if not needs_space(state["title"], l["text"]) else " "
                    state["title"] += glue + l["text"]  # 두 줄로 넘어간 쪽 제목
                    prev_title_y = l["y0"]
                    continue
                if kind == "title":
                    flush()
                    state.update(title=l["text"], related=None, model_heading=None, heading=None,
                                 inline=None, inline_open=False, feature=None)
                    skipping = False
                    prev_title_y = l["y0"]
                    continue
                prev_title_y = None
                if is_table_caption(page["lines"], i):  # 문제 해결 표 바로 위 제목 → 소제목 (section에 붙는다)
                    l = {**l, "kind": "heading"}
                    kind = "heading"
                if kind == "model_heading":
                    flush()
                    state.update(model_heading=l["text"].rstrip("/"), heading=None, inline=None, inline_open=False,
                                 feature=None)
                    skipping = False
                    continue
                if kind == "heading":
                    if re.fullmatch(r"[a-z]", l["text"]) or not re.search(r"\w", l["text"]):  # 그림 속 a, b, c · 제어 문자(레이저 477쪽 U+0014)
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
                    state.update(heading=None if skipping else l["text"], feature=None)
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
                feature = FEATURE_SCOPE.match(text)
                if feature and feature_scope(doc_id, feature.group(1)):  # → 다음 소제목까지의 적용 모델
                    carry = []  # 바로 앞의 "[참고]" 표시는 이 범위의 일부
                    while buf and buf[-1]["kind"] == "heading":
                        carry.insert(0, buf.pop())
                    flush()
                    buf.extend(carry)
                    state["feature"] = feature_scope(doc_id, feature.group(1))
                if (kind == "small" and state["inline"] and not state["inline_open"]
                        and buf and buf[-1]["kind"] in ("body", "bullet")):
                    # 본문 괄호 범위는 그 문단까지. 아래 표의 행까지 그 범위로 묶지 않는다
                    # (잉크젯 462쪽: "• (MFC-T930DW/…) 네트워크 인쇄…" 뒤 네트워크 보안 표 · 무선 보안 각주가 MFC 전용이 되던 것)
                    flush()
                    state.update(inline=None, inline_open=False)
                if kind == "body" and ONLY_MODELS.match(text):  # 이동 링크가 다음 줄로 넘어간 모델 목록
                    continue  # (표 칸의 모델 목록은 값의 적용 범위라서 남긴다)
                # --- 괄호 모델 범위 (본문만. 표 칸의 괄호는 표 처리에서 다룬다)
                if kind == "body" and state["inline_open"]:  # 앞 줄에서 넘어온 괄호 목록의 나머지
                    rest, closed, _ = text.partition(")")
                    state["inline"] += rest
                    state["inline_open"] = not closed
                scope = INLINE_SCOPE.match(text) if kind == "body" else None
                substep_line = SUBSTEP.match(text) or (buf and re.fullmatch(r"[a-z]\.", buf[-1]["text"].strip()))
                if (scope and scope.group(2) and substep_line and not state["inline"]
                        and any(STEP.match(b["text"]) for b in buf)):
                    # 절차 중간의 한 줄짜리 하위 단계 "b. (DCP-T830DW/DCP-T835DW) [Tray Setting]…"은
                    # ("c." 다음 줄에 "(DCP-…) 원하는 용지함 옵션…"이 오는 경우 포함)
                    # 괄호 표시를 단 채 절차 안에 둔다. 따로 떼면 절차가 3조각이 되어 검색에서 밀린다 (잉크젯 p55).
                    buf.append({**l, "pdf_page": page["pdf_page"], "printed_page": page["printed_page"]})
                    continue
                if scope:
                    carry = []  # 바로 앞의 "[중요]"·글머리표 · 각주 번호는 새 범위의 일부
                    while buf and (buf[-1]["kind"] in ("heading", "bullet") or is_footnote_number(buf[-1])):
                        carry.insert(0, buf.pop())
                    flush()
                    buf.extend(carry)
                    state.update(inline=scope.group(1), inline_open=scope.group(2) is None)
                elif state["inline"] and (STEP.match(text) or SUBSTEP.match(text) or kind == "bullet"
                                          or is_footnote_number(l)):
                    # 다음 단계·글머리표·각주 번호부터는 원래 범위로 돌아간다
                    # (잉크젯 459쪽: 각주 3의 모델군별 조건 뒤 공통 각주 4 · 5 · 6이 앞 모델 범위에 딸려 가던 것)
                    flush()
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
        chunks = chunk_qsg.build(doc_meta) if doc_meta.get("kind") == "qsg" else build(doc_meta)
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