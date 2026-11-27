"""Source query: real B03 parser + official catalog metadata only, no external API."""
import json
from pathlib import Path

import pytest

from src.common import config
from src.common.model_recognition import recognize
from src.retrieval.query_understanding import analyze
from src.retrieval.source_query import analyze_sources

DOCS = json.loads((Path(__file__).parent / "fixtures/day5_source_catalog.json").read_text(
    encoding="utf-8"))["documents"]


def run(q):
    return analyze_sources(q, documents=DOCS)


def assert_explicit(q, kind, document):
    result = run(q)
    assert not result.reasons, result.reasons
    assert result.requirements
    assert all(r.source.source_kind == kind and r.source.source_policy == "explicit"
               and r.source.allowed_document_ids == [document] for r in result.requirements)
    return result


@pytest.mark.parametrize("q,kind,document", [
    ("DCP-T830DW 브로슈어 기준 인쇄 속도", "brochure", "BRO-INKJET-T830"),
    ("DCP-T830DW 인쇄 속도를 사용자 설명서 기준으로 알려줘", "manual", "MAN-INKJET-CVT830"),
    ("MFC-L2805DW 빠른 설정 가이드에서 초기 설정 방법", "qsg", "QSG-LASER-CVL2480"),
    ("T830DW BRO-INKJET-T830 기준 무게", "brochure", "BRO-INKJET-T830"),
])
def test_single_source(q, kind, document):
    assert_explicit(q, kind, document)


def test_cross_document_same_model():
    a = run("DCP-T830DW 브로슈어 기준 인쇄 속도와 설명서 기준 양면 인쇄 설정 방법")
    assert not a.reasons
    assert [r.source.source_kind for r in a.requirements] == ["brochure", "manual"]
    assert [r.requirement.model for r in a.requirements] == ["DCP-T830DW"] * 2
    assert [r.requirement.item for r in a.requirements] == ["인쇄 속도", "function:print"]
    assert "procedure" in a.requirements[1].requirement.expected_evidence_type


def test_cross_document_different_models():
    a = run("DCP-T830DW 브로슈어 기준 무게와 MFC-L2805DW 설명서 기준 무게")
    assert not a.reasons
    assert [(r.requirement.model, r.source.allowed_document_ids) for r in a.requirements] == [
        ("DCP-T830DW", ["BRO-INKJET-T830"]), ("MFC-L2805DW", ["MAN-LASER-CVL2508"])]


def test_same_item_two_sources():
    a = run("DCP-T830DW 설명서와 브로슈어 기준 인쇄 속도 비교")
    assert not a.reasons
    assert [r.source.source_kind for r in a.requirements] == ["manual", "brochure"]
    assert len({r.source.requirement_id for r in a.requirements}) == 2
    assert len({r.requirement.coverage_key for r in a.requirements}) == 1


@pytest.mark.parametrize("model", ["DCP-T530DW", "DCP-T835DW", "HL-L2464DW",
                                   "DCP-L2605DW", "DCP-L2640DW", "MFC-L2885DW"])
def test_no_brochure(model):
    a = run(f"{model} 브로슈어 기준 무게")
    assert not a.reasons
    assert a.requirements[0].source.allowed_document_ids == []
    assert a.requirements[0].source.source_policy == "explicit"


def test_no_source_legacy():
    q = "DCP-T830DW의 무게는 얼마인가요?"
    a = run(q)
    assert a.legacy_passthrough and a.legacy == analyze(q)
    assert a.requirements[0].requirement == a.legacy.requirements[0]
    assert a.requirements[0].source.allowed_document_ids is None


def test_measurement_conditions_and_unit():
    a = assert_explicit("DCP-T830DW 브로슈어 기준 ESAT 흑백 인쇄 속도는 몇 ipm",
                        "brochure", "BRO-INKJET-T830")
    r = a.requirements[0]
    assert {"ESAT", "흑백"} <= set(r.requirement.conditions)
    assert r.source.requested_unit == "ipm"


