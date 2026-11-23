import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from src import api
from src.common.schemas import AgentResult, Citation, Metrics, Status, Usage


def answered():
    return AgentResult(
        status=Status.ANSWERED,
        answer="공식 근거가 있는 답변",
        citations=[
            Citation(
                id="c1",
                chunk_id="MAN-LASER-CVL2508#p622#02",
                document_id="MAN-LASER-CVL2508",
                pdf_page=622,
            )
        ],
        retrieved_chunk_ids=["MAN-LASER-CVL2508#p622#02"],
        metrics=Metrics(input_tokens=20, output_tokens=7),
    )


def test_runner_response_has_required_usage():
    response = api.to_runner(answered())
    assert response.abstained is False
    assert response.evidence[0].pdf_page == 622
    assert response.usage.model == "gpt-6-luna"
    assert response.usage.embedding_model == "text-embedding-3-small"
    assert response.usage.cache_hit is False
    assert response.usage.total_tokens == 27


def test_abstention_is_explicit_and_has_no_evidence():
    result = answered().model_copy(
        update={
            "status": Status.INSUFFICIENT_EVIDENCE,
            "answer": "공식 설명서에서 확인할 수 없습니다.",
        }
    )
    response = api.to_runner(result)
    assert response.abstained is True
    assert response.evidence == []


def test_invoke_returns_normal_response_for_insufficient_evidence(monkeypatch):
    from src.generation import answer as answer_module

    monkeypatch.setattr(
        answer_module,
        "answer",
        lambda question: AgentResult(
            status=Status.INSUFFICIENT_EVIDENCE,
            answer="제공된 공식 설명서에서는 질문에 답할 근거를 확인할 수 없습니다.",
            retrieved_chunk_ids=["MAN-LASER-CVL2508#p622#02"],
            metrics=Metrics(input_tokens=20, output_tokens=7),
        ),
    )

    response = api.invoke(SimpleRequest("MFC-L2805DW의 누적 국내 판매량은 몇 대입니까?"))

    assert response.abstained is True
    assert response.evidence == []
    assert response.usage.total_tokens == 27


def test_health_is_json_object_with_commit(monkeypatch):
    api.git_short_sha.cache_clear()
    monkeypatch.setenv("GIT_COMMIT_SHA", "abcdef123456")
    assert api.health() == {"status": "ok", "commit": "abcdef1"}
    api.git_short_sha.cache_clear()


def test_usage_total_must_match_parts():
    with pytest.raises(ValidationError):
        Usage(input_tokens=2, output_tokens=3, total_tokens=4)


def test_error_status_becomes_http_error(monkeypatch):
    from src.generation import answer as answer_module

    monkeypatch.setattr(
        answer_module,
        "answer",
        lambda question: AgentResult(
            status=Status.RETRIEVAL_ERROR,
            answer="검색 오류",
            failed_stage="retrieval",
        ),
    )
    with pytest.raises(HTTPException) as exc:
        api.invoke(SimpleRequest("질문"))
    assert exc.value.status_code == 500


class SimpleRequest:
    def __init__(self, question):
        self.question = question
