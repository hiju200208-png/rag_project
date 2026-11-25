"""C · LLM 재정렬 테스트. fixture 청크 + 가짜 임베딩 + 가짜 LLM (API 비용 0)."""
from __future__ import annotations

import json
import time

import httpx
import pytest
from openai import OpenAI

from src.common import config
from src.common.errors import RetrievalError
from src.common.schemas import GoldEvidence
from src.retrieval import rerank
from src.retrieval.base import search_with
from src.retrieval.rerank import (
    LlmReply,
    RerankFailed,
    ScoreError,
    build_prompt,
    excerpt,
    openai_llm,
    order,
    parse_scores,
)
from src.retrieval.run_search import DEFAULT_METHODS, run
from src.retrieval.search_log import make_record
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


@pytest.fixture
def rerank_all(monkeypatch):
    """비교 질문 재정렬 동작 자체를 보는 테스트용: single_model_only를 끈다 (운영 기본값은 켬)."""
    monkeypatch.setitem(config.RETRIEVAL["C_rerank"], "single_model_only", False)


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


def test_parse_scores_accepts_boundaries_and_floats():
    assert parse_scores('{"scores": {"1": 0, "2": 10, "3": 7.5}}', 3) == {1: 0.0, 2: 10.0, 3: 7.5}


# --- D1: 믿을 수 없는 응답은 재정렬하지 않는다 (ScoreError → B 복귀) ---
@pytest.mark.parametrize(("text", "reason", "detail"), [
    # 유한하지 않은 값 (이전에는 NaN·Infinity가 10점으로 바뀌어 1위가 됐다)
    ('{"scores": {"1": NaN, "2": 3, "3": 1}}', "invalid_scores", "유한한 수가 아닌 값: NaN"),
    ('{"scores": {"1": Infinity, "2": 3, "3": 1}}', "invalid_scores", "Infinity"),
    ('{"scores": {"1": -Infinity, "2": 3, "3": 1}}', "invalid_scores", "-Infinity"),
    # 중복 번호 (이전에는 마지막 값을 조용히 사용)
    ('{"scores": {"1": 2, "1": 9, "2": 3, "3": 1}}', "invalid_scores", "두 번 이상"),
    ('{"scores": [{"id": 1, "score": 2}, {"id": 1, "score": 9}, {"id": 2, "score": 0}, {"id": 3, "score": 0}]}',
     "invalid_scores", "두 번 이상"),
    # 숫자가 아닌 점수 / 범위 밖 (이전에는 무시하거나 0~10으로 잘라 사용)
    ('{"scores": {"1": "9", "2": 3, "3": 1}}', "invalid_scores", "숫자가 아님"),
    ('{"scores": {"1": true, "2": 3, "3": 1}}', "invalid_scores", "숫자가 아님"),
    ('{"scores": {"1": null, "2": 3, "3": 1}}', "invalid_scores", "숫자가 아님"),
    ('{"scores": {"1": 99, "2": 3, "3": 1}}', "invalid_scores", "0~10 밖"),
    ('{"scores": {"1": -1, "2": 3, "3": 1}}', "invalid_scores", "0~10 밖"),
    # 없는 후보 번호 / 번호가 정수가 아님
    ('{"scores": {"1": 2, "2": 3, "3": 1, "9": 5}}', "invalid_scores", "없는 후보 번호: 9"),
    ('{"scores": {"x": 2, "2": 3, "3": 1}}', "invalid_scores", "정수가 아님"),
    # 누락 (이전에는 점수 1개만 와도 재정렬 적용)
    ('{"scores": {"1": 9}}', "incomplete_scores", "점수 없는 후보 2/3개"),
    ('{"scores": {}}', "incomplete_scores", "3/3"),
    # 구조 오류
    ("", "parse_error", "JSON 객체가 없음"),
    ("점수를 매길 수 없습니다", "parse_error", "JSON 객체가 없음"),
    ("{broken", "parse_error", "JSON 객체가 없음"),
    ('{"scores": "10점"}', "parse_error", "객체·목록이 아님"),
    ('{"scores": [{"id": 1}, {"id": 2, "score": 1}, {"id": 3, "score": 1}]}', "parse_error", "id·score"),
])
def test_parse_scores_rejects_untrustworthy(text, reason, detail):
    with pytest.raises(ScoreError) as e:
        parse_scores(text, 3)
    assert e.value.reason == reason and detail in e.value.detail


