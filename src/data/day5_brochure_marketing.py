"""#118 공식 PDF의 홍보 문단 영역과 모델 범위. 본문은 해시 검증된 원본에서 읽는다."""
from __future__ import annotations

import re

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


def regions(pdf, doc_id, table_notes):
    """Yield original paragraphs with the source page for each printed note."""
    for did, page_no, rect, models, title in REGIONS:
        if did != doc_id:
            continue
        page = pdf[page_no - 1]
        text = _text(page, rect)
        if len(text) < 8:
            raise ValueError(f"빈 브로슈어 영역: {doc_id} {page_no}쪽 {title}")
        attached = []
        if doc_id == "BRO-INKJET-T830":
            for label in dict.fromkeys(_MARK.findall(text)):
                matches = [(p, data[label]) for p, data in table_notes.items() if label in data]
                if len(matches) != 1:
                    raise ValueError(f"각주를 식별할 수 없음: {doc_id} {label}")
                p, body = matches[0]
                attached.append((p, label, body))
        else:
            for label in dict.fromkeys(_STAR.findall(text)):
                definitions = []
                for block in page.get_text("blocks"):
                    if block[6] == 0 and block[4].lstrip().startswith("*"):
                        definitions.extend(line.strip() for line in block[4].splitlines()
                                           if line.strip().startswith(label + " "))
                if len(definitions) != 1:
                    raise ValueError(f"각주를 식별할 수 없음: {doc_id} {page_no}쪽 {label}")
                attached.append((page_no, label, definitions[0][len(label):].strip()))
        if len(models) > 1:
            title = "시리즈 공통 소개 > " + title
        yield page_no, models, SECTION + " > " + title, text, attached
