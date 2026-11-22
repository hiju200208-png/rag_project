# 실험 결과·로그

발제문 STEP 6과 평가표 6번("실패·재시도 포함 원본 로그와 지표·분모·단가·기준일 제공")에 따라
**공식 실험의 원본 로그는 저장소에 커밋합니다.** 비교표의 수치에서 질문별 원본 값과 분모까지 되짚을 수 있어야 합니다.

| 경로 | 커밋 | 내용 | 형식 |
|---|---|---|---|
| `retrieval_results.jsonl` | O | 한 줄 = 한 질문 × 한 검색 구성 | `schemas.RetrievalResult` (②) |
| `<run_id>.jsonl` | O | 답변 로그. 한 줄 = 한 질문 | `schemas.AnswerLog` (③) |
| `quality_scores.csv` | O | `query_id, config, answer, evidence, hit5, abstain_ok, latency_ms, cost` | 윤강 |
| `scratch/` | X | 개인 디버그 실행 | |
| `cache/` | X | 캐시 저장소 | |

## 로그 규칙

- 실패·타임아웃·재시도를 지우지 않습니다. 결과 파일은 덮어쓰지 않고 실행마다 새 파일 또는 줄 추가.
- 로그에 config 이름·프롬프트 버전·커밋 해시를 함께 남깁니다.
- **설명서 원문(청크 본문)은 넣지 않습니다.** 후보는 `chunk_id`·순위·점수만, 인용은 문서 ID·쪽·절만.
- 공개 10문항만 기록합니다. 비공개 문항과 정답표는 넣지 않습니다.
- API 키·개인정보가 오류 메시지에 섞이지 않았는지 커밋 전에 확인합니다.

## run_id 형식

`<YYYYMMDD-HHMM>_<검색구성>_<생성모델>_<옵션>` 예: `20261123-1400_C_rerank_gpt-x_cache`
