"""절차 1단계 보장 (base.ensure_first_step). 색인·API 없이 가짜 청크로."""
from src.common.schemas import Chunk
from src.retrieval.base import ensure_first_step
from src.retrieval.corpus import ChunkStore


def _c(cid, page, text, ctype="procedure", section="문제 해결 > 용지 걸림", models=("DCP-T830DW",)):
    return Chunk(chunk_id=f"D#p{page}#{cid}", document_id="D", applicable_models=list(models), source_url="u",
                 title="t", section=section, pdf_page=page, version="v", collected_at="c", chunk_type=ctype, text=text)


STORE = ChunkStore([
    _c("01", 320, "용지함에서 인쇄할 경우 LCD에 [Paper Jam]이 표시되면", ctype="text"),
    _c("01", 321, "1. 전기 콘센트에서 제품의 플러그를 뽑습니다. 2. 용지함을 꺼냅니다."),
    _c("01", 322, "7. 걸린 용지를 꺼냅니다."),
    _c("01", 323, "프린트 헤드를 이동합니다."),
    _c("01", 324, "14. 용지 지지대를 당깁니다. 15. 전원 코드를 연결합니다."),
    _c("01", 337, "1. 플러그를 뽑습니다.", section="문제 해결 > 다용도 용지함 걸림"),
    _c("02", 337, "3. 다용도 용지함 커버를 엽니다.", section="문제 해결 > 다용도 용지함 걸림"),
    _c("01", 458, "무게: 9.6kg", ctype="table_row", section="부록 > 사양"),
])


def ids(hits):
    return [h[0].split("#", 1)[1] for h in hits]


def test_inserts_step_one_before_first_later_step_and_keeps_k():
    hits = [("D#p323#01", 0.9), ("D#p458#01", 0.8), ("D#p324#01", 0.7), ("D#p320#01", 0.6), ("D#p322#01", 0.5),
            ("D#p321#01", 0.4)]
    out = ensure_first_step(hits, STORE, window=5, k=6)
    assert ids(out) == ["p321#01", "p323#01", "p458#01", "p324#01", "p320#01", "p322#01"]  # 아래에 있던 1단계를 올림
    assert len(ensure_first_step(hits, STORE, window=5, k=5)) == 5


def test_no_change_when_step_one_already_in_window_or_no_procedure():
    hits = [("D#p321#01", 0.9), ("D#p323#01", 0.8)]
    assert ensure_first_step(hits, STORE, 5, 5) == hits
    spec = [("D#p458#01", 0.9), ("D#p320#01", 0.8)]
    assert ensure_first_step(spec, STORE, 5, 5) == spec


# 같은 절·같은 모델 안에 독립 절차 2개 (예: 자동 양면 → 수동 양면). 이전 구현은 절 안의 첫 '1.'만 써서
# 두 번째 절차의 단계에도 첫 절차의 1단계(p500)를 넣었다 (#35 리뷰 지적)
TWO = "설정 > 양면 인쇄"
STORE2 = ChunkStore([
    _c("01", 500, "1. 자동 양면을 켭니다. 2. OK를 누릅니다.", section=TWO),
    _c("02", 500, "3. 인쇄합니다.", section=TWO),
    _c("01", 501, "수동 양면 인쇄: 1. 홀수 쪽을 인쇄합니다. 2. 용지를 뒤집습니다.", section=TWO),
    _c("02", 501, "3. 짝수 쪽을 인쇄합니다.", section=TWO),
    _c("01", 502, "그림: 용지 방향", section=TWO),
    _c("01", 503, "2. 다른 절차의 중간 단계(1단계 청크 없음).", section=TWO),
    _c("01", 504, "4. 이어지는 단계.", section=TWO),
])


def test_second_independent_procedure_maps_to_its_own_step_one():
    out = ids(ensure_first_step([("D#p501#02", 0.9), ("D#p458#01", 0.8)], STORE2, 5, 5))
    assert out[:2] == ["p501#01", "p501#02"]
    assert "p500#01" not in out
    # 첫 절차의 단계는 여전히 첫 절차의 1단계로
    assert ids(ensure_first_step([("D#p500#02", 0.9)], STORE2, 5, 5)) == ["p500#01", "p500#02"]
    # 번호 없는 이어짐 청크도 직전 절차(두 번째)로
    assert ids(ensure_first_step([("D#p502#01", 0.9)], STORE2, 5, 5)) == ["p501#01", "p502#01"]


def test_ambiguous_step_after_number_goes_backwards_is_left_alone():
    # 3 다음에 2가 나오면 어느 절차인지 알 수 없다 → 아무 1단계도 넣지 않는다 (뒤따르는 4도 마찬가지)
    for cid in ("D#p503#01", "D#p504#01"):
        hits = [(cid, 0.9), ("D#p458#01", 0.8)]
        assert ensure_first_step(hits, STORE2, 5, 5) == hits


