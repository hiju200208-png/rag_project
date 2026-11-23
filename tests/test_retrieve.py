"""RRF·비교 질문 배분·retrieve() 테스트. fixture 청크 + 가짜 임베딩 (비용 0)."""
from __future__ import annotations

import pytest

from src.retrieval.base import retrieve_with
from src.retrieval.bm25 import BM25Index
from src.retrieval.corpus import ChunkStore
from src.retrieval.embedding import EmbeddingCache
from src.retrieval.hybrid import interleave, rrf
from src.retrieval.tokenizer import strip_model_codes
from src.retrieval.vector import VectorIndex
from tests.test_vector_index import FIXTURE, FakeEmbed


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("idx")
    store = ChunkStore.from_file(FIXTURE)
    fake = FakeEmbed()
    vec, _ = VectorIndex.build(store.all(), path=tmp / "chroma", embed_fn=fake, cache=EmbeddingCache(tmp / "c.npz"))
    return {"store": store, "bm25": BM25Index.build(store.all()), "vector": vec}


def run(env, q, **kw):
    kw.setdefault("method", "B_hybrid")
    kw.setdefault("k", 20)
    kw.setdefault("models", None)
    return retrieve_with(q, **kw, **env)


def ids(r):
    return [c.chunk_id for c in r.candidates]


# --- RRF / interleave ---
def test_rrf_merges_duplicates_and_sums():
    out = rrf([[("a", 9.0), ("b", 5.0)], [("b", 0.9), ("c", 0.8)]], rrf_k=60)
    assert [c for c, _ in out] == ["b", "a", "c"]  # b는 두 목록 합산
    assert len({c for c, _ in out}) == 3
    assert out[0][1] == pytest.approx(1 / 62 + 1 / 61)


def test_rrf_ignores_raw_scores():
    """원점수 크기가 아니라 순위만 쓴다."""
    assert rrf([[("a", 1000.0)], [("b", 0.001)]]) == rrf([[("a", 1.0)], [("b", 1.0)]])


def test_rrf_tie_is_deterministic():
    assert [c for c, _ in rrf([[("x", 1)], [("y", 1)]])] == ["x", "y"]


def test_interleave_alternates_and_dedupes():
    a = [("a1", 1), ("s", 1), ("a3", 1)]
    b = [("s", 1), ("b2", 1)]
    assert [c for c, _ in interleave([a, b], 10)] == ["a1", "s", "b2", "a3"]
    assert len(interleave([a, b], 2)) == 2


def test_strip_model_codes():
    assert strip_model_codes("DCP-T830DW는 팩스가 되나요?") == "는 팩스가 되나요?"
    assert strip_model_codes("DCP-T830DW") == "DCP-T830DW"


# --- retrieve ---
def test_contract_fields(env):
    r = run(env, "DCP-T830DW 용지 걸림")
    assert r.method == "B_hybrid" and r.filter_models == ["DCP-T830DW"]
    assert [c.rank for c in r.candidates] == list(range(1, len(r.candidates) + 1))
    assert len(set(ids(r))) == len(ids(r))  # 중복 없음
    assert r.latency_ms is not None


def test_model_filter_applies_to_all_candidates(env):
    r = run(env, "DCP-T830DW 용지 걸림")
    assert ids(r)[0] in {"MAN-INKJET-CVT830#p320#02", "MAN-INKJET-CVT830#p321#01"}
    for cid in ids(r):
        assert "DCP-T830DW" in env["store"].get(cid).applicable_models


def test_625_auto_duplex_not_for_l2805(env):
    assert "MAN-LASER-CVL2508#p625#01" not in ids(run(env, "MFC-L2805DW 자동 양면 송신"))
    assert ids(run(env, "MFC-L2885DW 자동 양면 송신"))[0] == "MAN-LASER-CVL2508#p625#01"


