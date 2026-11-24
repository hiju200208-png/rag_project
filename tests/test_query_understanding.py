"""B03 질문 이해 (규칙 기반). 문항은 일반화된 예시 문장이며 공식 Hidden·생성 문항·정답 값을 쓰지 않는다."""
from __future__ import annotations

import pytest

from src.retrieval.base import search_with
from src.retrieval.query_understanding import analyze
from tests.test_retrieve import env  # noqa: F401  (모듈 fixture 재사용)

# (질문, 모델 상태, 확정 모델, 반드시 있어야 할 의도, 요구사항 coverage_key 목록)
CASES = [
    ("DCP-T830DW의 무게는 얼마인가요?", "single", ("DCP-T830DW",), {"spec"}, [("DCP-T830DW", "무게")]),
    ("T830DW와 MFC-T930DW의 인쇄 속도 차이", "multiple", ("DCP-T830DW", "MFC-T930DW"), {"spec", "comparison"},
     [("DCP-T830DW", "인쇄 속도"), ("MFC-T930DW", "인쇄 속도")]),
    ("DCP-T830DW의 무게와 크기, 소비 전력을 알려주세요", "single", ("DCP-T830DW",), {"spec", "multi_item"},
     [("DCP-T830DW", "무게"), ("DCP-T830DW", "크기"), ("DCP-T830DW", "소비 전력")]),
    ("유선 LAN을 지원하나요?", "unspecified", (), {"support"}, [(None, "connection:wired_lan")]),
    ("용지가 걸렸어요", "unspecified", (), {"troubleshooting"}, [(None, None)]),
    ("DCP-T830DW의 무선 설정 메뉴 경로는? 그리고 MFC-T930DW의 팩스 해상도는?", "multiple",
     ("DCP-T830DW", "MFC-T930DW"), {"menu_path", "spec"},
     [("DCP-T830DW", "connection:wireless_lan"), ("MFC-T930DW", "해상도")]),
    ("HL-L2464DW에서 양면 인쇄와 Wi-Fi Direct를 동시에 사용할 수 있나요?", "single", ("HL-L2464DW",), {"support"},
     [("HL-L2464DW", "function:print"), ("HL-L2464DW", "connection:wifi_direct"), ("HL-L2464DW", "io:duplex")]),
    ("MFC-L2805DW에서 복사와 스캔 해상도 비교", "single", ("MFC-L2805DW",), {"spec", "comparison"},
     [("MFC-L2805DW", "해상도"), ("MFC-L2805DW", "function:copy"), ("MFC-L2805DW", "function:scan")]),
    ("Windows에서 스캔하려면 드라이버를 먼저 설치해야 하나요?", "unspecified", (), {"setup", "how_to"},
     [(None, "function:scan")]),
    ("DCP-T830DWXL 잉크 교체 방법", "unknown", (), {"maintenance", "how_to"}, [(None, None)]),
    ("T830 무게", "incomplete", (), {"spec"}, [(None, "무게")]),
    ("DCP-T535DW 토너 교체", "out_of_scope", (), {"maintenance"}, [(None, None)]),
]


@pytest.mark.parametrize(("q", "status", "models", "intents", "keys"), CASES)
def test_cases(q, status, models, intents, keys):
    a = analyze(q)
    assert a.model_recognition_status == status
    assert a.requested_models == models
    assert intents <= set(a.question_intents)
    assert [r.coverage_key for r in a.requirements] == keys


def test_per_clause_scope_not_whole_question_filter():
    """조각마다 적용 모델이 다르면 multi_part — 질문 전체에 같은 모델 필터를 걸면 안 되는 질문임을 알린다."""
    a = analyze("DCP-T830DW의 무선 설정 메뉴 경로는? 그리고 MFC-T930DW의 팩스 해상도는?")
    assert "multi_part" in a.relation_types
    assert [r.scope_kind for r in a.requirements] == ["model_specific", "model_specific"]
    assert a.requirements[0].expected_evidence_type == ("menu_path",) or "menu_path" in a.requirements[0].expected_evidence_type
    assert "spec_table" in a.requirements[1].expected_evidence_type


def test_clause_without_model_inherits_question_models():
    a = analyze("MFC-L2805DW 팩스 설정 방법은? 그리고 최대 몇 매까지 보낼 수 있나요?")
    assert {r.model for r in a.requirements} == {"MFC-L2805DW"}
    assert a.requirements[-1].scope_kind == "inherited"


def test_model_plus_family_common_gets_separate_requirement():
    a = analyze("MFC-L2805DW의 급지 용량과 레이저 모델 공통 사양")
    assert "model_plus_family_common" in a.relation_types
    assert ("MFC-L2805DW", "급지 용량") in [r.coverage_key for r in a.requirements]
    assert any(r.model is None and r.scope_kind == "family_common" for r in a.requirements)


def test_mutually_exclusive_relation():
    a = analyze("HL-L2464DW에서 무선 LAN과 유선 LAN을 동시에 사용할 수 없나요?")
    assert "mutually_exclusive" in a.relation_types and "concurrent_use" not in a.relation_types


def test_condition_fragments_and_noun_myeon_not_condition():
    """'-면' 조건 어미만 조건으로 본다 (화면·양면 같은 명사, 목적 어미 '-려면'은 아님)."""
    a = analyze("MFC-L2885DW에서 팩스 수신 중 오류 메시지가 나오면 어떻게 하나요?")
    assert "나오면" in a.requirements[0].conditions and "conditional" in a.relation_types
    b = analyze("DCP-T830DW 화면에서 양면 인쇄 설정")
    assert not b.requirements[0].conditions and "conditional" not in b.relation_types
    c = analyze("스캔하려면 무엇이 필요한가요")
    assert "conditional" not in c.relation_types


