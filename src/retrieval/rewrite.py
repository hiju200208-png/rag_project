"""질의 재작성 (BM25용 어휘 확장): 사용자 말투 → 설명서 용어.

원래 질문 토큰은 지우지 않는다. Vector 질의는 바꾸지 않는다.
특정 문항·정답·쪽이 아니라 일반 어휘만 넣는다. 추가 API 호출 없음.
"""
from __future__ import annotations

import re

from src.retrieval.manual_terms import MAN_RULES, manual_expansion_terms
from src.retrieval.qsg_setup_terms import QSG_RULES, qsg_expansion_terms, query_clauses
from src.retrieval.tokenizer import tokenize

_SPEED = "속도 분당 인쇄 속도"
_WLAN = "무선 LAN Wi-Fi"
_WLAN_PATTERN = r"와이파이|wi-?fi|무선\s*(?:랜|lan)"
_DIRECT = re.compile(r"(?:wi-?fi|와이파이)\s*[- ]?\s*(?:direct|다이렉트)", re.IGNORECASE)
_EXCLUSION_SUFFIX = r"\s*(?:(?:가|이|는|을|를)\s*)?(?:아니라|말고|없이|대신|제외)"
_EXCLUDED_DIRECT = re.compile(_DIRECT.pattern + _EXCLUSION_SUFFIX, re.IGNORECASE)
_EXCLUDED_WLAN = re.compile(rf"(?:{_WLAN_PATTERN}){_EXCLUSION_SUFFIX}", re.IGNORECASE)
_PRINT = re.compile(r"인쇄|프린트|출력|\bprint(?:ing)?\b", re.IGNORECASE)
_OTHER_SPEED = re.compile(r"스캔|복사|팩스|인터넷|네트워크|통신|연결|전송|\b(?:scan|copy|fax)\b", re.IGNORECASE)

# 기존 일반 동의어 유지. 두 충돌 규칙만 문맥에 맞춰 좁힌다.
_BASE_SYNONYMS: tuple[tuple[str, str], ...] = (
    (r"화면|디스플레이|스크린", "LCD 액정 디스플레이 터치스크린"),
    (r"무거|가벼|무게|몸무게", "무게 중량"),
    (r"빠르|빠른|빨라|느리|느린|느려|속도", _SPEED),
    (r"종이", "용지"),
    (r"안\s*들어가|안\s*먹|못\s*먹|급지가?\s*안|안\s*당겨", "급지 용지 공급"),
    (r"크게|키우|키워|확대", "확대 배율"),
    (r"작게|줄이|줄여|축소", "축소 배율"),
    (r"시끄|소리|조용", "소음 저소음"),
    (r"전기|전력|전기세", "소비 전력"),
    (r"랜선|이더넷|유선\s*(?:랜|lan)", "유선 LAN 이더넷"),
    (_WLAN_PATTERN, _WLAN),
    (r"사이즈|치수|부피|본체\s*크기|크기\s*비교|가로.*세로|세로.*높이", "크기 치수 개요 mm"),
    (r"잉크\s*(?:가\s*)?(?:없|떨어|부족)", "잉크 부족 잉크 보충"),
    (r"토너\s*(?:가\s*)?(?:없|떨어|부족)", "토너 부족 토너 카트리지 교체"),
    (r"걸렸|끼었|끼였|낀", "용지 걸림"),
    (r"양쪽|앞뒤", "양면"),
)
SYNONYMS = _BASE_SYNONYMS + tuple((p, terms) for p, terms, _ in QSG_RULES) + MAN_RULES
_COMPILED = tuple((re.compile(p, re.IGNORECASE), terms) for p, terms in _BASE_SYNONYMS)


def expansion_terms(query: str) -> list[str]:
    """Lexical hints before tokenization; not facts or capability assertions."""
    out: list[str] = []
    for pattern, terms in _COMPILED:
        if not pattern.search(query):
            continue
        if terms == _WLAN:
            # Handle each mode independently so a comparison retains both,
            # while an explicitly excluded mention adds no lexical hint.
            if pattern.search(_EXCLUDED_WLAN.sub(" ", _DIRECT.sub(" ", query))):
                out.append(terms)
            if _DIRECT.search(_EXCLUDED_DIRECT.sub(" ", query)):
                out.append("Wi-Fi Direct")
        elif terms == _SPEED:
            # Do not turn an explicit scan/copy/network speed into print speed.
            clauses = [c for c in query_clauses(query) if pattern.search(c)]
            if clauses and all(_OTHER_SPEED.search(c) and not _PRINT.search(c) for c in clauses):
                out.append("속도")
            else:
                out.append(terms)
        else:
            out.append(terms)
    return out + qsg_expansion_terms(query) + manual_expansion_terms(query)


def expansion_tokens(query: str) -> list[str]:
    """질문에 맞는 설명서 용어의 BM25 토큰 (질문에 이미 있는 토큰은 빼고, 중복 없이)."""
    if not query:
        return []
    have = set(tokenize(query))
    out: list[str] = []
    for terms in expansion_terms(query):
        for t in tokenize(terms):
            if t not in have and t not in out:
                out.append(t)
    return out
