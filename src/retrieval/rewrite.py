"""질의 재작성 (BM25용 어휘 확장): 사용자 말투 → 설명서 용어.

사용자는 "화면", "무거워요", "빨라요", "종이"처럼 말하지만 설명서는 "LCD", "무게/중량", "인쇄 속도", "용지"라고 쓴다.
BM25는 글자가 같아야 점수가 나므로, 질문에 일상 표현이 있으면 설명서 용어 토큰을 BM25 질의에 덧붙인다.
- 원래 질문 토큰은 지우지 않는다 (덧붙이기만). Vector 질의는 바꾸지 않는다 (임베딩이 의미를 이미 다룬다).
- 특정 문항·정답·쪽이 아니라 설명서 전반의 일반 어휘만 넣는다. 추가 API 호출 없음.
"""
from __future__ import annotations

import re

from src.retrieval.qsg_setup_terms import QSG_RULES, qsg_expansion_terms
from src.retrieval.tokenizer import tokenize

# (질문에서 찾을 정규식, 덧붙일 설명서 용어). 활용형을 잡도록 어간 위주로 쓴다.
_BASE_SYNONYMS: tuple[tuple[str, str], ...] = (
    (r"화면|디스플레이|스크린", "LCD 액정 디스플레이 터치스크린"),
    (r"무거|가벼|무게|몸무게", "무게 중량"),
    (r"빠르|빠른|빨라|느리|느린|느려|속도", "속도 분당 인쇄 속도"),
    (r"종이", "용지"),
    (r"안\s*들어가|안\s*먹|못\s*먹|급지가?\s*안|안\s*당겨", "급지 용지 공급"),
    (r"크게|키우|키워|확대", "확대 배율"),
    (r"작게|줄이|줄여|축소", "축소 배율"),
    (r"시끄|소리|조용", "소음 저소음"),
    (r"전기|전력|전기세", "소비 전력"),
    # '유선 LAN'처럼 영문으로 쓴 경우도 잡는다 (11/24: SPEC-15 'LAN: 이더넷 UTP…' 행이 BM25 88위였던 원인)
    (r"랜선|이더넷|유선\s*(?:랜|lan)", "유선 LAN 이더넷"),
    (r"와이파이|wi-?fi|무선\s*(?:랜|lan)", "무선 LAN Wi-Fi"),
    (r"사이즈|치수|부피|본체\s*크기|크기\s*비교|가로.*세로|세로.*높이", "크기 치수 개요 mm"),
    (r"잉크\s*(?:가\s*)?(?:없|떨어|부족)", "잉크 부족 잉크 보충"),
    (r"토너\s*(?:가\s*)?(?:없|떨어|부족)", "토너 부족 토너 카트리지 교체"),
    (r"걸렸|끼었|끼였|낀", "용지 걸림"),
    (r"양쪽|앞뒤", "양면"),
)
SYNONYMS = _BASE_SYNONYMS + tuple((p, terms) for p, terms, _ in QSG_RULES)
_COMPILED = tuple((re.compile(p, re.IGNORECASE), terms) for p, terms in _BASE_SYNONYMS)


def expansion_tokens(query: str) -> list[str]:
    """질문에 맞는 설명서 용어의 BM25 토큰 (질문에 이미 있는 토큰은 빼고, 중복 없이)."""
    if not query:
        return []
    have = set(tokenize(query))
    out: list[str] = []
    for pattern, terms in _COMPILED:
        if pattern.search(query):
            for t in tokenize(terms):
                if t not in have and t not in out:
                    out.append(t)
    for terms in qsg_expansion_terms(query):
        for t in tokenize(terms):
            if t not in have and t not in out:
                out.append(t)
    return out
