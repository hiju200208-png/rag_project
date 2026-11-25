"""검색 공통 입구. A/B/C 모두 schemas.RetrievalResult(②)를 돌려준다.

생성 담당이 쓰는 함수 (docs/retrieval-interface.md):
    retrieve(query, method="B_hybrid", k=20, models=None) → RetrievalResult
    retrieve_detailed(...) → SearchOutcome(result, llm_usage, rerank)   C처럼 LLM을 부르는 구성의 실제 토큰 포함
    get_chunks(chunk_ids) → list[Chunk]   본문·문서 ID·PDF 쪽·적용 모델
"""
from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from itertools import pairwise

import numpy as np

from src.common.config import GENERATION, RETRIEVAL
from src.common.errors import RetrievalError
from src.common.model_codes import recognition
from src.common.schemas import Candidate, Chunk, RetrievalResult
from src.retrieval import adaptive, multi_query, telemetry
from src.retrieval.bm25 import BM25Index
from src.retrieval.corpus import ChunkStore
from src.retrieval.hybrid import Hits, interleave, rrf
from src.retrieval.query_understanding import QueryAnalysis, analyze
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
    # B03 질문 이해 (규칙 기반, 내부용). 모델 인식 상태·의도·모델별/항목별 요구사항. 검색 순서에는 아직 쓰지 않는다.
    query_analysis: QueryAnalysis | None = None
    # B04-A 질의 분해 계획 (하위 질의 글·모델 범위·요구사항 ID). 분해하지 않았으면 None
    decomposition: multi_query.DecompositionPlan | None = None
    # B05 internal only; lexical signals are not verified evidence.
    context_decision: adaptive.ContextDecision | None = None
    recovery: adaptive.RecoveryDecision | None = None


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


