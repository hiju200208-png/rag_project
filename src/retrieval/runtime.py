"""서버 프로세스에서 색인·청크를 한 번만 읽어 두는 곳.

질문마다 파일을 다시 읽으면 60초 제한과 P95에 바로 영향을 준다. api.py 시작 시 warmup()을 부르면
첫 질문도 빠르고, 색인이 없을 때 서버가 뜨는 순간 알 수 있다.

색인 위치는 VECTOR_STORE["backend"]로 고른다.
- "chroma"  : chunks.jsonl + index/bm25.pkl + index/chroma (PC·VM, 기본)
- "supabase": Supabase rag 스키마 (Vercel 서버, 환경 변수 RAG_INDEX_BACKEND=supabase). src/retrieval/remote_index.py
두 경우 모두 store()·bm25()·vector()가 같은 인터페이스를 돌려주므로 검색·생성 코드는 바뀌지 않는다.
"""
from __future__ import annotations

from functools import lru_cache

from src.common.config import BM25 as BM25_CONFIG
from src.common.config import VECTOR_STORE
from src.retrieval.bm25 import BM25Index
from src.retrieval.corpus import ChunkStore
from src.retrieval.vector import VectorIndex


def backend() -> str:
    b = VECTOR_STORE["backend"]
    if b not in ("chroma", "supabase"):
        raise ValueError(f"알 수 없는 색인 backend: {b} (chroma | supabase)")
    return b


@lru_cache(maxsize=1)
def _remote():
    """Supabase에서 청크·토큰·색인 정보를 한 번에 읽는다 (함수 인스턴스당 1회)."""
    from src.common.errors import RetrievalError
    from src.retrieval import remote_index

    b = remote_index.load_bundle()
    # warmup(lifespan)이 돌지 않는 환경이어도 맞지 않는 색인으로는 답하지 않게, 읽는 순간 대조한다 (API·검색 없음)
    problems = remote_index.meta_problems(b.meta, b.chunks, b.tokens)
    if problems:
        raise RetrievalError("Supabase 색인 검증 실패: " + "; ".join(problems)
                             + " → PC에서 python -m src.ops.upload_index 재실행")
    return b


@lru_cache(maxsize=1)
def store() -> ChunkStore:
    if backend() == "supabase":
        return ChunkStore(_remote().chunks)
    return ChunkStore.from_file()


@lru_cache(maxsize=1)
def bm25() -> BM25Index:
    if backend() == "supabase":
        b = _remote()
        bm = b.meta.get("bm25") or {}
        # 토큰·설정은 PC에서 만든 bm25.pkl 그대로 (설정이 현재 config와 다르면 warmup의 check가 FAIL)
        return BM25Index([c.chunk_id for c in b.chunks], b.tokens, k1=bm.get("k1", BM25_CONFIG["k1"]),
                         b=bm.get("b", BM25_CONFIG["b"]), use_section=bm.get("use_section", BM25_CONFIG["use_section"]),
                         fingerprint=b.meta["fingerprint"])
    return BM25Index.load()


@lru_cache(maxsize=1)
def vector():
    if backend() == "supabase":
        from src.retrieval.remote_index import SupabaseVectorIndex

        return SupabaseVectorIndex(_remote().meta)
    return VectorIndex.load()


def warmup() -> None:
    """청크·두 색인을 읽고 서로 맞는지 확인한다. 안 맞으면 RetrievalError (서버가 뜨는 순간 알 수 있게).

    질문 임베딩 클라이언트도 미리 만든다 (API 호출 없음). 첫 질문이 약 1초 느려지는 것을 막고, 키가 없으면 여기서 실패.
    """
    from src.retrieval.embedding import _client

    if backend() == "supabase":
        from src.retrieval import remote_index

        remote_index.check(_remote(), bm25(), vector())
        store()
    else:
        from src.retrieval.indexing import check

        check()
        store()
        bm25()
        vector()
    _client("query")


def reset() -> None:
    """색인을 새로 만든 뒤나 테스트에서 캐시를 비운다."""
    _remote.cache_clear()
    store.cache_clear()
    bm25.cache_clear()
    vector.cache_clear()
