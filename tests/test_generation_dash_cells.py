"""브로슈어 사양표 '-' 칸과 설명서의 명시적 미지원을 구분한다 (Day-5 팀 합의). 합성 근거, 외부 API 없음."""
import pytest

from src.common.schemas import Chunk
from src.generation import answer as module
from tests.chunk_index import patch_chunk_index

MODEL = "DCP-T830DW"


def chunk(cid: str, text: str, models=(MODEL,)) -> Chunk:
    return Chunk(chunk_id=cid, document_id=cid.split("#")[0], title="t", source_url="u", section="합성",
                 pdf_page=int(cid.split("#p")[1].split("#")[0]), text=text, applicable_models=list(models),
                 chunk_type="table_row", version="test", collected_at="2026-11-27")


# #118 형식: 대상 모델 열이 '-'인 항목만 모은 모델 전용 청크
DASH = chunk("BRO-INKJET-T830#p7#09",
             f"제품 브로슈어 사양표(PDF 7쪽)에서 {MODEL} 열이 '-'로 표시된 항목:\n"
             f"- 팩스 > 팩스 메모리: '-' ({MODEL} 칸에는 값이 기재되어 있지 않습니다)")
# 문구가 바뀌어 "없습니다"가 들어가도 '-' 행은 미지원 근거가 아니어야 한다
DASH_REWORDED = chunk("BRO-INKJET-T830#p7#10", f"- 팩스 > 팩스 메모리: '-' ({MODEL} 칸에는 값이 없습니다)")
# 설명서의 명시적 미지원 문장 (합성)
MANUAL_NO = chunk("MAN-INKJET-CVT830#p20#01", f"{MODEL}는 팩스 기능을 지원하지 않습니다.")
CTX = [DASH, DASH_REWORDED, MANUAL_NO]
Q = f"{MODEL}의 팩스 메모리는 어떻게 되나요?"


def grounded(text: str) -> bool:
    return module._claims_are_grounded(text, [MODEL], CTX, question=Q)


@pytest.mark.parametrize("dash", [DASH, DASH_REWORDED])
@pytest.mark.parametrize("claim", [
    f"{MODEL}는 팩스 메모리를 지원하지 않습니다.",
    f"{MODEL}는 팩스 메모리가 미지원입니다.",
    f"{MODEL}는 브로슈어 사양표에 '-'로 표시되어 있어 팩스 메모리를 지원하지 않습니다.",
])
def test_dash_cell_alone_does_not_confirm_unsupported(dash, claim):
    assert not grounded(f"{claim} [{dash.chunk_id}]")


@pytest.mark.parametrize("claim", [
    f"브로슈어 사양표에서 {MODEL}의 팩스 메모리 칸은 '-'로 표시되어 값이 없습니다.",
    f"{MODEL}의 팩스 메모리는 브로슈어 사양표에 ‘-’로 표시되어 있습니다.",
])
def test_reporting_the_dash_marking_is_grounded(claim):
    assert grounded(f"{claim} [{DASH.chunk_id}]")


def test_explicit_manual_statement_still_supports_unsupported():
    assert grounded(f"{MODEL}는 팩스 기능을 지원하지 않습니다. [{MANUAL_NO.chunk_id}]")


# --- 초안에 미지원 결론이 섞여도 '-' 표시 부분은 남기고 보류하지 않는다 (희주님 회귀: 나경 043·047·048) ---
ASK = f"{MODEL} 브로슈어 사양표에서 팩스 메모리 전송 칸은 어떻게 표시돼 있어?"
REPORT = f"브로슈어 사양표에서 {MODEL}의 팩스 메모리 전송 칸은 '-'로 표시되어 있습니다."


