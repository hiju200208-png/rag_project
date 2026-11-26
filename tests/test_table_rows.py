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


# ---- 문제 해결 장 표 (머리글 「문제 | 제안」 등 · 가로 괘선이 행 경계)
def tline(x, y, text, page=350, kind="small", **extra):
    return {"x0": x, "y0": y, "text": text, "kind": kind, "pdf_page": page, "printed_page": page - 6, **extra}


# 잉크젯 350쪽 「수신 팩스 인쇄」 표: 1행 문제 칸이 글머리표 4줄, 2행 "수신 시 검은색 선." (괘선 207.1 · 236.1)
FAX_PRINT = [
    tline(55.9, 128.9, "문제"), tline(207.4, 128.9, "제안"),
    tline(55.9, 146.0, "•", kind="bullet"), tline(70.0, 146.5, "진한 농도로 인쇄됨"),
    tline(207.4, 146.5, "일반적으로 이 문제는 전화 연결 상태가 나빠서 발생합니다."),
    tline(207.4, 157.9, "상대방에게 팩스를 다시 보내라고"),
    tline(55.9, 161.5, "•", kind="bullet"), tline(70.0, 161.9, "가로 줄무늬"),
    tline(207.4, 169.3, "요청하십시오."),
    tline(55.9, 177.0, "•", kind="bullet"), tline(70.0, 177.4, "맨 위쪽과 아래쪽 문장 잘림"),
    tline(55.9, 192.4, "•", kind="bullet"), tline(70.0, 192.9, "선 누락"),
    tline(55.9, 211.1, "수신 시 검은색 선."), tline(207.4, 211.1, "발신자의 스캐너가 더러울 수 있습니다."),
    tline(55.9, 240.1, "좌우 여백이 잘리거나 단면 페이"), tline(207.4, 240.1, "용지 크기 설정이 올바르지 않을 수 있습니다."),
    tline(55.9, 251.5, "지가 두 페이지에 인쇄됩니다."),
    tline(207.4, 284.4, "자동 축소를 설정합니다."),
]
FAX_PRINT_RULES = {350: [[124.9, 53, 204], [124.9, 204, 553], [142.4, 53, 205], [142.4, 204, 553],
                         [207.1, 53, 205], [207.1, 204, 553], [236.1, 53, 205], [236.1, 204, 553],
                         [280.4, 204, 553], [313.3, 53, 205], [313.3, 204, 553]]}


def test_troubleshoot_rows_follow_left_column_and_rules():
    texts = [p["text"] for p in rows(FAX_PRINT, FAX_PRINT_RULES)]
    assert texts == [
        ("진한 농도로 인쇄됨 / 가로 줄무늬 / 맨 위쪽과 아래쪽 문장 잘림 / 선 누락: 일반적으로 이 문제는 전화 연결 상태가"
         " 나빠서 발생합니다. 상대방에게 팩스를 다시 보내라고 요청하십시오."),
        "수신 시 검은색 선.: 발신자의 스캐너가 더러울 수 있습니다.",
        ("좌우 여백이 잘리거나 단면 페이지가 두 페이지에 인쇄됩니다.: 용지 크기 설정이 올바르지 않을 수 있습니다."
         " 자동 축소를 설정합니다."),
    ]


def test_troubleshoot_rows_without_rules_fall_back_to_left_column_gap():
    texts = [p["text"] for p in rows(FAX_PRINT)]
    assert texts[1] == "수신 시 검은색 선.: 발신자의 스캐너가 더러울 수 있습니다."
    assert not any(t.startswith(("문제", ":")) for t in texts)


# 잉크젯 352 → 353쪽: 「팩스 수신」 표가 쪽을 넘어감. 353쪽 맨 위에 머리글이 되풀이되고 왼쪽 열은 비어 있다
FAX_RECV = [
    tline(55.9, 153.6, "문제", 352), tline(207.4, 153.6, "제안", 352),
    tline(55.9, 171.1, "팩스를 수신할 수 없습니다.", 352), tline(207.4, 171.1, "훅 버튼을 눌러 확인합니다.", 352),
    tline(207.4, 787.9, "3. 자동 응답기에 송신 메시지를 녹음합니다.", 352),
    tline(55.9, 46.5, "문제", 353), tline(207.4, 46.5, "제안", 353),
    tline(221.5, 63.7, "•", 353, kind="bullet"), tline(235.7, 64.1, "5초 동안은 녹음하지 않습니다.", 353),
    tline(221.5, 79.2, "•", 353, kind="bullet"), tline(235.7, 79.6, "20초로 제한합니다.", 353),
    tline(207.4, 132.2, "4. 자동 응답기가 전화에 응답하도록 설정합니다.", 353),
]
FAX_RECV_RULES = {352: [[149.5, 53, 204], [167.1, 53, 205]], 353: [[42.5, 53, 204], [60.1, 53, 205], [277.1, 53, 205]]}


