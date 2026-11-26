import pytest

from src.retrieval import rewrite
from src.retrieval.manual_terms import manual_expansion_terms
from src.retrieval.qsg_setup_terms import QSG_RULES, qsg_expansion_terms

SETUP = QSG_RULES[1][1]


def test_drum_reset_does_not_add_generic_component_alias():
    assert "드럼 유니트" not in manual_expansion_terms("드럼 유닛을 초기화하려면?")


@pytest.mark.parametrize("question, term", [
    ("조작 패널에서 설정하려면?", "제어판"),
    ("조작부 버튼이 안 눌려요", "제어판"),
    ("control panel 설정", "제어판"),
    ("수동 급지구에 넣는 법", "수동 급지 슬롯"),
    ("수동 공급 슬롯에 용지를 넣으려면?", "수동 급지 슬롯"),
    ("드럼 유닛 교체 방법", "드럼 유니트"),
    ("신원 확인 카드의 뒷면도 복사하나요?", "ID 카드"),
    ("슬립 모드에서 나오지 않아요", "절전 모드"),
    ("sleep mode 시간", "절전 모드"),
    ("정숙 모드 끄는 방법", "정숙 모드 저소음 모드"),
    ("저소음 모드에서 속도가 달라지나요?", "정숙 모드 저소음 모드"),
    ("자동 전원 꺼짐 설정", "자동 전원 끄기 자동 전원 Off 모드"),
    ("출력 작업 취소", "인쇄 작업 취소"),
    ("팩스 받는 모드 설정", "수신 모드"),
    ("무선 설정 위저드 실행", "무선 설정 마법사"),
])
def test_explicit_manual_alias(question, term):
    assert term in manual_expansion_terms(question)
    assert term in rewrite.expansion_terms(question)


@pytest.mark.parametrize("question", [
    "설정 어디에 있어요?", "화면 메뉴가 안 보여요", "버튼이 안 눌려요",
    "대기 중 오류", "전원을 끄는 법", "팩스 보내는 방식", "복사 취소", "드럼 소리",
    "공유기 연결 설정", "자동 양면 복사 여부",
])
def test_generic_phrase_does_not_guess_menu(question):
    assert manual_expansion_terms(question) == []


@pytest.mark.parametrize("question", [
    "스캔 해상도 세팅", "무선 네트워크 세팅", "인쇄 품질 세팅", "팩스 세팅",
    "메뉴 세팅", "초기 설정이 아니라 네트워크 설정", "초기 세팅 대신 수동 설정",
])
def test_general_or_excluded_setup_does_not_expand_to_qsg(question):
    assert SETUP not in qsg_expansion_terms(question)


@pytest.mark.parametrize("question", [
    "최초 설치 방법", "첫 세팅은 어떻게 하나요?", "처음 셋업 방법", "초기 세팅 방법",
])
def test_explicit_initial_setup_retained(question):
    assert SETUP in qsg_expansion_terms(question)


def test_multiple_manual_aliases_keep_both_and_do_not_assert_support():
    q = "절전 모드 말고 정숙 모드에서 드럼 유닛 교체가 가능한가요?"
    terms = manual_expansion_terms(q)
    assert terms == ["드럼 유니트", "정숙 모드 저소음 모드"]
    assert all("지원" not in term for term in terms)


def test_explicit_negative_condition_preserved_in_raw_query(monkeypatch):
    seen = []

    def tokenize(text):
        seen.append(text)
        return text.lower().split()

    monkeypatch.setattr(rewrite, "tokenize", tokenize)
    q = "조작 패널 없이 슬립 모드를 해제할 수 없나요?"
    added = rewrite.expansion_tokens(q)
    assert seen[0] == q
    assert {"제어판", "절전"} <= set(added)
    assert len(added) == len(set(added))
