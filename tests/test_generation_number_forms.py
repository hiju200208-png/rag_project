"""같은 숫자의 다른 표기와 부분 답변 회수 (Day-4 자체 100문항 062·086·097 재생 진단). 합성 근거, 외부 API 없음."""
from src.common.schemas import Candidate, Chunk, RetrievalResult, Status
from src.generation import answer as module
from tests.chunk_index import patch_chunk_index

MODEL = "MFC-L2805DW"


def chunk(cid: str, text: str, models=(MODEL,)) -> Chunk:
    page = int(cid.split("#p")[1].split("#")[0])
    return Chunk(chunk_id=cid, document_id=cid.split("#")[0], title="t", source_url="u", section="합성",
                 pdf_page=page, text=text, applicable_models=list(models), chunk_type="text",
                 version="test", collected_at="2026-11-27")


def grounded(claim: str, c: Chunk, question: str = "질문") -> bool:
    return module._claims_are_grounded(f"{claim} [{c.chunk_id}]", [MODEL], [c], question=question)


# --- 다이얼 패드 입력: 원문은 한 자리씩 띄어 쓴다 ------------------------------------------
KEYPAD = chunk("MAN-LASER-CVL2508#p208#01", "3. 짧은 신호음이 두 번 들리면 9 5 4를 누릅니다.\n4. 새 번호 뒤에 # #를 누릅니다.")


def test_keypad_digits_spaced_in_source_support_the_joined_code():
    assert grounded("번호를 바꾸려면 짧은 신호음 두 번 뒤 `954`를 누릅니다.", KEYPAD)
    assert grounded("번호를 바꾸려면 짧은 신호음 두 번 뒤 954를 누릅니다.", KEYPAD)


def test_keypad_join_does_not_accept_a_different_code():
    assert not grounded("번호를 바꾸려면 짧은 신호음 두 번 뒤 `945`를 누릅니다.", KEYPAD)
    assert not grounded("번호를 바꾸려면 짧은 신호음 두 번 뒤 `95`를 누릅니다.", KEYPAD)


def test_spaced_digits_outside_keypad_input_are_not_joined():
    text = "표 1 2 3 열은 각각 다릅니다."
    assert module._normalize_numeric_text(text) == text


# --- 버전 표기: 원문 "macOS v14" = 답 "macOS 14" ------------------------------------------
MAC = chunk("MAN-INKJET-CVT830#p292#01",
            "macOS v14 및 macOS v13: Apple 메뉴 > 시스템 설정\nmacOS v12: Apple 메뉴 > 시스템 환경설정",
            models=("DCP-T830DW",))


def test_version_prefix_in_source_supports_plain_version_number():
    assert module._claims_are_grounded(
        f"DCP-T830DW · macOS 14: Apple 메뉴의 시스템 설정을 엽니다. [{MAC.chunk_id}]",
        ["DCP-T830DW"], [MAC], question="DCP-T830DW macOS 14에서 첫 설정 이름은?")


def test_version_prefix_does_not_invent_an_unlisted_version():
    assert not module._claims_are_grounded(
        f"DCP-T830DW · macOS 15: Apple 메뉴의 시스템 설정을 엽니다. [{MAC.chunk_id}]",
        ["DCP-T830DW"], [MAC], question="DCP-T830DW macOS 15에서 첫 설정 이름은?")


def test_unit_letter_after_a_number_is_not_a_version_prefix():
    assert module._normalize_numeric_text("전원: 220 V~240 V") == "전원: 220 V~240 V"


# --- 기본 설정(Day-4 통합 스위치 OFF)에서도 복합 질문의 근거 있는 부분은 남긴다 -------------------
def patch_search(monkeypatch, c: Chunk) -> None:
    patch_chunk_index(monkeypatch, [c])
    from src.retrieval import base

    monkeypatch.setattr(base, "retrieve", lambda *a, **k: RetrievalResult(
        method="B_hybrid", query="q", filter_models=[MODEL],
        candidates=[Candidate(chunk_id=c.chunk_id, rank=1, score=1.0)]))
    monkeypatch.setattr(base, "get_chunks", lambda got: [c])