@pytest.mark.parametrize("q,expected", [
    ("DCP-T830DW 브로슈어 기준 ESAT와 에코 모드 인쇄 속도 각각", {"ESAT", "에코 모드"}),
    ("MFC-L2805DW 브로슈어 기준 A4와 Letter 인쇄 속도 비교", {"A4", "Letter"}),
])
def test_condition_variants(q, expected):
    a = run(q)
    assert not a.reasons, a.reasons
    assert len(a.requirements) == 2
    assert {next(iter(expected & set(r.requirement.conditions))) for r in a.requirements} == expected
    assert all(len(expected & set(r.requirement.conditions)) == 1 for r in a.requirements)


@pytest.mark.parametrize("q", [
    "DCP-T830DW 브로슈어 기준 무게 설명서 기준 크기",
    "DCP-T830DW와 MFC-L2805DW 브로슈어 기준 무게, 설명서 기준 크기",
    "DCP-T830DW 브로슈어 기준 ESAT 에코 모드 인쇄 속도",
    "DCP-T830DW 브로슈어 기준 인쇄 속도 ipm ppm",
    "DCP-T236 브로슈어 기준 무게",
    "HL-L2400D 브로슈어 기준 무게",
    "DCP-T830DW BRO-UNKNOWN 기준 무게",
])
def test_unresolved_no_unrestricted_search(q):
    a = run(q)
    assert a.reasons
    assert all(r.source.source_policy == "unresolved" and r.source.allowed_document_ids is None
               for r in a.requirements)


def test_legacy_manual_lookup_never_selects_brochure(monkeypatch):
    monkeypatch.setattr(config, "metadata", lambda: {"documents": list(reversed(DOCS))})
    assert config.document_for_model("DCP-T830DW") == "MAN-INKJET-CVT830"
    assert config.documents_for_model("DCP-T830DW", "brochure") == ["BRO-INKJET-T830"]
    assert config.documents_for_model("DCP-T530DW", "brochure") == []


def test_registered_suffixless_outside_only():
    assert recognize("DCP-T236", target_codes=[], outside_codes=["DCP-T236"]).outside == ("DCP-T236",)
    assert recognize("DCP-T830", target_codes=["DCP-T830DW"], outside_codes=[]).incomplete == ("DCP-T830",)

def test_no_source_procedure_keeps_legacy():
    q = "DCP-T830DW 화면에서 양면 인쇄 설정"
    a = run(q)
    assert a.legacy_passthrough and a.legacy == analyze(q)


def test_conditions_with_korean_particle():
    a = assert_explicit("DCP-T830DW 브로슈어 기준 ESAT는 인쇄 속도가 몇 ipm",
                        "brochure", "BRO-INKJET-T830")
    assert "ESAT" in a.requirements[0].requirement.conditions


def test_condition_must_not_leak_across_items():
    a = run("DCP-T830DW 브로슈어 기준 흑백 인쇄 속도와 해상도")
    assert a.reasons == ("ambiguous_measurement_item",)


@pytest.mark.parametrize("q", [
    "DCP-T830DW 브로슈어 말고 인쇄 속도 알려줘",
    "DCP-T830DW 브로슈어는 제외하고 무게",
    "DCP-T830DW 브로슈어 기준이 아닌 설명서 기준 무게",
    "DCP-T830DW 브로슈어를 참고하지 말고 인쇄 속도",
    "DCP-T830DW 설명서가 아닌 브로슈어 기준 무게",
    "DCP-T830DW 브로슈어 없이 무게",
    "DCP-T830DW 브로슈어 기준으로 하지 말고 무게",
])
def test_excluded_source_is_not_positive(q):
    a = run(q)
    assert a.reasons == ("source_exclusion_unresolved",)
    assert a.requirements
    assert all(r.source.source_policy == "unresolved" and r.source.allowed_document_ids is None
               for r in a.requirements)


@pytest.mark.parametrize("q", [
    "DCP-T830DW 브로슈어 기준 무게 그리고 인쇄 속도",
    "DCP-T830DW 브로슈어 기준 무게; 인쇄 속도",
    "DCP-T830DW 브로슈어 기준 무게. 인쇄 속도",
])
def test_inherit_unique_source_across_clauses(q):
    a = assert_explicit(q, "brochure", "BRO-INKJET-T830")
    assert [r.requirement.item for r in a.requirements] == ["무게", "인쇄 속도"]


