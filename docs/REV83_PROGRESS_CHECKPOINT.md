# Rev8.3/8.4 진행 체크포인트 (19:21 KST)

- 브랜치 `integration/rev82-final-day5-advanced`, 기준 main `3fead6b`, PR #128(base main, Draft)
- ROUND: 기준선 완료, 실패 분석 완료, 런타임 수정 1건 시도 후 효과 없음으로 제외
- SET E 30/30, SET F 30/30, effort low E 30, 집중 6 → 실제 요청 126
- 최신 성능(자동 근사): E 86.8% / F 82.2% / 통합 84.9%, Evidence 91.2%, 토큰 127,634, P95 8.57s
- 활성 설정: main 기본값(Rev6 보강·간결 헤더·브로슈어 연계 ON, effort 미설정)
- 로그: Git 제외 로컬 결과 폴더(질문·정답·응답 미커밋)
- 남은 작업: E-Q24/F-Q08 검색 누락 해결, grounding retry 기여도 측정(첫 답 원문 로깅 필요), B 실행, 팀 fact-eval-v1 판정
- 재개: `uv run python -m src.evaluation.live_round --questions <질문> --output <새 폴더> --sha <HEAD> --fingerprint <색인 지문> --questions-sha256 <SHA> --env-file .env --server-defaults`

## 19:31 KST 갱신

- 공식 1회차 30문항 로컬 재실행 완료: 답변 19 / 보류 11, 토큰 100,326, P95 12.15s
- 최우선 다음 작업: 계산형 질문(5건)의 grounding retry 후 전체 보류 해결, 입력 사양 줄 부분 답변 보존
- 런타임 코드 변경 0건 유지
