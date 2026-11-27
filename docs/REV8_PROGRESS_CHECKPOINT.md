# Rev8 진행 기록

## E·F 후속 최적화 · ROUND 5 완료

2026-11-27 KST. `codex/rev8-day5-ef-optimization`, 실측 커밋 `0b9977c57377b36809bc93aeb1e17ddd4ce19c25`, 기준 main `46eab23c8f976b785e0561431280b9273f4e487b`. 후속 커밋은 공유 보고서와 체크포인트 갱신이다.

| 세트 | 기준 A / B | 최종 A / B | 문항별 최저 기준 → 최종 |
|---|---:|---:|---:|
| Day-5 | 75.57 / 76.82 | 83.12 / 87.41 | 71.96 → 83.12 |
| Day-3 | 98.89 / 100.00 | 100.00 / 100.00 | 98.89 → 100.00 |
| Day-4 | 95.92 / 95.34 | 96.50 / 96.51 | 94.76 → 94.76 |

Day-5 E·F의 문항별 최저 기본점수는 71.96에서 83.12로 올랐다. 두 번 모두 충족한 사실은 124/179개에서 148/179개로 늘었다. 기존 두 회차 모두 답변 만점이던 32문항 중 32개를 유지했고 9문항이 새로 두 회차 만점을 받았다.

기존 실측 240건 재사용. 집중 실험 36요청·83,913 SDK 토큰. 최종 240요청에서 SDK 492호출·515,201토큰. 신규 서비스 요청 276건으로 검증을 마쳤다.

최종 커밋의 전체·Strict 테스트가 각각 2,337개 통과했다. 실패·건너뜀은 0개다. PostgreSQL 18.4와 pgvector 0.8.7을 사용한 격리 통합 테스트도 통과했다.

활성 설정은 `B_hybrid`, Chroma, Rev6 coverage·compact header, 브로슈어 연계이며 생성 초기 SDK에는 `max_completion_tokens`만 지정했다. 미달 목표와 회귀 문항 수는 [후속 검증 보고서](REV8_DAY5_MAX_OPTIMIZATION_REPORT.md)에 기록했다.

로컬 증빙은 `results/eval_runs/rev8-ef-opt/`의 회차별 `responses.jsonl`, `agent.jsonl`, `usage_audit.jsonl`, `drafts.jsonl`, `conditions.json`, `status.json`이다. 집계는 `final-statistics.json`, `final-runtime-audit.json`, `regression/day{3,4}/score_summary.json`에, 상세 판정은 `PRIVATE_DAY5_60_상세.md`에 보존했다.

재개 시 `git fetch origin codex/rev8-day5-ef-optimization`로 최신 문서를 확인한다. 원본 로그 장비에서 `python -X utf8 compare_ef.py` 및 `python -X utf8 qa_runs.py`로 다시 집계할 수 있다. 해당 명령은 비공개 결과 폴더에서 실행한다. 고정 세트 실측은 완료했고 공식 Hidden과 운영 배포는 팀 검토 범위다.

## E·F 후속 최적화 · ROUND 2

2026-11-27 KST. 브랜치 `codex/rev8-day5-ef-optimization`의 시작 커밋은 `46eab23c8f976b785e0561431280b9273f4e487b`이다. #119의 HEAD `0e3600b`는 이 커밋의 조상이며 #120에서 기존 기술을 main에 병합했다.

- 기준선은 E·F 60문항의 실제 A/B 120응답이다. 답변·근거 문항별 최저로 계산한 기본 점수 71.96, 두 회차 모두 충족한 사실 124/179, 부당 보류 5/6건이다. Day-3와 Day-4는 동일 파일 트리의 실측 120응답을 확보했다.
- 공식 PDF 6종과 2,015청크 색인을 재사용한다. 기본 경로는 B_hybrid, Rev6 근거 보강과 압축 헤더 활성, 최초 생성 reasoning effort 미지정이다. 평가에 쓰는 E·F는 개발 세트다.
- 로컬 결과는 저장소 루트 기준 `results/eval_runs/day5-ef60-46eab23`, `rev8-main-merge`, 이번 작업의 `rev8-ef-opt`에 보존한다. 질문·정답·초안은 Git에서 제외한다. 기존 실측의 상위 검색, 최종 근거, 답변을 대조하고 생성 단계가 기록되지 않은 대표 실패만 새로 계측한다.

### ROUND 3 실측 및 ROUND 4 보완

추가 실측 22건을 순차 실행했다. 기존 버전에서 초안 진단 4건, 브로슈어 후보 `63e4494` 5건, 인터페이스 후보 `da198c9` 5건, 평량 후보 `c18e611` 8건이다. 보완 전 평량 후보에서 정확한 근거 비교는 회복됐지만 상충하는 설명을 통과시키는 반례가 있어 교정 중이다. 보호 문항에서 기본 모델의 생성 변동도 기록했다. 원본 SDK 영수증과 응답은 `probe-diagnostic`, `probe-rows`, `probe-scope`, `probe-generation`에 보존한다.

최종 동결 전에는 안전 보완과 설명서 각주 연결을 별도로 실측한다. 최종 E·F 120건과 Day-3·4 120건은 한 후보에서 실행한다. 재개 시 결과 경로의 `status.json`, 커밋 SHA, 질문 해시를 먼저 확인한다.

