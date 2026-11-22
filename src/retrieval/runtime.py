"""서버 프로세스에서 색인·청크를 한 번만 읽어 두는 곳.

질문마다 파일을 다시 읽으면 60초 제한과 P95에 바로 영향을 준다. api.py 시작 시 warmup()을 부르면
첫 질문도 빠르고, 색인이 없을 때 서버가 뜨는 순간 알 수 있다.
"""
from __future__ import annotations

from functools import lru_cache

from src.retrieval.bm25 import BM25Index
from src.retrieval.corpus import ChunkStore
from src.retrieval.vector import VectorIndex


@lru_cache(maxsize=1)
def store() -> ChunkStore:
    return ChunkStore.from_file()


@lru_cache(maxsize=1)
def bm25() -> BM25Index:
    return BM25Index.load()


@lru_cache(maxsize=1)
def vector() -> VectorIndex:
    return VectorIndex.load()


def warmup() -> None:
    """청크·두 색인을 읽고 서로 맞는지 확인한다. 안 맞으면 RetrievalError (서버가 뜨는 순간 알 수 있게)."""
    from src.retrieval.indexing import check

    check()
    store()
    bm25()
    vector()


def reset() -> None:
    """색인을 새로 만든 뒤나 테스트에서 캐시를 비운다."""
    store.cache_clear()
    bm25.cache_clear()
    vector.cache_clear()