def run_answer(monkeypatch, *drafts, context=(DASH,)):
    patch_chunk_index(monkeypatch, list(context))
    from src.common.schemas import Candidate, RetrievalResult
    from src.retrieval import base

    monkeypatch.setattr(base, "retrieve", lambda *a, **k: RetrievalResult(
        method="B_hybrid", query="q", filter_models=[MODEL],
        candidates=[Candidate(chunk_id=c.chunk_id, rank=i, score=1 / i) for i, c in enumerate(context, 1)]))
    monkeypatch.setattr(base, "get_chunks", lambda got: list(context))
    queue, prompts = list(drafts), []
    monkeypatch.setattr(module, "_call_llm", lambda prompt: prompts.append(prompt) or module.LlmReply(queue.pop(0), 20, 7))
    return module.answer(ASK), prompts


@pytest.mark.parametrize("draft", [
    # 한 줄에 표시 상태 + 미지원 결론 (쉼표로 이어진 절)
    f"브로슈어 사양표에서 {MODEL}의 팩스 메모리 전송 칸은 '-'로 표시되어 있어, 팩스 기능을 지원하지 않습니다. [{DASH.chunk_id}]",
    # 한 줄에 두 문장
    f"{REPORT} 따라서 {MODEL}는 팩스 메모리 전송을 지원하지 않습니다. [{DASH.chunk_id}]",
    # 표시 상태 줄 + 미지원 결론 줄
    f"- {REPORT} [{DASH.chunk_id}]\n- 즉 {MODEL}는 이 기능을 지원하지 않습니다. [{DASH.chunk_id}]",
])
def test_dash_marking_survives_when_draft_adds_unsupported_conclusion(monkeypatch, draft):
    result, prompts = run_answer(monkeypatch, draft)

    assert result.status == module.Status.ANSWERED
    assert "'-'로 표시되어 있" in result.answer
    assert not module.SUPPORT_NEGATION_RE.search(result.answer)
    assert [c.chunk_id for c in result.citations] == [DASH.chunk_id]
    assert len(prompts) == 1  # 교정 호출 없이 바로


def test_value_not_listed_clause_is_kept_and_closed_as_a_sentence():
    line = (f"- {MODEL}의 팩스 메모리 전송 칸은 '-'로 표시되어 있으며, 수치나 지원 값은 기재되어 있지 않아 "
            f"미지원으로 보입니다. [{DASH.chunk_id}]")
    assert module._without_dash_only_negation(line, CTX) == (
        f"- {MODEL}의 팩스 메모리 전송 칸은 '-'로 표시되어 있습니다. 수치나 지원 값은 기재되어 있지 않습니다. "
        f"[{DASH.chunk_id}]")


def test_unsupported_conclusion_first_keeps_the_dash_clause():
    line = f"{MODEL}는 팩스 메모리 전송을 지원하지 않으며, 사양표에는 '-'로 표시되어 있습니다. [{DASH.chunk_id}]"
    assert module._without_dash_only_negation(line, CTX) == f"사양표에는 '-'로 표시되어 있습니다. [{DASH.chunk_id}]"


def test_only_unsupported_conclusion_from_dash_cell_still_abstains(monkeypatch):
    only = f"{MODEL}는 팩스 메모리 전송을 지원하지 않습니다. [{DASH.chunk_id}]"
    result, prompts = run_answer(monkeypatch, only, only)

    assert result.status != module.Status.ANSWERED
    assert len(prompts) == 2


def test_manual_backed_negation_is_left_to_the_normal_check(monkeypatch):
    draft = (f"- {REPORT} [{DASH.chunk_id}]\n"
             f"- 설명서: {MODEL}는 팩스 기능을 지원하지 않습니다. [{MANUAL_NO.chunk_id}]")
    result, _ = run_answer(monkeypatch, draft, context=(DASH, MANUAL_NO))

    assert result.status == module.Status.ANSWERED
    assert result.answer == draft
    assert module._without_dash_only_negation(draft.splitlines()[1], CTX) is None


def test_answer_can_keep_dash_marking_and_manual_statement_apart():
    text = (f"- 브로슈어 사양표: {MODEL}의 팩스 메모리 칸은 '-'로 표시되어 값이 없습니다. [{DASH.chunk_id}]\n"
            f"- 설명서: {MODEL}는 팩스 기능을 지원하지 않습니다. [{MANUAL_NO.chunk_id}]")
    assert grounded(text)
