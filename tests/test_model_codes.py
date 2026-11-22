from src.common.model_codes import extract, extract_out_of_scope


def test_extract_exact():
    assert extract("MFC-L2805DW에서 종이가 걸렸어요") == ["MFC-L2805DW"]


def test_extract_loose_spacing():
    assert extract("dcp t830dw 와이파이 안 돼요") == ["DCP-T830DW"]


def test_extract_multiple_in_order():
    assert extract("MFC-L2885DW랑 MFC-L2805DW 화면 차이") == ["MFC-L2885DW", "MFC-L2805DW"]


def test_extract_none():
    assert extract("프린터가 안 돼요") == []


def test_out_of_scope_not_confused():
    q = "MFC-L2880DWXL 토너 교체"
    assert extract(q) == []
    assert extract_out_of_scope(q) == ["MFC-L2880DWXL"]
