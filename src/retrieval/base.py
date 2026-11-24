"""검색 공통 입구. A/B/C 모두 schemas.RetrievalResult(②)를 돌려준다.

생성 담당이 쓰는 함수 (docs/retrieval-interface.md):
    retrieve(query, method="B_hybrid", k=20, models=None) → RetrievalResult
    retrieve_detailed(...) → SearchOutcome(result, llm_usage, rerank)   C처럼 LLM을 부르는 구성의 실제 토큰 포함
    get_chunks(chunk_ids) → list[Chunk]   본문·문서 ID·PDF 쪽·적용 모델
"""
from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

import numpy as np

from src.common.config import RETRIEVAL
from src.common.model_codes import extract
from src.common.schemas import Candidate, Chunk, RetrievalResult
from src.retrieval.bm25 import BM25Index
from src.retrieval.corpus import ChunkStore
from src.retrieval.hybrid import Hits, interleave, rrf
from src.retrieval.rerank import LlmFn, LlmUsage, rerank_lists
from src.retrieval.rewrite import expansion_tokens
from src.retrieval.tokenizer import family_tokens, remove_model_codes, strip_model_codes
from src.retrieval.vector import VectorIndex

METHODS = ("A_vector", "B_hybrid", "C_rerank")


@dataclass
class SearchOutcome:
    """검색 결과 + 이 검색에서 쓴 생성형 LLM 토큰(C만, A·B는 0) + 재정렬 기록(C만)."""

    result: RetrievalResult
    llm_usage: LlmUsage = field(default_factory=LlmUsage)
    rerank: dict | None = None  # fallback 이유·지연·재정렬 전 순위/점수


def retrieve(query: str, method: str = "B_hybrid", k: int = 20,
             models: list[str] | None = None) -> RetrievalResult:
    """후보를 순위대로 최대 k개 (기본 20 = Runner retrieved_chunk_ids 한도).

    - 생성에는 앞의 GENERATION["max_context_chunks"]개(5)만 넘긴다.
    - models=None이면 질문에서 지정 10개 모델 코드를 찾아 그 모델에 적용되는 청크 안에서만 찾는다.
      모델이 없으면 필터 없이 두 설명서 전체. 모델이 2개 이상이면 모델별 후보를 번갈아 섞는다.
    - 색인 없음·임베딩 실패는 RetrievalError. 후보 0개는 오류가 아니라 빈 candidates.
    - method="C_rerank"는 gpt-6-luna를 부른다. 토큰을 usage에 합산하려면 retrieve_detailed()를 쓴다.
    """
    return retrieve_detailed(query, method=method, k=k, models=models).result


def retrieve_detailed(query: str, method: str = "B_hybrid", k: int = 20, models: list[str] | None = None,
                      llm_fn: LlmFn | None = None) -> SearchOutcome:
    from src.retrieval import runtime

    return search_with(query, method=method, k=k, models=models, store=runtime.store(), bm25=runtime.bm25(),
                       vector=runtime.vector(), llm_fn=llm_fn)


def retrieve_with(query: str, *, method: str, k: int, models: list[str] | None,
                  store: ChunkStore, bm25: BM25Index, vector: VectorIndex,
                  llm_fn: LlmFn | None = None) -> RetrievalResult:
    """retrieve()의 본체. 테스트에서 가짜 색인을 넣을 수 있게 분리."""
    return search_with(query, method=method, k=k, models=models, store=store, bm25=bm25, vector=vector,
                       llm_fn=llm_fn).result


def search_with(query: str, *, method: str, k: int, models: list[str] | None,
                store: ChunkStore, bm25: BM25Index, vector: VectorIndex,
                llm_fn: LlmFn | None = None) -> SearchOutcome:
    if method not in METHODS:
        raise ValueError(f"아직 없는 검색 구성: {method} (가능: {METHODS})")
    t0 = time.perf_counter()
    filter_models = extract(query) if models is None else list(models)
    hits: Hits = []
    before_rank: dict[str, int] = {}
    usage, rerank_info = LlmUsage(), None
    if query.strip() and k > 0:
        qvecs: dict[str, np.ndarray] = {}  # 같은 질문 글은 임베딩 API를 한 번만 (비교 질문에서 모델별로 재사용)

        def embed(text: str) -> np.ndarray:
            if text not in qvecs:
                qvecs[text] = vector.embed(text)
            return qvecs[text]

        base = RETRIEVAL["C_rerank"]["base"] if method == "C_rerank" else method
        groups = [[m] for m in filter_models] if len(filter_models) >= 2 else [filter_models]
        lists = [_search_one(_group_query(query, g, filter_models, base), base, g, store, bm25, vector, embed)
                 for g in groups]
        rerank_cfg = RETRIEVAL["C_rerank"]
        skip_rerank = (method == "C_rerank" and rerank_cfg.get("single_model_only", False)
                       and len(filter_models) >= 2)
        if skip_rerank:
            # 비교 질문은 B 순서 그대로 (재정렬이 모델별 근거 균형을 흔듦: 11/24 전체 실험). LLM 호출·토큰 0
            rerank_info = {"skipped": "comparison", "fallback": None, "fallback_detail": None, "latency_ms": 0.0,
                           "usage": usage.as_dict(), "prompt_version": rerank_cfg["prompt_version"]}
        elif method == "C_rerank":
            b_order = _b_final_order(lists)  # 재정렬 전 B의 실제 최종 순서 (k로 자르기 전 전체)
            lists, outcome = rerank_lists(query, filter_models, lists, store, llm_fn)
            usage, rerank_info = outcome.usage, outcome.info()
            # before_rank·로그의 재정렬 전 순위는 모델별 지역 순위가 아니라 B 최종 순위 (k보다 클 수 있음 = B top-k 밖)
            before_rank = {cid: r for r, (cid, _) in enumerate(b_order, 1)}
            rerank_info["before"] = {cid: {"rank": r, "score": round(s, 6)} for r, (cid, s) in enumerate(b_order, 1)}
        hits = interleave(lists, k) if len(lists) > 1 else lists[0][:k]
    result = RetrievalResult(
        method=method, query=query, filter_models=filter_models,
        candidates=[Candidate(chunk_id=cid, rank=r, score=round(s, 6), before_rank=before_rank.get(cid))
                    for r, (cid, s) in enumerate(hits, 1)],
        latency_ms=round((time.perf_counter() - t0) * 1000, 1),
    )
    return SearchOutcome(result=result, llm_usage=usage, rerank=rerank_info)