def test_comparison_gets_both_models_in_top5(env):
    r = run(env, "MFC-L2805DW랑 MFC-L2885DW LCD 화면 차이")
    assert r.filter_models == ["MFC-L2805DW", "MFC-L2885DW"]
    top5 = [env["store"].get(c) for c in ids(r)[:5]]
    assert any("MFC-L2805DW" in c.applicable_models and "MFC-L2885DW" not in c.applicable_models for c in top5) or \
        any(c.chunk_id == "MAN-LASER-CVL2508#p622#03" for c in top5)
    assert any(c.chunk_id == "MAN-LASER-CVL2508#p622#04" for c in top5)


def test_no_model_means_no_filter(env):
    r = run(env, "용지 걸림")
    assert r.filter_models == []
    docs = {env["store"].get(c).document_id for c in ids(r)}
    assert docs == {"MAN-INKJET-CVT830", "MAN-LASER-CVL2508"}


def test_out_of_scope_model_only_is_unfiltered(env):
    r = run(env, "MFC-L2880DWXL 토너 교체")
    assert r.filter_models == []  # 범위 밖 판정은 생성 쪽 extract_out_of_scope()


def test_explicit_models_override(env):
    r = run(env, "용지 걸림", models=["DCP-T530DW"])
    assert r.filter_models == ["DCP-T530DW"]
    assert all("DCP-T530DW" in env["store"].get(c).applicable_models for c in ids(r))


def test_k_limits_and_empty_query(env):
    assert len(run(env, "용지 걸림", k=3).candidates) == 3
    assert run(env, "   ").candidates == []
    assert run(env, "용지", k=0).candidates == []


def test_vector_only_method(env):
    r = run(env, "MFC-L2885DW 자동 양면 송신", method="A_vector")
    assert r.method == "A_vector" and ids(r)
    assert all("MFC-L2885DW" in env["store"].get(c).applicable_models for c in ids(r))


def test_comparison_embeds_question_once(env):
    """비교 질문도 질문 임베딩 API는 한 번 (PR #5 리뷰 P1-3)."""
    fake = env["vector"]._embed_fn
    before = fake.calls
    run(env, "MFC-L2805DW랑 MFC-L2885DW LCD 화면 차이")
    assert fake.calls - before == 1


def test_a_vector_uses_its_own_config(env, monkeypatch):
    """B 설정을 바꿔도 A 동작은 그대로 (PR #5 리뷰 P1-4)."""
    from src.common import config

    seen = []
    orig = env["vector"]._embed_fn

    def spy(texts):
        seen.extend(texts)
        return orig(texts)

    monkeypatch.setattr(env["vector"], "_embed_fn", spy)
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "vector_strip_model_codes", False)
    run(env, "MFC-L2885DW 자동 양면 송신", method="A_vector")
    assert seen == ["자동 양면 송신"]  # A 설정(True)대로 모델 코드를 뺌
    seen.clear()
    run(env, "MFC-L2885DW 자동 양면 송신", method="B_hybrid")
    assert seen == ["MFC-L2885DW 자동 양면 송신"]  # B는 바뀐 설정(False)


def test_unknown_method_rejected(env):
    with pytest.raises(ValueError):
        run(env, "용지", method="D_unknown")


# --- E1: 비교 질문 모델별 BM25 질의에서 다른 비교 모델 코드 제거 (기본 끔) ---
def test_remove_model_codes_only_listed_and_variants():
    from src.retrieval.tokenizer import remove_model_codes

    q = "MFC-L2805DW랑 mfc l2885dw 화면 차이"
    assert remove_model_codes(q, ["MFC-L2885DW"]) == "MFC-L2805DW랑 화면 차이"
    assert remove_model_codes(q, ["MFC-L2805DW"]) == "랑 mfc l2885dw 화면 차이"
    assert remove_model_codes(q, []) == q
    assert remove_model_codes("MFC-L2880DWXL 토너", ["MFC-L2880DW"]) == "MFC-L2880DWXL 토너"  # 긴 코드 일부와 혼동 안 함


