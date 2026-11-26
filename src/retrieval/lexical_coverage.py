"""Conservative local coverage candidate, not a factual verifier.

Only promote a source if it adds a distinctive query term without dropping
any already covered term, model, protected source, or context byte budget.
Uses the already loaded BM25 tokens; never embeds or generates. No gold data.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import math
import re
from functools import lru_cache

_STOP = frozenset('설명서 매뉴얼 질문 알려 주세 주다 무엇 얼마 어떤 어떤지 경우 해당 제품 모델 사용 하다 되다 가능 확인 정확 최대 최소 각각 일반 공식 근거 기반 설명 비교 필요 방법 어떻게 넣다 입력 출력 수치 값 옵션 조건 예상 문제'.split())


def _valid(t):
    return len(t) >= 2 and t not in _STOP and bool(re.search(r'[가-힣A-Za-z]', t)) and not re.fullmatch(r'(?:dcp|mfc|hl)[a-z0-9]+', t, re.I)


@dataclass(frozen=True)
class Choice:
    chunks: tuple
    ranked_ids: tuple[str, ...]
    added: tuple[str, ...] = ()
    gained: tuple[str, ...] = ()


class CoverageIndex:
    def __init__(self, chunks, token_rows, *, tokenize):
        self.lookup = {c.chunk_id: c for c in chunks}
        self.tokens = {cid: frozenset(t.lower() for t in ts if _valid(t.lower())) for cid, ts in token_rows if cid in self.lookup}
        self.df = Counter(t for ts in self.tokens.values() for t in ts)
        self.tokenize = tokenize

    def select(self, question, models, ranked_ids, baseline, *, render, limit):
        base = Choice(tuple(baseline), tuple(ranked_ids))
        if len(models) != 1 or len(baseline) < 2 or not ranked_ids or len(baseline) > limit:
            return base
        # Model code and inflection handling are shared with the real BM25 path.
        terms = {t.lower() for t in self.tokenize(question) if _valid(t.lower())}
        n = len(self.tokens)
        if not n:
            return base
        weights = {t: math.log((n + 1) / (self.df[t] + 1)) for t in terms if 0 < self.df[t] <= max(1, n * .35)}
        if len(weights) < 2:
            return base
        def matches(c):
            return self.tokens.get(c.chunk_id, frozenset()) & weights.keys()
        # Body check excludes section-only lexical overlap. Tokenization is
        # bounded to a small shortlist, not another full corpus scan.
        def actual(c):
            return {t.lower() for t in self.tokenize(c.text)} & weights.keys()
        covered = set().union(*(matches(c) for c in baseline))
        eligible = []
        before = {c.chunk_id for c in baseline}
        for cid, ts in self.tokens.items():
            if cid in before or models[0] not in self.lookup[cid].applicable_models:
                continue
            hit = ts & weights.keys()
            new = hit - covered
            if len(hit) >= 2 and new:
                eligible.append((sum(weights[t] for t in new), sum(weights[t] for t in hit), cid))
        eligible.sort(key=lambda x: (-x[0], -x[1], x[2]))
        if not eligible:
            return base
        budget = len(render(baseline).encode('utf-8'))
        best = None
        # Never replace the leading source or lose an already represented
        # term. One replacement/request bounds behavior and latency.
        for _, _, cid in eligible[:8]:
            candidate = self.lookup[cid]
            body = actual(candidate)
            gain = body - covered
            if len(body) < 2 or not gain:
                continue
            for pos in range(len(baseline)-1, 0, -1):
                trial = [*baseline[:pos], candidate, *baseline[pos+1:]]
                rest = set().union(*(matches(c) for c in trial))
                if not covered <= rest or not covered < rest or len(render(trial).encode('utf-8')) > budget:
                    continue
                score = (sum(weights[t] for t in gain), pos)
                if best is None or score > best[0]:
                    best = (score, trial, cid, gain)
        if best is None:
            return base
        _, trial, cid, gain = best
        final = list(ranked_ids)
        if cid not in final:
            retained = {c.chunk_id for c in trial}
            if len(final) >= 20:
                removable = next((i for i in range(len(final)-1, 4, -1) if final[i] not in retained), None)
                if removable is None:
                    return base
                final.pop(removable)
            final.append(cid)
        return Choice(tuple(trial), tuple(final), (cid,), tuple(sorted(gain)))


@lru_cache(maxsize=2)
def from_runtime(store, bm25):
    from src.retrieval.tokenizer import tokenize
    return CoverageIndex(store.all(), zip(bm25.chunk_ids, bm25.tokens, strict=True), tokenize=tokenize)
