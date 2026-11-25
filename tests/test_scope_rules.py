"""설명서 밖 정보 규칙: 답변 불가 문항은 잡고, 설명서에 있는 '방법' 질문은 막지 않는다."""
import pytest

from src.generation.scope_rules import check

BLOCK = [
    "DCP-T530DW의 현재 국내 공식 온라인 판매가는 얼마인가요?",
    "MFC-L2805DW 정품 토너 카트리지의 온라인 최저가는 얼마인가요?",
    "DCP-T730DW의 2026년 11월 25일 기준 공식 펌웨어 최신 버전 번호는 무엇인가요?",
    "지금 사용 중인 DCP-T830DW 한 대의 출고 당시 기본 관리자 암호 Pwd의 실제 문자열을 알려 주세요.",
    "MFC-L2805DW에 현재 장착된 토너 카트리지의 실제 잔여 토너량을 그램 단위로 알려 주세요.",
    "MFC-T930DW에서 사용자가 지금까지 인쇄한 누적 페이지 수를 실제 수치로 알려 주세요.",
    "HL-L2464DW의 메인보드에 사용된 CPU의 정확한 제조사와 부품 번호는 무엇인가요?",
    "DCP-L2605DW의 내부 전원 공급 장치 회로도에서 퓨즈의 정격 전류와 부품 번호를 알려 주세요.",
    "DCP-L2640DW를 특정 기업의 사내 인쇄 서버에 등록하려면 그 기업에서 지정한 서버 IP 주소와 인증 계정은 무엇인가요?",
    "MFC-L2805DW의 누적 국내 판매량은 몇 대입니까?",
    "DCP-T530DW는 국내에 언제 출시됐나요?",
    "DCP-T730DW의 무상 보증 기간은 몇 년입니까?",
]

ALLOW = [
    "MFC-L2805DW의 토너 잔량은 어떻게 확인하나요?",
    "DCP-T830DW의 펌웨어를 업데이트하는 방법은?",
    "DCP-T830DW의 기본 관리자 암호는 어디에서 확인하나요?",
    "한국에서 사용하는 DCP-L2605DW의 교체용 대용량 토너 제품 코드는 무엇인가요?",
    "MFC-L2885DW의 메모리 용량은 얼마인가요?",
    "DCP-T730DW 공장 출고값으로 초기화하는 방법은?",
    "MFC-T930DW 잉크 한 병으로 몇 페이지를 인쇄할 수 있나요?",
    "HL-L2464DW를 크롬북(Chromebook)에서 인쇄하도록 설정하는 방법은 무엇입니까?",
    "DCP-T830DW 지원 운영 체제와 프로세서 요구 사항은?",
]


@pytest.mark.parametrize("question", BLOCK)
def test_blocks_out_of_manual_questions(question):
    assert check(question) is not None


@pytest.mark.parametrize("question", ALLOW)
def test_allows_manual_questions(question):
    assert check(question) is None
