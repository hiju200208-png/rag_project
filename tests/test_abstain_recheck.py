"""11/25 정답형 보류 재확인 · 범위 밖 규칙 · compact 근거 표기 (src/generation/answer.py)."""
import pytest

from src.common.errors import GenerationError
from src.common.schemas import Chunk, Status
from src.generation import answer as module
from tests.test_generation_answer import retrieval


def _chunk(i, models=("MFC-L2885DW",), text=None):
    return Chunk(
        chunk_id=f"MAN-LASER-CVL2508#p{600 + i}#01",
        document_id="MAN-LASER-CVL2508",
        applicable_models=list(models),
        source_url="https://example.test/manual.pdf",
        title="레이저 설명서",
        section="부록 > 사양",
        pdf_page=600 + i,
        version="v1",
        collected_at="2026-11-22T00:00:00+09:00",
        text=text or f"항목{i} (MFC-L2885DW): 값 {i}",
    )


CHUNKS = [_chunk(i) for i in range(1, 13)]
CHUNKS[6] = _chunk(7, text="LCD (MFC-L2885DW): 2.7인치 TFT 컬러 터치스크린")


@pytest.fixture(autouse=True)
def _setup(monkeypatch):
    from src.retrieval import base

    monkeypatch.setattr(module, "AGENT_RETRIEVAL_CONFIG", "B_hybrid")
    gen = dict(module.GENERATION)
    gen["abstain_recheck"] = {"enabled": True, "context_chunks": 8, "comparison_context_chunks": 12,
                              "start_deadline_s": 22.0}
    gen["scope_rules"] = True
    monkeypatch.setattr(module, "GENERATION", gen)
    monkeypatch.setattr(base, "retrieve", lambda *a, **k: retrieval([c.chunk_id for c in CHUNKS]))
    by_id = {c.chunk_id: c for c in CHUNKS}
    monkeypatch.setattr(base, "get_chunks", lambda ids: [by_id[i] for i in ids])


def _script(monkeypatch, replies):
    prompts = []
    it = iter(replies)

    def call(prompt):
        prompts.append(prompt)
        item = next(it)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(module, "_call_llm", call)
    return prompts


def test_recheck_turns_wrongful_abstain_into_answer_with_wider_context(monkeypatch):
    cid = CHUNKS[6].chunk_id
    prompts = _script(monkeypatch, [
        module.LlmReply(module.INSUFFICIENT_MARKER, 100, 5),
        module.LlmReply(f"MFC-L2885DW의 LCD는 2.7인치입니다. [{cid}]", 160, 20),
    ])

    result = module.answer("MFC-L2885DW의 터치스크린 LCD 대각선 길이는 몇 인치인가요?")

    assert result.status == Status.ANSWERED
    assert result.citations[0].pdf_page == 607
    # 두 호출의 실측 토큰을 모두 보고한다
    assert (result.metrics.input_tokens, result.metrics.output_tokens) == (260, 25)
    assert result.metrics.retry_count == 1
    assert cid not in prompts[0]  # 첫 호출은 5개
    assert cid in prompts[1] and "<재확인 지시>" in prompts[1]  # 재확인은 8개


def test_recheck_happens_once_and_keeps_abstain(monkeypatch):
    prompts = _script(monkeypatch, [
        module.LlmReply(module.INSUFFICIENT_MARKER, 100, 5),
        module.LlmReply(module.INSUFFICIENT_MARKER, 150, 5),
    ])

    result = module.answer("MFC-L2885DW의 무선 LAN 최대 통신 거리는?")

    assert result.status == Status.INSUFFICIENT_EVIDENCE
    assert len(prompts) == 2
    assert result.metrics.input_tokens == 250


def test_recheck_failure_keeps_first_abstain(monkeypatch):
    _script(monkeypatch, [
        module.LlmReply(module.INSUFFICIENT_MARKER, 100, 5),
        GenerationError("rate limited"),
    ])

    result = module.answer("MFC-L2885DW의 무선 LAN 최대 통신 거리는?")

    assert result.status == Status.INSUFFICIENT_EVIDENCE
    assert result.metrics.input_tokens == 100


def test_recheck_skipped_after_deadline(monkeypatch):
    prompts = _script(monkeypatch, [module.LlmReply(module.INSUFFICIENT_MARKER, 100, 5)])
    gen = dict(module.GENERATION)
    gen["abstain_recheck"] = {**gen["abstain_recheck"], "start_deadline_s": 0.0}
    monkeypatch.setattr(module, "GENERATION", gen)

    result = module.answer("MFC-L2885DW의 무선 LAN 최대 통신 거리는?")

    assert result.status == Status.INSUFFICIENT_EVIDENCE
    assert len(prompts) == 1


