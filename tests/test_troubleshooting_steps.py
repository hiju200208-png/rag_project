import pytest

from src.common.schemas import Chunk
from src.generation.troubleshooting_steps import certify, requested

MODEL = "MFC-L2805DW"
FAX = f"{MODEL}에서 인쇄 불가 오류가 생겼습니다. 다른 팩스 기기로 옮기는 메뉴와 데이터 없음의 뜻은?"
BLACK = "DCP-L2605DW가 페이지 전체를 검게 인쇄합니다. 어디를 청소하고 마지막에 무엇을 확인하나요?"


def source(page, section, text, kind, models):
    return Chunk(chunk_id=f"MAN-TEST#p{page}#01", document_id="MAN-TEST", pdf_page=page,
                 title="설명서", source_url="https://example.invalid/manual", version="1", collected_at="2026-01-01",
                 applicable_models=models, section=section, text=text, chunk_type=kind)


def test_quality_check_requires_every_menu_selection_with_its_confirmation():
    model = "DCP-T830DW"
    question = f"{model} 컬러 인쇄가 흐리고 줄무늬가 생깁니다. 점검 시트를 인쇄하는 메뉴는?"
    section = "유지보수 > 인쇄 품질 확인"
    sub = section + " › " + model
    anchor = source(10, section, "노즐이 막혔을 수 있습니다. 노즐 확인 패턴을 점검합니다.", "text", [model])
    first = source(11, sub, "1. 메뉴를 누릅니다.\n2. [유지 관리]를 선택합니다. OK를 누릅니다. "
                   "[품질 확인]을 선택합니다. OK를 누릅니다.\n3. 컬러 시작을 누릅니다. 인쇄 품질 점검 시트가 인쇄됩니다.\n"
                   "4. 네 가지 색상 블록을 확인합니다.\n모든 선이 선명하게 표시되면 a를 눌러 [Yes (예)]를 선택하고 중지/나가기를 누릅니다.\n"
                   "누락된 선이 있으면 b를 눌러 [No (아니오)]를 선택합니다.\n가장 일치하는 패턴을 선택하고 OK를 누릅니다.", "procedure", [model])
    last = source(12, sub, "프린트 헤드를 청소해야 하는 경우 컬러 시작을 누릅니다. 청소 절차가 완료되면 "
                  "a를 누릅니다. 그런 다음 컬러 시작을 누릅니다. 시트가 다시 인쇄됩니다.", "procedure", [model])
    result = certify(question, [model], [anchor], [anchor, first, last])
    assert result and "[유지 관리] > [품질 확인]" in result[0]
    different_action = first.model_copy(update={"text": first.text.replace("[품질 확인]을 선택합니다.", "[품질 확인]을 건너뜁니다.")})
    assert certify(question, [model], [anchor], [anchor, different_action, last]) is None


def test_corona_wire_uses_the_actual_black_sample_row_and_its_cleaning_steps():
    model = "DCP-L2605DW"
    row = source(10, "문제 해결 > 인쇄 품질 개선", "완전 검게 인쇄됨: 드럼 유니트 내부의 코로나 와이어를 청소합니다.", "table_row", [model])
    steps = source(18, "일반 유지보수 > 코로나 와이어 청소",
                   "1. 전면 커버를 엽니다.\n2. 어셈블리를 분리합니다.\n3. 녹색 탭을 왕복한 뒤 탭의 화살표가 드럼 유니트의 화살표와 정렬되어야 합니다.\n"
                   "4. 어셈블리를 다시 넣습니다.\n5. 전면 커버를 닫습니다.", "procedure", [model])
    text, refs = certify(BLACK, [model], [steps], [row, steps])
    assert refs == (row, steps) and steps.text.splitlines()[2] in text
    wrong = row.model_copy(update={"text":row.text.replace("완전 검게 인쇄됨:", "토너 얼룩:")})
    assert certify(BLACK, [model], [steps], [wrong, steps]) is None
    assert certify(BLACK, [model], [steps], [row.model_copy(update={"version":"previous"}), steps]) is None


def test_fax_transfer_requires_the_model_procedure_and_related_error():
    section = "오류 및 유지보수 메시지 > 팩스 전송"
    sub = section + " > 다른 팩스 기기로 팩스 전송"
    anchor = source(11, "오류 표", "[인쇄 불가] ##: 제품을 끄기 전에 데이터를 다른 팩스 기기나 자신의 컴퓨터로 전송하십시오.", "table_row", [MODEL])
    error = source(17, section, "[인쇄 불가] ##: 팩스를 다른 팩스 기기 또는 컴퓨터로 전송합니다.", "text", [MODEL])
    pre = source(18, sub, "다른 팩스 기기로 팩스를 전송하기 전에 기지국 ID를 설정해야 합니다.", "text", [MODEL])
    panel = source(19, sub + " › " + MODEL, "1. 메뉴 > 서비스 > 데이터 전송 > 팩스 전송을 선택합니다.\n"
                   "2. [데이터 없음]은 남아있는 팩스가 없다는 의미입니다. 대상 팩스 번호를 입력하고 시작을 누릅니다.", "procedure", [MODEL])
    text, refs = certify(FAX, [MODEL], [anchor], [anchor,error,pre,panel])
    assert refs == (anchor,error,pre,panel)
    assert all(line in text for line in panel.text.splitlines())
    wrong = panel.model_copy(update={"section": sub+" › MFC-L2885DW"})
    assert certify(FAX,[MODEL],[anchor],[error,pre,wrong]) is None
    assert certify(FAX,[MODEL],[anchor],[error,pre,panel,panel]) is None


@pytest.mark.parametrize("q", [FAX + " PC로 전송하는 단계도요.", FAX + " MFC-L2885DW와 비교해 주세요.",
                               FAX + " 네트워크 연결 방법도 알려 주세요."])
def test_extra_destinations_models_and_network_procedures_keep_the_normal_path(q):
    assert not requested(q, [MODEL])
