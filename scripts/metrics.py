"""원본 로그 → 지표. 분모 규칙은 발제문 STEP 6 기준.

- Answer Accuracy   = 답변 점수 합 / 전체 채점 문항 (오류·타임아웃·누락 0, 정답형 거부 = 오답)
- Evidence Accuracy = 근거 점수 합 / 거부 제외 정답형
- Hit@5             = 상위 5개 안에 정답 근거 / 정답형 문항 수
- Abstention Acc.   = (정답형 응답 + 근거없음 올바른 거부) / 전체
- Latency           = 완료 응답의 평균·P50·P95 ms (+ 완료 n, 오류·타임아웃 건수)
- Tokens / Cost     = 재시도 포함 합 / 전체 시도 문항 수
- Success / Timeout = (정상 답변+처리된 거부) / 전체, 60초 초과 / 전체
"""
from __future__ import annotations

import math


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)
