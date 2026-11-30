"""테스트 공통 설정.

FINAL 완결성 보완(src.generation.final_completion)은 운영 기본 켜짐이지만, 기존 테스트는 LLM 호출 횟수와
답 원문을 정확히 검사하므로 기본으로 끈다. 완결성 보완 자체의 테스트(test_final_completion.py)만 켜 둔 채 실행한다.
"""
import pytest


@pytest.fixture(autouse=True)
def _final_completion_off(request, monkeypatch):
    if request.module.__name__.rsplit(".", 1)[-1] != "test_final_completion":
        monkeypatch.setenv("RAG_FINAL_COMPLETION", "0")