@pytest.mark.parametrize(("reply", "reason"), [
    ('{"scores": {"1": NaN}}', "invalid_scores"),
    ('{"scores": {"1": 10}}', "incomplete_scores"),
    ('{"scores": {"1": 10, "1": 0}}', "invalid_scores"),
])
def test_untrustworthy_reply_falls_back_to_b_and_keeps_tokens(env, reply, reason):  # noqa: F811
    """잘못된 응답이 와도 B 순서 그대로, 실제로 쓴 토큰은 기록, 이유·상세 남김."""
    q = "DCP-T830DW 용지 걸림"
    out = C(env, q, FakeLlm(reply=reply))
    assert ids(out) == ids(B(env, q))
    assert out.rerank["fallback"] == reason and out.rerank["fallback_detail"]
    assert out.llm_usage.total_tokens == 118 and out.llm_usage.calls == 1
    assert all(c.before_rank == c.rank for c in out.result.candidates)


def test_nan_cannot_promote_last_candidate(env):  # noqa: F811
    """이전 결함 재현: 마지막 후보에 NaN을 주면 10점으로 바뀌어 1위가 됐다 → 이제 B 순서 유지."""
    q = "DCP-T830DW 용지 걸림"
    b = ids(B(env, q))
    n = len(b)
    scores = ", ".join(f'"{i}": {"NaN" if i == n else 0}' for i in range(1, n + 1))
    out = C(env, q, FakeLlm(reply=f'{{"scores": {{{scores}}}}}'))
    assert ids(out)[0] == b[0] and ids(out)[0] != b[-1]
    assert out.rerank["fallback"] == "invalid_scores"


def test_complete_valid_reply_still_reranks(env):  # noqa: F811
    q = "DCP-T830DW 용지 걸림"
    b = ids(B(env, q))
    n = len(b)
    scores = ", ".join(f'"{i}": {10 if i == n else 0}' for i in range(1, n + 1))
    out = C(env, q, FakeLlm(reply=f'{{"scores": {{{scores}}}}}'))
    assert ids(out)[0] == b[-1] and out.rerank["fallback"] is None and out.rerank["fallback_detail"] is None


def test_order_ties_keep_b_rank_and_unscored_go_last():
    hits = [("a", 0.3), ("b", 0.2), ("c", 0.1), ("d", 0.05)]
    assert order(hits, {"c": 9, "b": 5, "a": 5}) == [("c", 9), ("a", 5), ("b", 5), ("d", -1.0)]


# --- 프롬프트 ---
def test_rerank_skips_when_each_list_has_at_most_one_candidate():
    from src.retrieval.corpus import ChunkStore
    from src.retrieval.rerank import rerank_lists

    lists = [[("a", 0.1)], [], [("b", 0.2)]]

    def llm(_):
        pytest.fail("candidate order cannot change")

    out, outcome = rerank_lists("query", ["A", "B"], lists, ChunkStore([]), llm)
    assert out == lists
    assert outcome.info()["skipped"] == "no_reorderable_candidates"
    assert outcome.usage.calls == outcome.usage.total_tokens == 0
    assert outcome.fallback is None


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


def test_comparison_question_one_call_and_both_models(env, rerank_all):  # noqa: F811
    llm = FakeLlm({"MAN-LASER-CVL2508#p622#04": 10, "MAN-LASER-CVL2508#p622#03": 9})
    out = C(env, "MFC-L2805DW랑 MFC-L2885DW LCD 화면 차이", llm)
    assert llm.calls == 1
    top2 = set(ids(out)[:2])
    assert top2 == {"MAN-LASER-CVL2508#p622#03", "MAN-LASER-CVL2508#p622#04"}
    assert len(set(ids(out))) == len(ids(out))


def _skip_case(env):  # noqa: F811
    llm = FakeLlm({"MAN-LASER-CVL2508#p622#04": 10})
    return llm, C(env, "MFC-L2805DW랑 MFC-L2885DW LCD 화면 차이", llm)


def test_comparison_skips_rerank_by_default(env):  # noqa: F811
    """single_model_only(기본 켬): 비교 질문은 LLM을 부르지 않고 B 순서·B 점수 그대로, 토큰 0."""
    assert config.RETRIEVAL["C_rerank"]["single_model_only"] is True
    llm, out = _skip_case(env)
    b = B(env, "MFC-L2805DW랑 MFC-L2885DW LCD 화면 차이")
    assert llm.calls == 0 and out.llm_usage.total_tokens == 0
    assert [(c.chunk_id, c.score) for c in out.result.candidates] == [(c.chunk_id, c.score) for c in b.result.candidates]
    assert out.result.method == "C_rerank"
    assert out.rerank["skipped"] == "comparison" and out.rerank["fallback"] is None
    assert all(c.before_rank is None for c in out.result.candidates)


