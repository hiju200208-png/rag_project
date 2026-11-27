"""Supabase 색인 백엔드 (VECTOR_STORE["backend"] == "supabase", Vercel 서버용).

파일 백엔드(chunks.jsonl + bm25.pkl + Chroma)와 같은 결과를 내는 것이 목표다.
- 청크·BM25 토큰: 서버 시작 시 <스키마>.chunks를 pos 순서(= chunks.jsonl 순서)로 한 번 읽어 메모리에 둔다.
  BM25는 지금처럼 함수 안에서 계산한다 (토큰은 PC에서 만든 bm25.pkl 값 그대로라 Kiwi로 다시 자르지 않음).
- 벡터: 질문마다 <스키마>.match_chunks(코사인, 모델 필터를 순위 전에)로 DB에서 찾는다. 벡터는 Chroma에 있던 값 그대로.
- 검증: <스키마>.index_meta의 fingerprint·청크 수·임베딩 모델·BM25 설정이 읽은 청크·현재 설정과 맞는지 (manifest 역할).

올리는 쪽은 src/ops/upload_index.py.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from src.common import supabase_db as db
from src.common.config import BM25 as BM25_CONFIG
from src.common.errors import RetrievalError
from src.common.schemas import Chunk
from src.retrieval.corpus import chunks_fingerprint
from src.retrieval.embedding import EmbedFn, embed_query, model_name, openai_embed_query

DIM = 1536


@dataclass
class Bundle:
    meta: dict
    chunks: list[Chunk]
    tokens: list[list[str]]


def vector_literal(v: np.ndarray | Sequence[float]) -> str:
    """pgvector 입력 형식 '[x,y,...]'. float32를 되돌렸을 때 같은 값이 되는 가장 짧은 표기
    (pgvector도 float32로 저장 → Chroma·임베딩 API 값과 비트 단위로 같다)."""
    return "[" + ",".join(str(x) for x in np.asarray(v, dtype=np.float32)) + "]"


def parse_vector(text: str) -> np.ndarray:
    return np.asarray([float(x) for x in text.strip("[]").split(",")], dtype=np.float32)


def load_meta() -> dict:
    rows = db.fetch("select fingerprint, chunks, embedding_model, dim, bm25, built_at, git_commit, uploaded_at "
                    f"from {db.schema()}.index_meta where id = 1")
    if not rows:
        raise RetrievalError(f"Supabase 색인 정보({db.schema()}.index_meta)가 없음 → python -m src.ops.upload_index 먼저 실행")
    keys = ("fingerprint", "chunks", "embedding_model", "dim", "bm25", "built_at", "git_commit", "uploaded_at")
    return dict(zip(keys, rows[0], strict=True))


def load_bundle() -> Bundle:
    meta = load_meta()
    rows = db.fetch(f"select chunk_id, data, bm25_tokens from {db.schema()}.chunks order by pos")
    if not rows:
        raise RetrievalError(f"Supabase 청크({db.schema()}.chunks)가 비어 있음 → python -m src.ops.upload_index 먼저 실행")
    chunks, tokens = [], []
    for cid, data, toks in rows:
        try:
            c = Chunk.model_validate(data)
        except ValueError as e:
            raise RetrievalError(f"Supabase 청크 형식 오류: {cid} ({e})") from None
        if c.chunk_id != cid:
            raise RetrievalError(f"Supabase 청크 ID 불일치: 행 {cid} != 데이터 {c.chunk_id}")
        chunks.append(c)
        tokens.append(list(toks))
    return Bundle(meta, chunks, tokens)


class SupabaseVectorIndex:
    """VectorIndex(Chroma)와 같은 인터페이스: fingerprint · count · embed · search · search_vector · self_check."""

    def __init__(self, meta: dict, embed_fn: EmbedFn = openai_embed_query):
        self._meta = meta
        self._embed_fn = embed_fn

    @property
    def fingerprint(self) -> str | None:
        return self._meta.get("fingerprint")

    def count(self) -> int:
        return int(self._meta.get("chunks") or 0)

    def embed(self, query: str) -> np.ndarray:
        return embed_query(query, embed_fn=self._embed_fn)

    def search(self, query: str, k: int = 20, models: Sequence[str] | None = None, *,
               document_ids: Sequence[str] | None = None) -> list[tuple[str, float]]:
        if not query.strip() or k <= 0 or (document_ids is not None and not document_ids):
            return []
        if document_ids is None:
            return self.search_vector(self.embed(query), k, models)
        return self.search_vector(self.embed(query), k, models, document_ids=document_ids)

    def search_vector(self, q: np.ndarray, k: int = 20, models: Sequence[str] | None = None, *,
               document_ids: Sequence[str] | None = None) -> list[tuple[str, float]]:
        if k <= 0 or (document_ids is not None and not document_ids):
            return []
        try:
            count = self.count()
        except (TypeError, ValueError, OverflowError) as e:
            raise RetrievalError("Supabase 색인 청크 수 형식 오류") from e
        if count <= 0:
            raise RetrievalError("Supabase 벡터 색인이 비어 있음")
        if document_ids is None:
            rows = db.fetch(f"select chunk_id, similarity from {db.schema()}.match_chunks(%s::extensions.vector, %s, %s)",
                            (vector_literal(q), min(k, count), list(models) if models else None))
        else:
            # Existing JSONB + text[] columns; no migration or change to old RPC.
            # Filter in SQL before ORDER BY/LIMIT, with all values bound.
            params = [vector_literal(q), list(dict.fromkeys(document_ids))]
            model_clause = ""
            if models:
                model_clause = " and c.applicable_models && %s::text[]"
                params.append(list(models))
            params.append(min(k, count))
            rows = db.fetch(
                f"select c.chunk_id, 1 - (c.embedding operator(extensions.<=>) q.v) as similarity "
                f"from {db.schema()}.chunks c cross join (select %s::extensions.vector as v) q "
                "where c.data->>'document_id' = any(%s::text[])"
                + model_clause + " order by similarity desc nulls last, c.pos limit %s", tuple(params))
        return [(cid, float(s)) for cid, s in rows]

    def self_check(self) -> None:
        """API 없이: 저장된 첫 청크 벡터로 검색해 그 청크가 최상위(동점 포함)에 나와야 한다."""
        rows = db.fetch(f"select chunk_id, embedding::text from {db.schema()}.chunks order by pos limit 1")
        if not rows:
            raise RetrievalError("Supabase 벡터 색인이 비어 있음")
        cid, vec = rows[0]
        hits = self.search_vector(parse_vector(vec), k=5)
        if not any(h == cid and s > 0.999 for h, s in hits):
            raise RetrievalError(f"Supabase 벡터 검색 자기 확인 실패: {cid}가 자기 벡터 검색 상위 5위에 없음")


def meta_problems(meta: dict, chunks: Sequence[Chunk], tokens: Sequence[Sequence[str]]) -> list[str]:
    """indexing.check()의 manifest·색인 확인과 같은 항목 (읽기 전용)."""
    problems = []
    fp = chunks_fingerprint(chunks)
    if meta.get("fingerprint") != fp:
        problems.append(f"index_meta fingerprint {str(meta.get('fingerprint'))[:12]} != 읽은 청크 {fp[:12]}")
    if meta.get("chunks") != len(chunks):
        problems.append(f"index_meta 청크 수 {meta.get('chunks')} != 읽은 청크 {len(chunks)}")
    if len(tokens) != len(chunks):
        problems.append(f"BM25 토큰 행 {len(tokens)} != 청크 {len(chunks)}")
    if meta.get("embedding_model") != model_name():
        problems.append(f"index_meta 임베딩 모델 {meta.get('embedding_model')} != 현재 설정 {model_name()}")
    if meta.get("dim") != DIM:
        problems.append(f"index_meta 벡터 차원 {meta.get('dim')} != {DIM}")
    bm25 = meta.get("bm25") or {}
    for key in ("tokenizer", "k1", "b", "use_section"):
        if bm25.get(key) != BM25_CONFIG[key]:
            problems.append(f"index_meta BM25 {key}={bm25.get(key)} != 현재 설정 {BM25_CONFIG[key]}")
    return problems


def check(bundle: Bundle, bm25, vector: SupabaseVectorIndex) -> dict:
    """서버 warmup용. 맞지 않거나 실제 검색이 안 되면 RetrievalError (서버가 뜨는 순간 알 수 있게)."""
    problems = meta_problems(bundle.meta, bundle.chunks, bundle.tokens)
    if not problems:
        sample = bundle.chunks[0]
        if not bm25.search(sample.text, k=5):
            problems.append(f"BM25 검색 결과 없음 (청크 {sample.chunk_id} 본문으로 검색)")
        try:
            vector.self_check()
        except RetrievalError as e:
            problems.append(str(e))
    if problems:
        raise RetrievalError("Supabase 색인 검증 실패: " + "; ".join(problems)
                             + " → PC에서 python -m src.ops.upload_index 재실행")
    return {"chunks": len(bundle.chunks), "fingerprint": bundle.meta["fingerprint"]}
