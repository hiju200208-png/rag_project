# Rev8.2 진행 체크포인트

- 브랜치 `integration/rev82-final-day5-advanced`, 기준 main `3fead6b`(#126 병합 포함)
- 평가 범위: SET E 심화 30문항만 사용. 질문·정답·응답은 로컬 전용이며 커밋하지 않는다.

## 활성 설정 확인 (main `3fead6b`의 `src/common/config.py`)

| 플래그 | main 기본값 | 비고 |
|---|---|---|
| `RAG_REV6_COVERAGE_CONTEXT` | ON (`"1"` 기본) | 요구사항별 BM25·전제 결합·지시어 해소·구조 형제 연결 |
| `RAG_REV6_COMPACT_HEADER` | ON | 간결 근거 머리 정보 |
| `RAG_REV8_BROCHURE_RELATIONS` | ON | 브로슈어 표 행·각주 연계(#126) |
| `RAG_REV51_REASONING_EFFORT` | 미설정 | 정확도 우선 프로필 |
| `RAG_REV7_REQUIREMENT_COVERAGE`, `RAG_REV7_SHARED_MODEL_SCOPE` | OFF | 변경하지 않음 |

검증 대상 기술은 이미 main 기본 런타임에서 켜져 있으므로 재구현하거나 중복 연결하지 않았다.

## 진행 상황 (19:10 KST)

- 완료: 최신 main fetch, 별도 워크트리·신규 브랜치 생성, 활성 플래그 확인, SET E 30문항·정답표 형식 확인
- 진행 중: 공식 PDF 6종 파싱·청킹·색인(로컬 전용, 커밋 제외)
- 남은 작업: SET E A 30요청 실측 → 사실 단위 판정 → 보고서 `docs/REV82_FINAL_DAY5_REPORT.md`

## 재개 명령

```powershell
uv run python -m src.data.parse_pdf
uv run python -m src.data.chunk
uv run python -m src.data.build_index --check
uv run uvicorn src.api:app --env-file .env --port 8000
```
