# Day-5 사실 단위 판정기 (fact-eval-v1)

`src/evaluation/fact_judge.py` — 저장된 실행 기록(jsonl)을 **API 호출 없이** 사실 단위로 재채점한다.
런타임(검색·생성·API)은 이 모듈을 import하지 않는다. 평가 계층 전용이며 표준 라이브러리만 쓴다.

> 내부 참고 지표다. 공식 점수가 아니며, 운영 측 채점 방식이 공개되면 그에 맞춘다.

## 실행

```bash
uv run python -m src.evaluation.fact_judge \
  --labels <라벨.json> --run <round-1.jsonl> --run <round-2.jsonl> --out <결과.json>
```

`--run`을 두 번 이상 주면 반복 비교(사실별 일치율, 사실별 최저 정확도)도 출력한다.

**질문 원문 대조:** 문항 ID가 같아도 실행 기록의 `question`이 라벨의 `question`과 다르면(라벨 개정으로 질문이 바뀐 경우)
그 문항은 채점하지 않고 `skipped_question_mismatch`에 따로 남긴다. 공백과 문장 끝 문장부호(`?` `.` `!`)만 무시하고,
숫자 안의 소수점·부호(`1.2`≠`12`, `-5`≠`5`)와 다른 기호는 그대로 비교한다.
새 라벨은 같은 질문으로 다시 실행한 기록에만 적용하고, 옛 질문 기록은 옛 질문 기준 라벨로 채점한다.
어느 한쪽에 질문이 없으면 `question_unchecked`로 표시한다. 일부러 섞어 보려면 `--allow-question-mismatch`.

**채점 상태 묶음:** 라벨 문항의 `scoring_state`가 `hold`이거나 `exclude_from_automatic_full_evidence_pass: true`이면 `hold`,
`observation_review`이면 `observation_review` 묶음으로 판정하되 **주 정확도 분모에서 빼고** `group_summaries`에 따로 집계한다.
나머지(`draft_review` 등)가 주 정확도다. 라벨 파일은 잘라 쓰지 않고 원본 전체를 넣는다(`label_meta.sha256` = 원본 파일 SHA-256).

**실행 환경 식별:** `--run-manifest <json>`(러너 meta·`conditions.json` 등, 없으면 실행 기록 폴더의 `conditions.json`)에서
코퍼스 지문·commit·모델·`questions_sha256`을 읽고, 실행 기록의 모델(`usage.model`)·질문셋 지문과 함께 `provenance`에 남긴다.
아래 중 하나라도 해당하면 `comparable: false`, 지표는 `diagnostic_only`("[진단 전용]", 최신 평가와 합산·보고 금지)로 둔다 (fail closed).

| 사유 | 조건 |
|---|---|
| `label_corpus_unknown` · `run_corpus_unknown` · `corpus_mismatch` | 라벨·실행 코퍼스 지문을 모르거나 다름 |
| `run_commit_unknown` · `model_unknown` | commit 또는 모델을 모름 |
| `mixed_models` · `manifest_model_mismatch` | 한 실행에 모델이 섞임, manifest와 실행 기록 모델이 다름 |
| `question_mismatch` · `question_unchecked` | 질문 원문이 라벨과 다르거나 대조할 질문이 없음 |
| `duplicate_query_id` | 한 실행에 같은 문항 ID가 두 번 이상 |
| `subset_run` | 채점 대상 문항 일부만 실행 (hold 문항은 빠져도 됨) → `subset: true` 진단 |
| `question_set_differs` | 위에 해당하지 않는데 질문셋 지문이 다름 |

라벨에 없는 문항이 실행에 더 있으면 `rows_without_label`을 비교 불가 사유와 기존 경고에 모두 남긴다. 해당 실행과 반복 비교는 진단 전용이다. 라벨에 포함된 HOLD 문항은 선택적으로 실행할 수 있다.
반복 비교는 각 실행이 모두 비교 가능하고 코퍼스·commit·모델·질문셋이 서로 같을 때만 비교 가능이다.
같은 잘못(옛 코퍼스 2회, 바뀐 질문셋 2회)이 반복돼도 `runN_not_comparable`로 진단 전용이 된다.

## 라벨 입력 (우선순위)

