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