@pytest.mark.parametrize("q", [
    "DCP-T830DW 무게 그리고 브로슈어 기준 인쇄 속도",
    "DCP-T830DW 설명서와 브로슈어 기준 무게 비교 그리고 인쇄 속도",
    "DCP-T830DW 설명서 또는 브로슈어 기준 무게 비교",
    "DCP-T830DW 설명서와 빠른 설정 가이드 또는 브로슈어 기준 무게",
    "DCP-T830DW 설명서/브로슈어 기준 무게",
])
def test_ambiguous_source_scope_never_widens(q):
    a = run(q)
    assert a.reasons and a.requirements
    assert all(r.source.source_policy == "unresolved" and r.source.allowed_document_ids is None
               for r in a.requirements)


@pytest.mark.parametrize("conjunction", ["또는", "혹은", "아니면"])
def test_source_or_is_one_restricted_requirement(conjunction):
    a = run(f"DCP-T830DW 설명서 {conjunction} 브로슈어 기준 무게")
    assert not a.reasons and len(a.requirements) == 1
    r = a.requirements[0].source
    assert r.source_policy == "any" and r.source_kind is None
    assert r.allowed_document_ids == ["MAN-INKJET-CVT830", "BRO-INKJET-T830"]


def test_or_respects_model_applicability():
    a = run("DCP-T530DW 설명서 또는 브로슈어 기준 무게")
    assert not a.reasons and len(a.requirements) == 1
    assert a.requirements[0].source.allowed_document_ids == ["MAN-INKJET-CVT830"]


@pytest.mark.parametrize("term", ["공식브로슈어", "브라더브로슈어", "브라더 공식브로슈어",
                                  "공식 브라더 브로슈어"])
def test_qualified_source_terms(term):
    assert_explicit(f"DCP-T830DW {term} 기준 무게", "brochure", "BRO-INKJET-T830")


def test_install_guide_alias():
    assert_explicit("DCP-T830DW 빠른 설치 가이드 기준 설정 방법",
                    "qsg", "QSG-INKJET-CVT830")


@pytest.mark.parametrize("phrase", [
    "브로슈어에서 찾지 말고", "브로슈어 기준으로는 답하지 말고",
    "브로슈어에서는 검색하지 않고", "브로슈어 사양표 기준으로 답변하지 말고",
    "설명서를 인용하지 말고", "QSG로 확인하지 말고",
    "브로슈어를 근거로 삼지 말고", "브로슈어에서 가져오지 말고",
])
def test_source_role_negation(phrase):
    a = run(f"DCP-T830DW {phrase} 무게")
    assert a.reasons == ("source_exclusion_unresolved",)
    assert not a.legacy_passthrough and a.requirements
    assert all(r.source.source_policy == "unresolved" and r.source.allowed_document_ids is None
               for r in a.requirements)


@pytest.mark.parametrize("question", [
    "DCP-T830DW 설명서에서 지원하지 않는 기능",
    "DCP-T830DW 설명서에서 인쇄되지 않을 때 해결 방법",
    "DCP-T830DW 설명서에서 용지를 사용하지 않을 때 보관 방법",
])
def test_feature_negation_is_not_source_exclusion(question):
    assert_explicit(question, "manual", "MAN-INKJET-CVT830")


@pytest.mark.parametrize("join", ["와 ", " 및 ", ", ", "랑 "])
def test_distinct_model_item_pairs(join):
    a = run(f"DCP-T830DW 브로슈어 기준 무게{join}MFC-L2805DW 인쇄 속도")
    assert not a.reasons and len(a.requirements) == 2
    assert [(r.requirement.model, r.requirement.item, r.source.allowed_document_ids)
            for r in a.requirements] == [
        ("DCP-T830DW", "무게", ["BRO-INKJET-T830"]),
        ("MFC-L2805DW", "인쇄 속도", ["BRO-LASER-L2805"])]
    assert len({r.source.requirement_id for r in a.requirements}) == 2


