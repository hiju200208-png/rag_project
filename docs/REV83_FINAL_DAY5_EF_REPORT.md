# Rev8.3 Day-5 SET E/F 실측 보고서

> 공식 평가(현재 제출 버전, 사용자 전달): Composite 65.31, Answer 66.1%, Evidence 69.2%, 지연 표시 14,562ms, 토큰 표시 86,613. 공식 제출 서버의 SHA·런타임 설정·색인 버전은 이 작업에서 확인할 수 없어 미확인이다. 문항과 채점 조건이 달라 아래 SET E/F 자체 평가와 직접 비교하지 않는다.

## 요약

- 기준 main `3fead6b`(#126 병합 포함), 작업 브랜치 `integration/rev82-final-day5-advanced`(Rev8.2 브랜치에서 E+F로 범위 확장)
- **런타임 코드 변경 없음.** main 기본값에서 Rev6 요구사항 보강, 간결 헤더, 브로슈어 연계가 이미 켜져 있어 재구현하지 않았다.
- SET E·F 각 30문항을 실제 API로 1회(A) 실행했다. 60요청 모두 HTTP 200이었고 API 오류는 0건이었다.
- 마감(19:30) 때문에 실패 원인 수정과 B 실행은 하지 못했다. 이번 표는 기준선 단일 실행 결과이며, 기준선이 곧 최종 결과다.
- E/F는 이번 개발 중에 본 문항이므로 독립 Hidden Holdout이나 공식 점수가 아니다.

## 실행 조건

| 항목 | 값 |
|---|---|
| 실행 코드 SHA | `0701b4e`(main `3fead6b` + 문서만 추가, tracked dirty 없음) |
| 러너 | `python -m src.evaluation.live_round --server-defaults` (순차, 독립 request_id, 캐시 없음) |
| 생성·임베딩 | 팀 설정 유지(`gpt-6-luna`, `text-embedding-3-small`), 검색 `B_hybrid` |
| 활성 플래그 | `RAG_REV6_COVERAGE_CONTEXT`·`RAG_REV6_COMPACT_HEADER`·`RAG_REV8_BROCHURE_RELATIONS` 기본 ON, `RAG_REV51_REASONING_EFFORT` 미설정 |
| 색인 | 공식 PDF 6종, 2,015청크(BRO-INKJET 119, BRO-LASER 60, MAN-INKJET 758, MAN-LASER 1032, QSG-INKJET 32, QSG-LASER 14), fingerprint `3f82a78c4d76` — Rev8 보고서의 청크 구성과 일치 |
| PDF SHA-256 앞자리 | BRO-INKJET `9e91abc9`, BRO-LASER `74f6a2f8`(등록부와 일치), QSG-INKJET `9c48b9b7`, QSG-LASER `46ae3f93`, MAN-INKJET `8887de50`, MAN-LASER `b53fe978` |

## 결과 (A 단일 실행)

판정은 **자동 근사 판정**이다. 기대 사실 문장의 모델명과 수치(천 단위 구분 기호 정규화)가 모두 답변에 있으면 인정한다. 단위·조건·결론의 의미 판정은 하지 않았다. 그래서 의미는 맞지만 모델명을 다시 쓰지 않은 답도 불인정으로 셌다(예: E-Q06). 팀 `fact_judge`(fact-eval-v1)는 라벨 형식 변환 시간이 없어 적용하지 못했다. REVIEW_REQUIRED는 0건으로 처리했고, 분모는 전체 기대 사실이다.

| 지표 | SET E | SET F | 통합(60) |
|---|---|---|---|
| 평가 완료 문항 | 30/30 | 30/30 | 60/60 |
| 핵심 사실 충족률(자동 근사) | 86.8% (92/106) | 82.2% (60/73) | 84.9% (152/179) |
| Evidence Accuracy(requires_evidence 사실의 문서·페이지 인용) | 93.1% (94/101) | 88.4% (61/69) | 91.2% (155/170) |
| 정상 보류 | 1/1 | 4/4 | 5/5 |
| 보류 대상 오답(False Answer) | 0 | 0 | 0 |
| 부당 보류 문항 | 1 (사실 4개) | 1 (사실 2개) | 2 (사실 6개) |
| SDK 호출 | 66 | 60 | 126 |
| SDK 전체 토큰 | 75,814 | 51,820 | 127,634 |
| 입력 / 출력(추론 포함) / 추론 | 59,521 / 16,293 / 11,303 | 45,891 / 5,929 / 3,179 | 105,412 / 22,222 / 14,482 |
| P50 / P95 | 3.66s / 9.82s | 2.18s / 4.38s | 2.93s / 8.57s |
| API 오류 | 0 | 0 | 0 |

Composite와 Answer Accuracy(팀 v3 산식)는 계산하지 않았다. 기존 정답 회귀는 비교할 이전 E/F 실행이 없어 미측정이다. 추론 토큰은 출력 토큰 안에 포함돼 있어 따로 더하지 않았다. 임베딩 토큰(E 2,014)은 전체 토큰에 포함된다. 재순위 호출은 없었다.

### 토큰 분해 (SET E)

| 단계 | 호출 | 입력 | 출력 |
|---|---|---|---|
| 질문 임베딩 | 30 | 2,014 | 0 |
| 최초 생성 | 30 | 48,688 | 11,825 |
| 근거 재시도(grounding_retry) | 6 | 8,819 | 4,468 |

SET E는 30문항 목표(50,000)를 약 52% 넘는다. 최초 생성 입력이 문항당 약 1,620토큰이고, 근거 재시도 6회가 전체의 17%를 차지한다. 출력의 69%는 추론 토큰이다.

## 주요 실패 (자동 판정 기준, 원인 분류)

| 유형 | 문항 | 내용 |
|---|---|---|
| 부당 보류 | E-Q24 | 두 모델의 외형 치수와 급지 매수를 묻는 복합 질문에서 브로슈어 치수 행을 근거로 쓰지 못해 전체 보류 |
| 부당 보류 | F-Q08 | 두 모델 비교 질문을 전체 보류 |
| 평가기 오판 가능 | E-Q06·Q07·Q08·Q25·Q26, F-Q01·Q20 | 값은 맞지만 답 문장에 모델명을 다시 쓰지 않음 |
| 수치 누락 | E-Q05·Q10·Q15, F-Q05·Q16·Q17·Q22·Q25 | 일부 조건 수치·각주 값 누락(사람 검토 필요) |

## Reasoning Effort low 비교

SET E 30문항을 같은 코드·색인으로 다시 실행했다. `RAG_REV51_REASONING_EFFORT=low`만 바꿨고, usage 원장에서 최초 생성에만 `reasoning_effort: low`가 전달된 것을 확인했다.

| 지표 | 기본(미설정) | effort low |
|---|---|---|
| 핵심 사실 충족률(자동 근사) | 86.8% | 77.4% |
| Evidence Accuracy | 93.1% | 83.2% |
| 보류 문항 / 부당 보류 사실 | 2 / 4 | 5 / 13 |
| 근거 재시도 호출 | 6 | 10 |
| SDK 전체 토큰 | 75,814 | 80,070 |

추론 토큰은 줄었지만 보류와 근거 재시도가 늘어 전체 토큰도 증가했다. **채택하지 않았다.**

## Rev8.4 런타임 실패 분석과 수정 시도 (19:16~19:20 KST)

| 항목 | 확인 결과 |
|---|---|
| E-Q24 부당 보류 | **Retrieval Miss.** 질문은 "폭·깊이·높이", 브로슈어 행은 "크기 [W X D X H]"라 검색 후보 20개에 치수 청크(BRO-INKJET p7, MAN-INKJET p458)가 없었다. 생성 단계가 근거 부족으로 보류했다(재시도 0). |
| F-Q08 부당 보류 | 최초 생성이 근거 검증에 실패한 뒤 grounding_retry 1회를 거쳐 `insufficient_evidence`(failed_stage=generation)로 끝났다. 정답 근거 청크도 검색 후보에 없었다. |
| Grounding Retry | E 6회(Q05·Q06·Q21·Q23·Q26·Q28), F 2회(Q08·Q17). 첫 답의 근거 통과 줄이 80%(`PARTIAL_KEEP_FAST`) 미만일 때 전체 재생성한다. 첫 답 원문이 로그에 없어 재시도가 사실 회복에 기여했는지는 판정하지 못했다. |

**시도한 런타임 수정(미채택):** `src/retrieval/rewrite.py`의 기존 크기 동의어 규칙에 "폭·깊이·높이" 표현을 추가했다. 관련 테스트 191 PASS였다. E-Q24·E-Q01·E-Q30·F-Q08·F-Q02·F-Q27 6문항을 실측(6요청)했지만 치수 청크가 여전히 후보에 들지 않았고 E-Q24도 계속 보류했다. 다른 5문항의 판정은 기준선과 같았다(정상 답변 2, 정상 보류 2, F-Q08 보류 유지). 효과가 없어 커밋을 push하기 전에 제외했다. **최종 브랜치의 런타임 코드 변경은 0건이다.**

실제 API 요청 합계: SET E 30 + SET F 30 + SET E effort low 30 + 집중 6 = 126요청(공식 평가 서버 호출 없음).

## 테스트

- 집중 테스트(`tests/test_*` 중 coverage·rev6·rev8·brochure·sdk_option·contract): **121 PASS**. 첫 실행의 1 ERROR는 `--basetemp`의 상위 폴더가 없어 생긴 환경 문제였고, 폴더를 만든 뒤 재실행해 통과했다.
- 전체 pytest: **2,447 PASS, 10 skipped** (36s)

## 재현

```powershell
uv run python -m src.data.parse_pdf
uv run python -m src.data.chunk
uv run python -m src.data.build_index --check   # 2015청크, 3f82a78c4d76
uv run python -m src.evaluation.live_round --questions <SET_E 또는 SET_F 질문> --output <새 결과 폴더> --sha <HEAD> --fingerprint <색인 전체 지문> --questions-sha256 <질문 SHA-256> --env-file .env --server-defaults
```

질문·정답·원본 응답·사실별 판정은 Git에서 제외된 로컬 경로에만 둔다.

## 롤백

이 브랜치는 문서만 추가한다. 런타임 롤백은 필요 없다.

## 미완료·미검증

- 실패 원인 수정과 수정 후 실측(ROUND 3), B 독립 실행
- 팀 fact-eval-v1/v3 판정, Composite, 사람 검토(REVIEW_REQUIRED)
- Strict pytest
- 토큰 목표(30문항 50,000)와 P95 3초 목표 미달