def test_attributes():
    a = analyze("DCP-T830DW 다용도 용지함의 최대 용지 무게 범위는 몇 g인가요?")
    attrs = set(a.requirements[0].attributes)
    assert {"max", "range", "value"} <= attrs
    b = analyze("HL-L2464DW에서 절전 모드를 해제하려면 어떤 메뉴로 들어가나요?")
    assert {"enable_disable", "menu_name", "steps"} <= set(b.requirements[0].attributes)


def test_unspecified_model_dependency_hint_is_hint_only():
    """모델 미지정: 특정 모델을 고르지 않고, 모델마다 다를 가능성만 표시한다 (생성 담당 판단 재료, 되묻지 않음)."""
    assert analyze("팩스 수신 메모리 용량은?").model_dependency_hint == "model_dependent_likely"
    assert analyze("용지 걸림 해결 방법").model_dependency_hint == "common_possible"
    assert analyze("DCP-T830DW 용지 걸림").model_dependency_hint is None
    assert analyze("팩스 수신 메모리 용량은?").requested_models == ()


@pytest.mark.parametrize(("q", "reason"), [
    ("DCP-T830DWXL 잉크 교체 방법", "model_unknown"),
    ("T830 무게", "model_incomplete"),
    ("DCP-T830DW와 DCP-T999DW 비교", "model_mixed"),
    ("DCP-T535DW 토너 교체", "model_out_of_scope"),
    ("DCP-T830DW", "no_intent_matched"),
])
def test_fallback(q, reason):
    a = analyze(q)
    assert a.fallback_required and reason in a.fallback_reasons and a.confidence_status == "low"


def test_confirmed_single_is_not_fallback():
    a = analyze("DCP-T830DW의 무게는?")
    assert not a.fallback_required and a.confidence_status == "high" and a.source == "rule_extraction"


def test_evidence_risk_flag():
    assert "evidence_risk" in analyze("HL-L2464DW 가격은 얼마인가요?").question_intents


def test_requirement_cap():
    q = "DCP-T830DW와 MFC-T930DW와 HL-L2464DW의 무게, 크기, 소음, 전압, 메모리 비교"
    a = analyze(q)
    assert len(a.requirements) == 12 and "too_many_requirements" in a.fallback_reasons


def test_as_dict_is_json_ready():
    import json

    d = analyze("T830DW와 MFC-T930DW의 인쇄 속도 차이").as_dict()
    json.dumps(d, ensure_ascii=False)
    assert d["requirements"][0]["coverage_key"] == ["DCP-T830DW", "인쇄 속도"]
    assert d["normalized_query"] == "DCP-T830DW와 MFC-T930DW의 인쇄 속도 차이"


# --- 검색 연결 (가짜 색인) ---
def _ids(out):
    return [(c.chunk_id, c.score) for c in out.result.candidates]


def test_search_outcome_carries_analysis(env):  # noqa: F811
    out = search_with("DCP-T830DW 용지 걸림", method="B_hybrid", k=20, models=None, **env)
    assert out.query_analysis is not None and out.query_analysis.requested_models == ("DCP-T830DW",)


def test_short_code_searches_like_full_code(env):  # noqa: F811
    """축약형 질문은 정식 코드 질문과 같은 필터·같은 검색 질의 → 같은 후보 (결과의 query는 원문)."""
    short = search_with("T830DW 용지 걸림", method="B_hybrid", k=20, models=None, **env)
    full = search_with("DCP-T830DW 용지 걸림", method="B_hybrid", k=20, models=None, **env)
    assert short.result.filter_models == ["DCP-T830DW"]
    assert _ids(short) == _ids(full)
    assert short.result.query == "T830DW 용지 걸림"


def test_unresolved_mixed_keeps_original_query(env):  # noqa: F811
    """미해결 언급이 섞이면 질문을 고쳐 쓰지 않는다 (확정 모델 필터는 기존과 같음)."""
    out = search_with("DCP-T830DW와 DCP-T999DW 용지 걸림", method="B_hybrid", k=20, models=None, **env)
    assert out.result.filter_models == ["DCP-T830DW"]
    assert out.query_analysis.normalized_query == "DCP-T830DW와 DCP-T999DW 용지 걸림"


def test_condition_variants_split_one_item():
    """'A와 B … 각각' (한 모델·한 항목): 변형마다 필수 근거를 따로 둔다."""
    a = analyze("MFC-L2805DW의 대기 모드와 절전 모드에서 소비 전력은 각각 몇 W인가요?")
    assert [r.item for r in a.requirements] == ["소비 전력|대기 모드", "소비 전력|절전 모드"]
    assert "condition_variants" in a.relation_types and "multi_item" in a.relation_types
    assert all(r.model == "MFC-L2805DW" for r in a.requirements)


def test_variants_not_applied_to_model_comparison():
    a = analyze("DCP-T830DW와 MFC-T930DW의 무게는 각각 얼마입니까?")
    assert [r.coverage_key for r in a.requirements] == [("DCP-T830DW", "무게"), ("MFC-T930DW", "무게")]


def test_hago_clause_split():
    a = analyze("MFC-T930DW로 팩스를 보내려면 전화선을 어디에 꽂아야 하고, 전화선이 함께 들어 있나요?")
    assert len(a.requirements) == 2 and {r.model for r in a.requirements} == {"MFC-T930DW"}
    assert "multi_part" not in a.relation_types  # 같은 모델의 두 조각은 multi_part가 아님