def test_paired_short_model_codes_keep_units_and_conditions():
    a = run("T830DW 브로슈어 기준 ESAT 인쇄 속도 ipm 및 L2805DW A4 인쇄 속도 ppm")
    assert not a.reasons and len(a.requirements) == 2
    assert [(r.requirement.model, r.source.requested_unit) for r in a.requirements] == [
        ("DCP-T830DW", "ipm"), ("MFC-L2805DW", "ppm")]
    assert "ESAT" in a.requirements[0].requirement.conditions
    assert "A4" not in a.requirements[0].requirement.conditions
    assert "A4" in a.requirements[1].requirement.conditions
    assert "ESAT" not in a.requirements[1].requirement.conditions


def test_shared_single_item_keeps_both_models():
    a = run("DCP-T830DW와 MFC-L2805DW 브로슈어 기준 무게 비교")
    assert not a.reasons
    assert [(r.requirement.model, r.requirement.item) for r in a.requirements] == [
        ("DCP-T830DW", "무게"), ("MFC-L2805DW", "무게")]


@pytest.mark.parametrize("q", [
    "DCP-T830DW 브로슈어 기준 무게 MFC-L2805DW 인쇄 속도",
    "DCP-T830DW와 MFC-L2805DW 브로슈어 기준 무게와 인쇄 속도",
    "DCP-T830DW 브로슈어 기준 무게와 MFC-L2805DW",
])
def test_ambiguous_model_item_pairs_never_authorize_search(q):
    a = run(q)
    assert a.reasons == ("ambiguous_model_item_binding",)
    assert a.requirements and not a.legacy_passthrough
    assert all(r.source.source_policy == "unresolved" and r.source.allowed_document_ids is None
               for r in a.requirements)


@pytest.mark.parametrize("condition", [
    "A4가 아닌 용지의 양면", "A4 제외한 용지의 양면", "양면이 아닌",
    "A4 양면이 아닌", "A4 말고 Letter 양면", "A4 이외 용지의 양면",
    "not A4 양면", "A4를 사용하지 않는 양면", "Letter 없이 A4 양면",
])
def test_excluded_measurement_never_becomes_positive(condition):
    result = run(f"MFC-L2805DW 설명서 기준 {condition} 인쇄 속도 ipm")
    assert result.reasons
    assert result.requirements
    assert all(r.source.source_policy == "unresolved" for r in result.requirements)


def test_positive_measurement_comparison_still_resolved():
    result = run("MFC-L2805DW 설명서 기준 A4와 Letter 양면 인쇄 속도 각각 ipm")
    assert not result.reasons
    assert len(result.requirements) == 2
    assert [set(r.requirement.conditions) for r in result.requirements] == [
        {"A4", "양면"}, {"Letter", "양면"}]


# Previously independent questions are now disclosed regression inputs. No
# gold values, model support verdicts or PDF pages are encoded in this parser.
@pytest.mark.parametrize("q,models", [
    ("자동 양면으로 팩스를 받는 기능은 제외하고, ADF 원고 양면을 자동으로 읽어 송신하는 기능만 보겠습니다. 레이저 사용 설명서상 MFC-L2805DW와 MFC-L2885DW의 지원 여부는 각각 어떻습니까?", ["MFC-L2805DW", "MFC-L2885DW"]),
    ("레이저 설명서 기준 팩스 수신은 빼고 ADF 원고를 자동 양면으로 읽어 송신하는 기능을 확인하려 합니다. MFC-L2885DW 및 MFC-L2805DW 각각 지원 여부를 알려 주세요.", ["MFC-L2885DW", "MFC-L2805DW"]),
])
def test_focused_fax_support_discourse(q, models):
    a = assert_explicit(q, "manual", "MAN-LASER-CVL2508")
    assert [r.requirement.model for r in a.requirements] == models
    for r in a.requirements:
        req = r.requirement
        assert req.item == "function:fax" and req.answer_type == "yes_no"
        assert set(req.conditions) == {"ADF", "양면", "자동", "송신"}
        assert "support" in req.intents and "spec" not in req.intents
        assert "수신" not in req.clause and "받는" not in req.clause
    assert a.legacy == analyze(q)


