"""QSG lexical expansion, guarded by intent within explicit sentence boundaries."""
from __future__ import annotations

import re

QSG_RULES: tuple[tuple[str, str, str], ...] = (
    (r"포장|개봉|언박싱|상자에서|보호\s*(?:테이프|필름)|구성품|처음\s*꺼내|설치(?:할|하는)?\s*때[^?.]{0,15}(?:먼저|처음)",
     "제품 포장 풀기 구성품 점검 보호 테이프 필름 포장재 제거",
     r"운반|운송|배송|재포장|다시\s*포장|이사|반송|(?:포장|개봉)\s*(?:이?\s*아니라|말고|대신)"),
    (r"처음\s*(?:설치|켜|사용|설정|세팅|셋업)|초기\s*(?:설정|세팅)|빠른\s*설정|(?:최초|첫)\s*(?:설치|설정|세팅|셋업)", "빠른 설정 가이드 초기 설정",
     (r"재설정|초기화|출고\s*(?:시|상태)|공장\s*(?:설정|초기화)|리셋|"
      r"초기\s*설정[^?.!]{0,12}복원|(?:처음\s*설치|초기\s*(?:설정|세팅))\s*(?:이?가?\s*아니라|말고|대신)")),
    (r"전화선|전화\s*(?:줄|케이블|코드)|팩스기로\s*(?:사용|쓰)", "전화선 코드 연결 LINE 콘센트",
     r"간섭|호환성|잡음|노이즈|통화\s*품질|통신\s*오류|전화선\s*(?:이?\s*아니라|말고|대신)"),
)
_COMPILED = tuple((re.compile(trigger, re.IGNORECASE), terms, re.compile(exclude, re.IGNORECASE))
                  for trigger, terms, exclude in QSG_RULES)
# Only strong sentence separators. Do not split '와/과' or '그리고' and guess scope.
_SENTENCE_BOUNDARY = re.compile(r"[?？!！\n]+|(?<=[.。])\s+")


def query_clauses(query: str) -> list[str]:
    """Keep ambiguous compound clauses intact; never rewrite the original query."""
    return [part for part in _SENTENCE_BOUNDARY.split(query) if part.strip()]


def qsg_expansion_terms(query: str) -> list[str]:
    """Suppress a rule on conflicting intent, not unrelated separate sentences."""
    clauses = query_clauses(query)
    return [terms for trigger, terms, exclude in _COMPILED
            if any(trigger.search(clause) and not exclude.search(clause) for clause in clauses)]
