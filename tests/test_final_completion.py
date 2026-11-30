"""FINAL 완결성 보완 (RAG_FINAL_COMPLETION): 빠진 질문 항목만 검증 통과 줄로 채운다. 합성 근거, 외부 API 없음."""
from src.common.schemas import AgentResult, Chunk, Citation, Metrics, Status
from src.generation import answer as core
from src.generation import final_completion
from tests.chunk_index import patch_chunk_index

T930, L2885 = "MFC-T930DW", "MFC-L2885DW"


def chunk(cid: str, text: str, models) -> Chunk:
    page = int(cid.split("#p")[1].split("#")[0])
    return Chunk(chunk_id=cid, document_id=cid.split("#")[0], title="t", source_url="u", section="합성",
                 pdf_page=page, text=text, applicable_models=list(models), chunk_type="text",
                 version="test", collected_at="2026-11-30")


INK = chunk("MAN-INKJET-CVT830#p422#01", "LCD 조명타이머: 10초, 20초, 30초, 1분, 2분, 3분, 5분 중에서 선택합니다.", [T930])
LASER = chunk("MAN-LASER-CVL2508#p548#01", "조명 타이머: 10초, 20초, 30초 중에서 선택합니다.", [L2885])
QUESTION = f"{T930}와 {L2885}의 LCD 조명타이머에서 선택할 수 있는 가장 긴 시간은 각각 얼마인가요?"


def answered(text: str, cited, ranked) -> AgentResult:
    return AgentResult(status=Status.ANSWERED, requested_models=[T930, L2885], answer=text,
                       citations=[core._citation(c, i) for i, c in enumerate(cited, 1)],
                       retrieved_chunk_ids=[c.chunk_id for c in ranked], metrics=Metrics())


def run(monkeypatch, reply: str, result: AgentResult) -> AgentResult:
    patch_chunk_index(monkeypatch, [INK, LASER])
    monkeypatch.setattr(core, "_call_llm", lambda prompt, client=None: core.LlmReply(reply, 100, 20))
    return final_completion.complete(QUESTION, result, requested_models=[T930, L2885])


FIRST = f"- {T930}: LCD 조명타이머에서 선택할 수 있는 가장 긴 시간은 5분입니다. [{INK.chunk_id}]"


def test_missing_model_line_is_added_with_citation(monkeypatch):
    base = answered(FIRST, [INK], [INK, LASER])
    out = run(monkeypatch, f"- {L2885}: 조명 타이머에서 선택할 수 있는 가장 긴 시간은 30초입니다. [{LASER.chunk_id}]", base)
    assert "30초" in out.answer and out.answer.startswith(FIRST)
    assert [c.chunk_id for c in out.citations] == [INK.chunk_id, LASER.chunk_id]
    assert out.metrics.input_tokens == 100 and out.metrics.output_tokens == 20


def test_line_with_value_absent_from_source_is_rejected(monkeypatch):
    base = answered(FIRST, [INK], [INK, LASER])
    out = run(monkeypatch, f"- {L2885}: 조명 타이머에서 선택할 수 있는 가장 긴 시간은 2분입니다. [{LASER.chunk_id}]", base)
    assert out.answer == FIRST


def test_none_reply_and_missing_marker_lines_change_nothing(monkeypatch):
    base = answered(FIRST, [INK], [INK, LASER])
    assert run(monkeypatch, "없음", base).answer == FIRST
    marker = f"- {L2885}의 최대 시간은 근거에서 확인되지 않습니다. [{LASER.chunk_id}]"
    assert run(monkeypatch, marker, base).answer == FIRST


def test_abstained_result_is_left_untouched(monkeypatch):
    abstained = AgentResult(status=Status.INSUFFICIENT_EVIDENCE, requested_models=[T930, L2885],
                            answer="제공된 공식 설명서에서는 질문에 답할 근거를 확인할 수 없습니다.",
                            retrieved_chunk_ids=[INK.chunk_id, LASER.chunk_id], metrics=Metrics())
    called = []
    patch_chunk_index(monkeypatch, [INK, LASER])
    monkeypatch.setattr(core, "_call_llm", lambda prompt, client=None: called.append(1))
    assert final_completion.complete(QUESTION, abstained, requested_models=[T930, L2885]) is abstained
    assert not called


def test_switch_is_on_by_default_and_zero_turns_it_off(monkeypatch):
    monkeypatch.delenv("RAG_FINAL_COMPLETION", raising=False)
    assert final_completion.enabled()
    monkeypatch.setenv("RAG_FINAL_COMPLETION", "0")
    assert not final_completion.enabled()
