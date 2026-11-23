# Handoff

작성 시점: 2026-11-23 KST

## 오늘 완료된 것

- PR #17: 모델별 LAN 근거 및 숫자·단위 검증 개선, `main` 병합
- PR #18: 근거 검증 실패 시 교정 생성 1회, `main` 병합
- PR #19: B Hybrid 사양 절 RRF 보강, `main` 병합
- 통합 커밋 `cdf3317`로 서버 배포·Preflight·Day-1 제출 #16 진행
- 공식 평가 로그 분석에서 `/agent/invoke` HTTP 500 13회 확인
- 근거 검증 실패가 API에서 HTTP 500으로 변환되는 문제를 원인으로 특정

## 현재 진행 중

### 생성·API

- PR #21 리뷰 중
- 목표: grounding failure만 정상 보류로 변환하고 실제 검색·LLM 장애와 timeout 상태는 유지
- 코드 리뷰 확인: 생성·API 테스트 68 passed, 변경 파일 Ruff와 diff 검사 통과
- 병합 후 실서버에서 500 재발 여부를 반드시 확인

### Day-2 API 계약

- PR #20 리뷰 필요
- `usage.cache_hit` 필수 필드와 QSG 문서 ID 2종을 반영
- 데이터·색인 작업과 독립적으로 검토 가능하지만 최종 배포는 4문서 통합 상태에서 검증

### 데이터·검색

- Day-2 QSG PDF 2종 추가 필요
- 새 청크 수와 fingerprint 확정 후 전체 색인 재생성
- 같은 기준 질문과 지표로 검색 기준선 재측정

## 다음 작업 순서

1. PR #21 리뷰·병합
2. PR #20 리뷰·병합
3. QSG PDF 2종 해시 확인, 파싱·청킹
4. 새 fingerprint로 색인 생성·검증
5. 최신 main 통합 테스트
6. 서버 배포 및 `/health.commit` 확인
7. DEV·Endpoint 검사와 11/24 09:00 이후 Preflight
8. Day-2 공식 제출

## 반드시 확인할 회귀

- grounding failure가 HTTP 500이 아니라 200/abstain으로 나오는가
- 실제 RetrievalError와 LLM 호출 장애는 HTTP 500인가
- timeout은 HTTP 504인가
- `usage.cache_hit`이 불리언으로 항상 존재하는가
- QSG evidence의 document_id와 pdf_page가 계약 검사를 통과하는가
- 서버 커밋, main 커밋, 색인 manifest가 서로 일치하는가

## 보안 주의

이 문서에는 Portal 계정, API 키, `.env`, ngrok 토큰, Hidden 평가 정보를 추가하지 않는다.
