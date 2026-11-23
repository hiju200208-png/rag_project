from types import SimpleNamespace

import pytest

from src.common.errors import GenerationError, RetrievalError
from src.common.schemas import Candidate, Chunk, RetrievalResult, Status
from src.generation import answer as module


def chunk(cid="MAN-LASER-CVL2508#p622#02"):
    return Chunk(
        chunk_id=cid,
        document_id="MAN-LASER-CVL2508",
        applicable_models=["MFC-L2885DW"],
        source_url="https://example.test/manual.pdf",
        title="레이저 설명서",
        section="제품 사양 > LCD",
        pdf_page=622,
        version="v1",
        collected_at="2026-11-22T00:00:00+09:00",
        text="MFC-L2885DW의 LCD는 2.7인치 TFT 컬러 터치스크린입니다.",
    )


def retrieval(ids):
    return RetrievalResult(
        method="B_hybrid",
        query="MFC-L2885DW LCD 크기는?",
        filter_models=["MFC-L2885DW"],
        candidates=[Candidate(chunk_id=cid, rank=i, score=1 / i) for i, cid in enumerate(ids, 1)],
    )


def patch_retrieval(monkeypatch, ids, chunks=None):
    from src.retrieval import base

    monkeypatch.setattr(base, "retrieve", lambda *a, **k: retrieval(ids))
    monkeypatch.setattr(base, "get_chunks", lambda got: list(chunks or [chunk()]))


def test_answer_uses_b_hybrid_and_real_usage(monkeypatch):
    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(f"2.7인치입니다. [{c.chunk_id}]", 20, 7),
    )

    result = module.answer("MFC-L2885DW LCD 크기는?")

    assert result.status == Status.ANSWERED
    assert result.retrieved_chunk_ids == [c.chunk_id]
    assert result.citations[0].pdf_page == 622
    assert result.metrics.input_tokens == 20
    assert result.metrics.output_tokens == 7


def test_empty_candidates_are_insufficient(monkeypatch):
    patch_retrieval(monkeypatch, [], [])
    result = module.answer("MFC-L2885DW 가격은?")
    assert result.status == Status.INSUFFICIENT_EVIDENCE
    assert result.citations == []


def test_retrieval_error_is_not_abstention(monkeypatch):
    from src.retrieval import base

    monkeypatch.setattr(base, "retrieve", lambda *a, **k: (_ for _ in ()).throw(RetrievalError("broken")))
    result = module.answer("MFC-L2885DW LCD 크기는?")
    assert result.status == Status.RETRIEVAL_ERROR
    assert result.failed_stage == "retrieval"


def test_generation_error_is_separate(monkeypatch):
    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(module, "_call_llm", lambda prompt: (_ for _ in ()).throw(GenerationError("bad")))
    result = module.answer("MFC-L2885DW LCD 크기는?")
    assert result.status == Status.GENERATION_ERROR
    assert result.failed_stage == "generation"


def test_generation_timeout_is_separate(monkeypatch):
    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(module, "_call_llm", lambda prompt: (_ for _ in ()).throw(TimeoutError("slow")))
    result = module.answer("MFC-L2885DW LCD 크기는?")
    assert result.status == Status.TIMEOUT
    assert result.failed_stage == "timeout"


def test_missing_inline_citation_is_generation_error(monkeypatch):
    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply("2.7인치입니다.", 20, 7))
    result = module.answer("MFC-L2885DW LCD 크기는?")
    assert result.status == Status.GENERATION_ERROR


def test_out_of_scope_skips_retrieval(monkeypatch):
    from src.retrieval import base

    monkeypatch.setattr(base, "retrieve", lambda *a, **k: pytest.fail("retrieve must not run"))
    result = module.answer("MFC-T935DW 팩스 설정 방법은?")
    assert result.status == Status.OUT_OF_SCOPE
    assert "MFC-T935DW" in result.answer


def test_temperature_is_not_sent():
    captured = {}

    class Completions:
        def create(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="답변"))],
                usage=SimpleNamespace(prompt_tokens=3, completion_tokens=2),
            )

    client = SimpleNamespace(chat=SimpleNamespace(completions=Completions()))
    reply = module._call_llm("prompt", client)
    assert "temperature" not in captured
    assert reply.input_tokens == 3
    assert reply.output_tokens == 2
