# Rev8 진행 기록

## ROUND 0 · 2026-11-27 KST

- 후속 브랜치 `integration/rev8-day5-max-optimization`. 팀 PR #119의 원격 HEAD `0e3600b8727bb5daa685d7a3568f8bea8b509a4f`에서 분기했다. #117과 #119는 모두 열려 있다.
- #119 작성자는 기존 4종 코퍼스의 Day-3·4 1차 120요청 실행 완료를 기록했다. PR에 결과 집계, 원시 응답, 전체·Strict 결과가 없었다. 로컬의 `rev7-live-30`은 다른 SHA와 질문지이므로 그 수치를 사용할 수 없다.
- 사용자가 지정한 Day-5 개발 평가셋은 `rev7-live-30/sealed/questions_only.json`, `yg920-rev7-independent-30/v1`, 30문항, SHA-256 `b42d697f5c83ca41fdae74bd448549c639397fa385c673e08e3342bfc303b30c`이다. 답변 가능 24건과 정상 보류 6건이 포함된다.
- 지정 모델 두 개의 접근을 SDK 모델 조회로 확인했다. 로컬 순차 실행에 `B_hybrid`, 프롬프트 v2, Rev6 coverage와 compact header ON, 최초 추론 강도 미지정을 사용한다. 별도 재정렬 및 Rev7 요구사항 중복 검색은 꺼져 있다.
- 공식 6종 1,122쪽과 해시를 확인했다. 기존 검색 색인은 4종 1,836청크다. #118의 2,048청크 구성에는 이 장비에 없는 비공개 검토 장부가 필요하다. 공식 PDF에서 재현할 수 있는 팀 파이프라인으로 새 작업트리의 색인을 별도 구축 중이다.
- 비공개 결과는 원래 작업공간의 `results/eval_runs/rev8-day5/`에 저장한다. 이 폴더 안의 모든 파일은 로컬 Git 제외 규칙을 적용했다. 이 시점의 평가 응답은 0건이다.
- 다음 단계는 6종 검색 지문 확인, Day-5 A/B 기준선, 실패별 근거 추적, 집중 실측, 최종 회귀 및 전체·Strict QA다.

## ROUND 2 · 기준선 집계 후 보존

브랜치 `integration/rev8-day5-max-optimization`, 서비스 실측 SHA `9220da0b5ec7e6203cfe90bdfe7db4530508d085`, 데이터 회귀 테스트 추가 SHA `19c30f327e1d3882b1f4f564e89e426a1fe8e113`. 이 체크포인트 이후 공유 브랜치 HEAD는 `git rev-parse HEAD`로 확인한다.

- 기준선 A/B는 각각 30/30 종료, 총 60개 실응답과 SDK 128회 영수증 확보. Composite 81.63/81.58, 132,565토큰, API 오류 0. 초기 경고로 중단된 네트워크 승인 뒤 사용자가 Day-5 및 Day-3·4 1차 질문과 검색된 PDF 발췌의 지정 OpenAI 모델 전송을 명시적으로 승인했다.
- 6종 2,015청크, 공통 지문 `3f82a78c4d76f2cc8accbd0fb838660b299895a560cc49776e2f09637847a537`. #119 4종 자산은 원본 작업공간에 보존했다. 조건·실측 세부값은 [중간 보고서](REV8_DAY5_MAX_OPTIMIZATION_REPORT.md)에 있다.
- 별도 로컬 후보 브랜치 `integration/rev8-brochure-context-trial`의 커밋 `1bb225c`에는 명시된 브로슈어 행을 최종 Context에 남기는 초안이 있다. 이 브랜치는 실측 전이며 공유 PR에서 제외했다. 현재 평가 작업트리는 `C:/dev/rag_project/results/scratch/rev8-day5`, 기준선 전용 작업트리는 `C:/dev/rag_project/results/scratch/rev8-baseline`이다.
- 사용 한도 종료 경고로 추가 개발·실측을 중단했다. 잔여율은 확인되지 않았다. 최종 후보, 소규모 후보 실측, 최종 Day-5 A/B, Day-3·4 회귀, 전체 및 Strict는 미완료다.
- 원시·감사 로그는 `C:/dev/rag_project/results/eval_runs/rev8-day5/{baseline-A,baseline-B}/`. 문항별 답변·근거·원문 자동 대조는 `score/PRIVATE_DAY5_ITEM_REPORT.ko.md`, 비공개 회귀 원문은 `regression/day3`과 `regression/day4`에 있다. 코퍼스 검증·색인 생성 영수증은 Rev8 작업트리의 `results/scratch/rev8/corpus/`에 있다.

