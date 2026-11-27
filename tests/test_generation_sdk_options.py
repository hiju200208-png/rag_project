"""Use the installed OpenAI SDK serializer and an in-memory HTTP transport."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import httpx
import pytest
from openai import OpenAI

from src.common import usage_audit
from src.common.errors import GenerationError
from src.generation import answer
from src.ops.runtime_manifest import _settings


@pytest.fixture
def sdk(monkeypatch):
    payloads = []

    def respond(request):
        payloads.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "mock-sdk", "object": "chat.completion", "created": 1,
            "model": "mock-model",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18,
                      "completion_tokens_details": {"reasoning_tokens": 3}},
        })

    with OpenAI(api_key="test", base_url="https://sdk.invalid/v1", max_retries=0,
                http_client=httpx.Client(transport=httpx.MockTransport(respond))) as client:
        monkeypatch.setattr(answer, "_client", lambda: client)
        yield payloads


def invoke(phase):
    return answer._invoke_llm(phase, phase=phase, context_text="", chunks=(), policy="compatibility")


@pytest.mark.parametrize("integrated", [False, True])
@pytest.mark.parametrize("effort", ["", "none", "low", "medium", "high"])
def test_sdk_serialization_and_journal(monkeypatch, sdk, tmp_path, integrated, effort):
    monkeypatch.setitem(answer.GENERATION, "day4_integration", integrated)
    monkeypatch.setitem(answer.GENERATION, "rev51_reasoning_effort", effort)
    monkeypatch.setitem(answer.GENERATION, "temperature", None)
    monkeypatch.setitem(answer.GENERATION, "max_completion_tokens", 2000)
    phases = ["initial", "empty_retry", "grounding_retry", "abstain_recheck"]
    events = []
    with usage_audit.capture("test", path=tmp_path / "unused", store=events.extend) as audit:
        for phase in phases:
            reply = invoke(phase)
            assert (reply.input_tokens, reply.output_tokens) == (11, 7)
        audit.reconcile(44, 28)

    policy = _settings("B_hybrid", "chroma", "test")["generation_sdk_policy"]
    assert policy["state"] == "configured"
    starts = [row for row in events if row["event"] == "call_started"]
    ends = [row for row in events if row["event"] == "call_finished"]
    for phase, sent, start, end in zip(phases, sdk, starts, ends, strict=True):
        expected = {"max_completion_tokens": 2000}
        if phase == "initial" and effort:
            expected["reasoning_effort"] = effort
        assert sent == {"model": answer.GENERATION["model"],
                        "messages": [{"role": "user", "content": phase}], **expected}
        assert start["phase"] == phase == end["phase"]
        assert start["generation_options"] == end["generation_options"] == expected
        assert policy["initial" if phase == "initial" else "followup"] == expected
    assert events[-1]["llm_reasoning_tokens"] == 12
    assert events[-1]["llm_total_tokens"] == 72
    assert events[-1]["audit_complete"] is True


@pytest.mark.parametrize("integrated", [False, True])
def test_overlap_preserves_phase_and_one_argument_signature(monkeypatch, sdk, integrated):
    monkeypatch.setitem(answer.GENERATION, "day4_integration", integrated)
    monkeypatch.setitem(answer.GENERATION, "rev51_reasoning_effort", "low")
    original = answer._call_llm
    barrier = Barrier(2)

    def overlapping(prompt):
        barrier.wait(timeout=5)
        return original(prompt)

    monkeypatch.setattr(answer, "_call_llm", overlapping)
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(invoke, ("initial", "grounding_retry")))
    assert [reply.text for reply in replies] == ["ok", "ok"]
    by_phase = {call["messages"][0]["content"]: call for call in sdk}
    assert by_phase["initial"]["reasoning_effort"] == "low"
    assert "reasoning_effort" not in by_phase["grounding_retry"]


@pytest.mark.parametrize("integrated", [False, True])
def test_invalid_phase_option_stops_before_sdk_and_cleans_up(monkeypatch, sdk, integrated):
    monkeypatch.setitem(answer.GENERATION, "day4_integration", integrated)
    monkeypatch.setitem(answer.GENERATION, "rev51_reasoning_effort", "minimal")
    assert _settings("B_hybrid", "chroma", "test")["generation_sdk_policy"]["state"] == "invalid_configuration"
    with usage_audit.phase("outer"):
        with pytest.raises(GenerationError):
            invoke("initial")
        assert answer._DISPATCH.get() is None
        assert usage_audit.current_phase() == "outer"
        assert sdk == []
        assert answer._call_llm("separate call").text == "ok"
        assert "reasoning_effort" not in sdk[0]
    assert usage_audit.current_phase() is None


def test_failure_in_budget_telemetry_does_not_leak_dispatch(monkeypatch, sdk):
    monkeypatch.setitem(answer.GENERATION, "day4_integration", True)
    monkeypatch.setitem(answer.GENERATION, "day4_compact_verified", True)
    monkeypatch.setitem(answer.GENERATION, "rev51_reasoning_effort", "low")

    def fail(_budget):
        raise RuntimeError("test telemetry failure")

    monkeypatch.setattr(answer.telemetry, "record_prompt_budget", fail)
    with pytest.raises(RuntimeError, match="test telemetry failure"):
        invoke("initial")
    assert answer._DISPATCH.get() is None
    assert answer._call_llm("separate call").text == "ok"
    assert "reasoning_effort" not in sdk[-1]


@pytest.mark.parametrize("detail", [{}, {"reasoning_tokens": None}, {"reasoning_tokens": True},
                                    {"reasoning_tokens": 3}])
def test_missing_or_inconsistent_reasoning_detail_remains_unknown(detail, tmp_path):
    from types import SimpleNamespace

    raw = {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5,
           "completion_tokens_details": detail}
    with usage_audit.capture("test", path=tmp_path / "unused", store=lambda rows: None) as audit:
        usage_audit.call("generation", lambda: SimpleNamespace(usage=raw))
        audit.reconcile(3, 2)
    assert audit.summary()["llm_reasoning_tokens"] is None
    assert audit.summary()["llm_total_tokens"] == 5
