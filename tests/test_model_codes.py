import pytest

from src.common.model_codes import extract, extract_out_of_scope, recognition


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


# --- B03: 경계 인식 (기존 부분 문자열 방식의 오인식 수정) ---
@pytest.mark.parametrize("q", ["DCP-T830DWXL 잉크", "XDCP-T830DW 잉크", "DCP-T830DW-XL 잉크", "DCP-T830DW2 잉크"])
def test_longer_identifier_not_cut_to_target(q):
    """기존: 기호를 지운 뒤 부분 문자열로 찾아 DCP-T830DW로 잘못 인식 → 지금은 확정하지 않는다."""
    assert extract(q) == [] and extract_out_of_scope(q) == []


def test_unique_short_code():
    assert extract("T830DW 무게") == ["DCP-T830DW"]
    assert extract_out_of_scope("L2880DW 토너") == ["MFC-L2880DW"]


def test_incomplete_not_guessed():
    assert extract("T830 무게") == [] and recognition("T830 무게").status == "incomplete"


def test_mixed_keeps_confirmed_targets():
    """지정 모델 + 존재 불명 모델: 확정된 지정 모델은 기존처럼 남기고, 상태는 mixed로 따로 알린다."""
    q = "DCP-T830DW와 DCP-T999DW 비교"
    assert extract(q) == ["DCP-T830DW"]
    assert recognition(q).status == "mixed" and recognition(q).unknown == ("DCP-T999DW",)
