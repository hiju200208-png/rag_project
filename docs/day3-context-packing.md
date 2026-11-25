# Day-3 B10 Context Packing (독립 정책, 운영 미연결)

`src/retrieval/context_packing.py` — `pack_context(ranked_ids, baseline_ids, lookup, *, models, link, limit)`

- 입력: 기존 검색 순위, 기존 Context 선택(`answer._select_context` 결과), 요청 모델, B08 `LinkResult`, 청크 수 예산
- 출력 `PackResult`: state(packed/fallback), chunk_ids, protected_ids, unmet, reason, sources(청크별 문서·PDF 시작/끝 쪽), context_chars, baseline_chars
- 필수 근거 묶음 = B08이 검증한 연결(표 행→각주, 그림→그림)만. 근접성·텍스트 유사도로 추정하지 않음

## 안전 규칙
| 상황 | 결과 |
|---|---|
| 구조 데이터 없음 / LinkResult가 candidate 아님 | 기존 Context 그대로 (fallback) |
| 묶음 청크 누락, 기존 Context 청크 누락 | fallback |
| 요청 모델 중 묶음 없는 모델 | fallback + unmet `model:X` |
| 필수 묶음이 예산 초과 | fallback (잘라서 성공 처리하지 않음) |
| 성공 | 필수 묶음 보호 + 남은 자리는 기존 Context 순서로 채움, 최하위부터 밀려남 |

- 중복 제거: 보호 청크는 절대 제거하지 않음. 그 외는 본문·적용 모델·문서·쪽 범위가 모두 같을 때만 제거
- 순서: 기존 순위, 각주·연결 그림은 해당 행 바로 뒤
- 결정성: 레코드 입력 순서와 무관 (묶음은 루트 순위→ID 순)

## 하지 않은 것
- `answer.py` 연결(D07, 생성 담당). 운영 경로 변경 없음
- 실제 G03 구조 데이터 검증 — 합성 fixture만 사용