@telemetry.trace_search
def search_with(query: str, *, method: str, k: int, models: list[str] | None,
                store: ChunkStore, bm25: BM25Index, vector: VectorIndex,
                llm_fn: LlmFn | None = None) -> SearchOutcome:
    if method not in METHODS:
        raise ValueError(f"아직 없는 검색 구성: {method} (가능: {METHODS})")
    t0 = time.perf_counter()
    rec = recognition(query)
    filter_models = list(rec.targets) if models is None else list(models)
    # 축약형·표기 변형(T830DW, dcp t830dw)은 정식 코드로 바꾼 질문으로 검색한다 (BM25 모델 토큰·벡터 질의 코드 제거·재정렬
    # 프롬프트가 같은 코드를 보게). 범위 밖·미해결 언급이 섞이면 원문 그대로. 결과의 query는 항상 원문.
    search_query = rec.normalized_query or query
    analysis = analyze(query)
    hits: Hits = []
    decomp = None
    family_groups: list[list[str]] = []
    context_decision = None
    recovery = None
    adaptive_on = False
    before_rank: dict[str, int] = {}
    usage, rerank_info = LlmUsage(), None
    if query.strip() and k > 0:
        qvecs: dict[str, np.ndarray] = {}  # 같은 질문 글은 임베딩 API를 한 번만 (비교 질문에서 모델별로 재사용)

        def embed(text: str) -> np.ndarray:
            if text not in qvecs:
                qvecs[text] = telemetry.observe("embedding", vector.embed, text)
            else:
                telemetry.embedding_reuse()
            return qvecs[text]

        base = RETRIEVAL["C_rerank"]["base"] if method == "C_rerank" else method
        telemetry.base_method(base)
        groups = [[m] for m in filter_models] if len(filter_models) >= 2 else [filter_models]
        # 제품군 비교 ("MFC-T930DW … DCP 모델과 다른 점"): 지목한 모델군을 별도 그룹으로 찾아 번갈아 섞는다.
        # filter_models(결과 계약)는 그대로, 비교 질문처럼 재정렬·1단계 보장은 하지 않는다
        family_groups = (multi_query.family_comparison_groups(analysis, filter_models)
                         if method != "A_vector" and RETRIEVAL[base].get("family_comparison_scope", False) else [])
        groups = groups + family_groups
        lists = [_search_one(_group_query(search_query, g, filter_models, base), base, g, store, bm25, vector, embed)
                 for g in groups]
        # B05 is opt-in and replaces eager B04 decomposition for the request.
        # 제품군 비교 그룹이 붙은 질문은 B05 진단 범위(요구 모델)와 검색 그룹이 달라 적응하지 않는다
        adaptive_on = (method != "A_vector" and k >= adaptive.MAX_POOL and not family_groups
                       and set(analysis.requested_models) == set(filter_models)
                       and RETRIEVAL[base].get("adaptive_retrieval", False))
        baseline_context = int(GENERATION["max_context_chunks"])
        if len(filter_models) >= 2:
            baseline_context = int(GENERATION.get("max_context_chunks_comparison", baseline_context))
        if method != "A_vector" and not adaptive_on and RETRIEVAL[base].get("query_decomposition", False):
            decomp = multi_query.plan(analysis, filter_models)
            if decomp is not None:
                # 하위 질의는 원래 질문 임베딩을 재사용 (추가 임베딩 호출 0). BM25·사양 절 목록만 하위 질의 글로 찾는다
                orig_vq = strip_model_codes(search_query) if RETRIEVAL[base]["vector_strip_model_codes"] else search_query
                lists = multi_query.apply(
                    decomp, groups, lists,
                    lambda text, ms: _search_one(text, base, ms, store, bm25, vector, lambda _t: embed(orig_vq)),
                    rrf_k=RETRIEVAL[base]["rrf_k"])
        if adaptive_on:
            # Recovery may reuse a vector already embedded by the baseline only.
            # Never issue a new embedding call or a second reranking LLM call.
            orig_vq = (strip_model_codes(search_query)
                       if filter_models and RETRIEVAL[base]["vector_strip_model_codes"] else search_query)
            if orig_vq not in qvecs or time.perf_counter() - t0 >= adaptive.MAX_PRE_RECOVERY_S:
                recovery = adaptive.RecoveryDecision("cache_or_request_budget")
            else:
                def rank_ids(rank_lists: list[Hits]) -> list[str]:
                    order = (interleave(rank_lists, adaptive.MAX_POOL) if len(rank_lists) > 1
                             else rank_lists[0][:adaptive.MAX_POOL])
                    return [cid for cid, _ in order]

                def reuse_cached(_text: str) -> np.ndarray:
                    telemetry.embedding_reuse()
                    return qvecs[orig_vq]

                try:
                    lists, recovery = adaptive.recover_lists(
                        analysis, rank_ids(lists), store.get, multi_query.plan(analysis, filter_models),
                        groups, lists,
                        lambda text, ms: _search_one(text, base, ms, store, bm25, vector,
                                                     reuse_cached),
                        lambda p, gs, ls, fn: multi_query.apply(
                            p, gs, ls, fn, rrf_k=RETRIEVAL[base]["rrf_k"]),
                        rank=rank_ids, started=time.perf_counter(), protected_k=baseline_context)
                except RetrievalError:
                    recovery = adaptive.RecoveryDecision("diagnostic_lookup_failed")
        rerank_cfg = RETRIEVAL["C_rerank"]
        skip_rerank = (method == "C_rerank" and rerank_cfg.get("single_model_only", False)
                       and (len(filter_models) != 1 or bool(family_groups)))
        if skip_rerank:
            # 모델 미지정·비교 질문은 B 순서 유지. 재정렬 LLM 호출·토큰 0.
            reason = ("comparison" if len(filter_models) >= 2 else "family_comparison" if family_groups
                      else "no_model")
            rerank_info = {"skipped": reason, "fallback": None, "fallback_detail": None, "latency_ms": 0.0,
                           "usage": usage.as_dict(), "prompt_version": rerank_cfg["prompt_version"]}
        elif method == "C_rerank":
            b_order = _b_final_order(lists)  # 재정렬 전 B의 실제 최종 순서 (k로 자르기 전 전체)
            lists, outcome = rerank_lists(search_query, filter_models, lists, store, llm_fn)
            usage, rerank_info = outcome.usage, outcome.info()
            # before_rank·로그의 재정렬 전 순위는 모델별 지역 순위가 아니라 B 최종 순위 (k보다 클 수 있음 = B top-k 밖)
            before_rank = {cid: r for r, (cid, _) in enumerate(b_order, 1)}
            rerank_info["before"] = {cid: {"rank": r, "score": round(s, 6)} for r, (cid, s) in enumerate(b_order, 1)}
        hits = interleave(lists, k) if len(lists) > 1 else lists[0][:k]
        step = RETRIEVAL.get(base, {}).get("procedure_first_step")
        # 비교 질문은 모델마다 절차가 따로 있어 1단계를 끼워 넣으면 다른 모델의 근거가 밀린다 (cmp11 CP07 실측)
        comparison = len(filter_models) >= 2 or bool(family_groups)
        if step and int(step.get("window", 0)) > 0 and not comparison:
            hits = telemetry.observe("first_step", ensure_first_step, hits, store, int(step["window"]), k)
        msg = RETRIEVAL.get(base, {}).get("error_message_lookup")
        if msg and int(msg.get("position", 0)) > 0:
            hits = ensure_error_message(query, hits, store, filter_models, int(msg["position"]), k)
        nxt = RETRIEVAL.get(base, {}).get("procedure_next_step")
        if (nxt and int(nxt.get("window", 0)) > 0 and not comparison
                and any("pre_post_step" in r.attributes for r in analysis.requirements)):
            hits = ensure_next_step(hits, store, int(nxt["window"]), k)
        if adaptive_on:
            # Choose a prefix of the FINAL relatedness ranking, including safety
            # step handling. This never moves a candidate or changes Hit@5.
            try:
                context_decision = adaptive.choose_context(
                    analysis, [cid for cid, _ in hits], store.get, baseline_context)
            except RetrievalError:
                context_decision = adaptive.ContextDecision(
                    baseline_context, "diagnostic_lookup_failed", ())
    result = RetrievalResult(
        method=method, query=query, filter_models=filter_models,
        candidates=[Candidate(chunk_id=cid, rank=r, score=round(s, 6), before_rank=before_rank.get(cid))
                    for r, (cid, s) in enumerate(hits, 1)],
        latency_ms=round((time.perf_counter() - t0) * 1000, 1),
    )
    return SearchOutcome(result=result, llm_usage=usage, rerank=rerank_info, query_analysis=analysis,
                         decomposition=decomp, context_decision=context_decision, recovery=recovery)


