"""데이터 계약. 단계 사이에 주고받는 타입은 이 파일에만 정의한다.

① 청크        노희주 → 고나경         (변경 PR 리뷰: 고나경)
② 검색 결과   고나경 → 황지나·윤강    (변경 PR 리뷰: 황지나)
③ 답변 로그   황지나 → 윤강           (변경 PR 리뷰: 윤강)
④ 평가 질문   윤강 → 전원
+ 공식 Runner 요청·응답 (운영 공지 형식, 바꾸지 않음)

근거: 팀 작업공간 6쪽, 서비스 기획안 v1.4 9장.
"""
from __future__ import annotations

from collections.abc import Sequence
from enum import Enum
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _PageCitable(Protocol):
    @property
    def document_id(self) -> str: ...

    @property
    def pdf_page(self) -> int | None: ...


# ---------------------------------------------------------------- ① 청크
class Chunk(BaseModel):
    """검색 단위. 발제문 필수 메타데이터 9종 + 권장 필드.

    text가 들어 있으므로 chunks.jsonl은 data/processed/에 두고 저장소에 올리지 않는다.
    """

    chunk_id: str  # 예: MAN-INKJET-CVT830#p321#01 (문서#p시작쪽#그 쪽 안 순번)
    document_id: str  # MAN-INKJET-CVT830 | MAN-LASER-CVL2508
    applicable_models: list[str]  # 지정 10개 모델 중 적용되는 것만
    document_type: Literal["pdf", "faq"] = "pdf"
    source_url: str
    title: str
    section: str | None = None  # 예: "용지 걸림 › DCP-T830DW/DCP-T835DW"
    pdf_page: int  # PDF 파일 첫 장부터 1로 센 쪽 (채점 기준)
    pdf_page_end: int | None = None  # 여러 쪽에 걸친 절차·표
    printed_page: str | None = None  # 본문에 인쇄된 쪽 (화면 보조)
    version: str
    collected_at: str
    chunk_type: Literal["text", "procedure", "table_row", "footnote"] = "text"
    product_line: Literal["inkjet", "laser_mono"] | None = None
    text: str


# ---------------------------------------------------------------- ② 검색 결과
class Candidate(BaseModel):
    chunk_id: str
    rank: int  # 1부터
    score: float
    before_rank: int | None = None  # 재정렬 전 순위 (C만)


class RetrievalResult(BaseModel):
    """한 줄 = 한 질문 × 한 구성. results/retrieval_results.jsonl"""

    query_id: str | None = None
    method: Literal["A_vector", "B_hybrid", "C_rerank"]
    query: str
    rewritten: str | None = None
    filter_models: list[str] = Field(default_factory=list)
    candidates: list[Candidate] = Field(default_factory=list)
    latency_ms: float | None = None


# ---------------------------------------------------------------- ③ 답변 (내부 JSON)
class Status(str, Enum):
    """기획안 6장 상태 11종. 실패를 근거 부족으로 바꾸지 않는다."""

    ANSWERED = "answered"
    UNSUPPORTED_CONFIRMED = "unsupported_confirmed"  # 공식 미지원 확인 = 정상 응답
    NEEDS_CONDITION = "needs_condition"  # 화면 전용 (평가 모드에서는 쓰지 않음)
    ANSWERED_BY_CONDITION = "answered_by_condition"  # 조건별 안내
    MODEL_CONFLICT = "model_conflict"  # 화면 전용
    OUT_OF_SCOPE = "out_of_scope"  # 거부
    PARTIAL = "partial"  # 일부만 확인
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"  # 거부
    RETRIEVAL_ERROR = "retrieval_error"
    GENERATION_ERROR = "generation_error"
    TIMEOUT = "timeout"


ABSTAIN_STATUSES = {Status.OUT_OF_SCOPE, Status.INSUFFICIENT_EVIDENCE}
ERROR_STATUSES = {Status.RETRIEVAL_ERROR, Status.GENERATION_ERROR, Status.TIMEOUT}


class Citation(BaseModel):
    id: str  # 답변 안의 출처 번호 (c1, c2 …)
    chunk_id: str
    document_id: str
    document_title: str | None = None
    source_url: str | None = None
    section: str | None = None
    pdf_page: int | None = None
    printed_page: str | None = None
    applicable_models: list[str] = Field(default_factory=list)


