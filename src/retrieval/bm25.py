"""BM25 키워드 검색 (B Hybrid의 한쪽). Kiwi 토큰 + 모델 코드 보존.

저장 파일(index/bm25.pkl)에는 라이브러리 객체 대신 chunk_id·토큰·설정만 넣고, 불러올 때 BM25Okapi를 다시 만든다.
청크 수천 개면 다시 만드는 데 1초도 안 걸리고, rank-bm25 버전이 바뀌어도 파일이 깨지지 않는다.
"""
from __future__ import annotations

import pickle
from collections.abc import Sequence
from pathlib import Path

from rank_bm25 import BM25Okapi

from src.common.config import BM25 as BM25_CONFIG
from src.common.errors import RetrievalError
from src.common.schemas import Chunk
from src.retrieval.corpus import chunks_fingerprint, index_text
from src.retrieval.tokenizer import tokenize

FORMAT_VERSION = 1


class BM25Index:
    def __init__(self, chunk_ids: list[str], tokens: list[list[str]], *, k1: float, b: float,
                 use_section: bool, fingerprint: str):
        if not chunk_ids:
            raise ValueError("청크가 0개라 BM25 색인을 만들 수 없음")
        if len(set(chunk_ids)) != len(chunk_ids):
            raise ValueError("chunk_id 중복")
        self.chunk_ids = chunk_ids
        self._position = {cid: i for i, cid in enumerate(chunk_ids)}
        self.tokens = tokens
        self.k1, self.b, self.use_section, self.fingerprint = k1, b, use_section, fingerprint
        self._bm25 = BM25Okapi(tokens, k1=k1, b=b)

    @classmethod
    def build(cls, chunks: Sequence[Chunk], *, k1: float = BM25_CONFIG["k1"], b: float = BM25_CONFIG["b"],
              use_section: bool = BM25_CONFIG["use_section"]) -> BM25Index:
        return cls([c.chunk_id for c in chunks], [tokenize(index_text(c, use_section)) for c in chunks],
                   k1=k1, b=b, use_section=use_section, fingerprint=chunks_fingerprint(chunks))

    def search(self, query: str, k: int = 20, allowed: set[str] | None = None,
               extra_tokens: Sequence[str] = ()) -> list[tuple[str, float]]:
        """(chunk_id, 점수) 점수 높은 순. 질문 토큰이 하나도 안 겹친 청크(0점)는 후보가 아니다.

        allowed를 주면 그 chunk_id 안에서만 순위를 매긴다 (모델 필터를 순위 매기기 전에 건다).
        extra_tokens는 질문 토큰에 덧붙일 토큰 (예: 모델군 'dcp'). 빈 질문에는 붙이지 않는다.
        같은 점수는 청크 파일 순서로 정렬해 매번 같은 결과가 나온다.
        """
        q = tokenize(query)
        q = q + list(extra_tokens) if q else q
        if not q or k <= 0:
            return []
        if allowed is None:
            scored = enumerate(self._bm25.get_scores(q))
        else:
            positions = [self._position[cid] for cid in allowed if cid in self._position]
            # Keep corpus-wide IDF and length normalization while scoring only eligible rows.
            scored = zip(positions, self._bm25.get_batch_scores(q, positions), strict=True)
        hits = [(i, s) for i, s in scored if s > 0]
        hits.sort(key=lambda x: (-x[1], x[0]))
        return [(self.chunk_ids[i], float(s)) for i, s in hits[:k]]

    # --- 저장·불러오기 ---
    def save(self, path: Path = BM25_CONFIG["path"]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"format": FORMAT_VERSION, "chunk_ids": self.chunk_ids, "tokens": self.tokens, "k1": self.k1,
                "b": self.b, "use_section": self.use_section, "fingerprint": self.fingerprint}
        tmp = path.with_suffix(".tmp")
        with open(tmp, "wb") as f:
            pickle.dump(data, f)
        tmp.replace(path)  # 쓰다 실패해도 기존 색인이 반쯤 덮이지 않게

    @classmethod
    def load(cls, path: Path = BM25_CONFIG["path"]) -> BM25Index:
        """우리 build_index가 만든 파일만 읽는다. 없거나 깨졌으면 RetrievalError."""
        if not path.exists():
            raise RetrievalError(f"BM25 색인 없음: {path} (python -m src.data.build_index 먼저 실행)")
        try:
            with open(path, "rb") as f:
                data = pickle.load(f)
            if data.get("format") != FORMAT_VERSION:
                raise ValueError(f"형식 버전 {data.get('format')} != {FORMAT_VERSION}")
            return cls(data["chunk_ids"], data["tokens"], k1=data["k1"], b=data["b"],
                       use_section=data["use_section"], fingerprint=data["fingerprint"])
        except Exception as e:
            raise RetrievalError(f"BM25 색인을 읽을 수 없음: {path} ({e}) → 색인 재생성 필요") from e