_STEP_NO = re.compile(r"(?:^|\s)(\d{1,2})\.\s")


def _step_span(text: str) -> tuple[int, int] | None:
    """청크의 (첫 단계 번호, 이어지는 마지막 단계 번호). 번호가 없으면 None.

    마지막 번호는 첫 번호에서 +1씩 이어지는 것만 센다 — 단계 안의 하위 목록('1. 2.')이 끼어도 흔들리지 않게.
    """
    nums = [int(n) for n in _STEP_NO.findall(text)]
    if not nums:
        return None
    last = nums[0]
    for n in nums[1:]:
        if n == last + 1:
            last = n
    return nums[0], last


def _first_step_map(store: ChunkStore) -> dict[str, str]:
    """절차 청크 → 그 청크가 속한 절차의 '1.' 단계 청크.

    문서·절·적용 모델이 같은 procedure 청크를 쪽·순번(#p321#01) 순서로 놓고, 단계 번호로 절차 경계를 나눈다.
    - 첫 단계 번호가 1인 청크 = 새 절차의 시작 (같은 절 안에 독립 절차가 둘 이상 있어도 각자 자기 1단계로)
    - 번호가 앞 청크보다 커지면 같은 절차, 번호 없는 청크(그림·주의 이어짐)도 같은 절차
    - 번호가 줄어들거나 같으면(1이 아닌데) 어느 절차인지 모호 → 다음 1단계가 나올 때까지 매핑하지 않는다(삽입 안 함)
    - 1단계보다 앞에 있는 청크도 매핑하지 않는다
    """
    # store 객체에 붙여 둔다. id(store)를 키로 쓰면 store가 사라진 뒤 같은 주소의 새 store가 옛 매핑을 받을 수 있다
    cached = getattr(store, "_first_step_map", None)
    if cached is None:
        groups: dict[tuple, list] = {}
        for c in store.all():
            if c.chunk_type == "procedure":
                groups.setdefault((c.document_id, c.section, tuple(c.applicable_models)), []).append(c)
        out: dict[str, str] = {}
        for chunks in groups.values():
            chunks.sort(key=lambda c: (c.pdf_page, c.chunk_id))
            start: str | None = None
            last = 0
            for c in chunks:
                span = _step_span(c.text)
                if span and span[0] == 1:
                    start, last = c.chunk_id, span[1]
                elif start is None:
                    continue
                elif span is None:
                    out[c.chunk_id] = start
                elif span[0] > last:
                    out[c.chunk_id] = start
                    last = span[1]
                else:
                    start = None  # 번호 역행: 다른 절차일 수 있어 끊는다
        store._first_step_map = out
        cached = out
    return cached


# 메시지 표 행은 "[메시지 이름] › 원인: 조치" 줄로 시작한다 (메뉴 경로의 [일반 설정] 같은 괄호는 제외)
_MSG_NAME_RE = re.compile(r"^\[([^\[\]\n]{2,40})\]\s*›", re.MULTILINE)
_MSG_SECTION_HINT = ("메시지",)


