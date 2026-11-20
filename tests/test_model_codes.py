from brother_rag.model_codes import extract


def test_extract_exact():
    assert extract("MFC-L2805DW에서 종이가 걸렸어요") == ["MFC-L2805DW"]


def test_extract_loose_spacing():
    assert extract("dcp t830dw 와이파이 안 돼요") == ["DCP-T830DW"]


def test_extract_none():
    assert extract("프린터가 안 돼요") == []