def scripted(monkeypatch, *replies) -> list:
    queue = list(replies)
    prompts = []
    monkeypatch.setattr(module, "_call_llm", lambda prompt: prompts.append(prompt) or queue.pop(0))
    return prompts


POWER = chunk("MAN-LASER-CVL2508#p622#06", "소비 전력 (평균) › 피크: 약 920 W")


def test_compound_value_question_keeps_supported_part_without_integration(monkeypatch):
    patch_search(monkeypatch, POWER)
    assert not module.integration.enabled()
    good = f"- 피크 소비 전력은 약 920 W입니다. [{POWER.chunk_id}]"
    prompts = scripted(monkeypatch, module.LlmReply(f"{good}\n- 대기 전력은 근거에 나와 있지 않습니다.", 20, 7))

    result = module.answer(f"{MODEL}의 피크 소비 전력은 얼마인가요? 대기 전력은 얼마인가요?")

    assert result.status == Status.ANSWERED
    assert result.answer == good
    assert len(prompts) == 1  # 교정 호출 없이 바로


def test_single_value_question_with_missing_value_still_abstains_without_integration(monkeypatch):
    patch_search(monkeypatch, POWER)
    good = f"- 피크 소비 전력은 약 920 W입니다. [{POWER.chunk_id}]"
    scripted(monkeypatch, module.LlmReply(f"- 대기 전력은 근거에 나와 있지 않습니다.\n{good}", 20, 7))

    result = module.answer(f"{MODEL}의 대기 전력은 얼마인가요?")

    assert result.status == Status.INSUFFICIENT_EVIDENCE


# --- 교정이 "근거 부족"을 내도 첫 답의 근거 있는 줄은 남긴다 (Day-4 통합 스위치와 무관) ---------
RECEIVE = chunk("MAN-LASER-CVL2508#p176#01", "[수신 중]이 표시되면 송수화기를 내려놓습니다.")


def test_insufficient_correction_keeps_grounded_part_of_first_answer(monkeypatch):
    patch_search(monkeypatch, RECEIVE)
    assert not module.integration.enabled()
    good = f"- 송수화기를 내려놓습니다. [{RECEIVE.chunk_id}]"
    first = f"{good}\n- 원격 코드를 바꾸는 메뉴는 제공된 근거에서 확인할 수 없습니다."
    prompts = scripted(monkeypatch, module.LlmReply(first, 20, 7), module.LlmReply(module.INSUFFICIENT_MARKER, 30, 2))

    result = module.answer(f"{MODEL}에서 [수신 중]이 표시되면 어떻게 하나요? 원격 코드는 어느 메뉴에서 바꾸나요?")

    assert result.status == Status.ANSWERED
    assert result.answer == good
    assert [c.chunk_id for c in result.citations] == [RECEIVE.chunk_id]
    assert len(prompts) == 2
    assert (result.metrics.input_tokens, result.metrics.output_tokens) == (50, 9)  # 두 호출 모두 보고


def test_insufficient_correction_without_enough_grounded_lines_still_abstains(monkeypatch):
    patch_search(monkeypatch, RECEIVE)
    first = ("- 원격 코드를 바꾸는 메뉴는 제공된 근거에서 확인할 수 없습니다.\n"
             "- 바꿀 수 있는 자리 수도 제공된 근거에서 확인할 수 없습니다.\n"
             f"- 송수화기를 내려놓습니다. [{RECEIVE.chunk_id}]")
    scripted(monkeypatch, module.LlmReply(first, 20, 7), module.LlmReply(module.INSUFFICIENT_MARKER, 30, 2))

    result = module.answer(f"{MODEL}에서 [수신 중]이 표시되면 어떻게 하나요? 원격 코드는 어느 메뉴에서 바꾸나요?")

    assert result.status == Status.INSUFFICIENT_EVIDENCE  # 사실 줄의 절반 미만만 근거 → 기존 기준대로 보류
