"""C · LLM 재정렬 테스트. fixture 청크 + 가짜 임베딩 + 가짜 LLM (API 비용 0)."""
from __future__ import annotations

import json
import time

import httpx
import pytest
from openai import OpenAI

from src.common import config
from src.retrieval import rerank
from src.retrieval.base import search_with
from src.retrieval.rerank import LlmReply, RerankFailed, build_prompt, openai_llm, order, parse_scores
from src.retrieval.run_search import DEFAULT_METHODS, run
from tests.test_retrieve import env  # noqa: F401  (모듈 fixture 재사용)
from tests.test_search_log import QS, read


class FakeLlm:
    """프롬프트의 후보 번호를 읽어, 지정한 chunk_id에 높은 점수를 주는 가짜 gpt-6-luna. 호출·토큰을 센다."""

    def __init__(self, favorite: dict[str, float] | None = None, reply: str | None = None, fail: Exception | None = None):
        self.favorite = favorite or {}
        self.reply, self.fail = reply, fail
        self.calls, self.prompts = 0, []

    def __call__(self, prompt: str) -> LlmReply:
        self.calls += 1
        self.prompts.append(prompt)
        if self.fail:
            raise self.fail
        if self.reply is not None:
            return LlmReply(self.reply, 111, 7)
        scores = {}
        for line in prompt.splitlines():
            if line.startswith("[") and "] (PDF" in line:
                n = int(line[1:line.index("]")])
                page = int(line.split("PDF ")[1].split("쪽")[0])
                scores[str(n)] = next((s for key, s in self.favorite.items() if f"p{page}#" in key), 1)
        return LlmReply(json.dumps({"scores": scores}), 500, 40)


def C(env, q, llm, **kw):  # noqa: F811
    kw.setdefault("models", None)
    return search_with(q, method="C_rerank", k=20, llm_fn=llm, **kw, **env)


def B(env, q):  # noqa: F811
    return search_with(q, method="B_hybrid", k=20, models=None, **env)


def ids(outcome):
    return [c.chunk_id for c in outcome.result.candidates]


# --- 응답 해석 ---
@pytest.mark.parametrize("text", [
    '{"scores": {"1": 7, "2": 0, "3": 10}}',
    '```json\n{"scores": {"1": 7, "2": 0, "3": 10}}\n```',
    '설명입니다 {"scores": {"1": 7, "2": 0, "3": 10}} 끝',
    '{"scores": [{"id": 1, "score": 7}, {"id": 2, "score": 0}, {"id": 3, "score": 10}]}',
    '{"1": 7, "2": 0, "3": 10}',
])
def test_parse_scores_formats(text):
    assert parse_scores(text, 3) == {1: 7.0, 2: 0.0, 3: 10.0}


def test_parse_scores_clamps_and_ignores_bad_entries():
    assert parse_scores('{"scores": {"1": 99, "2": -3, "9": 5, "x": 1, "3": true, "4": "8"}}', 4) == \
        {1: 10.0, 2: 0.0, 4: 8.0}


@pytest.mark.parametrize("text", ["", "점수를 매길 수 없습니다", "{broken", "[1, 2]"])
def test_parse_scores_unreadable(text):
    assert parse_scores(text, 3) == {}


def test_order_ties_keep_b_rank_and_unscored_go_last():
    hits = [("a", 0.3), ("b", 0.2), ("c", 0.1), ("d", 0.05)]
    assert order(hits, {"c": 9, "b": 5, "a": 5}) == [("c", 9), ("a", 5), ("b", 5), ("d", -1.0)]


# --- 프롬프트 ---
def test_prompt_has_question_models_candidates_and_is_truncated(env, monkeypatch):  # noqa: F811
    monkeypatch.setitem(config.RETRIEVAL["C_rerank"], "max_chars_per_candidate", 20)
    store = env["store"]
    cids = ["MAN-LASER-CVL2508#p625#01", "MAN-LASER-CVL2508#p625#02"]
    p = build_prompt("MFC-L2885DW 자동 양면 송신", ["MFC-L2885DW"], cids, store)
    assert "MFC-L2885DW 자동 양면 송신" in p and "대상 모델: MFC-L2885DW" in p
    assert "[1] (PDF 625쪽" in p and "[2] (PDF 625쪽" in p and "[3]" not in p
    assert "[적용 모델: MFC-L2805DW, MFC-L2885DW]" in p
    body = p.split("[1] (PDF 625쪽")[1].split("\n")[1]
    assert len(body) <= 20