@pytest.mark.parametrize(("q", "reason", "count"), [
    ("프린터 용지가 걸렸어요", "no_model", 0),
    ("T830 연결 방법", "no_model", 0),  # 불완전 모델명: 추측하지 않음 (B03)
    ("DCP-T830DWXL 연결 방법", "no_model", 0),  # 존재 불명: 안의 DCP-T830DW로 잘라 인식하지 않음 (B03)
    ("ABC-1234 모델 연결 방법", "no_model", 0),
    ("DCP-T535DW 연결 방법", "no_model", 0),
    ("MFC-L2805DW MFC-L2885DW DCP-T830DW LCD 비교", "comparison", 3),
])
def test_non_single_model_skips_rerank(env, q, reason, count):  # noqa: F811
    llm = FakeLlm()
    out = C(env, q, llm)
    b = B(env, q)
    assert len(out.result.filter_models) == count
    assert llm.calls == 0 and out.llm_usage.total_tokens == 0
    assert out.rerank["skipped"] == reason and out.rerank["fallback"] is None
    assert [(c.chunk_id, c.score) for c in out.result.candidates] == [
        (c.chunk_id, c.score) for c in b.result.candidates]
    assert all(c.before_rank is None for c in out.result.candidates)


def test_unique_short_code_is_single_model_and_reranks(env):  # noqa: F811
    """B03: 축약형 T830DW는 카탈로그에서 유일하면 DCP-T830DW로 확정 → 단일 모델 C. 재정렬 프롬프트에는 정식 코드."""
    llm = FakeLlm()
    out = C(env, "T830DW 연결 방법", llm)
    assert out.result.filter_models == ["DCP-T830DW"]
    assert out.result.query == "T830DW 연결 방법"  # 결과의 질문은 원문 그대로
    assert llm.calls == 1 and out.rerank.get("skipped") is None
    assert "DCP-T830DW 연결 방법" in llm.prompts[0]


def test_repeated_model_still_reranks(env):  # noqa: F811
    q = "MFC-L2805DW 팩스 사양, MFC-L2805DW 기준"
    llm = FakeLlm()
    out = C(env, q, llm)
    assert out.result.filter_models == ["MFC-L2805DW"]
    assert llm.calls == 1 and out.rerank.get("skipped") is None


def test_single_model_question_still_reranked_by_default(env):  # noqa: F811
    q = "MFC-L2805DW 팩스 사양"
    target = ids(B(env, q))[-1]
    llm = FakeLlm({target: 10})
    out = C(env, q, llm)
    assert llm.calls == 1 and ids(out)[0] == target and out.rerank.get("skipped") is None


@pytest.mark.parametrize("reason", [
    "no_api_key", "no_usage", "timeout", "api_error:APIConnectionError",
    "api_error:AuthenticationError", "api_error:RateLimitError",
])
def test_llm_call_failure_is_not_a_normal_b_answer(env, reason):  # noqa: F811
    q = "DCP-T830DW 용지 걸림"
    with pytest.raises(RetrievalError, match="재정렬 LLM 호출 실패") as exc:
        C(env, q, FakeLlm(fail=RerankFailed(reason)))
    assert reason in str(exc.value)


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


def test_openai_llm_rate_limit_keeps_safe_error_metadata():
    with pytest.raises(RerankFailed) as exc:
        openai_llm("프롬프트", client=sdk_client(lambda r: httpx.Response(
            429, headers={"x-request-id": "req-test-123"},
            json={"error": {"message": "quota exceeded"}},
        )))
    assert exc.value.reason == "api_error:RateLimitError"
    assert exc.value.detail == "status=429 provider_request_id=req-test-123"
    assert "quota exceeded" not in exc.value.detail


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


# --- before_rank = B 최종 순위 / gold_rank_before = 재정렬 전 B 결과 기준 (PR #7 리뷰) ---
CMP = "MFC-L2805DW랑 MFC-L2885DW LCD 화면 차이"


def page_of(env, cid):  # noqa: F811
    c = env["store"].get(cid)
    return GoldEvidence(document_id=c.document_id, pdf_page=c.pdf_page)


def B_k(env, q, k):  # noqa: F811
    return search_with(q, method="B_hybrid", k=k, models=None, **env)