def _spy_bm25(env, monkeypatch):
    seen = []
    orig = env["bm25"].search

    def spy(query, *a, **kw):
        seen.append(query)
        return orig(query, *a, **kw)

    monkeypatch.setattr(env["bm25"], "search", spy)
    return seen


CMP_Q = "MFC-L2805DW랑 MFC-L2885DW LCD 화면 차이"


def test_e1_off_by_default_keeps_query(env, monkeypatch):
    from src.common import config

    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "spec_section", {"prefix": "부록 > 사양", "k": 0})  # E1만 본다 (BM25 호출 수)
    assert config.RETRIEVAL["B_hybrid"]["comparison_drop_other_codes"] is False
    seen = _spy_bm25(env, monkeypatch)
    run(env, CMP_Q)
    assert seen == [CMP_Q, CMP_Q]  # 모델별 하위 검색 2번 모두 원질문 그대로


def test_e1_on_drops_other_model_code_per_group(env, monkeypatch):
    from src.common import config

    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "spec_section", {"prefix": "부록 > 사양", "k": 0})  # E1만 본다 (BM25 호출 수)
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "comparison_drop_other_codes", True)
    seen = _spy_bm25(env, monkeypatch)
    r = run(env, CMP_Q)
    assert seen == ["MFC-L2805DW랑 LCD 화면 차이", "랑 MFC-L2885DW LCD 화면 차이"]
    assert r.filter_models == ["MFC-L2805DW", "MFC-L2885DW"]  # 필터·결과 계약은 그대로
    for c in r.candidates:
        assert set(r.filter_models) & set(env["store"].get(c.chunk_id).applicable_models)


def test_e1_on_single_model_question_unchanged(env, monkeypatch):
    from src.common import config

    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "spec_section", {"prefix": "부록 > 사양", "k": 0})  # E1만 본다 (BM25 호출 수)
    q = "DCP-T830DW 용지 걸림"
    off = [c.chunk_id for c in run(env, q).candidates]
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "comparison_drop_other_codes", True)
    seen = _spy_bm25(env, monkeypatch)
    on = [c.chunk_id for c in run(env, q).candidates]
    assert seen == [q] and on == off


def test_e1_on_does_not_change_vector_query_or_embed_calls(env, monkeypatch):
    from src.common import config

    fake = env["vector"]._embed_fn
    before = fake.calls
    off_texts = []
    orig = env["vector"]._embed_fn

    def spy(texts):
        off_texts.extend(texts)
        return orig(texts)

    monkeypatch.setattr(env["vector"], "_embed_fn", spy)
    run(env, CMP_Q)
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "comparison_drop_other_codes", True)
    run(env, CMP_Q)
    assert off_texts[0] == off_texts[1] == "랑 LCD 화면 차이"  # Vector 질의는 원래부터 모델 코드를 모두 뺌
    assert len(off_texts) == 2 and fake.calls == before + 2  # 비교 질문도 실행마다 질문 임베딩 1회 (E1과 무관)


def test_e1_on_a_vector_unaffected(env, monkeypatch):
    from src.common import config

    off = [c.chunk_id for c in run(env, CMP_Q, method="A_vector").candidates]
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "comparison_drop_other_codes", True)
    on = [c.chunk_id for c in run(env, CMP_Q, method="A_vector").candidates]
    assert on == off


