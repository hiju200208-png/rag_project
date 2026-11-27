"""공식 API 기본 검색 구성 (config.AGENT_RETRIEVAL_CONFIG = B_hybrid, 11/25 Day-3 재정렬 끔 · 공지 #727 토큰)."""
import json
import os
import subprocess
import sys

import pytest

from src.common.schemas import Status
from src.generation import answer as module
from tests.chunk_index import patch_chunk_index
from tests.test_generation_answer import chunk, patch_retrieval, retrieval


@pytest.mark.parametrize(("coverage", "compact", "expected"), [
    (None, None, [True, True]),
    ("0", "1", [False, True]),
    ("1", "0", [True, False]),
])
def test_server_import_uses_accuracy_profile_and_independent_overrides(coverage, compact, expected):
    env = os.environ.copy()
    for key, value in (("RAG_REV6_COVERAGE_CONTEXT", coverage), ("RAG_REV6_COMPACT_HEADER", compact)):
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    process = subprocess.run(
        [sys.executable, "-c", "import json; from src.api import GENERATION as g; "
         "print(json.dumps([g['rev6_coverage_context'], g['rev6_compact_header']]))"],
        env=env, capture_output=True, text=True, check=True,
    )
    assert json.loads(process.stdout) == expected


def test_default_config_is_agent_retrieval_config_b_hybrid(monkeypatch):
    """config를 넘기지 않으면(공식 API 경로) config.AGENT_RETRIEVAL_CONFIG(B_hybrid)로 검색하고 재정렬 LLM을 부르지 않는다."""
    from src.common import config as cfg
    from src.retrieval import base

    assert cfg.AGENT_RETRIEVAL_CONFIG == "B_hybrid"
    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(base, "retrieve_detailed", lambda *a, **k: pytest.fail("기본값인데 C(재정렬) 경로를 탔음"))
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(f"2.7인치입니다. [{c.chunk_id}]", 20, 7))

    assert module.answer("MFC-L2885DW LCD 크기는?").status == Status.ANSWERED


def test_c_rerank_can_still_be_selected(monkeypatch):
    """재정렬을 다시 켜야 할 때를 위해 config="C_rerank"는 그대로 C 경로를 탄다 (단일 모델 질문만 재정렬 #39)."""
    from src.common import config as cfg
    from src.retrieval import base

    assert cfg.RETRIEVAL["C_rerank"]["single_model_only"] is True
    c = chunk()
    seen = {}

    def fake_detailed(question, method, models=None, **kw):
        from src.retrieval.rerank import LlmUsage

        seen["method"] = method
        return base.SearchOutcome(result=retrieval([c.chunk_id]), llm_usage=LlmUsage(input_tokens=0, output_tokens=0, calls=0))

    monkeypatch.setattr(base, "retrieve_detailed", fake_detailed)
    monkeypatch.setattr(base, "retrieve", lambda *a, **k: pytest.fail("C를 지정했는데 B 경로를 탔음"))
    patch_chunk_index(monkeypatch, [c])
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(f"2.7인치입니다. [{c.chunk_id}]", 20, 7))

    result = module.answer("MFC-L2885DW LCD 크기는?", config="C_rerank")

    assert seen["method"] == "C_rerank"
    assert result.status == Status.ANSWERED
