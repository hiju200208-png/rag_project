# 공식 평가 기록 (S7 "공식 결과" 탭이 읽는 파일)

| 파일 | 내용 | 언제 고치나 |
|---|---|---|
| `results.json` | **우리 팀(YG920)** 공식 제출 기록, 제출 1건 = 1줄 | 순위표·리더보드가 갱신될 때 |
| `reference.json` | 운영진 검증팀(RPM Pacemaker) 점수 — 공식 순위 제외, **날짜별 난이도 참고용** | 리더보드에 새 날짜가 뜰 때 |
| `scoring.json` | 채점 규칙: Composite 가중치, 순위 기준, 일별 0.08 · Final 0.24 · 발표 20점, 날짜별 단계 이름 | 운영진 공지로 규칙이 바뀔 때 |
| `captures/` | 공식 화면 캡처 원본 (근거 보관) | 기록을 추가할 때 같이 |

Hidden 문항 원문·공식 평가 요청 내용은 넣지 않습니다.

## results.json 키

| 키 | 순위표 열 | 예 |
|---|---|---|
| date · set | 평가 세트 | `2026-11-23` · `day1-2026-11-23` |
| submission · submitted_at | 몇 차 제출 · 최근 성공 시각 | `1` · `2026-11-23 19:24` |
| snapshot | 기준 시점 | `2026-11-23 19:25` |
| commit | 제출한 커밋 (모르면 `null`) | `cdf3317` |
| status | `FINALIZED`만 성적에 반영 (`평가 중` 등은 제외) | `FINALIZED` |
| composite | Composite | `70.52` |
| answer · evidence · hit5 · abstention · false_answer | 각 % 열 (0~1 소수, 공개 안 되면 `null`) | `0.700` |
| p95_ms · tokens | P95 · 토큰 | `5625` · `44049` |
| rank · teams | 순위 · 참가 팀 수 | `8` · `8` |
| note · capture | 메모 · `captures/` 안 캡처 파일 | |

일별 대표 점수는 S7이 자동으로 고릅니다: 그날 FINALIZED 제출 중 Composite 최고, 같으면 먼저 제출한 것.
현재: Day-1 1차 70.52(항목 상세 있음) · **2차 91.70(대표, 항목 상세 비공개)** → 확보 7.336점.

## daily_scores.json (2026-11-26 추가)

일차별 최종 성적: `base_score` · `token_adjustment` · `final_score` · `rank`/`teams` · `representative_submission` · `token_efficiency_version` · `token_median` · `leaderboard`(전체 팀) · `corrections`(정정 전·후). 없는 값은 `null` = 미확인.
- 정정 공지가 있을 때만 `src.ui.s7ops.correct_score`로 해당 날짜·항목을 고치고 전·후를 남긴다.
- 날짜별 채점 규칙 버전은 `scoring.json`의 `rule_versions`. 새 산식으로 과거 날짜를 다시 계산하지 않는다.
- results.json 행에 `final_score`가 있으면 누적 성적 계산에 그 값을 쓴다 (Day-3 = 93.01).
