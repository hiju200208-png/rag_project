"""A · Vector 검색. text-embedding-3-small + Chroma(index/chroma, 코사인).

- 임베딩은 우리가 직접 계산해 넣는다 (Chroma 기본 임베딩 함수를 쓰지 않음 → 공식 모델만 사용).
- 입력 글은 section + text (corpus.index_text). 원문 text는 바꾸지 않는다.
- 모델 필터는 Chroma where로 순위 매기기 전에 건다. 적용 모델마다 bool 메타데이터 "m_<모델코드>"를 둔다
  (Chroma 메타데이터는 리스트 필터가 불편해서).
- 색인을 다시 만들 때는 컬렉션을 지우고 새로 만든다 (중복·잔여 문서 없음).
- 컬렉션 메타데이터의 fingerprint로 청크 파일과 맞는 색인인지 확인한다.
"""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np

from src.common.config import VECTOR_STORE
from src.common.errors import RetrievalError
from src.common.schemas import Chunk
from src.retrieval.corpus import chunks_fingerprint, index_text
from src.retrieval.embedding import (
    EmbeddingCache,
    EmbedFn,
    embed_query,
    embed_texts,
    model_name,
    openai_embed,
    openai_embed_query,
)

COLLECTION = "chunks"
ADD_BATCH = 500


def model_key(model: str) -> str:
    return f"m_{model}"


def _client(path: Path):
    import chromadb
    from chromadb.config import Settings

    return chromadb.PersistentClient(path=str(path), settings=Settings(anonymized_telemetry=False))


def where_for_models(models: Sequence[str] | None) -> dict | None:
    if not models:
        return None
    clauses = [{model_key(m): True} for m in models]
    return clauses[0] if len(clauses) == 1 else {"$or": clauses}


def where_for_scope(models: Sequence[str] | None,
                    document_ids: Sequence[str] | None) -> dict | None:
    """Chroma metadata predicates, applied before nearest-neighbor ranking."""
    model_where = where_for_models(models)
    if document_ids is None:
        return model_where
    docs = list(dict.fromkeys(document_ids))
    if not docs:
        raise ValueError("empty document scope must short-circuit before query")
    doc_where = ({"document_id": docs[0]} if len(docs) == 1
                 else {"document_id": {"$in": docs}})
    return {"$and": [model_where, doc_where]} if model_where else doc_where


