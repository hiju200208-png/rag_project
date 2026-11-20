"""질문 → (리라이트) → 검색 → 생성 → 로그. 3일차에 연결."""
from __future__ import annotations

from .schemas import RunLog


def answer(question: str, retrieval_config: str = "C_rerank") -> RunLog:
    raise NotImplementedError("3일차: retrieve + generate 연결")
