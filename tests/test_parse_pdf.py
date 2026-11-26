"""parse_pdf.split_cells() 단위 테스트. PDF 없이 돌도록 레이저 627쪽 span 값을 그대로 옮겨 적었다."""
from src.data.parse_pdf import split_cells


def span(x0, y0, x1, size, text, font="Gulim"):
    return {"bbox": (x0, y0, x1, y0 + 9.5), "size": size, "font": font, "text": text}


def texts(groups):
    return ["".join(s["text"] for s in g).strip() for g in groups]


# 레이저 627쪽 "인쇄 속도 ¹ ² | 단면 인쇄 ³ | •" — 한 줄로 추출되지만 표의 세 칸
P627_SPEED = [
    span(55.9, 258.5, 100.2, 9.5, "인쇄 속도 "),
    span(100.2, 257.0, 111.4, 7.6, "1 2"),
    span(111.4, 255.4, 117.6, 9.5, " "),
    span(117.6, 258.5, 158.8, 9.5, "단면 인쇄"),
    span(158.8, 257.0, 165.7, 7.6, " 3"),
    span(165.7, 254.9, 171.8, 9.5, " ", "ArialMT"),
    span(171.8, 256.8, 175.2, 9.5, "•", "ArialMT"),
]


def test_p627_speed_line_split_into_head_subhead_and_bullet():
    assert texts(split_cells(P627_SPEED)) == ["인쇄 속도 1 2", "단면 인쇄 3", "•"]


def test_footnote_numbers_stay_with_their_cell():
    # 각주 번호는 지우지 않고 앞 칸 이름에 남긴다 (원문 각주 정보 보존)
    head, sub, _ = texts(split_cells(P627_SPEED))
    assert head.endswith("1 2") and sub.endswith("3")


def test_plain_sentence_with_space_spans_is_not_split():
    # 본문 문장은 공백 span으로 나뉘어도 한 줄 그대로
    line = [span(60, 100, 90, 10.0, "용지를"), span(90, 100, 93, 10.0, " "), span(93, 100, 130, 10.0, "넣습니다.")]
    assert texts(split_cells(line)) == ["용지를 넣습니다."]


def test_bullet_at_line_start_is_not_split():
    line = [span(60, 100, 64, 10.0, "•", "ArialMT"), span(64, 100, 70, 10.0, " "), span(70, 100, 130, 10.0, "제품 소개")]
    assert texts(split_cells(line)) == ["• 제품 소개"]


def test_footnote_at_line_end_is_not_split():
    # "첫장 인쇄 시간 ⁴"처럼 각주 번호로 끝나는 칸은 그대로
    line = [span(55.8, 548.4, 120, 9.5, "첫장 인쇄 시간 "), span(120, 547.0, 126.1, 7.6, "4")]
    assert texts(split_cells(line)) == ["첫장 인쇄 시간 4"]


# ---- 글자 간격으로 표 칸 나누기 (SPEC-05 · 06: 항목 이름 칸과 값 칸이 span 하나로 나옴)
def raw_line(size, *cells, gap=6.2, x0=180.0):
    """cells를 gap 간격으로 이어 붙인 rawdict 줄 (글자 폭 5pt, 칸 안 띄어쓰기는 공백 글자)."""
    from src.data.parse_pdf import raw_spans  # noqa: F401 - 아래 테스트에서 씀
    chars, x = [], x0
    for i, cell in enumerate(cells):
        if i:
            x += gap
        for ch in cell:
            chars.append({"c": ch, "bbox": (x, 77.0, x + 5, 88.0)})
            x += 5
    return {"spans": [{"size": size, "font": "Gulim", "bbox": (x0, 77.0, x, 88.0), "chars": chars}]}


def test_raw_spans_split_table_cell_at_wide_gap():
    from src.data.parse_pdf import raw_spans
    spans = raw_spans(raw_line(9.5, "최대 용지 용량", "일반 용지 최대 250매"))
    assert [s["text"] for s in spans] == ["최대 용지 용량", "일반 용지 최대 250매"]
    assert [s["cell_start"] for s in spans] == [False, True]
    assert texts(split_cells(spans)) == ["최대 용지 용량", "일반 용지 최대 250매"]


def test_raw_spans_keep_spaces_and_body_text():
    from src.data.parse_pdf import raw_spans
    assert len(raw_spans(raw_line(9.5, "일반 용지, 재생 용지", gap=0))) == 1  # 칸 경계 없음
    assert len(raw_spans(raw_line(10.0, "본문 문장", "다음 낱말"))) == 1  # 본문 글자 크기는 나누지 않음


# ---- 세로 괘선 자리 (잉크젯 298쪽: 원인 칸과 조치 칸이 띄어쓰기 하나를 사이에 두고 한 줄로 나옴)
def test_line_vcuts_marks_rule_after_space_only():
    from src.data.parse_pdf import line_vcuts, raw_spans
    spans = raw_spans(raw_line(9.5, "원인 문장. 조치 문장", gap=0, x0=187.5))
    # 글자 폭 5pt: "조"는 187.5 + 7*5 = 222.5에서 시작. 괘선 x=220 (글자 높이 77~88에 걸침)
    assert line_vcuts(spans, [(220.0, 40.0, 100.0)]) == [[7, 222.5]]
    assert line_vcuts(spans, [(220.0, 100.0, 140.0)]) == []  # 괘선이 다른 행 높이
    assert line_vcuts(spans, [(205.0, 40.0, 100.0)]) == []  # 낱말 중간("문|장")을 지나는 선 (그림 선)
    assert line_vcuts(raw_spans(raw_line(10.0, "본문 다음 낱말", gap=0, x0=187.5)), [(220.0, 40.0, 100.0)]) == []
