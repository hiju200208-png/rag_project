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


# --- 11/24 생성80 진단 후 보강 ---
def test_noun_phrase_is_not_split_into_items():
    """'메모리 전송 용량'처럼 접속 없이 붙은 명사구·'A4와 Letter 크기' 같은 수식은 항목으로 나누지 않는다."""
    assert plan_of("MFC-L2805DW의 메모리 전송 용량은 최대 몇 페이지입니까?") is None
    assert plan_of("DCP-L2605DW의 단면 인쇄 속도는 A4와 Letter 크기에서 각각 몇 페이지입니까?") is None


def test_item_inside_longer_word_not_counted():
    """'저소음' 안의 '소음'을 별도 항목으로 보고 나누지 않는다."""
    assert plan_of("MFC-L2805DW에서 저소음 모드로 인쇄할 때 소비 전력은 얼마입니까?") is None


def test_contentless_clause_not_a_subquery():
    p = plan_of("MFC-L2885DW의 대기 모드와 절전 모드 소비 전력은 각각 얼마인가요? 어떻게 확인하나요?")
    assert p is not None and all("어떻게 확인하나요" not in s.text for s in p.subqueries)


def test_multi_part_procedure_and_support_keep_evidence_types():
    """조각마다 모델이 다르면 항목 이름이 없어도 조각이 하위 질의. 기능 지원 근거와 사용 절차를 구분해 넘긴다."""
    p = plan_of("HL-L2464DW에서 팩스를 지원하나요? 그리고 MFC-L2805DW에서 팩스를 보내려면 어떻게 하나요?")
    by = {s.attach_model: s for s in p.subqueries}
    assert "support_statement" in by["HL-L2464DW"].expected_evidence_type
    assert "procedure" in by["MFC-L2805DW"].expected_evidence_type
    assert not by["MFC-L2805DW"].text.startswith("그리고")


def test_weighted_fusion_subqueries_cannot_outvote_original():
    """하위 질의 목록이 여러 개여도 합이 원래 목록 하나 무게라, 원래 1위를 다수결로 끌어내리지 못한다."""
    original = [("orig1", 1.0), ("x", 0.9), ("y", 0.8)]
    subs = [[("y", 1.0), ("orig1", 0.9), ("x", 0.1)]] * 3  # 하위 질의는 모두 y를 1위, 원래 1위를 2위로
    fused = multi_query.weighted_rrf([original, *subs], [1.0] + [1 / 3] * 3, rrf_k=20)
    assert fused[0][0] == "orig1"
    from src.retrieval.hybrid import rrf
    assert rrf([original, *subs], rrf_k=20)[0][0] != "orig1"  # 동일 가중 RRF였다면 밀림 (이전 방식)


def test_run_subqueries_for_conditional_recovery():
    """B05 조건부 복구용: 합치지 않고 요구사항별 하위 질의 결과를 돌려준다. only로 일부만 실행."""
    p = plan_of("DCP-T830DW의 무선 설정 메뉴 경로는? 그리고 MFC-T930DW의 팩스 해상도는?")
    calls = []
    out = multi_query.run_subqueries(p, lambda t, ms: calls.append(ms) or [("c", 1.0)], only={"R2"})
    assert list(out) == [("R2",)] and calls == [["MFC-T930DW"]]


# --- 제품군 비교 범위·절차 다음 단계 (11/24 미확보 근거 분석 후속) ---
def test_family_comparison_groups_same_manual_only():
    a = analyze("MFC-T930DW에서 무선 설정 순서는 무엇이고 DCP 모델과 다른 점은 무엇인가요?")
    assert a.compared_families == ("DCP",) and "family_comparison" in a.relation_types
    groups = multi_query.family_comparison_groups(a, ["MFC-T930DW"])
    assert len(groups) == 1 and groups[0] and all(m.startswith("DCP-T") for m in groups[0])  # 같은 잉크젯 설명서만
    assert "MFC-T930DW" not in groups[0]


@pytest.mark.parametrize("q", [
    "MFC-T930DW 같은 MFC 모델의 무게는?",       # 자기 모델군 언급은 비교 대상 아님
    "DCP 모델의 무게는?",                       # 확정 모델 없음
    "MFC-T930DW 무게와 DCP 모델",                # 비교 의도 없음
])
def test_no_family_comparison(q):
    a = analyze(q)
    assert multi_query.family_comparison_groups(a, list(a.requested_models)) == []


def test_family_comparison_search_keeps_filter_and_skips_rerank(env, monkeypatch):  # noqa: F811
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "family_comparison_scope", True)
    q = "MFC-T930DW 무선 설정은 DCP 모델과 어떻게 다른가요?"
    out = search_with(q, method="C_rerank", k=20, models=None, llm_fn=lambda p: pytest.fail("rerank called"), **env)
    assert out.result.filter_models == ["MFC-T930DW"]  # 결과 계약은 그대로
    assert out.rerank["skipped"] == "family_comparison"


def test_next_step_inserted_after_predecessor():
    from src.common.config import CHUNKS_PATH
    from src.retrieval.base import _next_step_map, ensure_next_step
    from src.retrieval.corpus import ChunkStore

    if not CHUNKS_PATH.exists():
        pytest.skip("source corpus not prepared")
    store = ChunkStore.from_file()
    a = "MAN-INKJET-CVT830#p31#05"
    b = "MAN-INKJET-CVT830#p32#01"
    assert _next_step_map(store)[a] == b
    other = [c.chunk_id for c in store.all() if c.chunk_id not in {a, b}][:10]
    hits = [(a, 1.0)] + [(cid, 0.5) for cid in other]
    out = ensure_next_step(hits, store, window=5, k=20)
    assert out[0][0] == a and out[1][0] == b and len(out) == 12


def test_defaults_next_step_off_family_on():
    assert config.RETRIEVAL["B_hybrid"]["procedure_next_step"]["window"] == 0
    assert config.RETRIEVAL["B_hybrid"]["family_comparison_scope"] is True  # E2E 확인 후 기본 켬
