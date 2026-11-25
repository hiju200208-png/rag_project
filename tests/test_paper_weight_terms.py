"""Public-manual vocabulary aliases; no product facts or hidden evaluation items."""
import pytest

from src.retrieval.manual_terms import manual_expansion_terms
from src.retrieval.rewrite import expansion_terms, expansion_tokens
from src.retrieval.tokenizer import tokenize

ALIAS = "용지 무게 중량"


@pytest.mark.parametrize("question", [
    "평량 범위가 궁금합니다", "급지할 수 있는 종이의 평량", "지원 grammage 문의",
    "용지 중량 제한", "종이중량 기준", "평량 제한이 없나요?",
])
def test_explicit_paper_weight_alias(question):
    assert ALIAS in manual_expansion_terms(question)
    assert ALIAS in expansion_terms(question)


@pytest.mark.parametrize("question", [
    "프린터 본체 무게", "제품 중량", "몸무게", "원고 무게", "문서의 무게",
    "스캐너 유리 허용 하중", "ADF 장치 무게", "용지 두께", "용지 크기",
    "평량이 아니라 본체 무게", "용지 중량 말고 제품 무게",
    "평량 제외하고 크기만", "grammage 대신 본체 무게", "",
])
def test_no_new_alias_for_other_intents(question):
    assert ALIAS not in manual_expansion_terms(question)
    assert ALIAS not in expansion_terms(question)


def test_separate_positive_mention_survives_exclusion():
    assert ALIAS in manual_expansion_terms("평량 말고 두께? 별도로 용지 중량도 알려 주세요.")


def test_token_expansion_is_additive_and_deduplicated():
    question = "DCP-T830DW 용지 평량"
    extra = expansion_tokens(question)
    original = tokenize(question)
    assert set(tokenize("무게 중량")) <= set(extra)
    assert not set(extra) & set(original)
    assert len(extra) == len(set(extra))
    assert "dcpt830dw" in original


def test_no_value_or_unit_inferred():
    assert set(expansion_tokens("평량")) == set(tokenize(ALIAS)) - set(tokenize("평량"))


def test_other_manual_rules_retained():
    assert manual_expansion_terms("조작 패널") == ["제어판"]
    assert manual_expansion_terms("드럼 유닛 초기화") == []
    assert manual_expansion_terms("드럼 유닛") == ["드럼 유니트"]
