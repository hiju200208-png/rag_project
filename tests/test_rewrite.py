"""질의 재작성(BM25 어휘 확장) — 일상 표현에만 설명서 용어 토큰을 덧붙이고, 원래 질문 토큰은 건드리지 않는다."""
from src.retrieval.rewrite import expansion_tokens
from src.retrieval.tokenizer import tokenize


def test_colloquial_words_get_manual_terms():
    assert {"lcd", "디스플레이"} <= set(expansion_tokens("MFC-L2885DW 화면 차이가 뭐예요?"))
    assert {"무게", "중량"} <= set(expansion_tokens("어느 쪽이 더 무거워요?"))
    assert "속도" in expansion_tokens("인쇄가 더 빠른 건 뭐예요?")
    assert "용지" in expansion_tokens("종이가 안 들어가요")
    assert "확대" in expansion_tokens("복사할 때 크게 키우려면?")


def test_no_trigger_no_expansion():
    assert expansion_tokens("MFC-L2805DW의 피크 소비 전력은 얼마입니까?") == [] or \
        set(expansion_tokens("MFC-L2805DW의 피크 소비 전력은 얼마입니까?")) <= {"소비", "전력"}
    assert expansion_tokens("DCP-T830DW 용지 걸림") == []
    assert expansion_tokens("") == []


def test_expansion_skips_tokens_already_in_question_and_dedupes():
    q = "LCD 화면 크기"
    toks = expansion_tokens(q)
    assert "lcd" not in toks and len(toks) == len(set(toks))
    assert not set(toks) & set(tokenize(q))


def test_retrieve_uses_synonyms_only_when_enabled(monkeypatch):
    from pathlib import Path

    from src.common import config
    from src.retrieval.base import retrieve_with
    from src.retrieval.bm25 import BM25Index
    from src.retrieval.corpus import ChunkStore

    store = ChunkStore.from_file(Path(__file__).parent / "fixtures" / "chunks_fixture.jsonl")
    bm25 = BM25Index.build(store.all())
    seen = []
    orig = bm25.search

    def spy(query, *a, **kw):
        seen.append(list(kw.get("extra_tokens", [])))
        return orig(query, *a, **kw)

    monkeypatch.setattr(bm25, "search", spy)

    class NoVec:
        def embed(self, text):
            return [0.0]

        def search_vector(self, *a, **kw):
            return []

    q = "MFC-L2885DW 화면 터치"
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "query_synonyms", False)
    retrieve_with(q, method="B_hybrid", k=5, models=None, store=store, bm25=bm25, vector=NoVec())
    assert not any("lcd" in e for e in seen)
    seen.clear()
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "query_synonyms", True)
    retrieve_with(q, method="B_hybrid", k=5, models=None, store=store, bm25=bm25, vector=NoVec())
    assert seen and all("lcd" in e for e in seen)  # 본 BM25·사양 목록 모두


def test_wired_lan_in_latin_letters_adds_ethernet():
    # 11/24: '유선 LAN'(영문)은 이전 규칙('유선 랜')에 안 걸려 'LAN: 이더넷 UTP…' 행이 BM25 88위였음
    assert set(tokenize("이더넷")) <= set(expansion_tokens("DCP-T830DW 유선 LAN 지원되나요?"))
    assert set(tokenize("이더넷")) <= set(expansion_tokens("유선랜 되나요"))
    assert set(tokenize("Wi-Fi")) <= set(expansion_tokens("무선 LAN 설정"))


def test_setup_questions_add_quick_setup_guide_terms():
    # 11/24 Day-2 빠른 설정 가이드: '설치할 때 먼저 제거할 것'이 가이드 p1(포장 풀기·보호 테이프)을 Top20에서 놓쳤음
    unbox = set(expansion_tokens("DCP-T835DW를 설치할 때 제품에서 먼저 제거해야 하는 것은 무엇입니까?"))
    assert set(tokenize("보호 테이프 필름 포장")) <= unbox
    assert {"점검", "보호", "테이프"} <= set(expansion_tokens("포장을 푼 다음 뭘 해야 하나요"))  # '포장'은 질문에 이미 있어 안 붙음
    assert set(tokenize("빠른 설정 가이드")) <= set(expansion_tokens("DCP-T830DW 처음 설치하고 잉크 채우는 법"))
    assert set(tokenize("LINE 콘센트")) <= set(expansion_tokens("MFC-T930DW를 팩스기로 사용할 때 전화선은?"))
    # 설치와 무관한 일반 질문에는 붙지 않는다
    for q in ("HL-L2464DW 토너 카트리지 교체 방법", "MFC-L2805DW 용지 걸림 해결", "DCP-T830DW의 무게는?"):
        assert not set(tokenize("포장 테이프 가이드 콘센트")) & set(expansion_tokens(q))
