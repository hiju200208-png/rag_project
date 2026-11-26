# 프로젝트 현재 상태 (인수인계)

> 갱신: 2026-11-26 20:10 KST · 기준 main `3fc2787` · 작성: Claude (고나경 세션)
> 새 공지·성적·병합이 생기면 이 파일과 `data/ops/plans/<날짜>.json`을 함께 갱신한다.

## 일정과 성적

| 일차 | 날짜 | 단계 | 최종 | 순위 | 비고 |
|---|---|---|---:|---:|---|
| Day-1 | 11/23 | BASELINE | 91.70 | 3/7 | 2차 대표 (1차 70.52) |
| Day-2 | 11/24 | SCALE | 89.98 | 4/7 | 2차 대표. 스냅샷 순위 3 → 최종 4 |
| Day-3 | 11/25 | STRUCTURE | 93.01 | 1/7 | 정정 후 (기본 91.37 + 토큰 +1.64). 정정 전 88.14 · 2위 |
| Day-4 | 11/26 | REASONING | 1차 62.41 | 운영 리더보드 6/6 (공식 순위 아님) | Answer 59.4 · Evidence 73.1 · Abstention 80 · FA 0 · P95 5.5s · 토큰 73,115. 2차 대기 |
| Day-5 | 11/27 | MAXIMUM | - | - | v3 자료(브로슈어 2종 추가) 안내 공지 반영 · 평가 안내 공지 대기 |

3일 평균 91.56 · 일별 8% 기준 누적 확보 21.9752. token-efficiency-v1.1 산식 원문 미확인 (공식 값만 기록, 추정 금지).
원본: `data/official/daily_scores.json` · `results.json` · `scoring.json`.

## Day-4 1차 진단 · 조치

- 보류 과다(Abstention 80%, False Answer 0%) — 로컬 사전 평가의 Day-4 기능 OFF(61.53, 보류 15/30)와 같은 양상 → 1차 서버 Day-4 env 미적용 의심.
- PR #101: 검증된 Day-4 조합 9개를 기본 ON (사전 평가 ON 92.13 · 보류 2/30 · 토큰 −40%). 병합 → 서버 재시작 → `/health?manifest=1` active 확인 필요.

## 공식 자료

PDF 4종 1,108쪽 (설명서 2종 Day-1부터, 빠른 설정 가이드 2종 Day-2부터). Day-5부터 v3: 브로슈어 BRO-INKJET-T830(8쪽) · BRO-LASER-L2805(6쪽) 추가 = 6종 1,122쪽 — SHA 일치, `data/raw`에만 저장, **파싱·색인 미처리**(업무 D5-H1). SHA-256은 `data/ops/documents.json`·공지 파일과 일치 확인 (인수인계 패키지 검증 기록).
색인: 청크 1,836 · fingerprint `eb40072bd2dd` (`index/manifest.json`, 만든 커밋 41b31ce).

## Git (2026-11-26 17:40)

- main `125b697`: #90 Day-4 통합 후보(#87·#88·#89) → #92 팩스 복합 근거(나경) → #94 ADF·USB 산술 검증(지나).
- 열린 PR: **#93** (희주) 문제 해결 장 표 행 복원, 청크 1,836→1,800 — 병합 시 재색인 필요 · #70 · #47 · #22 (지나, 오래됨).
- Day-4 추론 기능은 대부분 **환경변수 기본 OFF** (`RAG_DAY4_*`). 운영 서버에서 켠 조합은 관측하지 않음.
- 로컬: `C:\dev\rag_project`는 `improvement/day4-operational` (원격과 갈라진 로컬 커밋 있음, 건드리지 않음). S7 작업은 worktree `C:\dev\rag-s7` · 브랜치 `ui/s7-ops-workspace` (커밋·push 전). 무시된 데이터(`data/raw` · `data/processed` · `index` · `data/structure` · `results/scratch` · `results/eval_runs` · `logs`)는 `rag_project`로 연결(junction).

## S7 (이번 작업, 로컬)

- 9개 탭 → 6개 메뉴 (오늘의 작업 · 문항 관리 · 평가 실행 · 결과 분석 · 공식 성적 · 업무 연결).
- 평가 날짜와 출제 프로필 분리, BASELINE·SCALE·STRUCTURE·REASONING·MIXED, 혼합 비율·직접 구성·공지 추천·취약 영역 모드, 수량 정확 일치.
- REASONING 복수 근거 생성·검증 (`src/ui/qgen_reasoning.py`).
- 불변 스냅샷 · Preflight 차단 · 실행 잠금 · 자료 범위 강제 · UTF-8.
- 결과: 공식/내부 지표 분리, 오류 분류(자동/사람 검토), 실패 문항 재시험.
- 공식 성적: 기본·토큰 조정·최종·전체 순위·정정 이력·규칙 버전.
- 검증: pytest 전체 통과 (S7 신규 테스트 포함), 브라우저에서 6개 메뉴와 Mock 서버(fake_agent) 실행·재시험 흐름 확인.
- **아직 안 한 것**: 실제 LLM으로 REASONING 문항 생성(비용 승인 필요), 실제 API 평가(비용 승인 필요), main 병합.

## 남은 위험 · 확인 필요

1. Day-4 공지 원문 미확보 — `data/notices/2026-11-26.json`은 `reference` 상태. 마감·회차·채점 산식 미확인.
2. #93 병합 시 청크 수·색인 지문이 바뀜 → 그 전후 평가는 비교 불가 (S7 비교 조건 경고).
3. `metrics.evidence_score`는 `evidence_match: "all"` 문항만 근거 전부를 요구 (기존 문항은 하나만 맞아도 1.0). 정답형 거부 시 Evidence 분모 제외 규칙은 공지와 차이 — 윤강 님과 합의 필요 (평가기 미변경).
4. 모델 단가 미등록 → 비용 '미확인' 표시.
5. 문항 생성기의 모델-값 관계 검증은 청크 `applicable_models` 메타데이터에 의존 → 복수 근거 문항은 모두 `검수 필요`로 저장, 사람 원문 대조 필수.
