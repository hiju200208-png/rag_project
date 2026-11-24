"""공식 API 기본 검색 구성 (config.AGENT_RETRIEVAL_CONFIG = C_rerank, 단일 모델 질문만 재정렬 #39)."""
import pytest

from src.common.schemas import Status
from src.generation import answer as module
from tests.test_generation_answer import chunk, patch_retrieval, retrieval


def test_default_config_is_agent_retrieval_config_c_rerank(monkeypatch):
    """config를 넘기지 않으면(공식 API 경로) config.AGENT_RETRIEVAL_CONFIG(C_rerank)로 검색한다."""
    from src.common import config as cfg
    from src.retrieval import base

    assert cfg.AGENT_RETRIEVAL_CONFIG == "C_rerank"
    assert cfg.RETRIEVAL["C_rerank"]["single_model_only"] is True  # 비교 · 모델 미지정 질문은 B 순서 (#39)
    c = chunk()
    seen = {}

    def fake_detailed(question, method, models=None, **kw):
        from src.retrieval.rerank import LlmUsage

        seen["method"] = method
        return base.SearchOutcome(result=retrieval([c.chunk_id]), llm_usage=LlmUsage(input_tokens=0, output_tokens=0, calls=0))

    monkeypatch.setattr(base, "retrieve_detailed", fake_detailed)
    monkeypatch.setattr(base, "retrieve", lambda *a, **k: pytest.fail("기본값인데 B 경로를 탔음"))
    monkeypatch.setattr(base, "get_chunks", lambda got: [c])
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(f"2.7인치입니다. [{c.chunk_id}]", 20, 7))

    result = module.answer("MFC-L2885DW LCD 크기는?")

    assert seen["method"] == "C_rerank"
    assert result.status == Status.ANSWERED


def test_default_config_can_still_be_overridden_to_b(monkeypatch):
    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    from src.retrieval import base

    monkeypatch.setattr(base, "retrieve_detailed", lambda *a, **k: pytest.fail("B를 지정했는데 C 경로를 탔음"))
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(f"2.7인치입니다. [{c.chunk_id}]", 20, 7))

    assert module.answer("MFC-L2885DW LCD 크기는?", config="B_hybrid").status == Status.ANSWERED
