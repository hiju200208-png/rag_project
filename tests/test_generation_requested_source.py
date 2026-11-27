"""'-' 칸 기호 한 줄과 질문이 지정한 출처 (v2.2 '-' 9문항 회귀: 045 · 048). 합성 근거, 외부 API 없음."""
import pytest

from src.common.schemas import Candidate, Chunk, RetrievalResult, Status
from src.generation import answer as module
from tests.chunk_index import patch_chunk_index

INK, LASER = "DCP-T830DW", "MFC-L2805DW"


def chunk(cid: str, text: str, models) -> Chunk:
    return Chunk(chunk_id=cid, document_id=cid.split("#")[0], title="t", source_url="u", section="합성",
                 pdf_page=int(cid.split("#p")[1].split("#")[0]), text=text, applicable_models=list(models),
                 chunk_type="table_row", version="test", collected_at="2026-11-27")


DASH = chunk("BRO-INKJET-T830#p7#81", f"제품 브로슈어 사양표(PDF 7쪽)에서 {INK} 열이 '-'로 표시된 항목:\n"
             f"- 기능 > WebConnect: '-' ({INK} 칸에는 값이 기재되어 있지 않습니다)", [INK])
MAN_POWER = chunk("MAN-LASER-CVL2508#p623#02", "소비 전력 (평균) › 대기: 약 43 W (25 °C)", [LASER])
BRO_POWER = chunk("BRO-LASER-L2805#p5#31", "전력 소비량 (인쇄/대기): 약 470 W / 43 W", [LASER])
BRO_OTHER = chunk("BRO-LASER-L2805#p5#40", "최대 월간 인쇄량: 15,000 페이지", [LASER])
MAN_POWER_TEXT = f"{LASER}의 대기 소비 전력(평균)은 약 43 W입니다. [{MAN_POWER.chunk_id}]"


def run(monkeypatch, question, draft, context, models=None):
    patch_chunk_index(monkeypatch, list(context))
    from src.retrieval import base

    monkeypatch.setattr(base, "retrieve", lambda *a, **k: RetrievalResult(
        method="B_hybrid", query="q", filter_models=models or [],
        candidates=[Candidate(chunk_id=c.chunk_id, rank=i, score=1 / i) for i, c in enumerate(context, 1)]))
    monkeypatch.setattr(base, "get_chunks", lambda got: list(context))
    queue = [draft]
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(queue.pop(0), 20, 7))
    return module.answer(question)


# --- 048: '-' 칸 기호 한 줄은 문장으로 ------------------------------------------------------
@pytest.mark.parametrize("bare", ["WebConnect: -", "**WebConnect**: '-'", "- WebConnect : –", f"{INK} WebConnect: -."])
def test_bare_dash_symbol_line_becomes_a_sentence(bare):
    out = module._dash_symbol_lines_as_sentences(f"{bare} [{DASH.chunk_id}]", [DASH])
    assert "칸은 브로슈어 사양표에서 '-'로 표시되어 있으며, 값이 기재되어 있지 않습니다." in out
    assert out.endswith(f"[{DASH.chunk_id}]")
    assert not module.SUPPORT_NEGATION_RE.search(out)


def test_bare_dash_answer_goes_out_as_a_sentence(monkeypatch):
    result = run(monkeypatch, f"{INK}의 Web Connect는 브로슈어 사양표에서 어떤 표시로 되어 있나요?",
                 f"WebConnect: - [{DASH.chunk_id}]", [DASH], [INK])
    assert result.status == Status.ANSWERED
    assert result.answer == (f"WebConnect 칸은 브로슈어 사양표에서 '-'로 표시되어 있으며, 값이 기재되어 있지 않습니다. "
                             f"[{DASH.chunk_id}]")
    assert [c.chunk_id for c in result.citations] == [DASH.chunk_id]


