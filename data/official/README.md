# 공식 평가 결과 (S7 "공식 결과" 탭이 읽는 파일)

운영진 순위표에서 **우리 팀(YG920) 행만** `results.json`에 한 줄씩 추가합니다. 다른 팀 점수·Hidden 문항 원문은 넣지 않습니다.

| 키 | 순위표 열 | 예 |
|---|---|---|
| date · set | 평가 세트 | `2026-11-23` · `day1-2026-11-23` |
| submission · submitted_at | 공식 제출 수 · 최근 성공 | `1` · `2026-11-23 19:24` |
| snapshot | 기준 시점 | `2026-11-23 19:25` |
| commit | 제출한 커밋 | `cdf3317` |
| composite | Composite | `70.52` |
| answer · evidence · hit5 · abstention · false_answer | 각 % 열 (0~1 소수) | `0.700` |
| p95_ms · tokens | P95 · 토큰 | `5625` · `44049` |
| rank · teams | 순위 · 참가 팀 수 | `8` · `8` |
| note | 응답 요약 (선택) | `답변 17 · 보류 7 · 오류 6` |

공식 규칙 (Day-1 순위표로 확인): Composite = 100 × (0.7 × Answer + 0.3 × Evidence),
순위 = Answer → Evidence → P95(낮을수록) → Abstention → False Answer(낮을수록).
