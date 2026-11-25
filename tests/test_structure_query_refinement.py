"""Generalized B03 structure hints, synthetic inputs only."""
from types import SimpleNamespace

import pytest

from src.retrieval.query_understanding import _structure_hints, analyze


def hint(q, intents=()):
    req = SimpleNamespace(requirement_id="R1", model="DCP-T830DW", item="사양",
                          intents=intents, attributes=(), scope_kind="model_specific")
    return _structure_hints(q, [req])


@pytest.mark.parametrize("q", ["추가로 메뉴를 선택", "가로 줄무늬가 나타남", "세로줄 인쇄 오류",
                               "폭넓은 기능 설명", "세로 줄무늬 문제", "가로로 용지 이동"])
def test_non_dimension_context(q):
    h = hint(q)
    assert not h or "dimension_direction" not in h["intents"]
    assert not h or not h["directions"]


@pytest.mark.parametrize("q, expected", [("기기 가로와 세로 크기", ["width", "vertical"]),
    ("본체 너비와 높이", ["width", "height"]), ("도면 폭과 깊이 치수", ["width", "depth"]),
    ("용지 가로 210mm", ["width"])])
def test_physical_directions(q, expected):
    h = hint(q)
    assert h["directions"] == expected
    assert "dimension_direction" in h["intents"]
    assert not h["resolution_axes"]


@pytest.mark.parametrize("q", ["스캔 해상도 가로와 세로", "수평 및 수직 300dpi", "가로와 세로 몇 dpi"])
def test_resolution_axes(q):
    h = hint(q)
    assert "resolution_direction" in h["intents"]
    assert "dimension_direction" not in h["intents"]
    assert h["resolution_axes"] == ["horizontal", "vertical"]
    assert not h["directions"]


def test_mixed_axis_context_is_not_eligible():
    h = hint("본체 크기 및 스캔 해상도 가로와 세로")
    assert h["ambiguous_binding"] and "dimension_direction" not in h["intents"]


@pytest.mark.parametrize("q, expected", [
    ("그림 번호 1과 3", [("figure", "1"), ("figure", "3")]),
    ("도면에서 번호 5, 7 및 8", [("figure", "5"), ("figure", "7"), ("figure", "8")]),
    ("도식 6-B와 6-C", [("figure", "6-B"), ("figure", "6-C")]),
    ("빠른 설정 가이드 3-C와 3-D", [("step", "3-C"), ("step", "3-D")]),
    ("그림 (7)과 각주 (8)", [("figure", "7"), ("footnote", "8")]),
    ("주석 번호 6 및 9", [("footnote", "6"), ("footnote", "9")]),
    ("그림 20 mm", []), ("그림 (20) mm", []), ("그림 12.5", []),
    ("도면 2와 30 cm", [("figure", "2")]), ("그림 12-14", []),
    ("그림과 각주의 번호 9", []), ("그림 5번부터", []),
])
def test_reference_labels(q, expected):
    h = hint(q)
    assert [(r["kind"], r["label"]) for r in h["references"]] == expected


@pytest.mark.parametrize("q, region", [("대한민국용 소모품", "대한민국용"),
    ("호주 및 뉴질랜드의 경우 소모품", "호주 및 뉴질랜드의 경우"),
    ("필리핀에서 사용하는 제품", "필리핀에서"), ("인도 제외 적용 조건", "인도 제외")])
def test_region_condition(q, region):
    h = hint(q)
    assert h["region_conditions"] == [region]
    assert region in h["conditions"] and "regional_condition" in h["intents"]


def test_region_not_inferred_and_balanced_conditions():
    assert hint("한국어 메뉴 설정") is None
    h = hint("사양표에서 해상도(보간 제외) 조건")
    assert all(c.count("(") == c.count(")") for c in h["conditions"])
    assert any("보간 제외" in c for c in h["conditions"])


def test_full_analysis_keeps_legacy_contract_and_is_inactive():
    a = analyze("DCP-T830DW의 가로와 세로 치수는 얼마인가요?")
    assert a.version == "qu_v1" and not a.fallback_required
    assert a.extra["structure"]["production_enabled"] is False
    assert "dimension_direction" in a.extra["structure"]["hints"][0]["intents"]


@pytest.mark.parametrize("q, expected", [
    ("홍콩, 대만 및 한국의 경우", "홍콩, 대만 및 한국의 경우"),
    ("대만에서", "대만에서"),
    ("홍콩용", "홍콩용"),
    ("홍콩 및 대만의 경우", "홍콩 및 대만의 경우"),
    ("대만 제외", "대만 제외"),
    ("호주 및 뉴질랜드의 경우", "호주 및 뉴질랜드의 경우"),
])
def test_region_review_followup(q, expected):
    h = hint(q)
    assert h["region_conditions"] == [expected]
    assert expected in h["conditions"]
    assert "regional_condition" in h["intents"]


def test_region_followup_does_not_infer_language_scope():
    h = hint("대만어 메뉴 설정")
    assert h is None or not h["region_conditions"]
