"""검색 공통 입구. A/B/C 모두 schemas.RetrievalResult(②)를 돌려준다.

retrieve(query, method, k, models) → RetrievalResult
"""
from __future__ import annotations

from src.common.schemas import RetrievalResult


def retrieve(query: str, method: str = "C_rerank", k: int = 5,
             models: list[str] | None = None) -> RetrievalResult:
    raise NotImplementedError("2일차: A vector / B hybrid, 3일차: C rerank")
