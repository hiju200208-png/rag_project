"""질문 임베딩의 시간 예산 테스트 (PR #5 리뷰 P0-1). httpx 가짜 전송으로 503·타임아웃을 흉내 내 API를 부르지 않는다."""
from __future__ import annotations

import time

import httpx
import pytest

from src.common import config
from src.common.errors import RetrievalError
from src.retrieval.embedding import client_settings, embed_with, make_client

OFFICIAL_TIMEOUT_S = 60


@pytest.fixture(autouse=True)
def fake_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-not-a-real-key")  # .env보다 먼저 설정 → 실제 키를 쓰지 않음


def client_with(handler, purpose="query"):
    calls = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    return make_client(purpose, http_client=httpx.Client(transport=httpx.MockTransport(wrapped))), calls


def test_query_budget_leaves_time_for_generation():
    """질문 임베딩 최악 시간(타임아웃 × 시도 수 + 재시도 대기)이 60초의 절반을 넘지 않아야 한다."""
    timeout, retries = client_settings("query")
    worst = timeout * (1 + retries) + 2 * retries  # SDK 재시도 대기는 짧은 경우 1초 안팎, 넉넉히 2초
    assert worst <= OFFICIAL_TIMEOUT_S / 2


def test_query_and_build_policies_are_separate():
    assert client_settings("query") != client_settings("build")
    assert client_settings("query")[0] < client_settings("build")[0]
    with pytest.raises(ValueError):
        client_settings("other")


def test_503_retries_once_then_retrieval_error():
    client, calls = client_with(lambda r: httpx.Response(503, json={"error": {"message": "overloaded"}}))
    t0 = time.perf_counter()
    with pytest.raises(RetrievalError, match="임베딩 API 실패"):
        embed_with(client, ["질문"])
    assert len(calls) == 1 + config.EMBEDDING["query_max_retries"]
    assert time.perf_counter() - t0 < 10


def test_timeout_is_retrieval_error_not_hang():
    def slow(request):
        raise httpx.ReadTimeout("timed out", request=request)

    client, calls = client_with(slow)
    t0 = time.perf_counter()
    with pytest.raises(RetrievalError, match="Timeout"):
        embed_with(client, ["질문"])
    assert len(calls) == 1 + config.EMBEDDING["query_max_retries"]
    assert time.perf_counter() - t0 < 10


def test_400_is_not_retried():
    client, calls = client_with(lambda r: httpx.Response(400, json={"error": {"message": "bad"}}))
    with pytest.raises(RetrievalError):
        embed_with(client, ["질문"])
    assert len(calls) == 1


def test_success_returns_vectors_in_input_order():
    body = {"object": "list", "model": "text-embedding-3-small",
            "data": [{"object": "embedding", "index": 1, "embedding": [0.0, 1.0]},
                     {"object": "embedding", "index": 0, "embedding": [1.0, 0.0]}],
            "usage": {"prompt_tokens": 2, "total_tokens": 2}}
    client, _ = client_with(lambda r: httpx.Response(200, json=body))
    assert embed_with(client, ["a", "b"]) == [[1.0, 0.0], [0.0, 1.0]]


def test_missing_key_is_retrieval_error(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: False)
    with pytest.raises(RetrievalError, match="OPENAI_API_KEY"):
        make_client("query")