class Step(BaseModel):
    no: int
    text: str
    citation_ids: list[str] = Field(default_factory=list)


class AnswerBody(BaseModel):
    summary: str | None = None  # 결론 또는 첫 조치
    steps: list[Step] = Field(default_factory=list)


class Metrics(BaseModel):
    latency_ms: float | None = None
    retry_count: int = 0
    cache: Literal["hit", "miss", "off"] = "off"
    input_tokens: int = 0
    output_tokens: int = 0
    cost: float = 0.0
    tokens_estimated: bool = False


class AgentResult(BaseModel):
    """answer()의 출력. 화면(S5·S6·S7)과 로그가 쓰는 내부 JSON (기획안 9-1)."""

    query_id: str | None = None
    status: Status
    requested_models: list[str] = Field(default_factory=list)
    applied_models: list[str] = Field(default_factory=list)
    conditions: dict[str, str] = Field(default_factory=dict)
    answer_type: Literal["troubleshooting", "how_to", "spec", "comparison"] | None = None
    answer: str | None = None  # Runner로 보낼 문장 (12장 4번 작성 규칙)
    result: AnswerBody = Field(default_factory=AnswerBody)
    citations: list[Citation] = Field(default_factory=list)
    retrieved_chunk_ids: list[str] = Field(default_factory=list)  # 검색 순서 그대로
    failed_stage: Literal["retrieval", "generation", "timeout"] | None = None
    error: str | None = None
    metrics: Metrics = Field(default_factory=Metrics)


class AnswerLog(AgentResult):
    """results/<run_id>.jsonl 한 줄. 커밋 대상이므로 청크 본문은 넣지 않는다."""

    run_id: str
    question: str
    method: str  # A_vector / B_hybrid / C_rerank
    llm: str | None = None
    prompt_version: str | None = None
    rewrite: bool = False
    commit: str | None = None


# ---------------------------------------------------------------- ④ 평가 질문
class GoldEvidence(BaseModel):
    document_id: str
    pdf_page: int


class Question(BaseModel):
    """data/questions.json. 공개 10문항만 (비공개 문항은 다루지 않음)."""

    query_id: str
    question: str
    type: str
    gold_evidence: list[GoldEvidence] = Field(default_factory=list)
    answerable: bool = True


# ---------------------------------------------------------------- 공식 Runner 형식
class InvokeRequest(BaseModel):
    question: str
    request_id: str | None = None  # product_code는 오지 않음 → 질문에서 모델명 추출


class Evidence(BaseModel):
    document_id: str
    pdf_page: int | None = None  # 생략하면 문서 일치만 인정 → 확인된 근거에는 넣는다
    title: str | None = None
    section: str | None = None
    url: str | None = None


class Usage(BaseModel):
    """API 규격 v2의 실제 모델 호출 사용량. 추정값을 넣지 않는다."""

    model: Literal["gpt-6-luna"] = "gpt-6-luna"
    embedding_model: Literal["text-embedding-3-small"] = "text-embedding-3-small"
    cache_hit: bool = False
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)

    @model_validator(mode="after")
    def total_matches_parts(self) -> Usage:
        if self.total_tokens != self.input_tokens + self.output_tokens:
            raise ValueError("total_tokens must equal input_tokens + output_tokens")
        return self


class InvokeResponse(BaseModel):
    """HTTP 200 · UTF-8 JSON · 64KB 이하. evidence는 앞 5개만 채점."""

    answer: str = Field(min_length=1)
    evidence: list[Evidence] = Field(default_factory=list)
    abstained: bool = False
    retrieved_chunk_ids: list[str] = Field(default_factory=list, max_length=20)
    usage: Usage


RUNNER_EVIDENCE_LIMIT = 5  # 공식 채점은 evidence 앞 5개만 본다 (Team Agent API 규격 v2 7절)