@pytest.mark.parametrize("line", [
    f"WebConnect 칸은 '-'로 표시되어 있습니다. [{DASH.chunk_id}]",          # 이미 문장
    f"대기 전력: - [{MAN_POWER.chunk_id}]",                                  # '-' 칸 청크가 아님
    f"WebConnect: 지원 [{DASH.chunk_id}]",                                    # 기호가 아님
])
def test_other_lines_are_left_alone(line):
    assert module._dash_symbol_lines_as_sentences(line, [DASH, MAN_POWER]) == line


# --- 045: 질문이 지정한 출처를 먼저 인용 ----------------------------------------------------
BRO_Q = f"{LASER} 브로슈어의 대기 소비전력은?"


def test_different_source_text_is_not_assumed_equivalent(monkeypatch):
    result = run(monkeypatch, BRO_Q, MAN_POWER_TEXT, [MAN_POWER, BRO_OTHER, BRO_POWER], [LASER])
    assert result.status == Status.ANSWERED
    assert [c.chunk_id for c in result.citations] == [MAN_POWER.chunk_id]
    assert BRO_POWER.chunk_id not in result.answer


@pytest.mark.parametrize("question, context", [
    (f"{LASER}의 대기 소비전력은?", [MAN_POWER, BRO_POWER]),        # 출처를 지정하지 않음
    (BRO_Q, [MAN_POWER, BRO_OTHER]),                                # 지정 출처에 같은 값이 없음
])
def test_citation_unchanged_without_a_matching_requested_source(question, context):
    assert module._prefer_requested_source(MAN_POWER_TEXT, context, [LASER], question) == MAN_POWER_TEXT


def test_line_already_citing_requested_source_is_unchanged():
    line = f"{LASER}의 대기 소비 전력은 43 W입니다. [{BRO_POWER.chunk_id}]"
    assert module._prefer_requested_source(line, [MAN_POWER, BRO_POWER], [LASER], BRO_Q) == line


def test_requested_source_for_another_model_is_not_borrowed():
    other_model = chunk("BRO-LASER-L2805#p5#32", "전력 소비량 (인쇄/대기): 약 470 W / 43 W", ["HL-L2400D"])
    assert module._prefer_requested_source(MAN_POWER_TEXT, [MAN_POWER, other_model], [LASER], BRO_Q) == MAN_POWER_TEXT


def test_exact_duplicate_requested_source_is_independently_grounded():
    duplicate = chunk("BRO-LASER-L2805#p5#33", MAN_POWER.text, [LASER])
    out = module._prefer_requested_source(MAN_POWER_TEXT, [MAN_POWER, duplicate], [LASER], BRO_Q)
    assert f"[{duplicate.chunk_id}] [{MAN_POWER.chunk_id}]" in out


@pytest.mark.parametrize("value", ["인쇄 전력: 약 43 W", "대기: 약 43 W (30 °C)", "대기: 약 43 W"])
def test_same_number_other_item_or_condition_is_not_borrowed(value):
    candidate = chunk("BRO-LASER-L2805#p5#34", value, [LASER])
    assert module._prefer_requested_source(MAN_POWER_TEXT, [MAN_POWER, candidate], [LASER], BRO_Q) == MAN_POWER_TEXT


def test_partial_values_and_compound_source_do_not_add_citation():
    duplicate = chunk("BRO-LASER-L2805#p5#35", MAN_POWER.text, [LASER])
    partial = MAN_POWER_TEXT.replace("43 W", "43 W 및 99 W")
    assert module._prefer_requested_source(partial, [MAN_POWER, duplicate], [LASER], BRO_Q) == partial
    assert module._prefer_requested_source(MAN_POWER_TEXT, [MAN_POWER, duplicate], [LASER],
                                           BRO_Q + " 설명서와 비교") == MAN_POWER_TEXT


@pytest.mark.parametrize("label, models", [("다른 항목", [INK]), ("WebConnect", [LASER]), (f"{LASER} WebConnect", [INK])])
def test_dash_rewrite_requires_exact_item_and_model(label, models):
    line = f"{label}: - [{DASH.chunk_id}]"
    assert module._dash_symbol_lines_as_sentences(line, [DASH], models) == line
