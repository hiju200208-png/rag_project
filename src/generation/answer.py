"""파이프라인 진입부. 화면(src/app.py)과 /agent/invoke(src/api.py)가 같은 answer()를 부른다.

모델명 추출 · 캐시 조회 · 질문 재작성 → retrieve() → 상태 판정 · LLM 답변 · 인용 연결 → 내부 JSON.
RetrievalError / GenerationError / 시간 초과를 상태로 바꾸는 곳은 여기 한 곳뿐이다.
"""
from __future__ import annotations

from src.common.schemas import AgentResult


def answer(question: str, model: str | None = None, conditions: dict | None = None,
           config: str = "C_rerank") -> AgentResult:
    raise NotImplementedError("2~3일차: retrieve + generate 연결")
