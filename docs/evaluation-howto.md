# 평가 실행 · 제출 판단 (윤강)

공식 Runner와 같은 조건(문항당 60초, 연결 실패·HTTP 500/502/503/504일 때만 1회 재시도, Redirect·64KB·형식 검사)으로
`/agent/invoke`를 HTTP로 부르고, 제출 직전 GO / NO-GO를 판단한다. 표준 라이브러리만 사용한다.

## 1. 문항 준비 — `data/questions.json`

공개 DEV 문항을 넣는다. 형식은 `data/questions.example.json` 참고.

| 키 | 필수 | 설명 |
|---|---|---|
| `query_id`, `question` | O | |
| `answerable` | | 기본 `true`. 근거 없는 질문이면 `false` (정답 = `abstained: true`) |
| `gold_evidence` | 정답형 O | `[{document_id, pdf_page}]`. PDF 첫 장부터 센 쪽. 원문에서 직접 확인한 쪽만 |
| `key_facts` | 권장 | 답변에 꼭 있어야 할 핵심 사실. 문자열 또는 "이 중 하나" 목록. 없으면 답변 점수 미채점 |
| `type`, `note` | | 유형, 메모 |

공식 미지원(예: DCP 팩스)은 **정답형**이다. 거부하면 부당 거부로 오답 처리한다.

## 2. 평가 실행

```bash
# 실제 API가 없을 때: 가짜 서버로 실행기부터 검증
python -m src.evaluation.fake_agent --port 8001 &            # --mode flaky|slow|bad|redirect|huge|error
python -m src.evaluation.run --endpoint http://127.0.0.1:8001 --config B_hybrid

# 실제 서버
python -m src.evaluation.run --endpoint https://<고정주소>.ngrok-free.app --config B_hybrid --llm gpt-6-luna
python -m src.evaluation.run --rescore results/eval_runs/<run_id>.jsonl    # questions.json 고친 뒤 다시 채점
```

### 저장 로그의 내부 회귀 판정

```powershell
python -m src.evaluation.readiness --questions data/questions.json --corpus data/processed/chunks.jsonl --output results/scratch/readiness.json baseline1.jsonl baseline2.jsonl candidate1.jsonl candidate2.jsonl
```

입력은 공개 DEV 실행 로그다. 두 로그를 주면 문항별 차이를 진단하고, 네 로그를 주면 기준선 두 회차와 후보 두 회차의 최저점을 비교한다. 각 로그 옆의 `<run_id>.summary.json`에서 서버의 시작·종료 커밋, 실행 ID, 문항 목록·해시, 코퍼스 크기·지문, 실효 설정을 확인한다. 실효 설정은 `settings` 객체에 넣으며 필수 키는 `readiness.SETTINGS`에 있다. 기록이 없는 과거 실행은 HOLD로 남긴다.

`readiness_claims`는 검토된 단일 수치 절 라벨이다. 각 라벨에는 `model`, `item`, `condition`, 문자열 `value`, `unit`, `conclusion`과 필요한 경우 불리언 `polarity`를 사용한다. 모델별 지원 판정은 기존 `model_claims`를 재사용한다. 필수 근거는 B07의 `evidence_groups` 또는 검토된 `gold_chunk_match`로 정의하며 실제 인용 청크와 검색·Context 청크를 각각 비교한다.

추가 계측 결과는 공개 DEV 로그 사본에 붙여서 사용한다. `evidence_chunk_ids`와 `context_chunk_ids`는 처리 순서대로 기록한다. 검증기는 실제 판단 `blocked`와 리뷰 라벨 `should_block`을 `validator_decision`에 기록한다. 선택 인자 `--usage-journal`과 `--api-log`는 SDK Usage 검증에 함께 사용한다. 현재 조인은 검증된 단일 시도만 실측으로 인정한다. 승인된 비용 계측값은 `actual_cost`에 기록한다.

종료 코드는 PASS 0, NO-GO 1, HOLD 2다. 비교 조건을 충족한 실행에서 문항별 손실이 발생하면 NO-GO, 필수 계측이나 실행 조건을 확인할 수 없으면 HOLD다. 화면에는 건수만 출력하고, 새 JSON 파일을 지정하면 문항별 결과를 저장한다.

남는 파일: `results/eval_runs/<run_id>.jsonl`(문항별 원본), `<run_id>.summary.json`, `results/quality_scores.csv`(줄 추가).

## 3. 제출 직전 — GO / NO-GO

```bash
python -m src.evaluation.go_no_go --endpoint https://<고정주소>.ngrok-free.app --config B_hybrid
```

| 검사 | 실패(NO-GO) 조건 |
|---|---|
| 제출 주소 | 경로 포함, localhost·관리 포트 |
| 커밋 | 커밋 안 된 변경, HEAD ≠ origin/main, `/health`의 `commit` ≠ HEAD |
| `/health` | 10초 안에 200 아님 |
| DEV 전 문항 | 하나라도 오류·타임아웃·형식 위반 (`usage`는 11/24 09:00부터 필수) |

경고는 제출을 막지 않는다(부당 거부, 근거 없는 질문에 답함, 40초 이상, 재시도 발생, `pdf_page` 누락).
GO가 나와도 사람이 확인: 포털 Preflight 통과 · 등록 주소 일치 · 결과 확정까지 서버·ngrok·PC 켜 두기.

## 채점 가정 (공식 배점 미공개)

- 추정 Composite = 100 × (0.70 × Answer + 0.30 × Evidence). Hit@5·지연·토큰은 참고.
- 답변 점수 = `key_facts` 포함 비율(공백 무시). 오류·타임아웃·정답형 거부 = 0, 근거 없는 질문을 올바르게 거부 = 1.
- 근거 점수 = `evidence` 앞 5개 중 정답 (문서, 쪽) 있으면 1, `pdf_page` 없이 문서만 맞으면 0.5(`DOC_ONLY_CREDIT`), 아니면 0.
  실패 문항은 0으로 포함하고, 정답형 거부만 분모에서 뺀다.
- Hit@5는 `retrieved_chunk_ids`의 `문서#p쪽#순번`에서 쪽을 읽는다. 응답에 없으면 미측정.

공식 점수와 차이가 나면 `metrics.py` 상단 가정을 고친다.
