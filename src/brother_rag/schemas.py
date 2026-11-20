"""팀 공통 데이터 형식. 모든 담당이 이 스키마로 주고받는다."""
from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class Chunk(BaseModel):
    """검색 단위. 발제문 필수 메타데이터 + 권장 필드."""

    document_id: str
    chunk_id: str
    applicable_models: list[str]
    document_type: Literal["manual_pdf", "faq"] = "manual_pdf"
    source_url: str
    title: str
    section: str | None = None
    page_viewer: int | None = None  # PDF 뷰어 기준 쪽
    page_printed: str | None = None  # 인쇄된 쪽 번호
    version: str
    collected_at: str
    chunk_type: Literal["text", "table_row", "footnote", "procedure"] = "text"
    product_line: Literal["inkjet", "laser_mono"] | None = None
    text: str


class Candidate(BaseModel):
    chunk_id: str
    rank: int
    score: float
    source: Literal["vector", "bm25", "hybrid", "rerank"]


class Status(str, Enum):
    OK = "OK"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"  # 검색 완료 · 근거 부족 (거부)
    RETRIEVAL_ERROR = "RETRIEVAL_ERROR"
    GENERATION_ERROR = "GENERATION_ERROR"
    TIMEOUT = "TIMEOUT"


class Citation(BaseModel):
    chunk_id: str
    title: str
    source_url: str
    page: str | None = None
    section: str | None = None


class RunLog(BaseModel):
    """질문 1건의 원본 로그 (experiments/logs/<run_id>.jsonl 한 줄).

    평가 증빙으로 저장소에 커밋된다. 청크 본문(설명서 원문)은 넣지 않고
    chunk_id·순위·점수·출처 위치만 남긴다.
    """

    run_id: str
    qid: str | None = None
    question: str
    model_code: str | None = None  # 질문에서 추출한 제품 코드
    retrieval_config: str  # A_vector / B_hybrid / C_rerank
    generation_model: str | None = None
    prompt_version: str | None = None
    rewrite_query: str | None = None
    cache_hit: bool | None = None
    candidates: list[Candidate] = Field(default_factory=list)
    rerank_before: list[Candidate] = Field(default_factory=list)
    rerank_after: list[Candidate] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    answer: str | None = None
    status: Status
    failed_stage: str | None = None
    error: str | None = None
    retries: int = 0
    latency_ms: float | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost: float = 0.0
    tokens_estimated: bool = False