def runner_citations[C: _PageCitable](citations: Sequence[C], limit: int = RUNNER_EVIDENCE_LIMIT) -> list[C]:
    """Runner로 보낼 근거: 인용 순서대로 문서·쪽(document_id, pdf_page)이 처음 나온 것만 limit개까지.

    채점 칸은 문서·쪽 단위라 같은 쪽 청크가 두 번 들어가면 다른 필요한 쪽이 5칸 밖으로 밀린다.
    Citation과 Chunk 모두 받는다 (document_id·pdf_page만 본다).
    """
    chosen: list[C] = []
    seen: set[tuple[str, int | None]] = set()
    for cited in citations:
        page = (cited.document_id, cited.pdf_page)
        if page in seen:
            continue
        seen.add(page)
        chosen.append(cited)
        if len(chosen) >= limit:
            break
    return chosen

# ---------------------------------------------------------------- Day 5 내부 계약 후보 (운영 미연결)
class RequirementSource(BaseModel):
    """요구사항별 출처 제약. 질문에서 추출한 조건이며 확인된 사실이 아니다."""

    model_config = ConfigDict(extra="forbid")

    requirement_id: str = Field(min_length=1)
    source_kind: Literal["manual", "qsg", "brochure"] | None = None
    source_policy: Literal["any", "explicit", "unresolved"]
    allowed_document_ids: list[str] | None = None
    requested_unit: str | None = None

    @model_validator(mode="after")
    def validate_scope(self) -> RequirementSource:
        if not self.requirement_id.strip():
            raise ValueError("requirement_id must not be blank")
        if self.source_policy == "explicit":
            if self.source_kind is None or self.allowed_document_ids is None:
                raise ValueError("explicit source must be resolved to a document list")
            prefix = {"manual": "MAN-", "qsg": "QSG-", "brochure": "BRO-"}[self.source_kind]
            if any(not doc.startswith(prefix) or not doc[len(prefix):].strip()
                   for doc in self.allowed_document_ids):
                raise ValueError("explicit source kind and document ID mismatch")
        elif self.source_policy == "unresolved":
            if self.allowed_document_ids is not None:
                raise ValueError("unresolved source cannot authorize documents")
        elif self.source_kind is not None:
            raise ValueError("any source cannot specify a source kind")
        ids = self.allowed_document_ids
        if ids is not None and (len(ids) != len(set(ids)) or any(not x.strip() for x in ids)):
            raise ValueError("invalid document list")
        return self


class RequirementEvidence(BaseModel):
    """요구사항 하나의 특정 단계 근거 상태. complete는 정답 보증이 아니다."""

    model_config = ConfigDict(extra="forbid")

    requirement_id: str = Field(min_length=1)
    stage: Literal["search", "context"]
    state: Literal["complete", "partial", "missing", "not_applicable", "not_ready", "unresolved"]
    candidate_chunk_ids: list[str] = Field(default_factory=list)
    required_chunk_ids: list[str] = Field(default_factory=list)
    available_chunk_ids: list[str] = Field(default_factory=list)
    matched_record_ids: list[str] = Field(default_factory=list)
    missing_facets: list[str] = Field(default_factory=list)
    reason: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_coverage(self) -> RequirementEvidence:
        if not self.requirement_id.strip() or not self.reason.strip():
            raise ValueError("requirement_id and reason must not be blank")
        for ids in (self.candidate_chunk_ids, self.required_chunk_ids,
                    self.available_chunk_ids, self.matched_record_ids, self.missing_facets):
            if len(ids) != len(set(ids)) or any(not x.strip() for x in ids):
                raise ValueError("duplicate or blank evidence entries")
        available = set(self.available_chunk_ids)
        required = set(self.required_chunk_ids)
        if not available <= set(self.candidate_chunk_ids):
            raise ValueError("available evidence must come from authorized candidates")
        if self.state == "complete":
            if not required or not required <= available or self.missing_facets:
                raise ValueError("complete requires every verified required chunk and no missing facet")
        if self.state == "partial" and (not available or not self.missing_facets):
            raise ValueError("partial requires available evidence and missing facets")
        if self.state == "missing" and available:
            raise ValueError("missing requires empty available_chunk_ids")
        if self.state == "unresolved" and available:
            raise ValueError("unresolved requires empty available_chunk_ids")
        if self.state in {"not_applicable", "not_ready"} and available:
            raise ValueError("unavailable source cannot supply available evidence")
        return self
