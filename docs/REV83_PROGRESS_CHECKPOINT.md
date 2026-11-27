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

## 19:35 KST 갱신 (Rev8.8)

- 계산형 보류 경로 추적: 첫 답 근거 검증 실패 → 80% 미만이라 빠른 부분 답 불가 → grounding_retry → 교정 답이 INSUFFICIENT → 첫 답의 근거 통과 줄이 50%(`PARTIAL_KEEP_MIN`) 미만이면 전체 보류 (`src/generation/answer.py` 교정 후 처리 블록).
- 시도: 교정 답이 보류일 때 비율 하한을 없애 근거 통과 줄을 보존 → 기존 팀 테스트 `test_insufficient_correction_without_enough_grounded_lines_still_abstains`가 의도적으로 막는 규칙이라 실패. 검증 완화에 해당해 되돌림(커밋 안 함).
- 다음: 비율 완화가 아니라 계산 줄을 인용 사양 값과 계산식으로 결정적으로 검증해 근거 통과 줄로 인정하는 방식(기존 derived_reasoning 연결)으로 접근해야 한다. 정답표 파일은 이번 세션에서 받지 못해 채점은 하지 않았다.
- 런타임 코드 변경 0건 유지.

## 19:36 KST 갱신 (내부 정답표 재채점, API 재호출 없음)

- 팀 내부 자체 정답표(공식 아님, 30문항·104사실, REVIEW_REQUIRED 4사실은 Q27~Q30)로 19:27 기준선 응답을 자동 재채점했다. 정답표와 응답 원문은 커밋하지 않았다.
- Evidence(요구 근거 문서·페이지가 공개 Evidence에 포함): 59/100 = 59.0% (REVIEW 제외)
- 수치가 들어간 사실 30개 중 수치가 답에 모두 나온 사실: 8개. 계산형 5문항 보류가 주원인이다.
- 절차·문장형 사실 70개는 의미 판정이 필요해 자동 채점하지 않았다(사람 검토 또는 팀 fact-eval 필요).
- 런타임 수정·재검증은 마감(19:40) 전에 하지 못했다. 다음 작업은 계산 줄 결정적 검증(derived_reasoning 연결)과 절차 근거 검색 누락이다.

## 19:39 KST 갱신 — 런타임 수정 1건 채택

- 수정: `src/generation/answer.py` `_arithmetic_supported()` 신설, `_claims_are_grounded()`에서 명시된 계산식(`a 연산 b = c`) 줄을 결정적으로 검증한다. a·b는 인용 근거나 질문의 수치여야 하고 c는 정확한 계산 결과여야 한다(반올림 허용). 입력값의 모델 소유 검사는 그대로 수행한다(모델 간 값 뒤바뀜 차단 테스트 통과).
- 테스트: 생성·근거·계산 관련 308 PASS. 첫 시도(모든 수치 조합 허용)는 테스트 4건이 실패해 폐기했다.
- 실제 API(공식 1회차 계산형 5 + 정상 2 = 7요청): Q08 전체 보류 → 부분 답변(복사본 스택 99 사실 회복, 기준선 대비 +1사실). Q09·Q10·Q18·Q19는 여전히 보류. 정상 Q17·Q22는 유지(회귀 0). 7문항 토큰 30,261, grounding_retry 5회.
- 남은 원인: 첫 답이 계산식을 명시하지 않거나 계산 외 줄이 근거 검증에 실패해 교정 답이 보류로 끝난다. 다음 작업은 첫 답 원문 로깅으로 실패 줄을 특정하는 것이다.
