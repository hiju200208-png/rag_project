import pytest

from src.common.model_recognition import recognize

TARGETS = [
    "DCP-T530DW", "DCP-T730DW", "DCP-T830DW", "DCP-T835DW", "MFC-T930DW",
    "HL-L2464DW", "DCP-L2605DW", "DCP-L2640DW", "MFC-L2805DW", "MFC-L2885DW",
]
OUTSIDE = [
    "DCP-T535DW", "DCP-T536DW", "DCP-T735DW", "MFC-T935DW", "HL-L2480DW",
    "DCP-L2680DW", "MFC-L2800DW", "MFC-L2820DW", "MFC-L2880DW",
    "MFC-L2880DWXL", "MFC-L2920DW", "DCP-L2600D", "DCP-L2625DW",
    "MFC-L2806DW", "MFC-L2861DW", "MFC-L2886DW",
]


def rec(question, **kwargs):
    return recognize(question, target_codes=TARGETS, outside_codes=OUTSIDE, **kwargs)


@pytest.mark.parametrize("code", TARGETS)
def test_all_full_codes(code):
    result = rec(f"{code}에서 설정하는 법")
    assert result.targets == (code,)
    assert result.safe_to_apply and result.rerank_eligible


@pytest.mark.parametrize("code", TARGETS)
def test_all_unique_short_codes(code):
    short = code.split("-", 1)[1]
    result = rec(f"{short}는 어떻게 설정하나요?")
    assert result.targets == (code,)
    assert result.normalized_query == f"{code}는 어떻게 설정하나요?"
    assert result.rerank_eligible


@pytest.mark.parametrize("code", OUTSIDE)
def test_outside_full_and_short(code):
    for value in [code, code.split("-", 1)[1]]:
        result = rec(f"{value} 토너 교체")
        assert result.outside == (code,)
        assert not result.targets and not result.safe_to_apply
        assert not result.rerank_eligible


@pytest.mark.parametrize("question", ["dcp t830dw 와이파이", "dcpt830dw", "DCP - T830DW는"])
def test_loose_spacing(question):
    assert rec(question).targets == ("DCP-T830DW",)


def test_order_and_dedup():
    result = rec("T830DW와 MFC-T930DW, DCP-T830DW 비교")
    assert result.targets == ("DCP-T830DW", "MFC-T930DW")
    assert result.safe_to_apply and not result.rerank_eligible
    assert result.normalized_query == "DCP-T830DW와 MFC-T930DW, DCP-T830DW 비교"


@pytest.mark.parametrize("value", ["DCP-T830DWXL", "MFC-T830DW", "T830DWXL", "DCP-T999DW",
                                    "DCP-T830DW-XL", "T830DW123"])
def test_unknown_not_matched_as_target(value):
    result = rec(f"{value} 사용법")
    assert result.unknown == (value,)
    assert not result.targets and not result.safe_to_apply


@pytest.mark.parametrize("value", ["XDCP-T830DW", "ABC-T830DW"])
def test_no_embedded_partial_match(value):
    assert not rec(value).targets


@pytest.mark.parametrize("value", ["T830", "L2885", "DCP-T830"])
def test_incomplete_no_guess(value):
    result = rec(value)
    assert result.incomplete == (value,)
    assert not result.safe_to_apply


@pytest.mark.parametrize("unknown", ["DCP-T999DW", "DCP-T830DW-XL", "T830DW123"])
def test_mixed_target_unknown_blocks_rewrite_and_rerank(unknown):
    question = f"T830DW와 {unknown} 비교"
    result = rec(question)
    assert result.targets == ("DCP-T830DW",)
    assert result.unknown == (unknown,)
    assert result.normalized_query == question
    assert not result.safe_to_apply and not result.rerank_eligible


def test_mixed_target_outside_blocks_rerank():
    result = rec("T830DW와 T535DW 비교")
    assert result.outside == ("DCP-T535DW",)
    assert not result.safe_to_apply and not result.rerank_eligible


def test_ambiguous_suffix_checks_outside_catalog_too():
    result = recognize("T830DW 사용법", target_codes=["DCP-T830DW"], outside_codes=["MFC-T830DW"])
    assert result.ambiguous == ("T830DW",)
    assert not result.targets and not result.safe_to_apply


def test_full_code_disambiguates_suffix_collision():
    result = recognize("DCP-T830DW", target_codes=["DCP-T830DW"], outside_codes=["MFC-T830DW"])
    assert result.targets == ("DCP-T830DW",)
    assert result.rerank_eligible


def test_catalog_conflict_blocks_even_full_code():
    result = recognize("DCP-T830DW", target_codes=["DCP-T830DW"], outside_codes=["DCP-T830DW"])
    assert result.ambiguous == ("DCP-T830DW",)
    assert not result.safe_to_apply


def test_no_model_and_short_disabled():
    result = rec("A400 용지 100장")
    assert not any((result.targets, result.outside, result.unknown, result.incomplete, result.ambiguous))
    assert not result.rerank_eligible
    assert rec("T830DW", allow_short=False).incomplete == ("T830DW",)