class VectorIndex:
    def __init__(self, collection, embed_fn: EmbedFn = openai_embed_query):
        self._col = collection
        self._embed_fn = embed_fn

    @property
    def fingerprint(self) -> str | None:
        return (self._col.metadata or {}).get("fingerprint")

    def count(self) -> int:
        return self._col.count()

    @classmethod
    def build(cls, chunks: Sequence[Chunk], *, path: Path = VECTOR_STORE["path"], embed_fn: EmbedFn = openai_embed,
              cache: EmbeddingCache | None = None, vectors: np.ndarray | None = None) -> tuple[VectorIndex, int]:
        """(색인, API로 새로 임베딩한 글 수).

        vectors를 주면 임베딩을 다시 부르지 않는다. indexing.build()는 임베딩을 먼저 모두 끝낸 뒤
        (API 실패 시 저장 파일을 건드리지 않도록) 여기에 넘긴다.
        주의: 기존 컬렉션을 지우고 새로 만든다. 이 사이에 실패하면 벡터 색인이 비거나 일부만 남는다
        → indexing.build()가 manifest를 지운 상태로 두고, check()가 문서 수·fingerprint로 FAIL 처리한다.
        """
        if not chunks:
            raise ValueError("청크가 0개라 벡터 색인을 만들 수 없음")
        ids = [c.chunk_id for c in chunks]
        if len(set(ids)) != len(ids):
            raise ValueError("chunk_id 중복")
        sent = 0
        if vectors is None:
            vectors, sent = embed_texts([index_text(c) for c in chunks], embed_fn=embed_fn, cache=cache)
        if len(vectors) != len(chunks):
            raise ValueError(f"벡터 수 {len(vectors)} != 청크 수 {len(chunks)}")
        from chromadb.errors import NotFoundError

        client = _client(path)
        try:
            client.delete_collection(COLLECTION)
        except NotFoundError:
            pass  # 처음 만들 때는 없음
        col = client.create_collection(
            COLLECTION, configuration={"hnsw": {"space": "cosine"}},
            metadata={"fingerprint": chunks_fingerprint(chunks), "embedding_model": model_name(),
                      "dim": int(vectors.shape[1])})
        for s in range(0, len(chunks), ADD_BATCH):
            part = chunks[s:s + ADD_BATCH]
            col.add(ids=[c.chunk_id for c in part], embeddings=vectors[s:s + ADD_BATCH].tolist(),
                    metadatas=[{"document_id": c.document_id, "pdf_page": c.pdf_page,
                                **{model_key(m): True for m in c.applicable_models}} for c in part])
        return cls(col, embed_fn), sent

    @classmethod
    def load(cls, path: Path = VECTOR_STORE["path"], embed_fn: EmbedFn = openai_embed_query) -> VectorIndex:
        if not path.exists():
            raise RetrievalError(f"벡터 색인 없음: {path} (python -m src.data.build_index 먼저 실행)")
        try:
            col = _client(path).get_collection(COLLECTION)
        except Exception as e:
            raise RetrievalError(f"벡터 색인을 읽을 수 없음: {path} ({e}) → 색인 재생성 필요") from e
        meta = col.metadata or {}
        if meta.get("embedding_model") != model_name():
            raise RetrievalError(f"색인 임베딩 모델 {meta.get('embedding_model')} != {model_name()} → 색인 재생성 필요")
        return cls(col, embed_fn)

    def search(self, query: str, k: int = 20, models: Sequence[str] | None = None, *,
               document_ids: Sequence[str] | None = None) -> list[tuple[str, float]]:
        """(chunk_id, 코사인 유사도) 높은 순. models가 있으면 그 모델 중 하나라도 적용되는 청크만."""
        if not query.strip() or k <= 0 or (document_ids is not None and not document_ids):
            return []
        if document_ids is None:
            return self.search_vector(self.embed(query), k, models)
        return self.search_vector(self.embed(query), k, models, document_ids=document_ids)

    def embed(self, query: str) -> np.ndarray:
        """질문 임베딩 (실시간 클라이언트). 같은 질문을 여러 번 검색할 때 한 번만 부르도록 밖에서 재사용한다."""
        return embed_query(query, embed_fn=self._embed_fn)

    def self_check(self) -> None:
        """API 없이 실제 검색이 되는지 확인: 저장된 벡터 하나로 검색해 그 청크가 최상위(동점 포함)에 나와야 한다."""
        try:
            got = self._col.get(limit=1, include=["embeddings"])
        except Exception as e:
            raise RetrievalError(f"벡터 색인 읽기 실패: {e}") from e
        if not got["ids"]:
            raise RetrievalError("벡터 색인이 비어 있음")
        cid, vec = got["ids"][0], np.asarray(got["embeddings"][0], dtype=np.float32)
        hits = self.search_vector(vec, k=5)  # 같은 글이면 벡터도 같아 동점이 있을 수 있다
        if not any(h == cid and s > 0.999 for h, s in hits):
            raise RetrievalError(f"벡터 검색 자기 확인 실패: {cid}가 자기 벡터 검색 상위 5위에 없음")

    def search_vector(self, q: np.ndarray, k: int = 20, models: Sequence[str] | None = None, *,
               document_ids: Sequence[str] | None = None) -> list[tuple[str, float]]:
        if k <= 0 or (document_ids is not None and not document_ids):
            return []
        try:
            count = self.count()
            if count <= 0:
                raise RetrievalError("벡터 색인이 비어 있음")
            res = self._col.query(query_embeddings=[q.tolist()], n_results=min(k, count),
                                  where=where_for_scope(models, document_ids), include=["distances"])
            hits = [(cid, 1.0 - float(d)) for cid, d in zip(res["ids"][0], res["distances"][0], strict=True)]
        except RetrievalError:
            raise
        except Exception as e:
            raise RetrievalError(f"벡터 검색 실패: {e}") from e
        hits.sort(key=lambda x: -x[1])
        return hits