def test_comparison_before_rank_is_b_final_rank(env, rerank_all):  # noqa: F811
    """비교 질문: before_rank는 모델별 목록 안의 지역 순위가 아니라 B가 실제로 돌려준 최종 순위."""
    b = ids(B_k(env, CMP, 20))
    out = C(env, CMP, FakeLlm({b[-1]: 10}))
    assert out.result.filter_models == ["MFC-L2805DW", "MFC-L2885DW"]
    for c in out.result.candidates:
        assert c.before_rank == b.index(c.chunk_id) + 1
    # 모델별 목록을 번갈아 섞으므로 지역 순위로는 2번째 모델의 1위도 1이 된다 → 최종 순위로는 1과 2가 각각 하나씩
    assert sorted(c.before_rank for c in out.result.candidates)[:2] == [1, 2]
    assert out.rerank["before"][b[0]]["rank"] == 1 and out.rerank["before"][b[1]]["rank"] == 2


def test_single_model_before_rank_is_b_final_rank(env):  # noqa: F811
    q = "MFC-L2805DW 팩스 사양"
    b = ids(B_k(env, q, 20))
    out = C(env, q, FakeLlm({b[-1]: 10}))
    assert [c.before_rank for c in out.result.candidates] == [b.index(c) + 1 for c in ids(out)]


@pytest.mark.parametrize("q", ["DCP-T830DW 용지 걸림", CMP])
def test_top_k_truncation(env, q, monkeypatch):  # noqa: F811
    """k로 자를 때: C top-k에 B top-k 밖 후보가 올라오면 before_rank > k, B top-k와 같은 집합일 필요 없음."""
    from src.common import config

    # 자르기 로직만 본다: fixture B 순서에 기대는 테스트라 질의 재작성(B 순서를 바꿈)은 끈다
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "query_synonyms", False)
    monkeypatch.setitem(config.RETRIEVAL["C_rerank"], "single_model_only", False)  # 비교 질문 자르기도 본다
    k = 3
    b_full = ids(B_k(env, q, 20))
    b_top = ids(B_k(env, q, k))
    assert b_top == b_full[:k]  # B 결과 앞 k개 = B 최종 순서 앞 k개
    target = b_full[-1]
    assert b_full.index(target) + 1 > k
    out = search_with(q, method="C_rerank", k=k, models=None, llm_fn=FakeLlm({target: 10}), **env)
    assert len(out.result.candidates) == k
    # 단일 질문은 1위, 비교 질문은 모델별로 번갈아 섞으므로 그 모델 차례(1~2위)에 올라온다
    hit = next(c for c in out.result.candidates if c.chunk_id == target)
    assert hit.rank <= len(out.result.filter_models or [None])
    assert hit.before_rank == b_full.index(target) + 1 > k
    for c in out.result.candidates:
        assert c.before_rank == b_full.index(c.chunk_id) + 1
    assert len(out.rerank["before"]) == len(b_full)  # 재정렬 전 B 전체 순서 기록


def test_gold_rank_before_uses_b_result_not_reversed_c(env):  # noqa: F811
    """gold_rank_before = 재정렬 전 B 결과(같은 k개)에서의 정답 순위.
    C가 B top-k 밖 후보를 끌어올려 B 1위를 top-k 밖으로 밀어내도, B 기준 순위(1)가 남아야 한다."""
    q, k = "DCP-T830DW 용지 걸림", 3
    b_full = ids(B_k(env, q, 20))
    target, b_first = b_full[-1], b_full[0]
    llm = FakeLlm({target: 10, **{cid: 0 for cid in b_full[:-1]}})
    out = search_with(q, method="C_rerank", k=k, models=None, llm_fn=llm, **env)

    def rec(gold):
        return make_record(run_id="r", query=q, method="C_rerank", result=out.result, store=env["store"],
                           gold=[gold], answerable=True, rerank=out.rerank, llm_usage=out.llm_usage.as_dict())

    r1 = rec(page_of(env, b_first))  # B 1위 쪽
    assert r1["gold_rank_before"] == 1
    r2 = rec(page_of(env, target))  # B top-k 밖이었다가 C 1위
    assert r2["gold_rank"] == 1 and r2["gold_rank_before"] is None
    assert "before" not in r2["rerank"]  # 전체 B 순서는 로그 줄에 넣지 않음 (후보별 before_rank·before_score로 충분)


