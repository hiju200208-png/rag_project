"""Experimental QSG lexical rules: preserve setup expansions, exclude maintenance intent."""
from __future__ import annotations

import re

# The trigger and added terms are unchanged from #43. Only the exclusions are new.
QSG_RULES: tuple[tuple[str, str, str], ...] = (
    (r"포장|개봉|언박싱|상자에서|보호\s*(?:테이프|필름)|구성품|처음\s*꺼내|설치(?:할|하는)?\s*때[^?.]{0,15}(?:먼저|처음)",
     "제품 포장 풀기 구성품 점검 보호 테이프 필름 포장재 제거",
     r"운반|운송|배송|재포장|다시\s*포장|이사|반송"),
    (r"처음\s*(?:설치|켜|사용|설정)|초기\s*설정|빠른\s*설정|셋업|세팅", "빠른 설정 가이드 초기 설정",
     r"재설정|초기화|출고\s*(?:시|상태)|공장\s*(?:설정|초기화)|리셋"),
    (r"전화선|전화\s*(?:줄|케이블|코드)|팩스기로\s*(?:사용|쓰)", "전화선 코드 연결 LINE 콘센트",
     r"간섭|호환성|잡음|노이즈|통화\s*품질|통신\s*오류"),
)
_COMPILED = tuple((re.compile(trigger, re.IGNORECASE), terms, re.compile(exclude, re.IGNORECASE))
                  for trigger, terms, exclude in QSG_RULES)


def qsg_expansion_terms(query: str) -> list[str]:
    """Only suppress the matching QSG rule; do not change the original query."""
    return [terms for trigger, terms, exclude in _COMPILED
            if trigger.search(query) and not exclude.search(query)]
