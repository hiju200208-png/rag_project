"""B · BM25 + Vector, RRF 결합, 중복 제거, 비교 질문 모델별 배분.

RRF 점수 = Σ 1 / (rrf_k + 순위). BM25 점수와 코사인 유사도는 단위가 달라 직접 더하지 않는다.
"""
from __future__ import annotations

from collections.abc import Sequence

Hits = list[tuple[str, float]]


def rrf(ranked_lists: Sequence[Hits], rrf_k: int = 60) -> Hits:
    """여러 검색기의 순위 목록 → (chunk_id, RRF 점수) 높은 순. 같은 ID는 점수를 합쳐 한 번만.

    같은 점수면 더 앞 목록(BM25)에서의 최고 순위가 높은 쪽 → chunk_id 순으로 정렬해 매번 같게.
    """
    score: dict[str, float] = {}
    first_seen: dict[str, tuple[int, int]] = {}
    for li, hits in enumerate(ranked_lists):
        for r, (cid, _) in enumerate(hits, 1):
            score[cid] = score.get(cid, 0.0) + 1.0 / (rrf_k + r)
            first_seen.setdefault(cid, (r, li))
    return sorted(score.items(), key=lambda x: (-x[1], first_seen[x[0]], x[0]))


def interleave(per_model: Sequence[Hits], k: int) -> Hits:
    """모델별 결과를 번갈아 섞는다 (A1, B1, A2, B2 …). 이미 나온 ID는 건너뛴다.

    비교 질문에서 한 모델 근거만 상위 5개를 채우지 않게 한다.
    """
    out: Hits = []
    seen: set[str] = set()
    depth = max((len(h) for h in per_model), default=0)
    for i in range(depth):
        for hits in per_model:
            if i < len(hits) and hits[i][0] not in seen:
                seen.add(hits[i][0])
                out.append(hits[i])
                if len(out) == k:
                    return out
    return out