| 출처 | `label_source` | 설명 |
|---|---|---|
| `facts` | `facts` | 권장. 사실 하나 = 모델·항목·조건·기댓값 하나 |
| `reviewed_claims` | `reviewed_claims` | readiness DEV 세트 형식을 그대로 변환 |
| `key_facts` / `forbidden_facts` | `key_facts_adapter` | 기존 세트 호환. 표현 목록 → 텍스트 사실. 질문에 모델이 하나일 때만 모델에 묶음 |

`facts` 항목 필드 (QA v2 스키마):

```json
{
  "model": "DCP-T730DW",
  "item": "인쇄 기능 > 인쇄 속도",
  "condition": "흑백",
  "expected": "최대 12.0 ipm",
  "unit": "ipm",
  "conclusion": "value",
  "forbidden": [
    {"model": "DCP-T730DW", "condition": "흑백", "expected": "15", "unit": "ipm",
     "conclusion": "value", "source_model": "MFC-T930DW", "source_condition": null}
  ]
}
```

(값은 예시용 가상값)

- `conclusion`: `supported`/`unsupported`는 지원 여부(극성) 판정, `not_listed`는 원문 칸이 `'-'`·미기재라는 사실
  ("'-'로 표시", "기재되어 있지 않" → 인정, "값이 없" → SEMANTIC_MATCH, "확인할 수 없"·"미지원"만 → REVIEW;
  같은 행 다른 모델의 값·"지원"을 이 모델에 붙이면 forbidden으로 `WRONG_MODEL`),
  `value`·`measurement_standard`·`condition` 등은 값 판정.
- `expected`에 `→`가 있으면 메뉴 경로로 보고 단계가 순서대로 나오는지 본다.
- `forbidden` 객체: `model`/`condition`은 잘못된 주장이 붙는 대상, `source_model`/`source_condition`은 그 값의 실제 출처.
  - 대상 모델·조건 구간에서만 찾고, 같은 조각에 출처 모델·조건이 함께 적혀 있으면 정상 비교로 보고 넘어간다.
  - 출처가 다른 모델이면 `WRONG_MODEL`, 같은 모델의 다른 조건이면 `WRONG_CONDITION`.
  - 지원/미지원 반대 극성은 결론 판정이 이미 다루므로 금지값 검사에서 뺀다. 빈 배열은 "검사 생략"이다.
- 기존 형식(`values`+`unit`, `text[]`, `conclusion: yes/no`, `forbidden: [{value, unit, model}]`)도 그대로 읽는다.
- 기댓값이 20자를 넘는 자유 서술은 **REVIEW_REQUIRED**로 보낸다. 한 사실에는 하나의 값만 넣는 것이 원칙이다.
- 기존 세트의 `forbidden_facts`는 어느 사실의 것인지 알 수 없으므로 사실에 붙이지 않고, 문항 단위 `forbidden_hits`로 따로 센다. 부정된 절에 나온 경우("37매가 아니라…")는 적중으로 보지 않는다.

## 판정

| 판정 | 인정 | 뜻 |
|---|---|---|
| `CORRECT` | ✅ | 기댓값 표현 그대로 + 모델·조건 일치 |
| `SEMANTIC_MATCH` | ✅ | 숫자 형식·단위 별칭이 달라도 같은 값 (`dB(A)`=`dB`, `℃`=`°C`, `1,000`=`1000`) |
| `REVIEW_REQUIRED` | 분모 제외 | 라벨이 원자적이지 않음 / 단위 생략 / 값은 맞는데 조건을 못 찾음 |
| `WRONG_VALUE`, `WRONG_UNIT` | ❌ | 같은 항목인데 값·단위가 다름 |
| `WRONG_MODEL` | ❌ | 값이 다른 모델 절에만 있음 / 다른 모델의 금지값을 대상 모델에 붙임 |
| `WRONG_CONDITION` | ❌ | 같은 모델의 다른 조건 값을 이 조건에 붙임 |
| `WRONG_CONCLUSION` | ❌ | 지원/미지원을 반대로 말함 |
| `FORBIDDEN_VALUE`, `NEGATED` | ❌ | 금지값 / 값을 부정 |
| `CLAIMED_ABSENT`, `MISSING` | ❌ | "설명서에서 확인할 수 없습니다" / 언급 없음 |
| `REFUSED`, `QUESTION_ECHO`, `LIST_ONLY` | ❌ | 답변 전체가 거절·질문 반복·단어 나열 (일부만 거절한 부분 답변은 사실별로 판정) |

