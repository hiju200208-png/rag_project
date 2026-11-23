# Project State

마지막 갱신: 2026-11-23 KST

이 문서는 현재 작업 상태를 빠르게 파악하기 위한 인덱스다. 채택된 기술 기준은 `BASELINE.md`, 결정 이유는 `DECISIONS.md`, 당일 인수인계는 `HANDOFF.md`를 따른다.

## 현재 팀 역할

| 영역 | 담당 | 주요 범위 |
|---|---|---|
| 데이터·서버 | 노희주 | PDF·메타데이터·청킹, 서버 배포와 Endpoint 운영 |
| 검색·재정렬 | 고나경 | Vector/BM25/Hybrid/RRF, 검색 실험과 원인 분석 |
| 생성·API | 황지나 | 답변 생성, 근거 검증, `/agent/invoke` 응답 계약 |
| 평가·재현 | 윤강 | 공개 DEV 평가, Runner, 제출 전 GO/NO-GO |

## 채택된 현재 상태

- `main`: `cdf3317` — PR #17·#18·#19 통합 상태
- Day-1 데이터: 공식 설명서 2종, 청크 1,781개, fingerprint `092bc898189c`
- 검색: `B_hybrid` + 사양 절 BM25를 포함한 RRF
- 생성: `gpt-6-luna`, 근거 검증 실패 시 1회 교정 생성
- 임베딩: `text-embedding-3-small`
- Day-1 공식 제출: 제출 #16, 커밋 `cdf3317`
- 운영 분석: 공식 평가 구간에서 HTTP 500 13회가 확인됨. 근거 검증 실패가 `GENERATION_ERROR`로 분류된 뒤 API에서 500으로 변환된 것이 원인으로 분석됨.

## 우선순위가 높은 열린 작업

| 우선순위 | 작업 | 상태 | 판단 기준 |
|---|---|---|---|
| P0 | PR #21 근거 검증 실패를 정상 보류로 변환 | 리뷰 중 | 검증 실패만 200/abstain, 실제 검색·LLM 장애 500 및 timeout 504 유지 |
| P0 | Day-2 `BROTHER10-PUBLIC-v2` 데이터 반영 | 진행 필요 | QSG PDF 2종 해시·쪽 번호·문서 ID 보존, 4문서 색인 검증 |
| P0 | PR #20 Day-2 API 계약 | 리뷰 필요 | `usage.cache_hit`, QSG 문서 ID, 계약·Endpoint 회귀 검사 |
| P1 | Day-2 검색 기준선 | 데이터 반영 후 | 같은 질문·지표로 기존 기준선과 비교 |
| P2 | 오래된 문서·실험 PR 정리 | 보류 | 최신 main과 중복 여부 확인 후 병합 또는 종료 |

## Day-2 추가 공식 자료

| document_id | 파일명 | 대상 |
|---|---|---|
| `QSG-INKJET-CVT830` | `QSG-INKJET-CVT830.pdf` | 잉크젯 5종 |
| `QSG-LASER-CVL2480` | `QSG-LASER-CVL2480.pdf` | 레이저 5종 |

원본 PDF·청크·색인은 Git에 올리지 않는다. 공식 해시와 다운로드 정보는 데이터 담당 변경에서 `data/metadata.json`과 데이터 처리 문서에 반영한다.

## 통합·제출 게이트

```text
PR 리뷰 완료
→ 최신 main 통합
→ 단위·전체 회귀 테스트
→ 데이터 fingerprint·색인 manifest 확인
→ 서버 배포 커밋과 /health.commit 일치
→ DEV/Endpoint 검사
→ Portal Preflight PASS
→ 공식 제출
→ FINALIZED 전까지 서버·코드·색인 고정
```

## 상태 갱신 규칙

- PR 병합 시 관련 행의 상태와 `main` 커밋을 수정한다.
- 데이터 또는 색인이 바뀌면 청크 수와 fingerprint를 반드시 수정한다.
- 서버 배포와 공식 제출은 커밋·시각·제출 번호를 `HANDOFF.md`에 남긴다.
- 후보 실험 결과는 채택 전까지 `BASELINE.md`의 현재 기준에 섞지 않는다.