def test_official_model_only(monkeypatch):
    assert rerank.llm_model() == "gpt-6-luna"
    monkeypatch.setitem(config.RETRIEVAL["C_rerank"], "llm_model", "gpt-4o")
    with pytest.raises(ValueError, match="공식"):
        rerank.llm_model()


# --- C 검색 ---
def test_rerank_moves_best_chunk_up_and_records_before(env):  # noqa: F811
    q = "MFC-L2805DW 팩스 사양"
    b = ids(B(env, q))
    target = b[-1]  # B에서 가장 아래 후보
    assert len(b) > 1 and sum(f"p{target.split('#p')[1].split('#')[0]}#" in x for x in b) == 1  # 같은 쪽 후보 없음
    llm = FakeLlm({target: 10})
    out = C(env, q, llm)
    first = out.result.candidates[0]
    assert first.chunk_id == target and first.score == 10
    assert first.before_rank == b.index(target) + 1
    assert out.result.method == "C_rerank" and out.rerank["fallback"] is None
    assert sorted(ids(out)) == sorted(b)  # 후보 집합은 그대로, 순서만 바뀜
    assert llm.calls == 1


def test_rerank_reports_real_usage(env):  # noqa: F811
    out = C(env, "DCP-T830DW 용지 걸림", FakeLlm())
    assert out.llm_usage.as_dict() == {"model": "gpt-6-luna", "input_tokens": 500, "output_tokens": 40,
                                       "total_tokens": 540, "calls": 1}


def test_model_filter_kept_after_rerank(env):  # noqa: F811
    """LLM이 다른 모델 청크를 좋아해도 필터 밖 청크는 후보에 없으므로 나올 수 없다."""
    out = C(env, "MFC-L2805DW 자동 양면 송신", FakeLlm({"MAN-LASER-CVL2508#p625#01": 10}))
    assert "MAN-LASER-CVL2508#p625#01" not in ids(out)
    assert all("MFC-L2805DW" in env["store"].get(c).applicable_models for c in ids(out))


def test_comparison_question_one_call_and_both_models(env):  # noqa: F811
    llm = FakeLlm({"MAN-LASER-CVL2508#p622#04": 10, "MAN-LASER-CVL2508#p622#03": 9})
    out = C(env, "MFC-L2805DW랑 MFC-L2885DW LCD 화면 차이", llm)
    assert llm.calls == 1
    top2 = set(ids(out)[:2])
    assert top2 == {"MAN-LASER-CVL2508#p622#03", "MAN-LASER-CVL2508#p622#04"}
    assert len(set(ids(out))) == len(ids(out))


@pytest.mark.parametrize("reason", ["timeout", "api_error:APIConnectionError"])
def test_llm_failure_falls_back_to_b(env, reason):  # noqa: F811
    q = "DCP-T830DW 용지 걸림"
    out = C(env, q, FakeLlm(fail=RerankFailed(reason)))
    assert ids(out) == ids(B(env, q))  # B 순서 그대로
    assert out.rerank["fallback"] == reason
    assert out.llm_usage.total_tokens == 0
    assert all(c.before_rank == c.rank for c in out.result.candidates)


def test_unreadable_reply_falls_back_but_counts_tokens(env):  # noqa: F811
    """응답을 해석 못 해도 실제로 쓴 토큰은 usage에 남긴다 (추정·누락 금지)."""
    q = "DCP-T830DW 용지 걸림"
    out = C(env, q, FakeLlm(reply="죄송합니다"))
    assert ids(out) == ids(B(env, q))
    assert out.rerank["fallback"] == "parse_error"
    assert out.llm_usage.total_tokens == 118 and out.llm_usage.calls == 1


def test_b_hybrid_never_calls_llm(env):  # noqa: F811
    llm = FakeLlm()
    out = search_with("DCP-T830DW 용지 걸림", method="B_hybrid", k=20, models=None, llm_fn=llm, **env)
    assert llm.calls == 0 and out.llm_usage.total_tokens == 0 and out.rerank is None
    assert all(c.before_rank is None for c in out.result.candidates)


