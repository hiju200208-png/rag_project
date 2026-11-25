"""table_rows.rows() 단위 테스트. PDF 없이 돌아가도록 레이저 625쪽 팩스 사양표 줄을 그대로 옮겨 적었다."""
from src.data.table_rows import rows


def line(x, y, text, kind="small"):
    return {"x0": x, "y0": y, "text": text, "kind": kind, "pdf_page": 625, "printed_page": 618}


FAX_TABLE = [
    line(55.9, 491.6, "호환성"), line(125.3, 491.6, "ITU-T 수퍼 그룹 3"),
    line(55.9, 526.7, "모뎀 속도"), line(125.3, 526.7, "33,600 bps(자동 폴백)"),
    line(55.9, 544.3, "양면 인쇄 수신(MFC-L2800DW/MFC-L2805DW/MFC-L2820DW/MFC-L2885DW/MFC-L2880DW/"),
    line(125.3, 555.7, "MFC-L2880DWXL/MFC-L2920DW)"),
    line(125.3, 570.5, "Yes (예)"),
    line(55.9, 588.1, "자동 양면 송신(MFC-L2885DW/MFC-L2880DW/MFC-L2880DWXL/MFC-L2920DW)"),
    line(125.3, 602.9, "가능 (ADF에서)"),
    line(55.9, 620.5, "스캔 너비"), line(125.3, 620.5, "최대 208 mm"),
]


def by_text(pieces, phrase):
    found = [p for p in pieces if phrase in p["text"]]
    assert len(found) == 1, (phrase, pieces)
    return found[0]


def test_head_cell_inline_model_list_becomes_scope():
    pieces = rows(FAX_TABLE)
    send = by_text(pieces, "자동 양면 송신")
    assert send["text"] == "자동 양면 송신: 가능 (ADF에서)"
    assert set(send["scope"].split("/")) == {"MFC-L2885DW", "MFC-L2880DW", "MFC-L2880DWXL", "MFC-L2920DW"}


def test_inline_model_list_continued_on_next_line():
    recv = by_text(rows(FAX_TABLE), "양면 인쇄 수신")
    assert recv["text"] == "양면 인쇄 수신: Yes (예)"
    assert {"MFC-L2805DW", "MFC-L2885DW", "MFC-L2920DW"} <= set(recv["scope"].split("/"))


def test_rows_without_model_list_keep_table_scope():
    pieces = rows(FAX_TABLE)
    assert by_text(pieces, "33,600 bps")["scope"] is None
    assert by_text(pieces, "최대 208 mm")["scope"] is None


# ---- 쪽 경계 (#72 리뷰): 값이 다음 쪽으로 넘어가 조각이 나뉘어도 머리 칸 · 모델 목록 · 적용 범위는 두 조각에 모두 남아야 한다
def pline(x, y, text, page, kind="small"):
    return {"x0": x, "y0": y, "text": text, "kind": kind, "pdf_page": page, "printed_page": page - 7}


def test_value_split_across_pages_keeps_head_and_scope_on_both_pieces():
    # ADF형: "최대 20매"는 앞쪽 맨 아래, 조건 "용지: 80gsm"은 다음 쪽 맨 위
    table = [pline(56, 700, "스캔 너비", 458), pline(296, 700, "최대 215.9mm", 458),
             pline(56, 760, "자동 문서 공급장치(ADF)", 458), pline(296, 760, "최대 20매", 458),
             pline(296, 60, "용지: 80gsm", 459)]
    adf = [p for p in rows(table) if p["text"].startswith("자동 문서 공급장치(ADF): ")]
    assert [(p["text"], p["pdf_page"]) for p in adf] == [
        ("자동 문서 공급장치(ADF): 최대 20매", 458), ("자동 문서 공급장치(ADF): 용지: 80gsm", 459)]
    assert adf[0]["scope"] == adf[1]["scope"]


def test_head_scope_on_previous_page_applies_to_value_on_next_page():
    # 레이저 622 → 623형: 머리 칸과 모델 목록은 앞쪽 맨 아래, 값은 다음 쪽 맨 위
    table = [pline(56, 700, "소비 전력", 622), pline(158, 700, "인쇄", 622), pline(326, 700, "약 470 W", 622),
             pline(158, 760, "복사", 622), pline(158, 772, "(DCP-L2640DW/HL-L2480DW)", 622),
             pline(326, 60, "25 °C에서 약 490 W", 623)]
    copy = [p for p in rows(table) if "490 W" in p["text"]]
    assert len(copy) == 1 and copy[0]["pdf_page"] == 623
    assert copy[0]["text"].startswith("소비 전력 › 복사")
    assert set(copy[0]["scope"].split("/")) == {"DCP-L2640DW", "HL-L2480DW"}


def test_model_item_split_across_pages_keeps_model_note_and_scope():
    # 잉크젯 456 → 457형: 모델 목록으로 시작한 항목의 값 일부가 다음 쪽으로 넘어감
    table = [pline(56, 700, "소비 전력", 456), pline(296, 700, "•", 456, kind="bullet"),
             pline(311, 700, "(MFC-T930DW/MFC-T935DW)", 456), pline(311, 712, "복사: 약 16W", 456),
             pline(311, 60, "전원 Off: 약 0.10W", 457)]
    parts = [p for p in rows(table) if "MFC-T930DW" in p["text"]]
    assert [(p["text"], p["pdf_page"]) for p in parts] == [
        ("소비 전력 (MFC-T930DW, MFC-T935DW): 복사: 약 16W", 456),
        ("소비 전력 (MFC-T930DW, MFC-T935DW): 전원 Off: 약 0.10W", 457)]
    assert {p["scope"] for p in parts} == {"MFC-T930DW/MFC-T935DW"}