def test_continued_row_inherits_title_and_keeps_order():
    pieces = rows(FAX_RECV, FAX_RECV_RULES)
    assert [(p["text"], p["pdf_page"]) for p in pieces] == [
        ("팩스를 수신할 수 없습니다.: 훅 버튼을 눌러 확인합니다. 3. 자동 응답기에 송신 메시지를 녹음합니다.", 352),
        (("팩스를 수신할 수 없습니다.: • 5초 동안은 녹음하지 않습니다. • 20초로 제한합니다."
          " 4. 자동 응답기가 전화에 응답하도록 설정합니다."), 353),
    ]


# 레이저 475쪽 「인쇄 품질 개선」: 왼쪽 열은 그림이고 행 제목(그림 설명)이 값보다 아래에 있다
PRINT_QUALITY = [
    tline(55.9, 188.8, "잘못된 인쇄 품질 예", 475), tline(305.8, 188.8, "권장 사항", 475),
    tline(305.8, 205.9, "•", 475, kind="bullet"), tline(320.0, 206.3, "새 토너 카트리지를 설치합니다.", 475),
    tline(168.3, 295.2, "흐림", 475),
    tline(305.8, 340.0, "•", 475, kind="bullet"), tline(320.0, 340.4, "토너 절약 모드를 끕니다.", 475),
    tline(305.8, 372.0, "•", 475, kind="bullet"), tline(320.0, 372.4, "드럼 유니트를 청소하십시오.", 475),
    tline(157.2, 462.2, "회색 배경", 475),
]


def test_figure_caption_below_values_titles_its_row():
    rules = {475: [[184.7, 52.5, 302.9], [202.3, 52.5, 303.1], [368.4, 52.5, 303.1], [475.7, 52.5, 303.1]]}
    assert [p["text"] for p in rows(PRINT_QUALITY, rules)] == [
        "흐림: • 새 토너 카트리지를 설치합니다. • 토너 절약 모드를 끕니다.", "회색 배경: • 드럼 유니트를 청소하십시오."]


# 잉크젯 298 · 299쪽 「오류 메시지 | 원인 | 조치」: 원인 · 조치 칸이 한 줄로 붙은 줄(vcuts), 하위 행의 모델 목록
ERRORS = [
    tline(55.9, 46.5, "오류 메시지", 299), tline(187.5, 46.5, "원인", 299), tline(371.8, 46.5, "조치", 299),
    tline(55.9, 444.6, "[Cover is Open.]", 299),
    tline(187.5, 444.6, "커버가 잠기지 않았습니다. 커버를 다시 닫으", 299, vcuts=[[15, 371.8]]),
    tline(371.8, 456.0, "십시오.", 299),
    tline(55.9, 492.7, "[No Paper Fed]", 299),
    tline(187.5, 492.7, "용지가 부족합니다.", 299), tline(371.8, 492.7, "용지를 채웁니다.", 299),
    tline(187.5, 578.0, "용지가 수동 급지 슬롯의 가운데에 들어가지 않았습니다.", 299),
    tline(371.8, 578.0, "가운데에 다시 삽입합니다.", 299),
    tline(187.5, 604.2, "(DCP-T530DW/DCP-T535DW/", 299), tline(187.5, 615.6, "DCP-T730DW)", 299),
    tline(187.5, 723.7, "커버가 닫히지 않았습니다.", 299), tline(371.8, 723.7, "커버를 닫습니다.", 299),
]
ERRORS_RULES = {299: [[60.1, 53, 185], [60.1, 184, 369], [440.6, 53, 185], [488.7, 53, 185],
                      [574.0, 184, 369], [574.0, 368, 553], [641.1, 184, 369], [719.7, 184, 369], [775.4, 53, 185]]}


def test_error_table_keeps_cause_action_pairs_and_sub_row_models():
    pieces = rows(ERRORS, ERRORS_RULES)
    assert [(p["text"], p["scope"]) for p in pieces] == [
        ("[Cover is Open.]: 원인: 커버가 잠기지 않았습니다. / 조치: 커버를 다시 닫으십시오.", None),
        ("[No Paper Fed]: 원인: 용지가 부족합니다. / 조치: 용지를 채웁니다.", None),
        ("[No Paper Fed]: 원인: 커버가 닫히지 않았습니다. / 조치: 커버를 닫습니다.", None),
        (("[No Paper Fed] (DCP-T530DW, DCP-T535DW, DCP-T730DW): 원인: 용지가 수동 급지 슬롯의 가운데에 들어가지"
          " 않았습니다. / 조치: 가운데에 다시 삽입합니다."), "DCP-T530DW/DCP-T535DW/DCP-T730DW"),
    ]