def test_gold_rank_before_on_fallback_equals_gold_rank(env):  # noqa: F811
    """응답 해석 실패로 B 순서에 복귀하면 두 값이 같다."""
    q = "DCP-T830DW 용지 걸림"
    out = C(env, q, FakeLlm(reply="점수 없음"))
    gold = page_of(env, ids(out)[2])
    r = make_record(run_id="r", query=q, method="C_rerank", result=out.result, store=env["store"], gold=[gold],
                    answerable=True, rerank=out.rerank)
    assert r["gold_rank"] == r["gold_rank_before"]


def test_summary_counts_fallback_reasons(env, tmp_path):  # noqa: F811
    replies = iter(['{"scores": {"1": NaN}}', '{"scores": {"1": 1}}'])

    def llm(prompt):
        return LlmReply(next(replies), 10, 1)

    s = run(QS[:2], ["C_rerank"], lambda q, m: C(env, q, llm), env["store"], tmp_path / "r.jsonl")[0]
    assert s["rerank_fallback_reasons"] == {"invalid_scores": 1, "incomplete_scores": 1}
    assert s["rerank_fallbacks"] == ["T1", "T2"]
    row = read(tmp_path / "r.jsonl")[0]
    assert row["rerank"]["fallback"] == "invalid_scores" and "NaN" in row["rerank"]["fallback_detail"]


# --- H1 발췌 방식 (기본 head 유지, focus는 실험) ---

LONG = ("1. 전원 플러그를 뽑습니다.\n2. 용지함을 꺼냅니다.\n3. 덮개를 엽니다.\n"
        "4. 걸린 용지를 천천히 당겨 빼냅니다.\n5. 덮개를 닫습니다.\n6. 토너 잔량을 확인합니다.")


def test_excerpt_head_is_prefix():
    assert excerpt(LONG, "용지 걸림", 20, "head") == " ".join(LONG.split())[:20]


def test_excerpt_short_text_unchanged_in_both_modes():
    assert excerpt("짧은 글", "용지", 300, "focus") == excerpt("짧은 글", "용지", 300, "head") == "짧은 글"


def test_excerpt_focus_keeps_first_line_and_matching_lines_in_order():
    out = excerpt(LONG, "걸린 용지 빼기", 50, "focus")
    assert out.startswith("1. 전원 플러그를 뽑습니다.")
    assert "4. 걸린 용지를 천천히 당겨 빼냅니다." in out and " … " in out
    assert out.index("1.") < out.index("4.")
    assert len(out) <= 50
    assert "토너" not in out  # 질문과 안 겹치는 뒤쪽 줄은 빠짐


def test_excerpt_focus_text_is_verbatim():
    out = excerpt(LONG, "덮개", 60, "focus")
    for piece in out.replace(" …", "\n").split("\n"):
        piece = piece.strip(" …")
        if piece:
            assert piece in " ".join(LONG.split())


def test_excerpt_focus_without_overlap_equals_first_lines():
    out = excerpt(LONG, "팩스 수신", 30, "focus")
    assert out.startswith("1. 전원 플러그를 뽑습니다.")


def test_excerpt_unknown_mode():
    with pytest.raises(ValueError):
        excerpt(LONG, "q", 10, "summary")


def test_default_excerpt_mode_is_head():
    assert config.RETRIEVAL["C_rerank"]["excerpt_mode"] == "head"
    assert config.RETRIEVAL["C_rerank"]["max_chars_per_candidate"] == 300


# --- [P1] 후보 ID 검증: JSON 정수 또는 정규화된 정수 문자열만 ---
@pytest.mark.parametrize("text", [
    '{"scores": {"1": 3, "2": 5}}',                                       # 정수 문자열 키
    '{"scores": [{"id": 1, "score": 3}, {"id": 2, "score": 5}]}',          # JSON 정수
    '{"scores": [{"id": "1", "score": 3}, {"id": "2", "score": 5}]}',      # 정수 문자열
])
def test_candidate_id_valid_forms(text):
    assert parse_scores(text, 2) == {1: 3.0, 2: 5.0}


@pytest.mark.parametrize("bad_id", ["1.9", "true", "false", "null", '"1.9"', '"01"', '"+1"', '"-1"', '" 1"',
                                    '"1 "', '"1e0"', '"one"', "1.0", "-1", "0", "3", '"0"', '"3"'])
def test_candidate_id_invalid_forms(bad_id):
    """1.9→1, true→1, "01"→1처럼 다른 번호로 읽히지 않고 invalid_scores로 거부된다."""
    text = f'{{"scores": [{{"id": {bad_id}, "score": 3}}, {{"id": 2, "score": 5}}]}}'
    with pytest.raises(ScoreError) as e:
        parse_scores(text, 2)
    assert e.value.reason == "invalid_scores"


