"""질문에서 모델 코드 추출 (DCP-T830DW, dcp t830dw 등). 한 질문에 여러 모델이 나올 수 있다."""
from __future__ import annotations

import re

from .config import out_of_scope_model_codes, target_model_codes


def _norm(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", s.upper())


def _find(question: str, codes: list[str]) -> list[str]:
    q = _norm(question)
    # 긴 코드부터 찾아 MFC-L2880DWXL 안의 MFC-L2880DW 같은 부분 일치를 막는다
    found: list[str] = []
    for code in sorted(codes, key=len, reverse=True):
        n = _norm(code)
        if n in q:
            found.append(code)
            q = q.replace(n, " ")
    return sorted(found, key=lambda c: _norm(question).find(_norm(c)))


def extract(question: str) -> list[str]:
    """지정 10개 모델 중 질문에 나온 것 (질문 순서)."""
    return [c for c in _find(question, target_model_codes() + out_of_scope_model_codes())
            if c in target_model_codes()]


def extract_out_of_scope(question: str) -> list[str]:
    """설명서에는 있지만 범위 밖인 모델 → out_of_scope 상태 판정용."""
    return [c for c in _find(question, target_model_codes() + out_of_scope_model_codes())
            if c in out_of_scope_model_codes()]
