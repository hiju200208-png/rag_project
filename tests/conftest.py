"""테스트 공통 설정.

운영 기본값인 거부 재확인(RAG_REFUSAL_RECHECK, 기본 ON)은 첫 거부 뒤 LLM을 한 번 더 부른다.
기존 테스트는 거부 경로의 단일 호출 동작을 검증하므로 기본은 끄고,
재확인 동작은 해당 테스트에서 명시적으로 켠다 (tests/test_refusal_recheck.py).
"""
import pytest

from src.common import config


@pytest.fixture(autouse=True)
def _refusal_recheck_off_by_default(monkeypatch):
    monkeypatch.setitem(config.GENERATION, "refusal_recheck", False)
