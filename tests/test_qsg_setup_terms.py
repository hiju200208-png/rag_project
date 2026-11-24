import pytest

from src.retrieval.qsg_setup_terms import QSG_RULES, qsg_expansion_terms

PACK, SETUP, PHONE = [terms for _, terms, _ in QSG_RULES]


@pytest.mark.parametrize("question, expected", [
    ("DCP-T835DW를 설치할 때 제품에서 먼저 제거해야 하는 것은 무엇입니까?", [PACK]),
    ("DCP-T830DW 포장을 푼 다음 용지함에 무엇을 넣나요?", [PACK]),
    ("DCP-L2640DW 포장을 풀고 나서 용지함에는 무엇을 해야 하나요?", [PACK]),
    ("DCP-T730DW를 처음 설치할 때 용지함에 어떤 용지를 넣나요?", [SETUP]),
    ("보호 테이프를 어디서 떼나요?", [PACK]),
    ("제품 언박싱 방법", [PACK]),
    ("제품 구성품을 확인하고 싶어요", [PACK]),
    ("처음 설치하고 잉크 채우는 법", [SETUP]),
    ("초기 설정을 어떻게 하나요?", [SETUP]),
    ("빠른 설정 가이드가 필요해요", [SETUP]),
    ("MFC-T930DW를 팩스기로 사용할 때 전화선은?", [PHONE]),
    ("전화 케이블 연결 방법", [PHONE]),
    ("포장을 풀고 처음 설치할 때 전화선을 연결하려면?", [PACK, SETUP, PHONE]),
    ("DCP-T830DW 운반용 포장 방법", []),
    ("MFC-L2805DW 배송용 재포장", []),
    ("운송 전 제품을 다시 포장하려면?", []),
    ("반송용 포장 방법", []),
    ("이사 전에 프린터 포장하기", []),
    ("MFC-L2885DW 모든 설정 초기 설정으로 재설정", []),
    ("DCP-T730DW 네트워크 초기 설정으로 초기화", []),
    ("출고시 초기 설정으로 복원", []),
    ("공장 설정으로 세팅", []),
    ("MFC-T930DW 전화선 간섭", []),
    ("MFC-L2805DW 전화선 호환성 설정", []),
    ("전화선 잡음 해결", []),
    ("전화 케이블 통신 오류", []),
    ("토너 카트리지 교체 방법", []),
    ("용지 걸림 해결", []),
    ("본체 무게는 얼마인가요?", []),
    ("네트워크 설정 초기화", []),
    ("운반용 포장과 전화선 연결 방법", [PHONE]),
    ("전화선 간섭과 처음 설치 방법", [SETUP]),
    ("", []),
])
def test_qsg_intent_guard(question, expected):
    assert qsg_expansion_terms(question) == expected
