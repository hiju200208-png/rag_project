"""Optional #86 BM25 query signal; no rank insertion or direct evidence selection."""
from __future__ import annotations

import re

from src.retrieval.corpus import ChunkStore

# 메시지 표 행은 "[메시지 이름] › 원인: 조치" 줄로 시작한다 (메뉴 경로의 [일반 설정] 같은 괄호는 제외)
_MSG_NAME_RE = re.compile(r"^\[([^\[\]\n]{2,40})\]\s*›", re.MULTILINE)
_MSG_SECTION_HINT = ("메시지",)


def _message_index(store: ChunkStore) -> list[tuple[str, frozenset[str], str]]:
    """(chunk_id, 적용 모델, 공백 없앤 메시지 이름) — 오류·유지보수 메시지 표 행에 나오는 [메시지] 이름 목록."""
    cached = getattr(store, "_message_index_cache", None)
    if cached is not None:
        return cached
    index = []
    all_chunks = getattr(store, "all", None)
    for c in (all_chunks() if callable(all_chunks) else []):
        if c.chunk_type != "table_row" or not any(h in (c.section or "") for h in _MSG_SECTION_HINT):
            continue
        for name in _MSG_NAME_RE.findall(c.text):
            key = re.sub(r"\s+", "", name)
            if len(key) >= 3:
                index.append((c.chunk_id, frozenset(c.applicable_models), key))
    try:
        store._message_index_cache = index  # type: ignore[attr-defined]
    except AttributeError:
        pass
    return index


# 메시지 이름이 '화면에 뜬 메시지'로 쓰였다는 표지: 이름을 괄호·따옴표로 감쌌거나, 바로 뒤에 표시 동사가 온다.
# 이름만 겹치는 일반 질문("수동 급지 슬롯 용지 무게")은 제외한다 (11/25 점검: 768문항 중 5건 오작동 → 0건)
_MSG_OPEN = "[('\"‘“「"
_MSG_CUE_RE = re.compile(r"^.{0,4}?(?:메시지|메세지|오류|에러|표시|뜨|떠|떴|나타|나와|나옵|화면|LCD)")


def _named_as_message(q: str, key: str) -> bool:
    start = 0
    while (pos := q.find(key, start)) >= 0:
        before = q[pos - 1] if pos > 0 else ""
        if (before and before in _MSG_OPEN) or _MSG_CUE_RE.match(q[pos + len(key):]):
            return True
        start = pos + 1
    return False


MESSAGE_SECTION_TOKENS = ["오류", "유지", "보수", "메시지"]  # BM25 토크나이저 형태


def message_expansion_tokens(query: str, store: ChunkStore, models: list[str]) -> list[str]:
    """질문이 설명서 메시지 표에 있는 화면 메시지(괄호·따옴표로 감쌌거나 '뜨다·표시' 등과 함께 쓴 이름)를
    가리키면, 메시지 표 절 이름 토큰을 BM25 질의에 더한다. 표 행을 끼워 넣지 않고 점수 신호만 준다.
    해당 모델에 그 메시지가 없거나 메시지로 쓰이지 않은 이름이면 빈 목록."""
    q = re.sub(r"\s+", "", query)
    for _, applicable, key in _message_index(store):
        if key in q and (not models or applicable & set(models)) and _named_as_message(q, key):
            return list(MESSAGE_SECTION_TOKENS)
    return []
