"""Conservative MAN aliases: equivalent terms, never inferred features or values."""
from __future__ import annotations

import re

# Explicit paper-weight vocabulary only; do not equate general mass or
# scanner-glass load with paper grammage. No inferred units or values.
_PAPER_WEIGHT_PATTERN = r"평량|(?<![A-Za-z])grammage(?![A-Za-z])|(?:용지|종이)\s*중량"
_PAPER_WEIGHT_TERMS = "용지 무게 중량"
_EXCLUDED_PAPER_WEIGHT = re.compile(
    rf"(?:{_PAPER_WEIGHT_PATTERN})\s*(?:(?:이|가|은|는|을|를)\s*)?"
    r"(?:아니라|아닌|말고|대신|제외|없이)", re.IGNORECASE,
)

# Only explicit concepts. Generic '설정', '화면', '메뉴', '버튼', '대기' do not
# imply a particular menu or mode. Keep the original question, including negation.
MAN_RULES: tuple[tuple[str, str], ...] = (
    (_PAPER_WEIGHT_PATTERN, _PAPER_WEIGHT_TERMS),
    (r"조작\s*(?:부|패널)|컨트롤\s*패널|control\s+panel", "제어판"),
    (r"수동\s*(?:급지구|공급\s*슬롯)", "수동 급지 슬롯"),
    (r"드럼\s*유닛|drum\s+unit", "드럼 유니트"),
    (r"신분증|신원\s*확인\s*카드|\bidentification\s+card\b", "ID 카드"),
    (r"슬립\s*모드|sleep\s+mode", "절전 모드"),
    (r"정숙\s*모드|저소음\s*모드|quiet\s+mode", "정숙 모드 저소음 모드"),
    (r"자동\s*전원\s*(?:off|꺼짐|끄기|차단)", "자동 전원 끄기 자동 전원 Off 모드"),
    (r"(?:인쇄|출력)\s*(?:작업\s*)?취소", "인쇄 작업 취소"),
    (r"팩스\s*(?:받는|받기)\s*(?:모드|방식)|팩스\s*수신\s*모드", "수신 모드"),
    (r"무선\s*(?:설정|연결)\s*위저드|wireless\s+setup\s+wizard", "무선 설정 마법사"),
)
_COMPILED = tuple((re.compile(pattern, re.IGNORECASE), terms) for pattern, terms in MAN_RULES)
_DRUM_RESET = re.compile(r"초기화|재설정|리셋|\breset\b", re.IGNORECASE)


def manual_expansion_terms(query: str) -> list[str]:
    """Only add lexical equivalents of explicitly mentioned concepts."""
    out = []
    for pattern, terms in _COMPILED:
        candidate = _EXCLUDED_PAPER_WEIGHT.sub(" ", query) if terms == _PAPER_WEIGHT_TERMS else query
        if pattern.search(candidate) and not (terms == "드럼 유니트" and _DRUM_RESET.search(query)):
            out.append(terms)
    return out
