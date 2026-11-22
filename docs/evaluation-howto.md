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