@pytest.mark.parametrize("key", ["01", "1.9", "+1", "-1", "0", " 1"])
def test_candidate_id_invalid_object_keys(key):
    with pytest.raises(ScoreError) as e:
        parse_scores(f'{{"scores": {{"{key}": 3, "2": 5}}}}', 2)
    assert e.value.reason == "invalid_scores"


@pytest.mark.parametrize("bad", ['{"id": 1.9, "score": 9}', '{"id": true, "score": 9}', '{"id": "01", "score": 9}'])
def test_invalid_id_falls_back_to_b_and_keeps_tokens(env, bad):  # noqa: F811
    q = "DCP-T830DW 용지 걸림"
    b = ids(B(env, q))
    rest = ", ".join(f'{{"id": {i}, "score": 0}}' for i in range(2, len(b) + 1))
    out = C(env, q, FakeLlm(reply=f'{{"scores": [{bad}, {rest}]}}'))
    assert ids(out) == b
    assert out.rerank["fallback"] == "invalid_scores" and "정수가 아님" in out.rerank["fallback_detail"]
    assert out.llm_usage.total_tokens == 118


# --- [P2] 재정렬 성공 / B 복귀 / 검색 실패 구분 ---
def _status_run(env, tmp_path, retrieve_fn, method="C_rerank"):  # noqa: F811
    out = tmp_path / "r.jsonl"
    s = run(QS[:1], [method], retrieve_fn, env["store"], out)[0]
    return s, read(out)[0]


def test_rerank_status_success(env, tmp_path):  # noqa: F811
    s, row = _status_run(env, tmp_path, lambda q, m: C(env, q, FakeLlm()))
    assert row["status"] == "ok" and row["rerank_status"] == "success"
    assert (s["rerank_attempted"], s["rerank_success"], s["rerank_fallbacks"]) == (1, 1, [])


def test_rerank_status_parse_failure(env, tmp_path):  # noqa: F811
    s, row = _status_run(env, tmp_path, lambda q, m: C(env, q, FakeLlm(reply="점수 없음")))
    assert row["status"] == "ok" and row["rerank_status"] == "fallback"  # 검색은 성공, 재정렬은 복귀
    assert row["rerank"]["fallback"] == "parse_error" and row["llm_usage"]["total_tokens"] == 118
    assert (s["rerank_attempted"], s["rerank_success"]) == (1, 0) and s["rerank_fallbacks"] == ["T1"]


@pytest.mark.parametrize("reason", ["timeout", "api_error:InternalServerError"])
def test_rerank_status_api_error(env, tmp_path, reason):  # noqa: F811
    s, row = _status_run(env, tmp_path, lambda q, m: C(env, q, FakeLlm(fail=RerankFailed(reason))))
    assert row["status"] == "retrieval_error" and row["rerank_status"] == "not_attempted"
    assert reason in row["error"]
    assert s["errors"] == 1 and s["rerank_fallbacks"] == []


def test_rerank_status_skipped_for_comparison(env, tmp_path):  # noqa: F811
    from src.common.schemas import Question

    out = tmp_path / "r.jsonl"
    q = Question(query_id="CMP1", question=CMP, type="model_distinction", answerable=True,
                 gold_evidence=[GoldEvidence(document_id="MAN-LASER-CVL2508", pdf_page=622)])
    s = run([q], ["C_rerank"], lambda qq, m: C(env, qq, FakeLlm()), env["store"], out)[0]
    row = read(out)[0]
    assert row["rerank_status"] == "skipped" and row["rerank"]["skipped"] == "comparison"
    assert (s["rerank_skipped"], s["rerank_attempted"], s["rerank_success"], s["llm_tokens"]) == (1, 0, 0, 0)


def test_rerank_status_absent_for_b(env, tmp_path):  # noqa: F811
    s, row = _status_run(env, tmp_path, lambda q, m: B(env, q), method="B_hybrid")
    assert "rerank_status" not in row and s["rerank_attempted"] == 0 and s["rerank_success"] == 0


def test_rerank_status_when_search_itself_fails(env, tmp_path):  # noqa: F811
    from src.common.errors import RetrievalError

    def broken(q, m):
        raise RetrievalError("색인 없음")

    s, row = _status_run(env, tmp_path, broken)
    assert row["status"] == "retrieval_error" and row["rerank_status"] == "not_attempted"
    assert s["errors"] == 1 and s["rerank_attempted"] == 0 and s["rerank_fallbacks"] == []