def _group_query(query: str, group: list[str], filter_models: list[str], method: str) -> str:
    """비교 질문(모델 2개 이상)의 모델별 하위 검색 질의.

    comparison_drop_other_codes가 켜져 있으면 이 하위 검색의 대상이 아닌 *다른 비교 모델* 코드를 질의에서 뺀다.
    두 모델 코드가 모두 남아 있으면 BM25에서 '두 모델명만 나열한 청크'가 두 토큰을 다 맞춰 실제 값 행보다 앞서기 때문이다
    (11/23 STEP 0 진단). 단일 모델 질문·A_vector에는 영향이 없다 (Vector 질의는 이미 모델 코드를 모두 뺀다).
    """
    if len(filter_models) < 2 or not RETRIEVAL.get(method, {}).get("comparison_drop_other_codes", False):
        return query
    return remove_model_codes(query, [m for m in filter_models if m not in group])


def _b_final_order(lists: list[Hits]) -> Hits:
    """B_hybrid가 돌려줄 순서 그대로 (재정렬 후보 수로 자른 뒤, 비교 질문이면 모델별 번갈아 섞기). k로 자르지 않는다.

    B_hybrid 결과의 앞 k개와 같다 → C의 before_rank가 k 이하면 'B에서 그 순위', k보다 크면 'B top-k 밖'이다.
    """
    cut = int(RETRIEVAL["C_rerank"]["candidates"])
    cut_lists = [h[:cut] for h in lists]
    if len(cut_lists) > 1:
        return interleave(cut_lists, sum(len(h) for h in cut_lists))
    return list(cut_lists[0])


def _search_one(query: str, method: str, models: list[str], store: ChunkStore, bm25: BM25Index,
                vector: VectorIndex, embed: Callable[[str], np.ndarray]) -> Hits:
    cfg = RETRIEVAL[method]  # 구성마다 자기 설정만 읽는다 (A/B/C 독립 비교)
    vq = strip_model_codes(query) if models and cfg["vector_strip_model_codes"] else query
    if method == "A_vector":
        return vector.search_vector(embed(vq), k=cfg["top_k"], models=models or None)
    allowed = set().union(*(store.ids_for_model(m) for m in models)) if models else None
    extra = family_tokens(models) if cfg["bm25_family_token"] else []
    # 질의 재작성: 사용자 말투("화면"·"무거워요")에 설명서 용어("LCD"·"무게 중량") 토큰을 덧붙인다 (BM25만)
    synonyms = expansion_tokens(query) if cfg.get("query_synonyms", False) else []
    extra = extra + synonyms
    lexical = bm25.search(query, k=cfg["bm25_k"], allowed=allowed, extra_tokens=extra)
    semantic = vector.search_vector(embed(vq), k=cfg["vector_k"], models=models or None)
    lists = [lexical, semantic]
    spec = cfg.get("spec_section")
    if spec and int(spec.get("k", 0)) > 0:
        # 사양표 행은 짧고 질문의 일반 단어("방식"·"인쇄 방법"·"지원")가 절차·메뉴 청크에도 많아 BM25·Vector 모두에서 묻힌다
        # (11/23 공식 DEV 진단: 정답 사양 행 BM25 29·33위). 같은 BM25 질의를 사양 절 안에서만 한 번 더 돌려
        # 상위 k개를 세 번째 목록으로 RRF에 넣는다. 추가 API 호출 없음. 근거: docs/search-comparison.md "DEV-2"절
        spec_ids = store.ids_in_section(spec["prefix"])
        spec_allowed = spec_ids & allowed if allowed is not None else spec_ids
        # 사양 목록에는 모델군 토큰('mfc')을 붙이지 않는다: 모델 필터로 이미 범위가 정해졌고, 붙이면 "이 기능은 MFC 모델에서
        # 사용할 수 있습니다" 같은 짧은 각주가 사양 행보다 앞선다 (DEV-02 사양 목록 2위 → 1위)
        spec_extra = extra if spec.get("family_token", False) else synonyms
        lists.append(bm25.search(query, k=int(spec["k"]), allowed=spec_allowed, extra_tokens=spec_extra))
    return rrf(lists, rrf_k=cfg["rrf_k"])


def get_chunks(chunk_ids: Iterable[str]) -> list[Chunk]:
    """chunk_id 순서 그대로 청크를 돌려준다. 없는 ID면 RetrievalError (색인·청크 불일치)."""
    from src.retrieval import runtime

    return runtime.store().get_many(chunk_ids)
