"""B08(#60) 구조 레코드 만들기: 표 행 → 각주 연결을 PDF 원문에서 추출하고 원문 대조로 검증한다.

입구: python -m src.data.structure_records          → data/structure/footnote_records.json
      python -m src.data.structure_records --check  → 저장된 레코드가 **현재 청크**와 맞는지 확인 (파일을 쓰지 않음, 실패 시 exit 1)

원문 근거 (추정하지 않는 것):
- 표 칸 안 각주 표시는 PyMuPDF 글자 조각의 **위첨자 플래그**(flags & 1)인 숫자만 쓴다. 값 뒤 숫자를 짐작하지 않는다.
- 각주 목록은 표 아래 왼쪽 여백(x < 60)의 작은 번호(6~7pt) + 같은 줄 본문(8pt)이다.
- 표 행은 그 행 **뒤에 처음 나오는 각주 목록**에 연결하고, 같은 표 소속은 **원문 표 영역**(PyMuPDF find_tables, PDF 괘선)으로 확인한다.
  · 같은 쪽: 행이 표 T 안에 있고, 목록이 T 아래에 있으며, T와 목록 사이에서 다른 표가 시작하지 않고 본문 크기(≥ 9.9pt) 줄도 없을 때만 검증.
  · 다음 쪽: 행의 표가 쪽 아래 끝까지 이어지고, 다음 쪽 목록 위에 새 표 · 본문 크기 줄이 없을 때만 검증 (예: 레이저 p630 → p631).
  · 여러 쪽 (최대 3쪽 뒤): 사이 쪽마다 각주 목록 · 본문 크기 줄이 없고 괘선 표가 쪽 위~끝일 때만 (예: 잉크젯 p456 → p459).
  · 행이 감지된 표 안에 없거나 위 조건을 확인 못 하면 미검증.
- verified=True 조건: 위 관계 확인 · 각주 번호가 목록에 한 번만 있음 · 표 칸 글자가 청크 표 행 한 줄에 쪽 순서대로 유일하게 대응 ·
  각주 본문 전체가 그 쪽 각주 청크 **하나**에만 있음. 하나라도 어긋나면 verified=False와 사유(problems)를 남긴다
  (#60 resolve_links는 미검증 레코드를 쓰지 않고 기존 검색으로 돌아간다).
- "~만 해당 / 전용" 각주: 원문에 적힌 모델 코드(지정 10개 밖 모델 포함)와 행 적용 모델의 교집합만 적용 모델로 둔다.
  교집합이 비면 전체 행 모델로 되돌리지 않고 연결하지 않으며 행을 미검증으로 둔다.
- 버전: 만든 시점 청크의 **전체 fingerprint**(src.retrieval.corpus.chunks_fingerprint, chunk_id · 적용 모델 · 검색용 본문 해시)를 저장하고,
  --check는 현재 청크로 다시 계산해 다르면 실패한다 (ID · 모델이 같고 본문만 바뀐 경우도 잡는다).

레코드 필드는 #60 src/retrieval/structure.py의 StructureRecord와 같다. audit 필드는 사람 확인용 (원문 칸 글자 · 각주 글 · 위치).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from src.common.config import CHUNKS_PATH, ROOT, metadata

OUT_PATH = ROOT / "data" / "structure" / "footnote_records.json"
FOOT_NUM_MAX_X = 60      # 각주 번호는 왼쪽 여백
FOOT_NUM_SIZE = (5.5, 7.2)
FOOT_TEXT_SIZE = (7.5, 8.6)
SUP_SIZE_MAX = 8.5
BODY_SIZE_MIN = 9.9      # 이 크기 이상 줄 = 본문 · 제목 (표 칸은 9.5pt)
PAGE_FOOTER_Y = 790      # 쪽 번호 영역
PAGE_HEADER_Y = 30       # 쪽 머리 영역
ONLY_RE = re.compile(r"(?:만\s*해당|전용)")
MODEL_CODE_RE = re.compile(r"(?:DCP|MFC|HL)-[A-Z0-9]+")
MODEL_LIST_IN_NOTE = re.compile(r"\((?:DCP|MFC|HL)-[A-Z0-9]+(?:\s*/\s*(?:DCP|MFC|HL)-[A-Z0-9]+)*\)")


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


@dataclass
class PageData:
    """한 쪽에서 뽑은 것: 위첨자 표시가 붙은 표 칸, 각주 목록(묶음), 전체 줄 (y · 크기만, 관계 확인용)."""
    marked: list[dict] = field(default_factory=list)   # {"y","x","cell","markers"}
    blocks: list[list[dict]] = field(default_factory=list)  # [[{"y","n","text"}]]
    lines: list[dict] = field(default_factory=list)    # {"y","size","sup"}
    tables: list[tuple[float, float]] = field(default_factory=list)  # 원문 표 영역 (위 y, 아래 y), PDF 괘선 기준


# ------------------------------------------------------------------ PDF 읽기 (I/O)
# 단위 지수 위첨자 ("80 g/m" + 위첨자 "2" = g/m²): 각주 번호가 아니다 (레이저 624 · 625쪽 #65 재검증).
# 숫자 2 · 3 전체를 빼면 진짜 각주 2 · 3도 잃으므로, 위치와 문맥으로만 구분한다:
# 앞에 공백 없는 한 글자 2/3 + 앞 조각에 붙어 있음(간격 < 1pt) + 앞 조각이 길이 · 넓이 단위로 끝남.
# 진짜 각주 표시는 앞에 공백이 붙어 나온다 (" 2", " 1": 625쪽 "용지 출력 2", "문서 크기 1").
UNIT_BEFORE_EXPONENT = re.compile(r"(?:^|[\d\s/(])(?:[ckm]?m|g/m|in|ft)$")
EXPONENT_GAP = 1.0


def _is_unit_exponent(prev: dict | None, span: dict) -> bool:
    text = span["text"]
    return (prev is not None and bool(span["flags"] & 1) and text.strip() in {"2", "3"} and not text[0].isspace()
            and span["bbox"][0] - prev["bbox"][2] < EXPONENT_GAP
            and bool(UNIT_BEFORE_EXPONENT.search(prev["text"])))


def _unit_exponents(spans: list[dict]) -> list[dict]:
    """단위 지수 위첨자는 위첨자 표시만 떼고 본문 글자로 둔다. 청커도 위첨자 조각을 그대로 이어 붙여
    청크 본문이 "g/m2"라서, 글자를 바꾸지 않아야 칸 대응 · 각주 본문 대조가 맞는다."""
    out = []
    for i, s in enumerate(spans):
        if _is_unit_exponent(spans[i - 1] if i else None, s):
            s = {**s, "flags": s["flags"] & ~1}
        out.append(s)
    return out


def extract_page(page) -> PageData:
    lines = []
    for block in page.get_text("dict")["blocks"]:
        for ln in block.get("lines", []):
            spans = [s for s in ln["spans"] if s["text"].strip()]
            if spans:
                lines.append(_unit_exponents(spans))
    data = PageData()
    notes: list[dict] = []
    for spans in lines:
        sup = [s for s in spans if s["flags"] & 1 and s["size"] <= SUP_SIZE_MAX and re.fullmatch(r"[\d\s,]+", s["text"])]
        body_spans = [s for s in spans if s not in sup]
        data.lines.append({"y": spans[0]["bbox"][1], "size": max(s["size"] for s in body_spans or spans),
                           "sup": bool(sup)})
        if sup:
            body = "".join(s["text"] for s in body_spans).strip()
            if body:
                data.marked.append({"y": spans[0]["bbox"][1], "x": spans[0]["bbox"][0], "cell": body,
                                    "markers": [int(n) for s in sup for n in re.findall(r"\d+", s["text"])]})
            continue
        first = spans[0]
        if (first["bbox"][0] < FOOT_NUM_MAX_X and FOOT_NUM_SIZE[0] <= first["size"] <= FOOT_NUM_SIZE[1]
                and re.fullmatch(r"\d+", first["text"].strip())):
            notes.append({"y": first["bbox"][1], "n": int(first["text"].strip()),
                          "text": "".join(s["text"] for s in spans[1:]).strip()})
    # 번호와 본문이 다른 줄로 잡힌 경우 · 여러 줄 각주: 같은 y(±3) 또는 다음 번호 전까지의 8pt 줄을 붙인다
    notes.sort(key=lambda n: n["y"])
    for spans in lines:
        s0 = spans[0]
        if not (FOOT_TEXT_SIZE[0] <= s0["size"] <= FOOT_TEXT_SIZE[1] and s0["bbox"][0] >= FOOT_NUM_MAX_X):
            continue
        y, text = s0["bbox"][1], "".join(s["text"] for s in spans).strip()
        same = [n for n in notes if abs(n["y"] - y) < 3]
        if same:
            if not same[0]["text"]:
                same[0]["text"] = text
            continue
        prev = [n for n in notes if n["y"] < y]
        if prev and y - prev[-1]["y"] < 40:
            prev[-1]["text"] = (prev[-1]["text"] + " " + text).strip()
    data.marked.sort(key=lambda m: (m["y"], m["x"]))
    data.blocks = _blocks(notes)
    if data.marked or data.blocks:  # 표 영역 찾기는 느려서 필요한 쪽만 (쪽당 1~4초)
        data.tables = sorted((t.bbox[1], t.bbox[3]) for t in page.find_tables().tables)
    return data


def _blocks(notes: list[dict]) -> list[list[dict]]:
    """각주 목록 묶음: 번호가 1부터 다시 시작하거나, 30pt 넘게 떨어지고 번호도 이어지지 않으면 새 목록.
    (여러 줄 각주 뒤에는 다음 번호가 30pt 넘게 떨어질 수 있음: 잉크젯 459쪽 각주 3 → 4)"""
    out: list[list[dict]] = []
    for n in notes:
        if (not out or n["n"] == 1
                or (n["y"] - out[-1][-1]["y"] > 30 and n["n"] != out[-1][-1]["n"] + 1)):
            out.append([n])
        else:
            out[-1].append(n)
    return out


# ------------------------------------------------------------------ 연결 (순수 함수, 합성 테스트 대상)
def _row_lines(chunk: dict) -> list[str]:
    return [ln for ln in chunk["text"].split("\n") if ln.strip()]


MARKER_BEFORE_COLON = re.compile(r"(?<=[^\d\s])(?:\s+\d(?=[\s:]))+(?=\s*:)")


def _drop_markers(line: str) -> str:
    """청크 줄에 남은 위첨자 번호 자리("복사 3: 약 16W", "전원 Off 4 5: 약 0.10W")를 뺀다 — 칸 대응에만 쓴다.
    PDF 칸 글자는 위첨자를 떼고 뽑으므로 ("복사: 약 16W") 그대로 비교하면 못 찾는다."""
    return MARKER_BEFORE_COLON.sub("", line)


def _line_key(line: str) -> str:
    """칸 대응용 청크 줄 글자: 위첨자 자리와 칸 이름 · 값 사이 첫 콜론 하나만 뺀다 (값 안의 콜론은 유지).
    원문에서 칸 이름과 값이 한 줄이면 PDF 칸 글자에 콜론이 없다 (레이저 626쪽 "첫 복사본 출력 시간23 °C 에서 10초 미만"
    ↔ 청크 "첫 복사본 출력 시간 1: 23 °C 에서 10초 미만"). "비율: 1:2"는 "비율1:2"가 되고 "비율12"와 같아지지 않는다."""
    label, sep, value = line.partition(":")
    if not sep:
        return _norm(_drop_markers(line))
    return _norm(_drop_markers(label + sep)[:-1] + value)  # 위첨자 자리는 이름 쪽에서만 뺀다


SPLIT_ROW_LABEL = re.compile(r"\s*\(((?:DCP|MFC|HL)-[A-Z0-9]+(?:\s*,\s*(?:DCP|MFC|HL)-[A-Z0-9]+)*)\)\s*$")


def _split_row(cand: list[tuple], target_models: set[str] | None = None) -> bool:
    """원문 칸 하나가 청크에서 모델군별 줄 여러 개로 나뉘었는지 (잉크젯 459쪽 "ADF 길이 1" → T730 줄 · T830 줄).

    모두 만족할 때만 인정한다 (#88 리뷰 P1):
    · 줄마다 이름 끝에 모델 목록 괄호가 있고, 괄호를 뺀 이름이 모두 같다
    · 모든 줄이 같은 절(section)이다 — 같은 이름의 다른 표 행을 함께 묶지 않는다
    · 괄호 모델을 대상 모델로 투영한 집합 = 그 청크의 적용 모델 집합, 비어 있지 않다
      (대상 밖 T735 · T935는 투영에서 빠진다. 괄호와 메타데이터가 뒤바뀌면 거부)
    · 줄끼리 모델이 겹치지 않는다
    """
    if len(cand) < 2:
        return False
    labels, sections, seen = set(), set(), set()
    for chunk, _li, line in cand:
        label = _drop_markers(line).partition(":")[0]
        found = SPLIT_ROW_LABEL.search(label)
        if not found:
            return False
        named = set(MODEL_CODE_RE.findall(found.group(1)))
        if target_models is not None:
            named &= target_models
        models = set(chunk["applicable_models"])
        if not named or named != models:
            return False
        if models & seen:
            return False
        seen |= models
        labels.add(_norm(SPLIT_ROW_LABEL.sub("", label)))
        sections.add(chunk.get("section"))
    return len(labels) == 1 and len(sections) == 1


def _item_path(section: str, line: str) -> tuple[str, ...]:
    label = line.partition(":")[0]
    parts = [p.strip() for p in label.split("›") if p.strip()]
    sec = section.split("›")[-1].split(">")[-1].strip()
    return tuple(dict.fromkeys([sec, *parts]))


TABLE_TOL = 3.0          # 표 영역 경계 허용 오차 (pt)
MAX_SPAN_PAGES = 3      # 행 쪽에서 각주 목록 쪽까지 최대 몇 쪽 뒤까지 표 연속을 확인하는지


def _table_of(page: PageData, y: float) -> tuple[float, float] | None:
    return next((t for t in page.tables if t[0] - TABLE_TOL <= y <= t[1] + TABLE_TOL), None)


def _target_block(pages: dict[int, PageData], pno: int, m: dict) -> tuple[tuple[int, int] | None, str]:
    """행 → (쪽, 목록 번호), 문제. 같은 쪽 뒤 목록 → 없으면 이어지는 다음 쪽 첫 목록.

    같은 표 소속은 원문 표 영역(PDF 괘선)으로 적극 확인한다 (#65 재리뷰: 글자 크기 · 본문 부재만으로는 부족).
    · 같은 쪽: 행이 표 T 안에 있고, 목록이 T 아래에 있으며, T와 목록 사이에서 다른 표가 시작하지 않아야 한다.
    · 다음 쪽: 행의 표가 쪽 아래 끝까지 이어지고, 다음 쪽 목록 위에 새 표 · 본문 크기 줄이 없어야 한다
      (넘어온 표 칸 줄은 허용: 잉크젯 459쪽 맨 위 일반 사양 마지막 행 → 바로 아래 각주 1~6).
    · 여러 쪽 (최대 MAX_SPAN_PAGES쪽 뒤): 사이 쪽마다 각주 목록 · 본문 크기 줄(새 제목)이 없고,
      괘선 표가 잡히면 그 표가 쪽 위에서 시작해 쪽 끝까지 이어져야 한다 (잉크젯 456 → 459쪽 일반 사양 각주).
    확인 못 하면 연결 후보는 남기되 문제(problem)를 달아 미검증으로 둔다.
    """
    page = pages[pno]
    table = _table_of(page, m["y"])
    for k, b in enumerate(page.blocks):
        if b[0]["y"] > m["y"]:
            by = b[0]["y"]
            between = [ln for ln in page.lines
                       if m["y"] + 1 < ln["y"] < by - 1 and ln["size"] >= BODY_SIZE_MIN and not ln["sup"]]
            if between:
                return (pno, k), "text_between_row_and_footnotes"
            if table is None:
                return (pno, k), "row_table_not_detected"
            other = [t for t in page.tables if t != table and table[1] - TABLE_TOL < t[0] < by]
            if by < table[1] - TABLE_TOL or other:
                return (pno, k), "footnote_list_not_right_after_row_table"
            return (pno, k), ""
    target = pno + 1
    while target in pages and not pages[target].blocks and target < pno + MAX_SPAN_PAGES:
        target += 1
    nxt = pages.get(target)
    if not nxt or not nxt.blocks:
        return None, "no_footnote_block"
    if table is None:
        return (target, 0), "row_table_not_detected"
    first_y = nxt.blocks[0][0]["y"]
    if table[1] < PAGE_FOOTER_Y - 30 or any(t[0] < first_y for t in nxt.tables):
        return (target, 0), "next_page_not_continuation"
    below = [ln for ln in page.lines if ln["y"] > m["y"] + 1 and ln["y"] < PAGE_FOOTER_Y and ln["size"] >= BODY_SIZE_MIN]
    # 목록 위에는 넘어온 표 칸 줄(표의 마지막 행들)만 있어야 한다. 본문 크기 줄(제목 · 설명)이 있으면 다른 내용이다
    above = [ln for ln in nxt.lines if PAGE_HEADER_Y < ln["y"] < first_y - 1 and ln["size"] >= BODY_SIZE_MIN]
    if below or above or not all(_continues(pages[q]) for q in range(pno + 1, target)):
        return (target, 0), "next_page_not_continuation"
    return (target, 0), ""


def _continues(page: PageData) -> bool:
    """표가 이 쪽을 지나 다음 쪽으로 계속 이어지는 사이 쪽인지: 각주 목록 · 본문 크기 줄(새 제목)이 없고,
    괘선 표가 잡혔다면 첫 표가 쪽 위에서 시작하고 마지막 표가 쪽 끝까지 간다 (도해만 있는 쪽은 표가 안 잡힐 수 있음)."""
    if page.blocks:
        return False
    if any(PAGE_HEADER_Y < ln["y"] < PAGE_FOOTER_Y and ln["size"] >= BODY_SIZE_MIN for ln in page.lines):
        return False
    if page.tables:
        return page.tables[0][0] <= PAGE_HEADER_Y + 30 and page.tables[-1][1] >= PAGE_FOOTER_Y - 30
    return True


def link_document(doc_id: str, pages: dict[int, PageData],
                  by_page: dict[tuple[str, int], list[dict]],
                  target_models: set[str] | None = None) -> tuple[list[dict], list[dict]]:
    """표 행 레코드 + 각주 레코드, 건너뜀 목록."""
    # 표 칸 → 청크 표 행 줄: 쪽 전체에서 같은 글자는 (y, x) 순서대로 k번째 ↔ k번째 줄. 개수가 다르면 확정하지 않는다.
    assign: dict[tuple[int, float, float], tuple] = {}
    for pno, page in pages.items():
        total = Counter(_norm(m["cell"]) for m in page.marked)
        seen: dict[str, int] = defaultdict(int)
        for m in page.marked:
            key = _norm(m["cell"])
            rows = [(c, li, line) for c in by_page.get((doc_id, pno), []) if c["chunk_type"] == "table_row"
                    for li, line in enumerate(_row_lines(c))]
            cand = [r for r in rows if key and key in _norm(_drop_markers(r[2]))]
            if not cand and total[key] == 1:
                # 칸 이름과 값이 한 줄인 칸만: 콜론을 뺀 글자로 다시 찾는다 (넓히면 다른 칸 후보가 섞여 순서 대응이 깨짐)
                cand = [r for r in rows if key and key in _line_key(r[2])]
            if total[key] == 1 and _split_row(cand, target_models):
                assign[(pno, m["y"], m["x"])] = (cand, -1, True)  # -1 = 나뉜 줄 전부에 연결
            else:
                assign[(pno, m["y"], m["x"])] = (cand, seen[key], len(cand) == total[key])
            seen[key] += 1

    records: list[dict] = []
    skipped: list[dict] = []
    for pno in sorted(pages):
        for m in pages[pno].marked:
            target, relation_problem = _target_block(pages, pno, m)
            if target is None:
                skipped.append({"document_id": doc_id, "page": pno, "cell": m["cell"], "reason": relation_problem})
                continue
            cand, idx, unique = assign[(pno, m["y"], m["x"])]
            if not cand or idx >= len(cand):
                skipped.append({"document_id": doc_id, "page": pno, "cell": m["cell"],
                                "reason": "no_table_row_line" if not cand else "occurrence_mismatch"})
                continue
            fpage, k = target
            block = pages[fpage].blocks[k]
            counts = Counter(n["n"] for n in block)
            notes = {n["n"]: n for n in block}
            scope_id = f"{doc_id}#p{fpage}#fn{k + 1}"
            foot_chunks = [c for c in by_page.get((doc_id, fpage), []) if c["chunk_type"] != "table_row"]
            for chunk, li, line in (cand if idx == -1 else [cand[idx]]):
                row_id = f"{chunk['chunk_id']}/L{li + 1}"
                path = _item_path(chunk["section"], line)
                problems = [p for p in [relation_problem] if p]
                if not unique:
                    problems.append("cell_count_differs_between_pdf_and_chunk")
                if len(_norm(m["cell"])) <= 2:  # "예" 같은 칸: 행렬표에서 어느 열의 표시인지 특정할 수 없음
                    problems.append("generic_cell_text")
                links = []
                for n in sorted(set(m["markers"])):
                    note = notes.get(n)
                    if note is None:
                        problems.append(f"fn{n}_not_in_block")
                        continue
                    if counts[n] > 1:
                        problems.append(f"fn{n}_duplicate_number")
                        continue
                    if len(_norm(note["text"])) < 4:
                        problems.append(f"fn{n}_text_empty")
                        continue
                    owners = [c for c in foot_chunks if _norm(note["text"]) in _norm(c["text"])]
                    if len(owners) != 1:
                        if not owners and len(MODEL_LIST_IN_NOTE.findall(note["text"])) >= 2:
                            # 모델군별 조건이 한 각주에 둘 이상 (잉크젯 459쪽 각주 3): 청크가 모델군별로 갈라져 있어 하나로 확정 못 함
                            problems.append(f"fn{n}_model_split_across_chunks")
                        else:
                            problems.append(f"fn{n}_chunk_{'missing' if not owners else 'ambiguous'}")
                        continue
                    named = MODEL_CODE_RE.findall(note["text"])
                    if named and ONLY_RE.search(note["text"]):
                        fmodels = [x for x in chunk["applicable_models"] if x in named]
                        if not fmodels:
                            problems.append(f"fn{n}_model_only_no_overlap")
                            continue
                    else:
                        fmodels = list(chunk["applicable_models"])
                    if set(fmodels) - set(owners[0]["applicable_models"]):
                        # 각주 본문이 든 청크의 적용 모델이 행 모델을 다 포함하지 않음 (공통 각주가 다른 모델군 청크에 섞임, G02 사례 5)
                        problems.append(f"fn{n}_footnote_chunk_models_differ")
                        continue
                    fid = f"{row_id}/fn{n}"
                    links.append(fid)
                    records.append({
                        "record_id": fid, "parent_chunk_id": owners[0]["chunk_id"], "document_id": doc_id,
                        "content_type": "footnote", "applicable_models": fmodels,
                        "item_path": [*path, f"각주 {n}"], "source_pages": [fpage], "scope_id": scope_id,
                        "linked_record_ids": [], "verified": True,
                        "audit": {"footnote_no": n, "footnote_text": note["text"], "y": round(note["y"], 1)},
                    })
                records.append({
                    "record_id": row_id, "parent_chunk_id": chunk["chunk_id"], "document_id": doc_id,
                    "content_type": "table_row", "applicable_models": list(chunk["applicable_models"]),
                    "item_path": list(path), "source_pages": [pno], "scope_id": scope_id,
                    "linked_record_ids": links, "verified": not problems,
                    "audit": {"pdf_cell": m["cell"], "markers": m["markers"], "y": round(m["y"], 1),
                              "chunk_line": line, "problems": problems},
                })
    return _merge_rows(records), skipped


def _merge_rows(records: list[dict]) -> list[dict]:
    """같은 청크 줄에 위첨자 칸이 둘 이상이면 (한 행에 표시 둘) 표 행 레코드를 합친다. 하나라도 미검증이면 미검증."""
    merged: dict[str, dict] = {}
    for r in records:
        m = merged.get(r["record_id"])
        if m is None:
            merged[r["record_id"]] = r
        elif r["content_type"] == "table_row":
            m["linked_record_ids"] = list(dict.fromkeys(m["linked_record_ids"] + r["linked_record_ids"]))
            m["verified"] = m["verified"] and r["verified"]
            m["audit"]["markers"] = sorted(set(m["audit"]["markers"]) | set(r["audit"]["markers"]))
            m["audit"]["problems"] = list(dict.fromkeys(m["audit"]["problems"] + r["audit"]["problems"]))
            if m["scope_id"] != r["scope_id"]:
                m["verified"] = False
                m["audit"]["problems"].append("row_links_two_footnote_lists")
    return list(merged.values())


# ------------------------------------------------------------------ 버전
def current_fingerprint(chunks_path: Path = CHUNKS_PATH) -> str:
    from src.retrieval.corpus import chunks_fingerprint, load_chunks
    return chunks_fingerprint(load_chunks(chunks_path))


def build(chunks_path: Path = CHUNKS_PATH) -> dict:
    import pymupdf

    chunks = [json.loads(x) for x in chunks_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    by_page: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for c in chunks:
        for p in range(c["pdf_page"], (c.get("pdf_page_end") or c["pdf_page"]) + 1):
            by_page[(c["document_id"], p)].append(c)
    records: list[dict] = []
    skipped: list[dict] = []
    for doc in metadata()["documents"]:
        if not doc["document_id"].startswith("MAN-"):
            continue
        pdf = pymupdf.open(ROOT / doc["local_file"])
        pages = {i + 1: extract_page(pdf[i]) for i in range(len(pdf))}
        pages = {p: d for p, d in pages.items() if d.marked or d.blocks}
        r, s = link_document(doc["document_id"], pages, by_page, set(doc["target_models"]))
        records += r
        skipped += s
    return {
        "version": 2,
        "chunks_fingerprint": current_fingerprint(chunks_path),
        "source": "PyMuPDF superscript spans + footnote lists in data/raw PDFs",
        "records": records,
        "skipped": skipped,
    }


def check(path: Path = OUT_PATH, chunks_path: Path = CHUNKS_PATH) -> int:
    """저장된 레코드가 현재 청크와 맞는지. 다르면 1 (fingerprint 불일치 · 없는 청크 · 모델 범위 · 끊긴 연결)."""
    data = json.loads(path.read_text(encoding="utf-8"))
    now = current_fingerprint(chunks_path)
    bad: list[tuple[str, str]] = []
    if data.get("chunks_fingerprint") != now:
        saved = str(data.get("chunks_fingerprint"))[:12]
        msg = f"chunks_fingerprint mismatch: saved {saved} != current {now[:12]} → structure_records로 다시 만드세요"
        bad.append(("(file)", msg))
    chunks = {json.loads(x)["chunk_id"]: json.loads(x)
              for x in chunks_path.read_text(encoding="utf-8").splitlines() if x.strip()}
    ids = {r["record_id"] for r in data["records"]}
    for r in data["records"]:
        c = chunks.get(r["parent_chunk_id"])
        if c is None:
            bad.append((r["record_id"], "missing_chunk"))
        elif not set(r["applicable_models"]) <= set(c["applicable_models"]):
            bad.append((r["record_id"], "models_outside_chunk"))
        for lid in r["linked_record_ids"]:
            if lid not in ids:
                bad.append((r["record_id"], f"dangling_link {lid}"))
    print(f"레코드 {len(data['records'])}개 · 문제 {len(bad)}개 · 청크 fingerprint {now[:12]}")
    for b in bad[:20]:
        print("  ", *b)
    return 1 if bad else 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    if args.check:
        return check()
    data = build()
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    rows = [r for r in data["records"] if r["content_type"] == "table_row"]
    print(f"표 행 {len(rows)}개 (검증 {sum(r['verified'] for r in rows)}) · 각주 연결 "
          f"{sum(r['content_type'] == 'footnote' for r in data['records'])}개 · 건너뜀 {len(data['skipped'])}개 → {OUT_PATH}")
    return check()


if __name__ == "__main__":
    raise SystemExit(main())
