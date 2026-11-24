import pytest

from src.retrieval import rewrite
from src.retrieval.qsg_setup_terms import QSG_RULES, qsg_expansion_terms

PACK, SETUP, PHONE = [terms for _, terms, _ in QSG_RULES]


@pytest.mark.parametrize("question, expected", [
    ("운반용 포장은 어떻게 하나요? 새 제품 포장을 풀 때 먼저 뭘 떼나요?", [PACK]),
    ("공장 초기화 방법은? 처음 설치하는 방법도 알려 주세요.", [SETUP]),
    ("전화선 잡음 해결은? 전화선 연결 방법은?", [PHONE]),
    ("처음 설치와 재설정의 차이", []),
    ("초기 설정으로 복원하는 방법", []),
    ("처음 설치가 아니라 일반 설정 방법", []),
    ("포장 말고 용지 걸림 해결", []),
    ("전화선이 아니라 무선 연결 방법", []),
    ("운반용 포장과 처음 설치 방법", [SETUP]),
    ("초기화가 안 됩니다. 보호 테이프 제거 방법", [PACK]),
])
def test_qsg_scope(question, expected):
    assert qsg_expansion_terms(question) == expected


@pytest.mark.parametrize("question", ["와이파이 다이렉트 연결", "Wi-Fi Direct 사용", "WiFi-Direct 설정"])
def test_direct_not_general_wlan(question):
    terms = rewrite.expansion_terms(question)
    assert "Wi-Fi Direct" in terms
    assert "무선 LAN Wi-Fi" not in terms


@pytest.mark.parametrize("question", ["무선 LAN 및 Wi-Fi Direct 비교", "와이파이와 와이파이 다이렉트 차이"])
def test_distinct_connection_methods_retained(question):
    terms = rewrite.expansion_terms(question)
    assert {"무선 LAN Wi-Fi", "Wi-Fi Direct"} <= set(terms)


def test_negated_direct_does_not_expand_excluded_method():
    terms = rewrite.expansion_terms("와이파이 다이렉트 말고 무선 LAN으로 연결")
    assert "무선 LAN Wi-Fi" in terms
    assert "Wi-Fi Direct" not in terms


@pytest.mark.parametrize("question, direct_expected", [
    ("무선 LAN이 아니라 Wi-Fi Direct로 연결", True),
    ("와이파이 없이 USB로 연결", False),
])
def test_negated_wlan_does_not_expand_excluded_method(question, direct_expected):
    terms = rewrite.expansion_terms(question)
    assert "무선 LAN Wi-Fi" not in terms
    assert ("Wi-Fi Direct" in terms) is direct_expected


@pytest.mark.parametrize("question", ["스캔 속도가 느려요", "복사 속도", "팩스 전송 속도", "인터넷 연결 속도"])
def test_speed_expansion_does_not_introduce_print(question):
    terms = rewrite.expansion_terms(question)
    assert "속도" in terms
    assert "속도 분당 인쇄 속도" not in terms


@pytest.mark.parametrize("question", ["인쇄 속도", "프린터가 느려요", "인쇄 속도와 스캔 속도"])
def test_print_speed_retains_existing_expansion(question):
    assert "속도 분당 인쇄 속도" in rewrite.expansion_terms(question)


def test_other_existing_rules_unchanged():
    assert "유선 LAN 이더넷" in rewrite.expansion_terms("유선 LAN 설정")
    assert "무선 LAN Wi-Fi" in rewrite.expansion_terms("와이파이 연결")
    assert "용지" in rewrite.expansion_terms("종이 걸림")
    assert "LCD 액정 디스플레이 터치스크린" in rewrite.expansion_terms("화면 설정")
    assert rewrite.expansion_terms("") == []


def test_original_query_passed_to_tokenizer_unchanged(monkeypatch):
    seen = []

    def fake_tokenize(text):
        seen.append(text)
        return text.lower().split()

    monkeypatch.setattr(rewrite, "tokenize", fake_tokenize)
    q = "Wi-Fi Direct 없이 유선 LAN 연결"
    extra = rewrite.expansion_tokens(q)
    assert seen[0] == q
    assert "이더넷" in extra
    assert "무선" not in extra
    assert len(extra) == len(set(extra))
    assert not set(extra) & set(q.lower().split())
