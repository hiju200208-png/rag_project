"""공식 Runner 엔드포인트. 내부 JSON(AgentResult) → answer · evidence · abstained 변환.

실행: uvicorn src.api:app --port 8000
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from functools import lru_cache

from fastapi import FastAPI, HTTPException

from src.common import usage_audit
from src.common.config import EMBEDDING, GENERATION, ROOT
from src.common.schemas import (
    ABSTAIN_STATUSES,
    ERROR_STATUSES,
    AgentResult,
    Evidence,
    InvokeRequest,
    InvokeResponse,
    Status,
    Usage,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    from src.retrieval.runtime import warmup

    warmup()
    yield


app = FastAPI(title="Brother RAG Agent", lifespan=lifespan)


@lru_cache(maxsize=1)
def git_short_sha() -> str:
    configured = os.environ.get("GIT_COMMIT_SHA")
    if configured:
        return configured[:7]
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            check=True,
            capture_output=True,
            cwd=ROOT,
            text=True,
            timeout=2,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("실행 커밋 SHA를 확인할 수 없습니다") from exc


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "commit": git_short_sha()}


def to_runner(r: AgentResult) -> InvokeResponse:
    abstained = r.status in ABSTAIN_STATUSES
    evidence = []
    if not abstained:
        seen_pages = set()
        for c in r.citations:
            page = (c.document_id, c.pdf_page)
            if page in seen_pages:
                continue
            seen_pages.add(page)
            evidence.append(
                Evidence(document_id=c.document_id, pdf_page=c.pdf_page, title=c.document_title,
                         section=c.section, url=c.source_url)
            )
            if len(evidence) == 5:
                break
    usage = Usage(
        model=GENERATION["model"],
        embedding_model=EMBEDDING["model"],
        cache_hit=r.metrics.cache == "hit",
        input_tokens=r.metrics.input_tokens,
        output_tokens=r.metrics.output_tokens,
        total_tokens=r.metrics.input_tokens + r.metrics.output_tokens,
    )
    return InvokeResponse(
        answer=r.answer or "제공된 설명서에서 이 정보를 확인할 수 없어요.",
        evidence=evidence,
        abstained=abstained,
        retrieved_chunk_ids=r.retrieved_chunk_ids[:20],
        usage=usage,
    )


@app.post("/agent/invoke")
def invoke(req: InvokeRequest) -> InvokeResponse:
    # 평가 모드: 되묻지 않는다. 모델은 질문 문장에서만 찾는다.
    from src.generation.answer import answer, is_abstainable_failure, is_grounding_failure
    from src.ops import request_log
    from src.retrieval import telemetry

    started = time.perf_counter()
    with (
        usage_audit.capture(
            getattr(req, "request_id", None), path=request_log.LOG_PATH.with_name("usage_audit.jsonl")
        ) as audit,
        telemetry.capture() as trace,
    ):
        result = answer(req.question)
        audit.reconcile(result.metrics.input_tokens, result.metrics.output_tokens)
    grounding_failure = is_grounding_failure(result)
    if is_abstainable_failure(result):
        # 근거로 입증하지 못한 답·재생성까지 빈 답은 장애(500)가 아니라 보류다. 사용한 토큰은 그대로 보고한다.
        # RateLimit·연결 실패 같은 다른 LLM 장애는 아래에서 그대로 500 (Runner 재시도 대상).
        result = result.model_copy(update={
            "status": Status.INSUFFICIENT_EVIDENCE,
            "answer": "제공된 공식 설명서에서는 질문에 답할 근거를 확인할 수 없습니다.",
            "citations": [],
        })
    if result.status in ERROR_STATUSES:
        code = 504 if result.status == Status.TIMEOUT else 500
        _log_request(req, result, code, grounding_failure, started, trace.snapshot(), audit.invocation_id)
        raise HTTPException(status_code=code, detail=result.status.value)
    response = to_runner(result)
    _log_request(req, result, 200, grounding_failure, started, trace.snapshot(), audit.invocation_id,
                 evidence=response.evidence)
    return response


def _log_request(req: InvokeRequest, result: AgentResult, http_status: int, grounding_failure: bool,
                 started: float, retrieval_trace: dict | None = None, usage_audit_id: str | None = None,
                 evidence: list[Evidence] | None = None) -> None:
    """요청 한 줄 기록 (logs/agent.jsonl). 질문 원문은 남기지 않는다. 실패해도 응답에 영향 없음."""
    from src.ops import request_log

    try:
        commit = git_short_sha()
    except RuntimeError:
        commit = "unknown"
    try:
        request_log.write_record(request_log.build_record(
            question=req.question, request_id=req.request_id, commit=commit, http_status=http_status,
            result=result, grounding_failure=grounding_failure,
            latency_ms=(time.perf_counter() - started) * 1000, retrieval_trace=retrieval_trace,
            usage_audit_id=usage_audit_id, evidence=evidence))
    except Exception as e:  # noqa: BLE001 - 기록 실패가 Runner 응답을 막으면 안 된다
        print(f"[request_log] 기록 실패: {type(e).__name__}: {e}", file=sys.stderr)