# 레이저 443 → 444쪽: 조치 칸 글머리표 항목 첫 줄이 모델 목록이고 내용은 다음 쪽 맨 위. 원인 칸에만 있는 구분선(630.0)은 하위 행이 아님
SELF_TEST = [
    tline(55.9, 46.5, "오류 메시지", 443), tline(222.5, 46.5, "원인", 443), tline(389.2, 46.5, "조치", 443),
    tline(55.9, 758.7, "[스캔 불가] ##", 443), tline(222.5, 758.7, "기계적인 문제가 있습니다.", 443),
    tline(389.2, 758.3, "•", 443, kind="bullet"), tline(403.4, 758.7, "(MFC-L2800DW/", 443),
    tline(403.4, 770.1, "MFC-L2805DW)", 443),
    tline(55.9, 46.5, "오류 메시지", 444), tline(222.5, 46.5, "원인", 444), tline(389.2, 46.5, "조치", 444),
    tline(403.4, 64.1, "팩스 데이터를 컴퓨터로 전송하십시오.", 444),
    tline(389.2, 112.7, "•", 444, kind="bullet"), tline(403.4, 113.1, "문서를 제거합니다.", 444),
    tline(55.9, 602.0, "[자가 진단]", 444), tline(222.5, 602.0, "퓨저가 올바르게 작동하지 않습니다.", 444),
    tline(389.2, 602.0, "•", 444, kind="bullet"), tline(403.4, 602.0, "전원을 껐다가 켜십시오.", 444),
    tline(222.5, 640.0, "퓨저가 너무 뜨겁습니다.", 444),
]
SELF_TEST_RULES = {
    443: [[60.1, 53, 220], [60.1, 219, 386], [60.1, 386, 553], [735.6, 53, 220], [735.6, 219, 386], [735.6, 386, 553]],
    444: [[60.1, 53, 220], [60.1, 219, 386], [60.1, 386, 553], [198.1, 53, 220], [198.1, 219, 386], [198.1, 386, 553],
          [601.1, 53, 220], [601.1, 219, 386], [601.1, 386, 553], [630.0, 219, 386],
          [735.6, 53, 220], [735.6, 219, 386], [735.6, 386, 553]],
}


def test_leading_model_list_scopes_item_across_page_and_partial_rule_keeps_pair():
    pieces = [(p["text"], p["scope"], p["pdf_page"]) for p in rows(SELF_TEST, SELF_TEST_RULES)]
    assert pieces == [
        ("[스캔 불가] ##: 원인: 기계적인 문제가 있습니다.", None, 443),
        ("[스캔 불가] ##: 조치: • 문서를 제거합니다.", None, 444),
        ("[스캔 불가] ## (MFC-L2800DW, MFC-L2805DW): 조치: 팩스 데이터를 컴퓨터로 전송하십시오.",
         "MFC-L2800DW/MFC-L2805DW", 444),
        ("[자가 진단]: 원인: 퓨저가 올바르게 작동하지 않습니다. 퓨저가 너무 뜨겁습니다. / 조치: • 전원을 껐다가 켜십시오.",
         None, 444),
    ]


# 잉크젯 360쪽: 조치 칸이 "(DCP-…)" 문단과 "(MFC-…)" 문단으로 나뉜다 (글머리표 없음)
def test_parenthesized_model_paragraphs_become_scoped_pieces():
    table = [
        tline(55.9, 379.0, "원인", 360), tline(197.4, 379.0, "조치", 360),
        tline(55.9, 396.6, "(인쇄를 중지했습니다.)", 360),
        tline(197.4, 396.6, "(DCP-T530DW/DCP-T730DW/", 360), tline(197.4, 408.0, "DCP-T830DW)", 360),
        tline(197.4, 422.4, "1. Wi-Fi를 누릅니다.", 360),
        tline(197.4, 491.3, "(MFC-T930DW/MFC-T935DW)", 360), tline(197.4, 509.4, "1. 설정을 누릅니다.", 360),
    ]
    pieces = [(p["text"], p["scope"]) for p in rows(table, {360: [[392.0, 53, 553], [600.0, 53, 553]]})]
    assert pieces == [
        ("(인쇄를 중지했습니다.) (DCP-T530DW, DCP-T730DW, DCP-T830DW): 1. Wi-Fi를 누릅니다.",
         "DCP-T530DW/DCP-T730DW/DCP-T830DW"),
        ("(인쇄를 중지했습니다.) (MFC-T930DW, MFC-T935DW): 1. 설정을 누릅니다.", "MFC-T930DW/MFC-T935DW"),
    ]