def test_value_on_one_page_is_not_split():
    table = [pline(56, 100, "자동 문서 공급장치(ADF)", 458), pline(296, 100, "최대 20매", 458),
             pline(296, 112, "용지: 80gsm", 458)]
    assert [(p["text"], p["pdf_page"]) for p in rows(table)] == [("자동 문서 공급장치(ADF): 최대 20매 용지: 80gsm", 458)]


def p223(x, y, text):
    return {"x0": x, "y0": y, "text": text, "kind": "small", "pdf_page": 223, "printed_page": "216"}


# 레이저 223쪽 동보 전송 그룹 표 (Day-3 1차 Hidden: 두 모델의 한도를 구분하지 못해 보류)
MODEL_HEADER_TABLE = [
    p223(61.4, 217.7, "적용 가능한 모델"), p223(261.1, 217.7, "최대 그룹 수"), p223(401.7, 217.7, "그룹 내 최대 개수"),
    p223(61.4, 235.3, "MFC-L2800DW/MFC-L2805DW"), p223(261.1, 235.3, "20"), p223(401.7, 235.3, "209"),
    p223(61.4, 253.0, "MFC-L2820DW/MFC-L2885DW/"), p223(261.1, 253.0, "20"), p223(401.7, 253.0, "199"),
    p223(61.4, 264.0, "MFC-L2880DW/MFC-L2880DWXL/"), p223(61.4, 276.0, "MFC-L2920DW"),
]


def test_model_header_table_keeps_model_per_row():
    pieces = rows(MODEL_HEADER_TABLE)
    a = by_text(pieces, ": 209")
    b = by_text(pieces, ": 199")
    assert a["text"] == "적용 가능한 모델 MFC-L2800DW/MFC-L2805DW › 최대 그룹 수 20 › 그룹 내 최대 개수: 209"
    assert set(a["scope"].split("/")) == {"MFC-L2800DW", "MFC-L2805DW"}
    assert "MFC-L2885DW" in b["text"] and "MFC-L2920DW" in b["text"]
    assert set(b["scope"].split("/")) == {"MFC-L2820DW", "MFC-L2885DW", "MFC-L2880DW", "MFC-L2880DWXL", "MFC-L2920DW"}


def p51(x, y, text):
    return {"x0": x, "y0": y, "text": text, "kind": "small", "pdf_page": 51, "printed_page": "44"}


def p55(x, y, text):
    return {"x0": x, "y0": y, "text": text, "kind": "small", "pdf_page": 55, "printed_page": "48"}


# 잉크젯 51쪽 인쇄 불가능 영역: 방향마다 열 하나 (위 그림 이름표 줄은 머리글 위라 버린다)
MARGIN_TABLE = [
    p51(52, 259, "봉투용지"),
    p51(156, 400, "상단 (1)"), p51(256, 400, "왼쪽 (2)"), p51(356, 400, "하단 (3)"), p51(456, 400, "오른쪽 (4)"),
    p51(56, 417, "낱장"), p51(156, 417, "3mm"), p51(256, 417, "3mm"), p51(356, 417, "3mm"), p51(456, 417, "3mm"),
    p51(56, 435, "봉투용지"), p51(156, 435, "12mm"), p51(256, 435, "3mm"), p51(356, 435, "12mm"), p51(456, 435, "3mm"),
]

# 레이저 55쪽: 한 열에 두 방향, 값 칸이 여러 줄
SCAN_AREA_TABLE = [
    p55(56, 322, "용도"), p55(181, 322, "문서 크기"), p55(306, 322, "상단 (1)"), p55(431, 322, "왼쪽 (2)"),
    p55(306, 337, "하단 (3)"), p55(431, 337, "오른쪽 (4)"),
    p55(56, 354, "팩스(송신)"), p55(181, 354, "Letter, Legal"), p55(306, 354, "2.9 mm"), p55(431, 354, "3.9 mm"),
    p55(181, 372, "A4"), p55(306, 372, "2.9 mm"), p55(431, 372, "(ADF)"), p55(431, 387, "1.0 mm"),
    p55(431, 402, "(스캐너 유리)"), p55(431, 416, "3.0 mm"),
    p55(56, 434, "복사 1"), p55(181, 434, "A4"), p55(306, 434, "4.0 mm"), p55(431, 434, "3.0 mm"),
]


def test_direction_table_pairs_each_value_with_its_direction():
    texts = [p["text"] for p in rows(MARGIN_TABLE)]
    assert texts == ["낱장 › 상단 3mm · 왼쪽 3mm · 하단 3mm · 오른쪽 3mm",
                     "봉투용지 › 상단 12mm · 왼쪽 3mm · 하단 12mm · 오른쪽 3mm"]


def test_direction_table_shared_column_and_multiline_value():
    texts = [p["text"] for p in rows(SCAN_AREA_TABLE)]
    assert texts == [
        "팩스(송신) › Letter, Legal › 상단·하단 2.9 mm · 왼쪽·오른쪽 3.9 mm",
        "팩스(송신) › A4 › 상단·하단 2.9 mm · 왼쪽·오른쪽 (ADF) 1.0 mm (스캐너 유리) 3.0 mm",
        "복사 1 › A4 › 상단·하단 4.0 mm · 왼쪽·오른쪽 3.0 mm",
    ]
