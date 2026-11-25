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


def test_runner_usage_reports_real_cache_hit():
    result = answered().model_copy(update={
        "metrics": Metrics(cache="hit", input_tokens=0, output_tokens=0),
    })

    response = api.to_runner(result)

    assert response.usage.cache_hit is True
    assert response.usage.total_tokens == 0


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


def test_grounding_failure_becomes_abstention_not_http_error(monkeypatch):
    """근거 검증 실패는 장애가 아니라 보류: 200, abstained=true, evidence=[], 사용한 토큰은 그대로 보고."""
    from src.generation import answer as answer_module

    failed = answered().model_copy(update={
        "status": Status.GENERATION_ERROR,
        "answer": "답변 생성 단계에서 근거 검증에 실패했습니다.",
        "failed_stage": "generation",
        "error": answer_module.GROUNDING_FAILURE_PREFIX + "교정 답변도 근거 검증을 통과하지 못했습니다",
    })
    monkeypatch.setattr(answer_module, "answer", lambda question: failed)
    response = api.invoke(SimpleRequest("질문"))
    assert response.abstained is True
    assert response.evidence == []
    assert "근거를 확인할 수 없습니다" in response.answer
    assert response.usage.total_tokens == 27


def test_llm_generation_error_still_http_500(monkeypatch):
    from src.generation import answer as answer_module

    monkeypatch.setattr(
        answer_module,
        "answer",
        lambda question: AgentResult(
            status=Status.GENERATION_ERROR,
            answer="답변 생성 단계에서 오류가 발생했습니다.",
            failed_stage="generation",
            error="APIConnectionError: connection reset",
        ),
    )
    with pytest.raises(HTTPException) as exc:
        api.invoke(SimpleRequest("질문"))
    assert exc.value.status_code == 500


def test_rerank_api_limit_error_is_http_500_and_logged(monkeypatch):
    from src.common.errors import RetrievalError
    from src.generation import answer as answer_module
    from src.retrieval import base

    error = "재정렬 LLM 호출 실패: api_error:RateLimitError (status=429 provider_request_id=req-test-123)"
    monkeypatch.setattr(base, "retrieve_detailed", lambda *a, **k: (_ for _ in ()).throw(RetrievalError(error)))
    monkeypatch.setattr(answer_module, "_call_llm", lambda prompt: pytest.fail("생성 LLM을 호출하면 안 됩니다"))
    logged = []
    monkeypatch.setattr(api, "_log_request", lambda req, result, code, *rest: logged.append((result, code)))

    with pytest.raises(HTTPException) as exc:
        api.invoke(SimpleRequest("MFC-L2885DW의 사양은?"))

    assert exc.value.status_code == 500
    assert logged[0][1] == 500
    assert logged[0][0].error == error


def test_generation_incomplete_becomes_abstention_not_http_error(monkeypatch):
    """재생성까지 빈 답이면 장애가 아니라 보류: 200, abstained=true, 사용한 토큰은 그대로 보고."""
    from src.generation import answer as answer_module

    failed = answered().model_copy(update={
        "status": Status.GENERATION_ERROR,
        "answer": "답변 생성 단계에서 답변 본문을 만들지 못했습니다.",
        "failed_stage": "generation",
        "error": answer_module.GENERATION_INCOMPLETE_PREFIX + "간결 지시로 재생성한 답변도 비어 있습니다",
    })
    monkeypatch.setattr(answer_module, "answer", lambda question: failed)
    response = api.invoke(SimpleRequest("질문"))
    assert response.abstained is True
    assert response.evidence == []
    assert "근거를 확인할 수 없습니다" in response.answer
    assert response.usage.total_tokens == 27


@pytest.mark.parametrize("question", ["", "   "])
def test_blank_question_returns_abstention_without_search(monkeypatch, question):
    from src.generation import answer as answer_module
    from src.retrieval import base

    monkeypatch.setattr(base, "retrieve", lambda *a, **k: (_ for _ in ()).throw(AssertionError("검색 호출")))
    monkeypatch.setattr(answer_module, "_call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError("LLM")))
    response = api.invoke(SimpleRequest(question))
    assert response.abstained is True
    assert response.evidence == []
    assert response.usage.total_tokens == 0