def test_e1_ranks_model_specific_row_over_model_list_note(env, monkeypatch):
    """두 모델명만 나열한 청크보다 그 모델의 실제 값 행이 BM25에서 앞서는지 (fixture 소규모 확인)."""
    from src.common import config
    from src.retrieval.tokenizer import family_tokens

    store, bm25 = env["store"], env["bm25"]
    q = "MFC-L2805DW랑 MFC-L2885DW 자동 양면 송신"
    m = "MFC-L2885DW"
    allowed = store.ids_for_model(m)
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "comparison_drop_other_codes", True)
    from src.retrieval.base import _group_query

    q_on = _group_query(q, [m], ["MFC-L2805DW", m], "B_hybrid")
    assert "MFC-L2805DW" not in q_on and m in q_on
    hits = bm25.search(q_on, k=5, allowed=allowed, extra_tokens=family_tokens([m]))
    assert hits[0][0] == "MAN-LASER-CVL2508#p625#01"


# --- 사양 절 BM25 목록을 RRF 세 번째 입력으로 (spec_section) ---
def test_ids_in_section_only_spec_chunks(env):
    spec = env["store"].ids_in_section("부록 > 사양")
    assert spec and all(env["store"].get(i).section.startswith("부록 > 사양") for i in spec)
    assert "MAN-LASER-CVL2508#p278#01" not in spec


def _scores(r):
    return {c.chunk_id: c.score for c in r.candidates}


def test_spec_section_off_is_previous_behavior(env, monkeypatch):
    from src.common import config

    q = "HL-L2464DW 메모리 용량"
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "spec_section", {"prefix": "부록 > 사양", "k": 0})
    off = _scores(run(env, q))
    monkeypatch.delitem(config.RETRIEVAL["B_hybrid"], "spec_section")
    assert _scores(run(env, q)) == off  # 설정이 없을 때와 k=0이 같다


def test_spec_section_only_raises_spec_chunks_within_filter(env, monkeypatch):
    from src.common import config

    q = "HL-L2464DW 메모리 용량"
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "spec_section", {"prefix": "부록 > 사양", "k": 0})
    off = _scores(run(env, q))
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "spec_section", {"prefix": "부록 > 사양", "k": 3})
    r = run(env, q)
    on = _scores(r)
    spec = env["store"].ids_in_section("부록 > 사양")
    for cid, s in on.items():
        assert "HL-L2464DW" in env["store"].get(cid).applicable_models  # 모델 필터 유지
        if cid in spec:
            assert s >= off.get(cid, 0.0)  # 사양 행만 점수가 오를 수 있다
        else:
            assert s == off[cid]  # 사양 밖 청크 점수는 그대로
    assert ids(r)[0] == "MAN-LASER-CVL2508#p622#01"


def test_spec_section_k_comparison_only_for_multi_model_questions(env, monkeypatch):
    """단일 모델 질문은 사양 목록 k, 비교 질문(모델 2개+)은 k_comparison을 쓴다 (없으면 k)."""
    from src.common import config

    ks = []
    orig = env["bm25"].search

    def spy(query, k=20, allowed=None, extra_tokens=None):
        ks.append(k)
        return orig(query, k=k, allowed=allowed, extra_tokens=extra_tokens)

    monkeypatch.setattr(env["bm25"], "search", spy)
    bm25_k = config.RETRIEVAL["B_hybrid"]["bm25_k"]
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "spec_section",
                        {"prefix": "부록 > 사양", "k": 5, "k_comparison": 3})
    run(env, "HL-L2464DW 메모리 용량")
    assert ks == [bm25_k, 5]
    ks.clear()
    run(env, CMP_Q)
    assert ks == [bm25_k, 3, bm25_k, 3]  # 모델별 하위 검색마다 k_comparison
    ks.clear()
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "spec_section", {"prefix": "부록 > 사양", "k": 5})
    run(env, CMP_Q)
    assert ks == [bm25_k, 5, bm25_k, 5]  # k_comparison이 없으면 k


def test_spec_section_does_not_change_a_vector(env, monkeypatch):
    from src.common import config

    q = "HL-L2464DW 메모리 용량"
    off = ids(run(env, q, method="A_vector"))
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "spec_section", {"prefix": "부록 > 사양", "k": 3})
    assert ids(run(env, q, method="A_vector")) == off
