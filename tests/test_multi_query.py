"""B04-A 질의 분해·적용 범위. 문항은 일반화된 예시 문장 (공식 Hidden·생성 문항·정답 값 아님)."""
from __future__ import annotations

import pytest

from src.common import config
from src.retrieval import multi_query
from src.retrieval.base import search_with
from src.retrieval.query_understanding import analyze
from tests.test_retrieve import env  # noqa: F401  (모듈 fixture 재사용)


def plan_of(q):
    a = analyze(q)
    return multi_query.plan(a, list(a.requested_models))


def test_multi_item_one_subquery_per_item_keeps_condition():
    p = plan_of("MFC-L2805DW에서 저소음 모드로 인쇄할 때 소음과 소비 전력은 얼마입니까?")
    texts = [s.text for s in p.subqueries]
    assert len(texts) == 2
    assert all("저소음 모드로 인쇄할 때" in t for t in texts)  # 조건 표현은 지우지 않는다 ('저소음' 안의 '소음'도 보존)
    assert "소비 전력" not in texts[0] and "소비 전력" in texts[1]
    assert all(s.models == ("MFC-L2805DW",) for s in p.subqueries)


def test_condition_variants_distinct_subqueries_same_item():
    p = plan_of("MFC-L2805DW의 대기 모드와 절전 모드에서 소비 전력은 각각 몇 W인가요?")
    texts = [s.text for s in p.subqueries]
    assert "절전 모드" not in texts[0] and "대기 모드" in texts[0]
    assert "대기 모드" not in texts[1] and "절전 모드" in texts[1]
    assert [s.coverage_keys for s in p.subqueries] == [(("MFC-L2805DW", "소비 전력|대기 모드"),),
                                                       (("MFC-L2805DW", "소비 전력|절전 모드"),)]


def test_multi_part_each_clause_gets_its_own_model_scope():
    p = plan_of("DCP-T830DW의 무선 설정 메뉴 경로는? 그리고 MFC-T930DW의 팩스 해상도는?")
    by_model = {s.attach_model: s for s in p.subqueries}
    assert set(by_model) == {"DCP-T830DW", "MFC-T930DW"}
    assert "MFC-T930DW" not in by_model["DCP-T830DW"].text and "팩스" not in by_model["DCP-T830DW"].text
    assert by_model["MFC-T930DW"].models == ("MFC-T930DW",)
    assert "menu_path" in by_model["DCP-T830DW"].expected_evidence_type
    assert "spec_table" in by_model["MFC-T930DW"].expected_evidence_type


def test_family_common_uses_manual_models_from_metadata():
    p = plan_of("MFC-L2805DW의 급지 용량과 레이저 모델 공통 사양")
    fam = [s for s in p.subqueries if s.scope_kind == "family_common"]
    assert len(fam) == 1 and fam[0].attach_model is None
    assert set(fam[0].models) == set(multi_query.family_models("MFC-L2805DW"))
    assert "MFC-L2805DW" in fam[0].models and "DCP-T830DW" not in fam[0].models  # 다른 설명서 모델은 범위 밖
    assert "MFC-L2805DW" not in fam[0].text  # 특정 모델 코드는 지우고 범위는 필터로


@pytest.mark.parametrize("q", [
    "DCP-T830DW 무게",                    # 단일 요구사항
    "유선 LAN을 지원하나요?",              # 모델 미지정
    "T830 무게",                           # 불완전 모델명 (fallback)
    "DCP-T830DW와 DCP-T999DW 무게 비교",   # 혼합 (fallback)
    "DCP-T830DW와 MFC-T930DW의 무게 비교",  # 순수 비교: 기존 모델별 검색이 이미 처리
])
def test_no_plan_falls_back_to_existing_search(q):
    assert plan_of(q) is None


def test_caller_model_filter_respected():
    a = analyze("DCP-T830DW의 무게와 크기")
    assert multi_query.plan(a, ["MFC-T930DW"]) is None


def test_subquery_cap():
    a = analyze("DCP-T830DW의 무게, 크기, 소음, 전압, 메모리 용량, 소비 전력, 해상도")
    assert len(a.requirements) == 7 and multi_query.plan(a, ["DCP-T830DW"]) is None


def test_apply_merges_per_group_with_rrf_only_for_matching_group():
    p = plan_of("DCP-T830DW의 무선 설정 메뉴 경로는? 그리고 MFC-T930DW의 팩스 해상도는?")
    calls = []

    def search(text, models):
        calls.append(tuple(models))
        return [("sub-" + models[0], 1.0)]

    lists = [[("a1", 1.0), ("a2", 0.5)], [("b1", 1.0)]]
    out = multi_query.apply(p, [["DCP-T830DW"], ["MFC-T930DW"]], lists, search, rrf_k=20)
    assert sorted(calls) == [("DCP-T830DW",), ("MFC-T930DW",)]
    assert {c for c, _ in out[0]} == {"a1", "a2", "sub-DCP-T830DW"}
    assert {c for c, _ in out[1]} == {"b1", "sub-MFC-T930DW"}
    assert out[0][0][0] == "a1"  # 원래 1위는 두 목록 1위 합 — 강제 배치 없음


# --- 검색 연결 (가짜 색인) ---
Q = "DCP-T830DW의 무게와 크기, 소비 전력을 알려주세요"


def test_default_off_keeps_b03_search(env):  # noqa: F811
    assert config.RETRIEVAL["B_hybrid"]["query_decomposition"] is False
    out = search_with(Q, method="B_hybrid", k=20, models=None, **env)
    assert out.decomposition is None


def test_on_adds_no_embedding_calls(env, monkeypatch):  # noqa: F811
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "query_decomposition", True)
    seen = []
    orig = env["vector"].embed
    monkeypatch.setattr(env["vector"], "embed", lambda t: seen.append(t) or orig(t))
    out = search_with(Q, method="B_hybrid", k=20, models=None, **env)
    assert out.decomposition is not None and len(out.decomposition.subqueries) == 3
    assert len(set(seen)) == 1  # 원래 질문 임베딩 하나만
    assert out.result.filter_models == ["DCP-T830DW"] and len(out.result.candidates) <= 20