def test_empty_query_no_llm_call(env):  # noqa: F811
    llm = FakeLlm()
    out = C(env, "   ", llm)
    assert out.result.candidates == [] and llm.calls == 0


# --- 실제 SDK 호출부 (httpx 가짜 전송, API 호출 없음) ---
def sdk_client(handler):
    return OpenAI(api_key="test-not-real", max_retries=0, timeout=2.0,
                  http_client=httpx.Client(transport=httpx.MockTransport(handler)))


def chat_body(content, usage=True):
    body = {"id": "x", "object": "chat.completion", "created": 0, "model": "gpt-6-luna",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": content}}]}
    if usage:
        body["usage"] = {"prompt_tokens": 321, "completion_tokens": 12, "total_tokens": 333}
    return body


def test_openai_llm_uses_official_model_and_sdk_tokens():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json=chat_body('{"scores": {"1": 3}}'))

    r = openai_llm("프롬프트", client=sdk_client(handler))
    assert seen["model"] == "gpt-6-luna"
    assert "temperature" not in seen  # gpt-6-luna는 기본값만 허용 (0을 보내면 400, 11/22 실호출 확인)
    assert seen["max_completion_tokens"] == 2000
    assert (r.input_tokens, r.output_tokens) == (321, 12)


def test_temperature_sent_only_when_configured(monkeypatch):
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json=chat_body("{}"))

    monkeypatch.setitem(config.RETRIEVAL["C_rerank"], "temperature", 0.2)
    openai_llm("프롬프트", client=sdk_client(handler))
    assert seen["temperature"] == 0.2


def test_rerank_time_budget():
    """질문 임베딩 최악 + 재정렬 타임아웃이 60초의 절반 남짓 안에 들어야 생성 시간이 남는다."""
    from src.retrieval.embedding import client_settings

    t, r = client_settings("query")
    worst_embed = t * (1 + r) + 1
    c = config.RETRIEVAL["C_rerank"]
    assert c["max_retries"] == 0
    assert worst_embed + c["timeout_s"] <= 35


def test_openai_llm_timeout_is_fast_rerank_failure():
    def slow(request):
        raise httpx.ReadTimeout("timed out", request=request)

    t0 = time.perf_counter()
    with pytest.raises(RerankFailed) as e:
        openai_llm("프롬프트", client=sdk_client(slow))
    assert e.value.reason == "timeout" and time.perf_counter() - t0 < 5


def test_openai_llm_5xx_is_api_error():
    with pytest.raises(RerankFailed) as e:
        openai_llm("프롬프트", client=sdk_client(lambda r: httpx.Response(503, json={"error": {"message": "x"}})))
    assert e.value.reason.startswith("api_error:")


def test_openai_llm_without_usage_is_failure_not_zero():
    with pytest.raises(RerankFailed) as e:
        openai_llm("프롬프트", client=sdk_client(lambda r: httpx.Response(200, json=chat_body("{}", usage=False))))
    assert e.value.reason == "no_usage"


# --- 실험 로그 ---
def test_run_search_logs_rerank_usage_and_before(env, tmp_path):  # noqa: F811
    out = tmp_path / "r.jsonl"
    llm = FakeLlm({"MAN-INKJET-CVT830#p321#": 10})
    s = run(QS[:1], ["C_rerank"], lambda q, m: C(env, q, llm), env["store"], out)[0]
    row = read(out)[0]
    assert row["method"] == "C_rerank" and row["llm_usage"]["total_tokens"] == 540
    assert row["rerank"]["fallback"] is None and row["rerank"]["prompt_version"] == "rerank_v1"
    assert "before" not in row["rerank"]
    assert all("before_score" in c and c["before_rank"] for c in row["candidates"])
    assert row["gold_rank"] == 1 and row["gold_rank_before"] is not None
    assert row["config"]["retrieval"]["llm_model"] == "gpt-6-luna"
    assert s["llm_tokens"] == 540 and s["rerank_fallbacks"] == []
    assert "[fixture]" not in out.read_text(encoding="utf-8")


def test_run_search_default_excludes_c():
    assert "C_rerank" not in DEFAULT_METHODS
