"""전체 거부 뒤 재확인 (Day-4 통합 플래그와 무관한 기본 동작)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from src.common import config, request_budget
from src.common.schemas import Status
from src.generation import answer
from src.retrieval import telemetry
from tests.test_day4_runtime_candidate import MODEL, MockSDK, Q, chunk, fake_retrieval

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def baseline(monkeypatch):
    # 통합 경로는 끄고 기본 생성 경로만 사용한다.
    monkeypatch.setitem(config.GENERATION, "day4_integration", False)
    monkeypatch.setitem(config.GENERATION, "day4_fast_recovery", False)
    monkeypatch.setitem(config.GENERATION, "day4_claim_recovery", False)
    monkeypatch.setattr(answer, "AGENT_RETRIEVAL_CONFIG", "B_hybrid")


@pytest.mark.parametrize("value, expected", [(None, "True"), ("0", "False"), ("1", "True")])
def test_default_config_turns_refusal_recheck_on(value, expected):
    # 다른 테스트가 쓰는 설정 객체를 바꾸지 않도록 별도 프로세스에서 확인한다.
    env = {k: v for k, v in os.environ.items() if k != "RAG_REFUSAL_RECHECK"}
    if value is not None:
        env["RAG_REFUSAL_RECHECK"] = value
    out = subprocess.run([sys.executable, "-c", "from src.common.config import GENERATION as G; "
                          "print(G['refusal_recheck'])"], cwd=ROOT, env=env, capture_output=True, text=True,
                         check=True)
    assert out.stdout.strip() == expected


@pytest.mark.parametrize("second, expected", [("correct", Status.ANSWERED),
                                              ("wrong", Status.INSUFFICIENT_EVIDENCE),
                                              ("refusal", Status.INSUFFICIENT_EVIDENCE)])
def test_refusal_recheck_adds_ranked_sources_without_integration(baseline, monkeypatch, second, expected):
    monkeypatch.setitem(config.GENERATION, "refusal_recheck", True)
    distractors = [chunk(i, "설치 방법 " + str(i)) for i in range(1, 6)]
    rank_eight = [chunk(i, "기타 " + str(i)) for i in range(6, 8)]
    target = chunk(8, "중량: 12 kg")  # 첫 문맥(5개) 밖, 넓힌 문맥(10개) 안
    fake_retrieval(monkeypatch, distractors + rank_eight + [target])
    reply = {"correct": f"중량: 12 kg [{target.chunk_id}]", "wrong": f"중량: 999 kg [{target.chunk_id}]",
             "refusal": "INSUFFICIENT_EVIDENCE"}[second]
    sdk = MockSDK(["INSUFFICIENT_EVIDENCE", reply])
    monkeypatch.setattr(answer, "_client", lambda: sdk)
    with request_budget.capture(seconds=15), telemetry.capture():
        result = answer.answer(Q)
    assert result.status == expected
    assert len(sdk.calls) == 2 and result.metrics.retry_count == 1
    assert target.chunk_id in sdk.calls[1]["messages"][-1]["content"]


def test_refusal_recheck_off_keeps_single_call(baseline, monkeypatch):
    monkeypatch.setitem(config.GENERATION, "refusal_recheck", False)
    fake_retrieval(monkeypatch, [chunk(1, "중량: 12 kg")])
    sdk = MockSDK(["INSUFFICIENT_EVIDENCE"])
    monkeypatch.setattr(answer, "_client", lambda: sdk)
    assert answer.answer(Q).status == Status.INSUFFICIENT_EVIDENCE
    assert len(sdk.calls) == 1
    assert MODEL in Q