def _message_index(store: ChunkStore) -> list[tuple[str, frozenset[str], str]]:
    """(chunk_id, 적용 모델, 공백 없앤 메시지 이름) — 오류·유지보수 메시지 표 행에 나오는 [메시지] 이름 목록."""
    cached = getattr(store, "_message_index_cache", None)
    if cached is not None:
        return cached
    index = []
    all_chunks = getattr(store, "all", None)
    for c in (all_chunks() if callable(all_chunks) else []):
        if c.chunk_type != "table_row" or not any(h in (c.section or "") for h in _MSG_SECTION_HINT):
            continue
        for name in _MSG_NAME_RE.findall(c.text):
            key = re.sub(r"\s+", "", name)
            if len(key) >= 3:
                index.append((c.chunk_id, frozenset(c.applicable_models), key))
    try:
        store._message_index_cache = index  # type: ignore[attr-defined]
    except AttributeError:
        pass
    return index


# 메시지 이름이 '화면에 뜬 메시지'로 쓰였다는 표지: 이름을 괄호·따옴표로 감쌌거나, 바로 뒤에 표시 동사가 온다.
# 이름만 겹치는 일반 질문("수동 급지 슬롯 용지 무게")은 제외한다 (11/25 점검: 768문항 중 5건 오작동 → 0건)
_MSG_OPEN = "[('\"‘“「"
_MSG_CUE_RE = re.compile(r"^.{0,4}?(?:메시지|메세지|오류|에러|표시|뜨|떠|떴|나타|나와|나옵|화면|LCD)")


def _named_as_message(q: str, key: str) -> bool:
    start = 0
    while (pos := q.find(key, start)) >= 0:
        before = q[pos - 1] if pos > 0 else ""
        if before in _MSG_OPEN or _MSG_CUE_RE.match(q[pos + len(key):]):
            return True
        start = pos + 1
    return False


MESSAGE_SECTION_TOKENS = ["오류", "유지", "보수", "메시지"]  # BM25 토크나이저 형태


def message_expansion_tokens(query: str, store: ChunkStore, models: list[str]) -> list[str]:
    """질문이 설명서 메시지 표에 있는 화면 메시지(괄호·따옴표로 감쌌거나 '뜨다·표시' 등과 함께 쓴 이름)를
    가리키면, 메시지 표 절 이름 토큰을 BM25 질의에 더한다. 표 행을 끼워 넣지 않고 점수 신호만 준다.
    해당 모델에 그 메시지가 없거나 메시지로 쓰이지 않은 이름이면 빈 목록."""
    q = re.sub(r"\s+", "", query)
    for _, applicable, key in _message_index(store):
        if key in q and (not models or applicable & set(models)) and _named_as_message(q, key):
            return list(MESSAGE_SECTION_TOKENS)
    return []


def ensure_error_message(query: str, hits: Hits, store: ChunkStore, models: list[str], position: int, k: int) -> Hits:
    """질문에 LCD 메시지 이름("토너 부족", [크기 오류 DX] 등)이 그대로 있으면 그 메시지가 적힌 메시지 표 행을
    position 위치 안으로 올린다 (질문 모델에 적용되는 행만, 추가 API 호출 0).
    11/25 Day-3 1차: "토너 부족" 질문에서 메시지 표(p445)가 14위라 생성 근거에 못 들어가 보류."""
    q = re.sub(r"\s+", "", query)
    wanted = []
    for cid, applicable, key in _message_index(store):
        if key in q and (not models or applicable & set(models)) and _named_as_message(q, key):
            wanted.append((len(key), cid))  # 긴 이름 우선 (아래 정렬)
    if not wanted:
        return hits
    ordered = [cid for _, cid in sorted(wanted, key=lambda t: -t[0])]
    picked = list(dict.fromkeys(ordered))[:2]
    rest = [(cid, sc) for cid, sc in hits if cid not in picked]
    top_score = hits[0][1] if hits else 1.0
    head = rest[:max(position - 1, 0)]
    return (head + [(cid, top_score) for cid in picked] + rest[len(head):])[:k]


