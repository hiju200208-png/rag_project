"""Model- and situation-scoped fixes for external answering-machine setup drafts."""
import pytest

from src.common.schemas import Chunk
from src.generation import tad_setup


MODEL = "MFC-L2805DW"
QUERY = f"{MODEL} 외부 TAD 설치 시 벨 횟수와 제품의 벨소리 지연 적용 여부는?"
SECTION = "팩스 > 전화 서비스 및 외부 장치 > 외부 TAD(자동 응답기)"
RULE = "외부 TAD는 벨울림이 네 번 울리기 전에 응답해야 합니다(두 번 벨울림 권장)."
DELAY = "제품의 벨소리 지연 설정은 적용되지 않습니다."


def chunk(page, section, text, kind):
    return Chunk(document_id="MAN-TEST", chunk_id=f"MAN-TEST#p{page}#01", pdf_page=page,
                 applicable_models=[MODEL], title="Brother 설명서", section=section,
                 source_url="https://example.invalid/manual", version="1", collected_at="2026-01-01",
                 text=text, chunk_type=kind)


SETUP = chunk(10, SECTION, RULE, "text")
CONNECT = chunk(11, SECTION + " > 외부 TAD 연결", f"외부 TAD 연결 ({DELAY})", "procedure")
FAULT = chunk(20, "문제 해결 > 전화 및 팩스 문제", "팩스를 수신할 수 없습니다.: 자동 응답기의 벨 횟수를 줄입니다.", "table_row")
RECEIVE = chunk(25, "팩스 > 수신 모드", "팩스/전화 모드의 벨 횟수입니다.", "text")
ROWS = [FAULT, SETUP, CONNECT, RECEIVE]
DRAFT = (f"수신 모드를 선택합니다. [{RECEIVE.chunk_id}]\n"
         f"자동 응답기의 응답 벨 횟수는 2회로 설정합니다. [{FAULT.chunk_id}]\n"
         f"외부 TAD 모드의 별도 설정값은 안내되어 있지 않습니다. [{RECEIVE.chunk_id}]")


def test_replaces_fault_setting_and_quotes_scoped_delay_without_overwriting_other_claims():
    repaired, rows = tad_setup.repair(QUERY, [MODEL], DRAFT, ROWS, [])
    assert repaired.startswith(DRAFT.splitlines()[0] + "\n")
    assert f"{RULE} [{SETUP.chunk_id}]" in repaired
    assert f"외부 TAD를 연결한 경우 {DELAY} [{CONNECT.chunk_id}]" in repaired
    assert FAULT.chunk_id not in repaired and "안내되어 있지" not in repaired
    assert rows == ROWS
    assert tad_setup.repair(QUERY, [MODEL], repaired, ROWS, []) is None


def test_range_from_troubleshooting_is_replaced_by_this_editions_verbatim_installation_rule():
    rule = "외부 TAD는 5회 벨소리 내에 응답해야 합니다(3회 벨소리로 설정 권장)."
    other = SETUP.model_copy(update={"text": rule})
    line = f"코드는 LINE 단자에 연결합니다. [{RECEIVE.chunk_id}]"
    draft = line + f" / 안내된 설정은 **1~2회 울리기 전에 응답**하도록 하는 것입니다. [{FAULT.chunk_id}]"
    result, _ = tad_setup.repair(f"{MODEL} 외부 자동 응답기 설치 때 벨 몇 번이 권장되나요?",
                                 [MODEL], draft, [other, FAULT, RECEIVE], [])
    assert result == line + f" / {rule} [{SETUP.chunk_id}]"


def test_keeps_a_shared_citation_when_the_same_block_contains_an_independent_fact():
    mixed = f"수신 상태는 표시창에서 확인합니다. {DRAFT.splitlines()[1]}"
    repaired, _ = tad_setup.repair(QUERY, [MODEL], mixed, ROWS, [])
    assert repaired.startswith("수신 상태는 표시창에서 확인합니다.")
    assert f"[{SETUP.chunk_id}]" in repaired and f"[{FAULT.chunk_id}]" in repaired


@pytest.mark.parametrize("question,rows", [
    (QUERY, [FAULT, RECEIVE]),
    (QUERY, [FAULT, CONNECT, RECEIVE, SETUP.model_copy(update={"applicable_models": ["MFC-T930DW"]})]),
    (QUERY, [FAULT, SETUP, RECEIVE, CONNECT.model_copy(update={"version": "2"})]),
    (QUERY, [*ROWS, chunk(12, SECTION, RULE, "text")]),
    (f"{MODEL} 외부 TAD를 연결했는데 팩스 수신 장애가 생겼어요. 벨 횟수는?", ROWS),
])
def test_requires_applicable_unambiguous_installation_evidence_in_current_context(question, rows):
    assert tad_setup.repair(question, [MODEL], DRAFT, rows, ROWS) is None