### 다음 세션에서 이어갈 순서

기존 60건은 재호출 없이 아래에서 읽는다. 한도 해제 후 로컬 후보 차이를 검토하고, 실제 top20·최종 Context·교정 결과를 비교해 실패 문항과 정상 대조군만 먼저 실측한다. 효과를 확인한 커밋에서 정확도 프로필과 질문 원문을 고정하고 최종 회차를 진행한다.

```powershell
Set-Location C:/dev/rag_project/results/scratch/rev8-day5
git status --short --branch
git show --stat 1bb225c
$py = 'C:/dev/rag_project/.venv/Scripts/python.exe'
$private = 'C:/dev/rag_project/results/eval_runs/rev8-day5'
& $py -X utf8 "$private/score_day5.py" --round baseline-A baseline-B
& $py -X utf8 -m src.data.build_index --check
```

아래는 **후속 검증에 채택한 코드에서만** 실행하는 새 최종 A/B 명령이다. 기존 결과 디렉터리는 덮어쓰지 않는다. Day-3·4도 같은 고정 SHA·프로필을 사용하고, 질문 파일과 지문은 `regression/manifest.json`을 대조한다. 기존 v2 보호 지표와 Day-5 v3 사실 지표는 분리한다.

```powershell
$candidate = (git rev-parse HEAD).Trim()
$questions = 'C:/dev/rag_project/results/eval_runs/rev7-live-30/sealed/questions_only.json'
$qsha = 'b42d697f5c83ca41fdae74bd448549c639397fa385c673e08e3342bfc303b30c'
$fp = '3f82a78c4d76f2cc8accbd0fb838660b299895a560cc49776e2f09637847a537'
foreach ($round in @('final-A','final-B')) {
  & $py -X utf8 -m src.evaluation.live_round --questions $questions --questions-sha256 $qsha --output "$private/$round" --sha $candidate --fingerprint $fp --env-file C:/dev/rag_project/.env
  if ($LASTEXITCODE -ne 0) { break }
}
& $py -X utf8 -m pytest -q tests/
& $py -X utf8 -m pytest -q --strict-config --strict-markers tests/
```

재개 프롬프트 — “Rev8 체크포인트 ROUND 2부터 재개해 주세요. 저장한 기준선 60건을 재사용하고, 로컬 표 행 후보와 수치 교정 실패를 집중 검증한 뒤 효과가 있는 변경만 최종 A/B·회귀·QA에 반영하세요. #119 원시 120건과 루브릭 확보 여부를 다시 확인하고, 공식 제출 없이 기존 Draft PR을 갱신하세요.”

## ROUND 3 · 집중 실측

기존 60응답을 원문과 대조해 기준선 A/B 각각 54/70사실을 확인했다. 응답과 SDK 영수증은 재사용했다. 표 행 보존 커밋 `1bffbbb`의 5건 실측에서 사실 충족이 기준선 7/13·8/13에서 12/13으로 올랐다. 두 문서·모델 간 속성 비교와 설명서·브로슈어 복합 질문에서 누락 행을 회복했다.

`566adf8`의 추가 6건에서는 단위와 배율이 모두 회복됐고 한도 계산 두 문항은 계속 보류됐다. 두 건의 최초·교정 초안 4개에서 부분 답변 검증 경로가 계산 인증을 전달받지 못하는 현상을 재현했다. 각 실측의 비공개 `probe-rows`, `probe-math`에 원시 응답·교정·SDK 영수증이 있다. 누적 실측은 71건이다.

## ROUND 3 · 부분 답변과 계산 재검증

같은 7문항에서 두 후보를 각각 한 번씩 호출했다. `862fb39`은 9/20사실, `fc2fb91`은 16/20사실을 인정했다. 같은 문항의 보존 기준선은 A·B 모두 5/20이었다. 두 번째 후보에서 용지함 범위·상한 비교, 첨부 개수·전체 용량 계산 및 메뉴 절차 답변을 모두 회복했고 정상 보류 1건을 유지했다. 복합 모델 배율 비교는 올바른 초안이 검증 후 누락되는 변동이 남았다. 두 표 행의 모델·속성·단위에 기반한 독립 증명으로 이 실패를 추가 확인한다.

기준선 60건과 집중 25건을 보관했다. 두 실측 디렉터리는 `probe-repair`와 `probe-verified`다. 공개 답변과 초안, 인용, SDK 영수증, 응답 해시에 묶인 사실 판정은 같은 비공개 평가 디렉터리에 있다.