def ensure_first_step(hits: Hits, store: ChunkStore, window: int, k: int) -> Hits:
    """상위 window 안에 어떤 절차의 2단계 이후만 있고 그 절차의 1단계가 없으면, 1단계를 그 바로 앞에 넣는다.

    기획안 v1.4: 오류 해결 답변의 첫 조치는 원문 1단계. 생성에는 상위 5개만 들어가서, 같은 절차의 중간 단계가
    1단계보다 높게 검색되면 첫 조치가 빠진다 (11/24 대표 시나리오: 321쪽 1단계 9위, 323·324쪽 단계는 Top5).
    절차마다 한 번만, 전체 길이는 k 유지. 넣은 1단계의 점수는 바로 뒤 청크 점수를 쓴다(표시용).
    """
    first_of = _first_step_map(store)
    out = list(hits)
    done: set[str] = set()
    i = 0
    while i < min(window, len(out)):
        cid, score = out[i]
        first = first_of.get(cid)
        top_ids = {c for c, _ in out[:window]}
        if first and first not in done and first not in top_ids:
            out = [h for h in out if h[0] != first]  # 더 아래에 있었다면 옮긴다
            out.insert(i, (first, score))
            done.add(first)
            i += 1  # 넣은 1단계를 건너뛰고 원래 청크로
        elif first:
            done.add(first)
        i += 1
    return out[:k]


def _next_step_map(store: ChunkStore) -> dict[str, str]:
    """절차 청크 → 같은 절차의 바로 다음 청크 (_first_step_map과 같은 절차 경계). 쪽을 넘어 끊긴 절차를 잇기 위해."""
    cached = getattr(store, "_next_step_map", None)
    if cached is None:
        first_of = _first_step_map(store)
        starts = set(first_of.values())
        groups: dict[tuple, list] = {}
        for c in store.all():
            if c.chunk_type == "procedure":
                groups.setdefault((c.document_id, c.section, tuple(c.applicable_models)), []).append(c)
        out: dict[str, str] = {}
        for chunks in groups.values():
            chunks.sort(key=lambda c: (c.pdf_page, c.chunk_id))
            for a, b in pairwise(chunks):
                pa = a.chunk_id if a.chunk_id in starts else first_of.get(a.chunk_id)
                if pa and pa == first_of.get(b.chunk_id):
                    out[a.chunk_id] = b.chunk_id
        store._next_step_map = out
        cached = out
    return cached


def ensure_next_step(hits: Hits, store: ChunkStore, window: int, k: int) -> Hits:
    """질문이 순서("~한 다음")를 묻고 상위 window 안 절차 청크의 다음 단계 청크가 window 밖이면, 그 바로 뒤에 넣는다.

    ensure_first_step과 같은 방식 (길이 k 유지, 점수는 앞 청크 점수). 정답 위치가 아니라 같은 절차의 연속성만 쓴다.
    """
    next_of = _next_step_map(store)
    out = list(hits)
    i = 0
    while i < min(window, len(out)):
        cid, score = out[i]
        nxt = next_of.get(cid)
        if nxt and nxt not in {c for c, _ in out[:window]}:
            out = [h for h in out if h[0] != nxt]
            out.insert(i + 1, (nxt, score))
            i += 1
        i += 1
    return out[:k]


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
        return telemetry.observe("vector", vector.search_vector, embed(vq), k=cfg["top_k"], models=models or None)
    allowed = set().union(*(store.ids_for_model(m) for m in models)) if models else None
    extra = family_tokens(models) if cfg["bm25_family_token"] else []
    # 질의 재작성: 사용자 말투("화면"·"무거워요")에 설명서 용어("LCD"·"무게 중량") 토큰을 덧붙인다 (BM25만)
    synonyms = expansion_tokens(query) if cfg.get("query_synonyms", False) else []
    if cfg.get("error_message_expansion", False):
        # 화면 메시지를 묻는 질문이면 BM25 질의에만 메시지 표 절 단서를 덧붙인다 (순위는 BM25·RRF가 정함, 강제 삽입 아님)
        synonyms = synonyms + message_expansion_tokens(query, store, models)
    extra = extra + synonyms
    lexical = telemetry.observe("bm25", bm25.search, query, k=cfg["bm25_k"], allowed=allowed, extra_tokens=extra)
    semantic = telemetry.observe("vector", vector.search_vector, embed(vq), k=cfg["vector_k"], models=models or None)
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
        lists.append(telemetry.observe("bm25_spec", bm25.search, query, k=int(spec["k"]),
                                       allowed=spec_allowed, extra_tokens=spec_extra))
    return telemetry.observe("rrf", rrf, lists, rrf_k=cfg["rrf_k"])


def get_chunks(chunk_ids: Iterable[str]) -> list[Chunk]:
    """chunk_id 순서 그대로 청크를 돌려준다. 없는 ID면 RetrievalError (색인·청크 불일치)."""
    from src.retrieval import runtime

    return runtime.store().get_many(chunk_ids)