def test_each_procedure_gets_its_own_step_one_once():
    hits = [("D#p323#01", 0.9), ("D#p337#02", 0.8), ("D#p324#01", 0.7)]
    out = ids(ensure_first_step(hits, STORE, 5, 10))
    assert out == ["p321#01", "p323#01", "p337#01", "p337#02", "p324#01"]


# --- C_rerank 뒤에도 1단계 보장 (가짜 임베딩·가짜 LLM, API 비용 0) ---
def _env(tmp_path, chunks):
    from src.retrieval.bm25 import BM25Index
    from src.retrieval.embedding import EmbeddingCache
    from src.retrieval.vector import VectorIndex
    from tests.test_vector_index import FakeEmbed

    store = ChunkStore(chunks)
    vec, _ = VectorIndex.build(store.all(), path=tmp_path / "chroma", embed_fn=FakeEmbed(),
                               cache=EmbeddingCache(tmp_path / "c.npz"))
    return {"store": store, "bm25": BM25Index.build(store.all()), "vector": vec}


JAM = "문제 해결 > 용지 걸림 › DCP-T830DW"
C_CHUNKS = [
    _c("01", 321, "1. 전기 콘센트에서 제품의 플러그를 뽑습니다. 2. 용지함을 꺼냅니다.", section=JAM,
       models=("DCP-T830DW", "MFC-T930DW")),
    _c("01", 323, "7. 걸린 용지를 꺼냅니다. 8. 프린트 헤드를 이동합니다. 용지 걸림", section=JAM,
       models=("DCP-T830DW", "MFC-T930DW")),
    *[_c("01", p, f"용지 걸림 관련 안내 {p}", ctype="text", section="문제 해결 > 용지 걸림",
         models=("DCP-T830DW", "MFC-T930DW")) for p in (330, 331, 332, 333, 334)],
]
FAV = {"D#p323#01": 10, "D#p330#01": 9, "D#p331#01": 8, "D#p332#01": 7, "D#p333#01": 6, "D#p334#01": 5,
       "D#p321#01": 0}  # LLM이 중간 단계를 1위, 1단계를 꼴찌(6위 밖)로


def _ids(out):
    return [c.chunk_id.split("#", 1)[1] for c in out.result.candidates]


def test_c_rerank_still_gets_step_one_when_llm_prefers_later_step(tmp_path):
    from src.retrieval.base import search_with
    from tests.test_rerank import FakeLlm

    env = _env(tmp_path, C_CHUNKS)
    llm = FakeLlm(FAV)
    out = search_with("DCP-T830DW 용지 걸림", method="C_rerank", k=20, models=None, llm_fn=llm, **env)
    assert out.rerank["fallback"] is None and llm.calls == 1
    assert _ids(out)[:3] == ["p321#01", "p323#01", "p330#01"]  # 재정렬 순서에서 1단계를 중간 단계 바로 앞에 끼움
    assert len(_ids(out)) == len(C_CHUNKS)
    assert out.llm_usage.total_tokens == 540  # 재정렬 토큰은 그대로 집계


def test_c_rerank_fallback_and_comparison_keep_b_behavior(tmp_path, monkeypatch):
    from src.common import config
    from src.retrieval.base import search_with
    from src.retrieval.rerank import RerankFailed
    from tests.test_rerank import FakeLlm

    env = _env(tmp_path, C_CHUNKS)
    q = "DCP-T830DW 용지 걸림"
    b = search_with(q, method="B_hybrid", k=20, models=None, **env)
    c = search_with(q, method="C_rerank", k=20, models=None, llm_fn=FakeLlm(fail=RerankFailed("timeout")), **env)
    assert c.rerank["fallback"] == "timeout" and _ids(c) == _ids(b)
    # 기본값: 비교 질문은 재정렬하지 않으며 B 순서·점수를 유지한다.
    cmp_q = "DCP-T830DW와 MFC-T930DW 용지 걸림 차이"
    b_cmp = search_with(cmp_q, method="B_hybrid", k=20, models=None, **env)
    llm = FakeLlm(FAV)
    out = search_with(cmp_q, method="C_rerank", k=20, models=None, llm_fn=llm, **env)
    assert out.rerank["skipped"] == "comparison" and llm.calls == 0
    assert out.llm_usage.total_tokens == 0
    assert [(c.chunk_id, c.score) for c in out.result.candidates] == [
        (c.chunk_id, c.score) for c in b_cmp.result.candidates]

    # 실험 옵션을 켜서 비교 재정렬을 강제하더라도 1단계는 끼우지 않는다.
    monkeypatch.setitem(config.RETRIEVAL["C_rerank"], "single_model_only", False)
    out = search_with(cmp_q, method="C_rerank", k=20, models=None,
                      llm_fn=FakeLlm(FAV), **env)
    assert _ids(out)[0] == "p323#01" and _ids(out).index("p321#01") >= 5
