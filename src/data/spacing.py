"""줄바꿈 자리에 띄어쓰기가 있었는지 판단한다.

PDF에는 줄 끝 공백 정보가 남아 있지 않다. 한국어는 낱말 중간에서도 줄이 바뀌므로
("걸" + "린 용지") 무조건 붙이면 "인쇄할 수" + "있습니다" → "수있습니다"처럼 원문이 바뀌고,
무조건 띄우면 "걸 린 용지"가 된다.

그래서 줄 경계 앞뒤 두 어절만 공백 없이 붙인 뒤, 형태소 분석기 Kiwi의 띄어쓰기 교정이
그 경계에 공백을 넣는지 보고 정한다. (2026-11-22, 잉크젯 14·320쪽 등 9개 사례 모두 일치)
"""
from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=1)
def _kiwi():
    from kiwipiepy import Kiwi  # 처음 쓸 때만 불러온다 (모델 로딩에 몇 초 걸림)

    return Kiwi()


@lru_cache(maxsize=50_000)
def needs_space(prev: str, nxt: str) -> bool:
    """prev 줄 끝과 nxt 줄 시작 사이에 공백이 있어야 하면 True."""
    left = " ".join(prev.split()[-2:])
    right = " ".join(nxt.split()[:2])
    if not left or not right:
        return True
    spaced = _kiwi().space(left + right)
    # left의 글자(공백 제외)를 모두 지난 바로 다음 자리가 공백인지 본다
    remaining = len(left.replace(" ", ""))
    for i, ch in enumerate(spaced):
        if ch != " ":
            remaining -= 1
            if remaining == 0:
                return i + 1 < len(spaced) and spaced[i + 1] == " "
    return True