@pytest.mark.parametrize("q,models,docs", [
    ("잉크젯 브로슈어의 Scan To 대상 중 컴퓨터의 파일 저장과 별개로 USB 메모리를 직접 대상으로 지정하려 합니다. DCP-T830DW와 MFC-T930DW 각각 지원 여부를 구분해 주세요.", ["DCP-T830DW", "MFC-T930DW"], [["BRO-INKJET-T830"]]*2),
    ("Scan To에서 USB 플래시 드라이브로 직접 저장하는 스캔 기능을 확인하겠습니다. 잉크젯 브로슈어 기준 MFC-T930DW 및 DCP-T730DW의 지원 여부는 각각 어떤가요?", ["MFC-T930DW", "DCP-T730DW"], [["BRO-INKJET-T830"]]*2),
    ("USB 메모리로 직접 스캔하는 기능을 확인하고 싶습니다. 브로슈어 기준 DCP-T530DW와 DCP-T830DW의 지원 여부를 알려 주세요.", ["DCP-T530DW", "DCP-T830DW"], [[], ["BRO-INKJET-T830"]]),
])
def test_focused_usb_storage_support_discourse(q, models, docs):
    a = run(q)
    assert not a.reasons, a.reasons
    assert [r.requirement.model for r in a.requirements] == models
    assert [r.source.allowed_document_ids for r in a.requirements] == docs
    for r in a.requirements:
        req = r.requirement
        assert req.item == "function:scan" and req.answer_type == "yes_no"
        assert set(req.conditions) == {"USB 메모리", "직접 대상"}
        assert set(req.features) == {"function:scan", "device:usb_storage"}
        assert "support" in req.intents and "spec" not in req.intents
        assert "컴퓨터" not in req.clause
    assert a.legacy == analyze(q)


def test_focused_receive_is_not_transmit():
    a = assert_explicit("팩스 송신은 제외하고 자동 양면 수신 기능만 보겠습니다. 레이저 설명서 기준 MFC-L2885DW의 지원 여부를 알려 주세요.", "manual", "MAN-LASER-CVL2508")
    assert len(a.requirements) == 1
    assert set(a.requirements[0].requirement.conditions) == {"자동", "양면", "수신"}
    assert "송신" not in a.requirements[0].requirement.clause


@pytest.mark.parametrize("topic", [
    "팩스 송신과 수신 기능을 확인하겠습니다",
    "팩스 송신을 지원하지 않는 기능을 확인하겠습니다",
    "팩스 송신과 인쇄 기능을 확인하겠습니다",
    "스캔 USB 메모리와 SD 카드에 직접 저장하는 기능을 확인하겠습니다",
    "스캔 USB 메모리의 저장 용량을 확인하겠습니다",
    "Scan To 컴퓨터와 별개로 USB 메모리 또는 SD 카드에 직접 저장하려 합니다",
    "팩스 송신은 제외하고 수신은 빼고 양면 송신 기능을 확인하겠습니다",
])
def test_focused_ambiguous_support_stays_unresolved(topic):
    a = run(f"{topic}. 설명서 기준 MFC-L2805DW와 MFC-L2885DW의 지원 여부를 알려 주세요.")
    assert a.reasons and not a.legacy_passthrough
    assert all(r.source.source_policy == "unresolved" for r in a.requirements)


@pytest.mark.parametrize("q", [
    "ADF 팩스 송신을 확인하겠습니다. 설명서와 브로슈어 기준 MFC-L2805DW와 MFC-L2885DW의 지원 여부를 알려 주세요.",
    "ADF 팩스 송신을 확인하겠습니다. 설명서를 제외하고 MFC-L2805DW와 MFC-L2885DW의 지원 여부를 알려 주세요.",
    "ADF 팩스 송신을 확인하겠습니다. 설명서 기준 MFC-L2805DW와 HL-L2400D의 지원 여부를 알려 주세요.",
    "ADF 팩스 송신을 확인하겠습니다. 설명서 기준 MFC-L2805DW와 MFC-L2885DW의 무게와 지원 여부를 알려 주세요.",
])
def test_focused_no_implicit_source_or_model_widening(q):
    a = run(q)
    assert a.reasons and all(r.source.source_policy == "unresolved" for r in a.requirements)