def test_answered_question_makes_single_call(monkeypatch):
    cid = CHUNKS[0].chunk_id
    prompts = _script(monkeypatch, [module.LlmReply(f"값 1입니다. [{cid}]", 100, 5)])

    result = module.answer("MFC-L2885DW의 항목1은?")

    assert result.status == Status.ANSWERED
    assert len(prompts) == 1


def test_scope_rule_abstains_without_any_call(monkeypatch):
    prompts = _script(monkeypatch, [])

    result = module.answer("DCP-T530DW의 현재 국내 공식 온라인 판매가는 얼마인가요?")

    assert result.status == Status.INSUFFICIENT_EVIDENCE
    assert prompts == []
    assert (result.metrics.input_tokens, result.metrics.output_tokens) == (0, 0)


def test_compact_context_marks_common_chunks_and_keeps_model_rows(monkeypatch):
    gen = dict(module.GENERATION)
    gen["context_format"] = "compact"
    monkeypatch.setattr(module, "GENERATION", gen)
    common = _chunk(1, models=("HL-L2464DW", "DCP-L2605DW", "DCP-L2640DW", "MFC-L2805DW", "MFC-L2885DW"))
    one = _chunk(2)

    text = module._context([common, one])

    assert f"[{common.chunk_id}] 절: 부록 > 사양 | 적용 모델: 설명서 공통(5개 모델 모두)" in text
    assert f"[{one.chunk_id}] 절: 부록 > 사양 | 적용 모델: MFC-L2885DW" in text
    assert "문서:" not in text


def test_reasoning_effort_rejected_falls_back_once(monkeypatch):
    class BadRequestError(Exception):
        pass

    calls = []

    class Usage:
        prompt_tokens, completion_tokens = 10, 2

    class Resp:
        usage = Usage()
        choices = [type("C", (), {"message": type("M", (), {"content": "ok"})(), "finish_reason": "stop"})()]

    class Client:
        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    calls.append(kw)
                    if "reasoning_effort" in kw:
                        raise BadRequestError("unsupported parameter: reasoning_effort")
                    return Resp()

    gen = dict(module.GENERATION)
    gen["reasoning_effort"] = "low"
    monkeypatch.setattr(module, "GENERATION", gen)
    monkeypatch.setattr(module, "_REASONING_EFFORT_REJECTED", set())

    reply = module._call_llm("q", client=Client())
    again = module._call_llm("q", client=Client())

    assert reply.text == "ok" and again.text == "ok"
    assert ["reasoning_effort" in kw for kw in calls] == [True, False, False]


def test_supplement_is_visible_to_prompt_and_verifier(monkeypatch):
    target = CHUNKS[0]
    monkeypatch.setattr(module, "_supplements", lambda: {target.chunk_id: "[각주 1] 작업당 1페이지 기준"})
    prompts = _script(monkeypatch, [
        module.LlmReply(f"작업당 1페이지 기준입니다. [{target.chunk_id}]", 100, 5),
    ])

    result = module.answer("MFC-L2885DW의 항목1 수명 조건은?")

    assert "[각주 1] 작업당 1페이지 기준" in prompts[0]
    assert result.status == Status.ANSWERED
    assert CHUNKS[0].text == "항목1 (MFC-L2885DW): 값 1"  # 원본 청크는 바뀌지 않는다


def test_supplements_off_or_missing_file_is_noop(monkeypatch):
    module._supplements.cache_clear()
    gen = dict(module.GENERATION)
    gen["context_supplements"] = False
    monkeypatch.setattr(module, "GENERATION", gen)
    try:
        assert module._supplemented(CHUNKS[:2]) == CHUNKS[:2]
    finally:
        module._supplements.cache_clear()


def test_soft_grounded_requires_scoped_citation():
    own, other = CHUNKS[0], _chunk(20, models=("DCP-L2605DW",))
    assert module._soft_grounded(f"값 [{own.chunk_id}]", [own, other], ["MFC-L2885DW"])
    assert not module._soft_grounded(f"값 [{other.chunk_id}]", [own, other], ["MFC-L2885DW"])
    assert not module._soft_grounded("값 (출처 없음)", [own], ["MFC-L2885DW"])
    assert not module._soft_grounded(module.INSUFFICIENT_MARKER, [own], ["MFC-L2885DW"])
