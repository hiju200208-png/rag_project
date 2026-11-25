"""B03 STRUCTURE hints: synthetic questions; no hidden labels or product facts."""
import json

import pytest

from src.retrieval.query_understanding import analyze


def hints(question):
    return analyze(question).extra["structure"]["hints"]


@pytest.mark.parametrize("q,kind,evidence", [
    ("DCP-T830DW 그림 2의 기호는 무엇인가요?", "figure_reference", "figure_label"),
    ("HL-L2464DW 도해의 너비와 높이 치수는?", "diagram_dimensions", "spec_table"),
    ("MFC-T930DW 제어판 아이콘 설명", "panel_symbol", "figure_label"),
    ("DCP-T830DW 그림에서 오른쪽 부품 위치", "component_location", "figure"),
    ("MFC-L2885DW 각주 3의 조건은 무엇인가요?", "footnote_reference", "footnote"),
    ("MFC-L2805DW 사양표에서 해당 행과 열의 의미", "table_structure", "spec_table"),
    ("DCP-T830DW [설정] → [네트워크] 메뉴 경로", "menu_hierarchy", "menu_path"),
    ("HL-L2464DW 그림 설명 캡션", "caption", "caption"),
])
def test_explicit_structure_intent(q, kind, evidence):
    h = hints(q)[0]
    assert kind in h["intents"] and evidence in h["expected_evidence_type"]
    assert h["source"] == "rule_extraction"
    assert analyze(q).extra["structure"]["production_enabled"] is False


def test_figure_and_footnote_numbers_not_measurements():
    h = hints("DCP-T830DW 그림 4와 각주 2의 의미, 25 mm 단위")[0]
    assert h["references"] == [{"kind": "figure", "label": "4"}, {"kind": "footnote", "label": "2"}]
    assert h["units"] == ["mm"]
    h = hints("DCP-T830DW 그림 25 mm의 의미")[0]
    assert h["references"] == []


def test_direction_is_not_inferred_from_symbol_or_vertical():
    h = hints("HL-L2464DW 그림의 *, **, ***와 세로 치수는?")[0]
    assert h["symbols"] == ["*", "**", "***"]
    assert h["directions"] == ["vertical"]
    assert "height" not in h["directions"] and "depth" not in h["directions"]
    assert "symbol_mapping" not in h


def test_markdown_emphasis_not_symbol():
    h = hints("DCP-T830DW 그림 **주의** 설명")[0]
    assert h["symbols"] == []


def test_condition_and_range_units_kept_as_question_hints():
    h = hints("MFC-L2805DW 사양표에서 양면 인쇄인 경우 최대 50 g/m² 제한")[0]
    assert "condition_exception" in h["intents"]
    assert any("경우" in c for c in h["conditions"])
    assert "g/m²" in h["units"]
    assert "max" in h["numeric_attributes"]
    assert "numeric_constraint" in h["intents"]


def test_menu_segments_only_explicit_hierarchy():
    h = hints("DCP-T830DW [설정] → [네트워크] 메뉴 경로")[0]
    assert h["menu_segments"] == ["설정", "네트워크"]
    assert "structure" not in analyze("DCP-T830DW 설정 방법").extra


def test_multipart_clauses_keep_models_separate():
    a = analyze("DCP-T830DW 그림 2의 버튼 위치? MFC-T930DW 각주 1의 의미?")
    hs = a.extra["structure"]["hints"]
    assert [h["models"] for h in hs] == [["DCP-T830DW"], ["MFC-T930DW"]]
    assert [h["references"][0]["kind"] for h in hs] == ["figure", "footnote"]
    assert "multi_part" in a.relation_types


@pytest.mark.parametrize("q", ["그림 2의 의미", "DCP-T999DW 그림 2의 의미",
                               "DCP-T830DW와 MFC-T930DW 그림 2의 기호는?"])
def test_ambiguous_or_unresolved_structure_is_not_eligible(q):
    assert not analyze(q).extra["structure"]["eligible_for_matching"]


def test_ordinary_query_legacy_contract_unchanged():
    a = analyze("DCP-T830DW의 무게는 얼마인가요?")
    assert "structure" not in a.extra
    assert a.requirements[0].coverage_key == ("DCP-T830DW", "무게")
    assert a.requirements[0].expected_evidence_type == ("spec_table",)
    assert not a.fallback_required
    assert a.version == "qu_v1"


def test_figure_only_preserves_legacy_fallback_but_has_offline_hint():
    a = analyze("DCP-T830DW 그림 2")
    assert a.fallback_required and "no_intent_matched" in a.fallback_reasons
    assert a.extra["structure"]["eligible_for_matching"]
    json.dumps(a.as_dict(), ensure_ascii=False)