## ROUND 5 · 최종 검증 완료

2026-11-27 KST, 브랜치 `integration/rev8-day5-max-optimization`, 실행 SHA `f4d84432495e16502dffaa7a0c89c626a0e282dc`. 보고서·체크포인트만 포함한 마지막 커밋은 `git rev-parse HEAD`로 확인한다. PR #120의 기준 브랜치는 `integration/rev72-performance-recovery`다.

- **ROUND 0–1.** #119 원격 HEAD `0e3600b8727bb5daa685d7a3568f8bea8b509a4f` 확인. 팀이 보고한 #119의 120개 응답과 당시 비공개 v2 판정표는 확보하지 못했다. 공식 PDF 6종, 기존 1,836 + 신규 179 = 2,015청크로 검증했다. 공통 지문은 `3f82a78c4d76f2cc8accbd0fb838660b299895a560cc49776e2f09637847a537`이다.
- **ROUND 2.** Rev7 고정 30문항의 A/B 기준선 60건을 재사용했다. 기준선 서비스 `9220da0`, 팀 v3 81.63/81.58, 원문 대조 54/70씩, 부당 보류 3건씩. 기준선 API는 추가 호출하지 않았다.
- **ROUND 3.** 실측 28건을 순서대로 보존했다. 표 행 `1bffbbb` 5건, 수치·단위 `566adf8` 6건, 부분 검증 `862fb39` 7건, 한도·메뉴 `fc2fb91` 7건, 두 표 행 배율 `f4d8443` 3건. 중간 후보의 실패도 [기여도 표](REV8_DAY5_MAX_OPTIMIZATION_REPORT.md)에 포함했다.
- **ROUND 4.** 동결한 동일 SHA에서 Day-5 개발, Day-3·4 공식 1차를 각각 새 프로세스로 A/B 실행했다. 순차 180요청, SDK 368회·390,786토큰. Day-5 91.51/98.06, 합산 135/140사실. Day-3 100.00/100.00, Day-4 95.92/96.51. 원문 대조를 모두 완료했다. 보존 실측 누계는 268건(기준선 60 + 집중 28 + 최종 180)이다.
- **ROUND 5.** 전체·Strict 각각 2,294 통과, 외부 테스트 DB 미설정으로 1건 건너뜀. 6회차의 SHA, 질문·PDF·색인 지문, SDK 영수증, 실제 응답 계약을 대조했다. 로컬 Chroma, B_hybrid, 프롬프트 v2, Rev6 coverage·compact header ON, 최초 reasoning effort 미지정이다.

## 증빙과 재현

원래 작업공간의 Git 제외 경로 `C:/dev/rag_project/results/eval_runs/rev8-day5/`에 다음 결과를 두었다. 각 실측의 `responses.jsonl`, `agent.jsonl`, `usage_audit.jsonl`, `conditions.json`, `status.json`은 회차별 원본이다.

| 내용 | 상대 경로 |
|---|---|
| 기준선·집중 실측 | `baseline-A,B/`, `probe-rows/`, `probe-math/`, `probe-repair/`, `probe-verified/`, `probe-ratio/` |
| 최종 실측 | `final-A,B/`, `day3-A,B/`, `day4-A,B/` |
| Day-5 네 회차 문항·실제 답·근거·사실별 판정 | `score/PRIVATE_DAY5_ITEM_REPORT.ko.md` |
| Day-5 30문항별 기술 적용·회복·하락·잔여 원인 | `score/PRIVATE_DAY5_CHANGE_APPENDIX.ko.md` |
| Day-3·4 기존 판정 기준과 새 회귀 결과 | `regression/판정기준.md`, `regression/day3/score_summary.json`, `regression/day4/score_summary.json`, 각 폴더의 `score_details.json` |
| Day-3·4 판정 차이와 잔여 문제 요약 | `regression/회귀_실측보고서.md` |
| 회차 조건·토큰 감사, 근거 재생, 최종 테스트 | `final-audit.json`, `trace-impact.json`, `tests/suite-161608269599/`, `tests/suite-161638872194/` |

평가 장비의 작업트리에서 아래 명령으로 결과를 다시 확인한다. 나머지 채점·재현 명령 및 롤백은 [최종 실측 보고서](REV8_DAY5_MAX_OPTIMIZATION_REPORT.md)에 있다.

```powershell
Set-Location C:/dev/rag_project/results/scratch/rev8-day5
git status --short --branch
$py = 'C:/dev/rag_project/.venv/Scripts/python.exe'
$runs = 'C:/dev/rag_project/results/eval_runs/rev8-day5'
& $py -X utf8 "$runs/final_audit.py"
& $py -X utf8 "$runs/score_day5.py" --round baseline-A baseline-B final-A final-B
```

추가 확인이 필요한 범위는 당시 #119 원본 점수와의 직접 비교, 별도 Postgres 통합 환경 및 공식 Hidden 성적이다. 내부 점수·속도·토큰 목표의 미달 범위는 최종 보고서에 기록했다. 공식 제출·운영 배포·main 병합은 팀 검토 후의 별도 작업이다.
