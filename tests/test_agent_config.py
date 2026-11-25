"""공식 API 기본 검색 구성. 11/25 Day-3부터 B_hybrid (토큰 효율 조정점수 #727 → 재정렬 끔). C는 config로 지정할 때만."""
import pytest

from src.common.schemas import Status
from src.generation import answer as module
from tests.test_generation_answer import chunk, patch_retrieval, retrieval


def test_default_config_is_agent_retrieval_config_b_hybrid(monkeypatch):
    """config를 넘기지 않으면(공식 API 경로) config.AGENT_RETRIEVAL_CONFIG(B_hybrid)로 검색하고 재정렬 LLM을 부르지 않는다."""
    from src.common import config as cfg
    from src.retrieval import base

    assert cfg.AGENT_RETRIEVAL_CONFIG == "B_hybrid"
    assert cfg.RETRIEVAL["B_hybrid"]["adaptive_retrieval"] is False  # B + 적응 끔 = retrieve() 경로 (재정렬 호출 0)
    c = chunk()
    seen = {}

    def fake_retrieve(question, method, models=None, **kw):
        seen["method"] = method
        return retrieval([c.chunk_id])

    monkeypatch.setattr(base, "retrieve", fake_retrieve)
    monkeypatch.setattr(base, "retrieve_detailed", lambda *a, **k: pytest.fail("기본값인데 C(재정렬) 경로를 탔음"))
    monkeypatch.setattr(base, "get_chunks", lambda got: [c])
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(f"2.7인치입니다. [{c.chunk_id}]", 20, 7))

    result = module.answer("MFC-L2885DW LCD 크기는?")

    assert seen["method"] == "B_hybrid"
    assert result.status == Status.ANSWERED
    assert result.metrics.input_tokens == 20


def test_c_rerank_still_selectable(monkeypatch):
    c = chunk()
    from src.retrieval import base

    def fake_detailed(question, method, models=None, **kw):
        from src.retrieval.rerank import LlmUsage

        return base.SearchOutcome(result=retrieval([c.chunk_id]), llm_usage=LlmUsage(input_tokens=11, output_tokens=2, calls=1))

    monkeypatch.setattr(base, "retrieve_detailed", fake_detailed)
    monkeypatch.setattr(base, "get_chunks", lambda got: [c])
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(f"2.7인치입니다. [{c.chunk_id}]", 20, 7))

    result = module.answer("MFC-L2885DW LCD 크기는?", config="C_rerank")

    assert result.status == Status.ANSWERED
    assert result.metrics.input_tokens == 31  # 재정렬 11 + 생성 20


def test_default_config_can_still_be_overridden_to_b(monkeypatch):
    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    from src.retrieval import base

    monkeypatch.setattr(base, "retrieve_detailed", lambda *a, **k: pytest.fail("B를 지정했는데 C 경로를 탔음"))
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(f"2.7인치입니다. [{c.chunk_id}]", 20, 7))

    assert module.answer("MFC-L2885DW LCD 크기는?", config="B_hybrid").status == Status.ANSWERED
