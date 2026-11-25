"""서버 요청 기록(logs/agent.jsonl) 테스트. 질문 원문이 남지 않는지, 기록 실패가 응답을 막지 않는지."""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from src import api
from src.common.schemas import AgentResult, Citation, Metrics, Status
from src.ops import request_log

QUESTION = "MFC-L2805DW의 피크 소비 전력은 얼마입니까?"


class Req:
    def __init__(self, question, request_id="r-1"):
        self.question = question
        self.request_id = request_id


def answered():
    return AgentResult(
        status=Status.ANSWERED,
        answer="약 920 W입니다.",
        requested_models=["MFC-L2805DW"],
        citations=[Citation(id="c1", chunk_id="MAN-LASER-CVL2508#p622#06",
                            document_id="MAN-LASER-CVL2508", pdf_page=622)],
        retrieved_chunk_ids=["MAN-LASER-CVL2508#p622#06"],
        metrics=Metrics(input_tokens=100, output_tokens=20, retry_count=0),
    )


@pytest.fixture
def log_path(tmp_path, monkeypatch):
    path = tmp_path / "logs" / "agent.jsonl"
    monkeypatch.setattr(request_log, "LOG_PATH", path)
    monkeypatch.setattr(api, "git_short_sha", lambda: "abc1234")
    return path


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def patch_answer(monkeypatch, result):
    from src.generation import answer as answer_module

    monkeypatch.setattr(answer_module, "answer", lambda question: result)


def test_answered_request_is_logged_without_question_text(monkeypatch, log_path):
    patch_answer(monkeypatch, answered())
    api.invoke(Req(QUESTION))
    [r] = rows(log_path)
    assert r["http_status"] == 200 and r["status"] == "answered" and r["commit"] == "abc1234"
    assert r["request_id"] == "r-1" and r["evidence"] == [["MAN-LASER-CVL2508", 622]]
    assert r["input_tokens"] == 100 and r["output_tokens"] == 20 and r["latency_ms"] >= 0
    assert r["question_sha"] == request_log.question_fingerprint(QUESTION) and r["question_len"] == len(QUESTION)
    raw = log_path.read_text(encoding="utf-8")
    assert QUESTION not in raw and "920 W" not in raw  # 질문·답변 원문은 남기지 않음


def test_logged_evidence_matches_runner_page_selection(monkeypatch, log_path):
    result = answered()
    pages = [100, 100, 101, 102, 103, 104]
    result.citations = [
        Citation(id=f"c{i}", chunk_id=f"MAN-LASER-CVL2508#p{page}#{i:02d}",
                 document_id="MAN-LASER-CVL2508", pdf_page=page)
        for i, page in enumerate(pages, 1)
    ]
    patch_answer(monkeypatch, result)

    response = api.invoke(Req(QUESTION))
    [record] = rows(log_path)

    assert [item.pdf_page for item in response.evidence] == [100, 101, 102, 103, 104]
    assert record["evidence"] == [[item.document_id, item.pdf_page] for item in response.evidence]


def test_error_request_is_logged_before_http_error(monkeypatch, log_path):
    patch_answer(monkeypatch, AgentResult(status=Status.RETRIEVAL_ERROR, answer="검색 오류",
                                          failed_stage="retrieval", error="index missing"))
    with pytest.raises(HTTPException) as exc:
        api.invoke(Req(QUESTION))
    assert exc.value.status_code == 500
    [r] = rows(log_path)
    assert r["http_status"] == 500 and r["failed_stage"] == "retrieval" and r["error"] == "index missing"


def test_grounding_failure_logged_as_abstention(monkeypatch, log_path):
    from src.generation import answer as answer_module

    failed = answered().model_copy(update={
        "status": Status.GENERATION_ERROR, "failed_stage": "generation",
        "error": answer_module.GROUNDING_FAILURE_PREFIX + "교정 답변도 통과 못 함"})
    patch_answer(monkeypatch, failed)
    response = api.invoke(Req(QUESTION))
    assert response.abstained is True
    [r] = rows(log_path)
    assert r["http_status"] == 200 and r["status"] == "insufficient_evidence"
    assert r["grounding_failure"] is True and r["error"].startswith("grounding_failed: ")


def test_log_write_failure_does_not_break_response(monkeypatch, log_path):
    patch_answer(monkeypatch, answered())
    monkeypatch.setattr(request_log, "LOG_PATH", log_path.parent)  # 디렉터리라 파일로 열 수 없음
    log_path.parent.mkdir(parents=True)
    response = api.invoke(Req(QUESTION))
    assert response.abstained is False


def test_long_error_is_truncated():
    r = request_log.build_record(question="q", request_id=None, commit="x", http_status=500,
                                 result=AgentResult(status=Status.GENERATION_ERROR, error="e" * 1000),
                                 grounding_failure=False, latency_ms=1.0)
    assert len(r["error"]) == request_log.ERROR_CHARS


def test_summary_counts(tmp_path):
    path = tmp_path / "agent.jsonl"
    base = {"ts": "2026-11-24T10:00:00+09:00", "commit": "abc1234", "input_tokens": 10, "output_tokens": 5,
            "retry_count": 0}
    lines = [
        {**base, "http_status": 200, "status": "answered", "latency_ms": 1000.0},
        {**base, "http_status": 200, "status": "insufficient_evidence", "grounding_failure": True,
         "latency_ms": 3000.0, "retry_count": 1},
        {**base, "http_status": 500, "status": "retrieval_error", "failed_stage": "retrieval",
         "error": "index missing", "latency_ms": 200.0},
    ]
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n{broken", encoding="utf-8")
    s = request_log.summarize(request_log.load(path))
    assert s["requests"] == 3 and s["http_status"] == {"200": 2, "500": 1}
    assert s["grounding_failure_abstained"] == 1 and s["retry_count_total"] == 1
    assert s["latency_ms"]["max"] == 3000.0 and s["tokens_per_request"] == 15.0
