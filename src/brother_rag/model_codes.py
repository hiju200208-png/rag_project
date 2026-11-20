"""질문에서 지정 모델 코드 추출 (DCP-T830DW, dcp t830dw, T830 등)."""
from __future__ import annotations

import re

from .config import target_model_codes


def _norm(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", s.upper())


def extract(question: str) -> list[str]:
    q = _norm(question)
    return [code for code in target_model_codes() if _norm(code) in q]
