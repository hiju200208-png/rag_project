"""Synthetic checks for the selected, default-off PR #86 candidates."""
from types import SimpleNamespace

import pytest

from src.common import config
from src.generation import answer, scope_rules
from src.retrieval.message_expansion import message_expansion_tokens
from src.data import context_supplements as supplements


@pytest.mark.parametrize("q", ["DCP-L2605DW의 현재 판매가는 얼마인가요?",
                              "MFC-T930DW의 실제 남은 잉크량을 ml로 알려 주세요.",
                              "HL-L2464DW의 CPU 제조사와 부품 번호를 알려 주세요."])
def test_scope_explicit_value(q):
    assert scope_rules.check(q) is not None


@pytest.mark.parametrize("q", ["DCP-L2605DW의 원고 최대 무게를 그램 단위로 알려 주세요.",
                              "관리자 암호를 어디서 확인하나요?",
                              "현재 판매가와 인쇄 속도를 함께 알려 주세요.",
                              "기본 암호의 실제 문자열 확인 방법은 무엇인가요?",
                              "USB 메모리의 실제 문자열을 인쇄하는 법은?"])
def test_scope_ambiguous_or_in_scope(q):
    assert scope_rules.check(q) is None


def test_scope_short_circuit(monkeypatch):
    monkeypatch.setitem(config.GENERATION, "pr86_scope_rules", True)
    monkeypatch.setattr(answer, "_call_llm", lambda *a, **k: pytest.fail("LLM invoked"))
    r = answer.answer("DCP-L2605DW의 현재 판매가는 얼마인가요?")
    assert r.status.value == "insufficient_evidence" and not r.retrieved_chunk_ids


def test_message_tokens_keep_model_and_message_context():
    def c(text, model, kind="table_row"):
        return SimpleNamespace(chunk_id=text, text=text, applicable_models=[model],
                               chunk_type=kind, section="문제 해결 > 오류 및 유지보수 메시지")
    store = SimpleNamespace(all=lambda: [c("[합성 오류] › 원인: 조치", "DCP-L2605DW"),
                                         c("[다른 메시지] › 원인: 조치", "MFC-L2885DW"),
                                         c("[설정 메뉴] › 조치", "DCP-L2605DW", "procedure")])
    assert message_expansion_tokens("DCP-L2605DW에 [합성 오류]가 뜹니다", store, ["DCP-L2605DW"])
    assert not message_expansion_tokens("합성 오류 원고 사양", store, ["DCP-L2605DW"])
    assert not message_expansion_tokens("[다른 메시지]가 뜹니다", store, ["DCP-L2605DW"])
    assert not message_expansion_tokens("[설정 메뉴]가 뜹니다", store, ["DCP-L2605DW"])


def test_review_only_collect(monkeypatch):
    monkeypatch.setattr(supplements, "table_model_rows", lambda *a: {"synthetic": ["candidate A"]})
    monkeypatch.setattr(supplements, "missing_footnotes", lambda *a: {"synthetic": ["candidate B"]})
    assert supplements.collect([]) == {"synthetic": ["candidate A", "candidate B"]}
