# Retrieval V2 — 개인 실험 기준선 (2026-11-24)

## 범위와 상태
- 실험 시작점: `1c5bbe07c003853691f323a0912748d88ccee067` (PR #36까지 병합된 main). 실험 브랜치: `experiment/retrieval-v2`.
- #29, #30, #41은 확인 시점 미병합. 이후 실제 병합 상태를 확인하여 반영하고 변경 전후 결과를 구분한다.
- 공식 서버·main 변경 금지. 팀 제출 버전 및 공식 점수와 개인 실험을 분리한다.
- #41 정식 리뷰는 개인 작업 범위에서 제외. 생성 실패 토큰 보존 및 생성 시간 제한 변경은 생성 담당 범위.
- 공식 Day-2 1차 제출 SHA/결과: 미확인 (data/official/results.json에 Day-1만 기록). Day-1 1차 70.52, 2차 91.70은 공식 기록, Day-2 기준선으로 사용하지 않는다.

## 고정 조건
- 공지: data/notices/2026-11-24.json, BROTHER10-PUBLIC-v2, MAN 2종 + QSG 2종.
- 팀 보고 색인: 1,829 청크, fingerprint 07cce650c928. 현재 실험 환경에서 실제 색인 검증 미완료.
- 첨부 MAN 두 파일의 SHA-256을 계산하여 공지와 일치 확인:
  - MAN-INKJET-CVT830: 8887de50224f50958ce4652873feb1761904176854e3f70517e6710a9d401287
  - MAN-LASER-CVL2508: b53fe97856ebb4cf5c7c1a1f0c21893452bd70337363a4e16e4f5b64e0992280
- QSG 두 파일과 실제 색인은 현재 검증 환경에 없음. 원문, 파생 청크, 색인, 개인 로그를 Git에 올리지 않는다.
- 모델: gpt-6-luna / text-embedding-3-small. E1 OFF, 공식 기본 C_rerank, 정확히 1개 모델만 C, 나머지 B. 기존 검색 Top20 및 생성 컨텍스트 5개 유지.
- 평가 시간 제한: 공식 요청 60초. 검색 및 재시도 예산을 넘기지 않는다.
- Git blob ID (SHA-256 파일 해시와 다름): data/questions.json = adea1f750b065d500465673e664dad6186d6767b; data/questions_self_spec_v1.json = aad16e6ac263dc29605f9d52f390ce18386f610a. 실제 실행 시 평가 파일 SHA-256을 별도 기록. #29/#30 반영 시 새 버전으로 구분.

## 이전 실측 (팀 보고, 현재 HEAD에서 재실행하지 않음)
- #39 aac164c 격리 B/C 비교: DEV10 Composite 93.0→100; 자체29 95.2→96.5; 자체96 83.0→85.7; 최대 12.2초, 오류/타임아웃 0 보고.
- 자체29 Evidence 96.0→92.3 하락은 후속 통합 실행에서 재현되지 않음. 자체96 악화 3개는 쪽 순위 하락 없음; AUTO-M04 Top5 동일, QN-05 순서 변경. 동일 쪽 순위만으로 전체 청크 동일성을 보장하지 않는다.
- 당시 E2E 문항별 파일 삭제됨(팀 보고). 과거 결과와 후속 통합 실행을 같은 실행으로 취급하지 않는다.
- 후속 통합 E2E: DEV10 100, 자체29 95.2/Evidence 96.0, 근거 검증 실패 1/120(SPEC-15). 공식 평가 점수 아님.

## 실제 실행 절차 (로컬 검증 환경, 운영 서버 사용 금지)
1. 최신 실험 브랜치를 체크아웃하고 기존 로컬 PDF/색인 복사본 준비. 팀 공지 및 실제 SHA와 일치 확인.
2. `uv run python -m src.data.verify_sources`
3. `uv run python -m src.data.build_index --check` — 재색인하지 않고 fingerprint·청크 수 확인. 불일치 시 중단.
4. 평가 파일 SHA-256을 기록(Windows: Get-FileHash data/questions.json -Algorithm SHA256; 자체 평가 파일도 동일). 실행마다 새 파일명 사용.
5. 검색 기준선: `uv run python -m src.retrieval.run_search --questions data/questions.json --methods B_hybrid C_rerank --out results/scratch/v2_baseline_dev.jsonl --strict`
6. 자체29: `uv run python -m src.retrieval.run_search --questions data/questions_self_spec_v1.json --methods B_hybrid C_rerank --out results/scratch/v2_baseline_self29.jsonl --strict`
7. QSG15(#29) 및 정답 청크 라벨(#30), 자체96 등은 실제 파일 확보·SHA 고정 후 실행. 없는 파일을 추정 생성하지 않음.
8. E2E는 격리 B/C 서버에서 동일 코드·색인·문항으로 실행. `--config`는 평가 결과의 이름이지 실제 서버 구성을 바꾸지 않는다. 실제 서버 설정과 /health commit을 확인.
9. 문항별 Top20/Top5·인용·응답·시간·토큰·상태를 로컬 비공개에 저장. 기존 파일 덮어쓰기 금지. 원문/파생 청크 및 비공개 평가 로그는 커밋 금지.

## 우선 실패 진단
| 문항/유형 | 확인된 현상(팀 보고) | 검증 과제 |
|---|---|---|
| QSG-05 | 정답 QSG 7쪽 B/C 모두 20위 밖; QSG 6쪽 일부 근거로 답변 개선 | WLAN / Wi-Fi Direct 의도 구분, MAN p243 대체 완전 근거 |
| QSG-13 | 정답 쪽 13→13 | 케이블 규격과 포함 여부 근거 동시 확보 |
| H3 | 기존 첫 단계 삽입으로 타 근거 밀린 사례 | 절차 관련성과 필수 근거 충족 확인 |
| CP07 | 비교 검색 순위 불안정 | 모델별 근거 그룹 확인 |
| QN-05 | MAN/QSG 순서 변경, 정답 쪽 순위 동일 | 청크·실제 인용 및 중복 여부 확인 |
| 토너 교체 / 용지 걸림 | 말투 차이로 검색 또는 응답 변동 | 검색과 생성 변동 분리 |
| SPEC-15 / DEV-06 | 기존 비교 회귀 대상 | B 유지 및 정확한 근거 보존 |
| SPEC-03 | MAN p192 라벨 보완 #30 | 병합 후 기존 결과 재채점 (알고리즘 개선과 구분) |

## 채택 조건
기준선 확보 → 실제 실패 분석 → 모델 인식/질문 이해 → 조건부 분해 → 근거 충족 Top5 → 진단 로그 → 독립 평가. 새 기능 기본 OFF 또는 실험 브랜치 한정, 기존 정상 문항·정당 보류·모델 범위·계약·지연 회귀 확인 후 채택. 평가 라벨 변경과 알고리즘 개선의 효과를 따로 기록한다. 평가 문항 ID나 정답을 실행 코드에 하드코딩하지 않는다.

## 현재 완료/미완료
- 완료: 기준 main 확인, 별도 브랜치 생성, 공지/metadata/평가 기록 및 검색 설정 확인, MAN 2종 첨부 해시 확인, 이전 팀 보고 및 실패 목록 정리.
- 미완료: Day-2 실제 제출 SHA/결과, QSG 2종/실제 색인 검증, 실제 평가 파일 SHA-256, 최신 기준선 실측과 문항별 원본 확보. 실제 pytest/Ruff/LLM/임베딩 호출은 이번 단계에서 실행하지 않음.


> STEP 1 정정: QSG-05 실제 대상은 DCP-T530DW. 이전 QSG 쪽 순위 보고와 #39 청크 순위 실험은 별개 실행이다. 상세: [STEP 1 실패 진단](retrieval-v2-failure-analysis.md).