답변 불가 문항(`insufficient_evidence`, `out_of_scope`)은 `CORRECT_ABSTAIN` / `FALSE_ANSWER`로 따로 센다.

### 모델 결합 규칙

- 답변을 줄·문장 단위 절로 나누고, 절마다 모델 코드를 찾는다. `[문서#p쪽#번호]` 인용은 지운다.
- 모델 제목 줄(`DCP-T730DW:`)은 아래 줄로 이어진다.
- 한 절에 모델이 둘 이상이면 "모두/둘 다/공통" 표현이 있을 때만 양쪽에 묶는다.
- "A는 X, B는 Y"처럼 한 문장에 모델이 여럿이면 쉼표·접속 어미 조각마다 그 조각의 모델에 묶는다.
- 같은 모델에 조건만 다른 사실이 있으면 더 구체적인 조건의 사실이 그 조각을 차지한다 (`인쇄` ⊂ `저소음 인쇄`).
- 같은 모델·같은 단위인데 항목만 다른 사실(표준 용지함 vs 다목적 용지함)은 항목 낱말이 있는 조각에서 값을 읽는다.
- 같은 모델에 지원 여부 사실이 여럿이면(스캔·복사·팩스) 그 항목을 말하는 조각의 극성만 본다.
- 메뉴 경로(`A > B`)나 `항목: 값` 줄은 서술어가 없어도 주장으로 본다 (단어 나열 아님).

## 출력

- `label_meta`: 라벨 파일 이름·sha256·schema·revision·corpus_fingerprint·사실 수.
  **라벨 버전(v1/v2)이 다른 결과는 비교하거나 합산하지 않는다.** 콘솔 줄에도 `라벨 <revision> <sha256 앞 12자리>`를 찍는다.
- `provenance[]`: 실행별 코퍼스 지문·commit·모델·질문셋 지문, `question_issues`(changed·missing·duplicate·unchecked·extra),
  `subset`, `comparable`·`reasons`·`warnings`.
- `summaries[]`: 주 정확도 묶음. `diagnostic_only`, `fact_accuracy`(REVIEW 제외, 동일 가중), 판정별 개수, 답변 불가 정답 수, `cases_with_forbidden_hit`,
  `skipped_question_mismatch`(질문 불일치로 제외한 문항), `question_unchecked`, `excluded_groups`(분모에서 뺀 묶음별 문항·사실 수).
- `group_summaries[]`: `hold`·`observation_review` 묶음별 같은 형식의 별도 집계.
  - `review_by_reason`, `review_facts`: 분모에서 뺀 REVIEW_REQUIRED 사실을 사유별 개수와 사실 목록(`query_id`·`fact_id`·사유)으로 따로 남긴다.
- `repeat`: `fact_agreement`, `fact_accuracy_min`(주 묶음만), `provenance`(`comparable`·`diagnostic_only`·`reasons`).
- `cases[][]`: 사실별 판정과 사유, `fact_id`, `label_source`.

## 점검 기록

- 합성 테스트 55개(`tests/test_fact_judge.py`): 공식 PDF 원문·평가 정답 없이 가상값만 쓴다.
- 비공개 QA v2 라벨(저장소 밖)로 다섯 가지 합성 답변 점검: 정답 문장, 모델별 한 줄 압축, 금지값 바꿔 넣기, 형제 사실끼리 값 맞바꾸기, 숫자만 바꾸기.
  템플릿 답변이라 실제 생성 답변의 다양한 표현은 실행 기록으로 다시 확인해야 한다.
- 회귀 기준선(2회 실행)을 `key_facts_adapter`로 재채점했을 때 문항별 결과가 기존 `answer_score`와 모두 같았다. 기존 라벨이 키워드라서 생기는 정상적인 일치이고, 차이는 모델·단위·조건을 담은 `facts` 라벨에서 드러난다.

## 하지 않는 것

- 런타임 답변·검색·프롬프트 변경 없음, LLM 판정 없음(결정적 규칙만).
- 비공개 QA 문항·정답, PDF 파생 데이터는 저장소에 넣지 않는다. 라벨 파일은 로컬 경로로만 넘긴다.
