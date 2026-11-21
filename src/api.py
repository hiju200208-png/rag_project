"""공식 Runner 엔드포인트. 내부 JSON(AgentResult) → answer · evidence · abstained 변환.

실행: uvicorn src.api:app --port 8000
"""
from __future__ import annotations

from fastapi import FastAPI

from src.common.schemas import ABSTAIN_STATUSES, AgentResult, Evidence, InvokeRequest, InvokeResponse

app = FastAPI(title="Brother RAG Agent")


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


def to_runner(r: AgentResult) -> InvokeResponse:
    abstained = r.status in ABSTAIN_STATUSES
    evidence = [] if abstained else [
        Evidence(document_id=c.document_id, pdf_page=c.pdf_page, title=c.document_title,
                 section=c.section, url=c.source_url)
        for c in r.citations
    ]
    return InvokeResponse(
        answer=r.answer or "제공된 설명서에서 이 정보를 확인할 수 없어요.",
        evidence=evidence,
        abstained=abstained,
        retrieved_chunk_ids=r.retrieved_chunk_ids[:20],
    )


@app.post("/agent/invoke")
def invoke(req: InvokeRequest) -> InvokeResponse:
    from src.generation.answer import answer

    # 평가 모드: 되묻지 않는다. 모델은 질문 문장에서만 찾는다.
    return to_runner(answer(req.question))
