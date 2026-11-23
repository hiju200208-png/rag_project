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
