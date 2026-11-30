"""Control sequence and scope from the public stored-fax printing procedure."""
import pytest

from src.common.schemas import Chunk
from src.generation.stored_fax_print import certify, requested


MODEL = "MFC-T930DW"
DIRECT = f"{MODEL} 메모리에 저장된 팩스는 어떻게 인쇄하나요?"
DIAGNOSIS = f"{MODEL} PC-FAX RESULT:NG 메모리 오류 시 제어판 인쇄 절차를 알려 주세요."


def row(page, kind, section, text):
    return Chunk(document_id="MAN-INKJET-CVT830", chunk_id=f"MAN-INKJET-CVT830#p{page}#01",
                 pdf_page=page, applicable_models=[MODEL], title="잉크젯 설명서",
                 source_url="https://example.invalid/inkjet", text=text, section=section,
                 version="KOR 버전 0", collected_at="2026-01-01", chunk_type=kind)


PRINT = row(186, "procedure", "메모리 수신 옵션 > 제품의 메모리에 저장된 팩스 인쇄",
            "• 이 기능은 흑백 팩스에서만 사용할 수 있습니다.\n"
            "• 팩스를 인쇄한 후 제품 메모리에서 삭제됩니다.\n1. 설정을 누릅니다.\n"
            "2. a 또는 b을 눌러 다음을 선택합니다. a. [팩스]을 선택합니다. OK를 누릅니다. "
            "b. [팩스 인쇄]를 선택합니다. OK를 누릅니다.\n3. c을 누릅니다.")
TROUBLE = row(353, "table_row", "전화 및 팩스 문제 › 팩스 송신",
              "PC- FAX 메시지를 송신하고 송신 확인 리포트에 RESULT:NG가 표시되면 제품의 메모리가 "
              "부족한 것일 수 있습니다. → 관련 정보: 제품의 메모리에 저장된 팩스 인쇄")
RECEIVE = row(185, "procedure", "팩스 수신 > PC-FAX 수신 기능을 사용하여 수신한 팩스를 컴퓨터로 전송",
              "컴퓨터를 꺼도 제품은 팩스를 수신하고 메모리에 저장합니다.")
REF = f"[{PRINT.chunk_id}]"


@pytest.mark.parametrize("route", [
    "[팩스 인쇄] 메뉴를 선택한 후 ▶를 누르세요.",
    "[설정] → [팩스] → [팩스 인쇄]로 이동합니다. 오른쪽 방향키를 누릅니다.",
    "팩스 인쇄 메뉴를 선택하고 OK를 누릅니다.",
    "[설정] > [팩스] > [팩스 인쇄]를 선택해 OK를 누른 뒤 c를 누릅니다.",
])
def test_expands_only_an_incomplete_affirmative_print_instruction(route):
    assert requested(DIRECT, [MODEL])
    plan = certify(MODEL, [PRINT], [], question=DIRECT)
    before = "출력 대상을 확인합니다. "
    extra = "\n용지를 준비합니다."
    result = plan.repair(before + route + " 인쇄한 팩스는 제품 메모리에서 삭제됩니다. " + REF + extra)
    assert result.startswith(before) and result.endswith(REF + extra)
    assert "[설정]을 누릅니다. 위·아래 화살표(▲/▼)로 [팩스]를 선택해 OK를 누르고, " in result
    assert "[팩스 인쇄]를 선택해 OK를 누른 뒤 오른쪽 화살표(▶)를 누릅니다." in result
    assert result.count("OK") == 2 and result.count("▶") == 1
    assert "흑백 팩스" in result and "인쇄한 팩스는 제품 메모리에서 삭제" in result
    assert plan.repair(result) == result


@pytest.mark.parametrize("line", [
    "[설정] > [팩스] > OK > [팩스 인쇄] > OK에서 마지막으로 ▶를 누릅니다. " + REF,
    "[팩스 인쇄] 메뉴를 선택하면 안 됩니다. " + REF,
    "[팩스 인쇄]를 선택합니다. [복사] 버튼을 누릅니다. " + REF,
    "[팩스 인쇄]를 선택하고 왼쪽 화살표를 누릅니다. " + REF,
    "[팩스 인쇄]를 선택하고 [뒤로]를 누릅니다. " + REF,
    "[설정] > OK > [팩스 인쇄]를 선택합니다. " + REF,
    "[팩스 인쇄]를 선택하고 ▶를 누릅니다.",
    f"[팩스 인쇄]를 선택하고 ▶를 누릅니다. {REF} [{TROUBLE.chunk_id}]",
])
def test_preserves_complete_contradictory_or_uncited_steps(line):
    assert certify(MODEL, [PRINT], [], question=DIRECT).repair(line) == line


def test_diagnostic_question_keeps_the_pc_off_and_pc_fax_evidence():
    assert requested(DIAGNOSIS, [MODEL])
    assert certify(MODEL, [PRINT, TROUBLE], [], question=DIAGNOSIS) is None
    assert certify(MODEL, [PRINT, TROUBLE, RECEIVE], [], question=DIAGNOSIS).chunks == (PRINT, TROUBLE, RECEIVE)
    wrong = RECEIVE.model_copy(update={"source_url":"https://example.invalid/other"})
    assert certify(MODEL, [PRINT, TROUBLE, wrong], [], question=DIAGNOSIS) is None
    assert not requested(DIRECT.replace("인쇄하나요", "재전송하나요"), [MODEL])
    assert not requested(DIRECT.replace(MODEL, "DCP-T830DW"), [MODEL])
    assert not requested(DIRECT + " Wi-Fi 연결 방법도 알려주세요.", [MODEL])


@pytest.mark.parametrize(("source","new"), [
    ("[팩스]을 선택합니다. OK", "[팩스]을 선택합니다. 중지"),
    ("3. c을", "3. d을"),
    ("흑백 팩스에서만", "모든 팩스에서"),
    ("메모리에서 삭제됩니다", "메모리에 남습니다"),
])
def test_refuses_to_infer_changed_buttons_or_unsupported_deletion(source, new):
    changed = PRINT.model_copy(update={"text":PRINT.text.replace(source,new)})
    assert certify(MODEL, [changed], [], question=DIRECT) is None
