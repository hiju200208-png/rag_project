# Day-3 B10 Context Packing (독립 정책, 운영 미연결)

`src/retrieval/context_packing.py` — `pack_context(ranked_ids, baseline_ids, lookup, *, requirements, link, limit)`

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

## 리뷰 반영 (#68 독립 검토)
- **요구사항 계약:** `requirements=[PackRequirement(model, item, conditions)]`. 모든 요구(모델 × 항목)가 검증된 묶음으로 확인될 때만 Packing. 하나라도 미확인이면 기존 Context로 되돌림(fallback)
  - 조건이 붙은 요구는 B08에 조건 계약이 아직 없어 항상 fallback → **복합·조건 질문은 활성화 대상 아님**
  - 모델 또는 항목이 비어 있거나 요구 목록이 비면 fallback
- **같은 부모 청크 공유:** 여러 레코드의 연결 청크를 합집합으로 보존. 레코드·seed 입력 순서와 무관하게 (순위, ID) 순
- **중복 제거:** 내부 공백 삭제 없이 본문 동일성만 봄(줄바꿈 종류와 앞뒤 공백만 정규화)
- **보호 청크 포함 검증:** 최종 결과에 protected_ids가 전부 없으면 fallback
- **토큰 예산:** 이 모듈은 청크 수 예산만 다룸. 토큰·글자 예산은 **D07 연동 검증 과제**(context_chars·baseline_chars는 진단값)
- **(model, item) 쌍 검증 (P1):** 같은 부모 청크의 레코드를 묶어도 모델·항목을 따로 합치지 않고, 레코드별 `모델 × item_path` 쌍만 충족으로 인정. 예: 레코드1(A, 전력)+레코드2(B, 무게) → "A 무게" 요구는 미충족으로 fallback. 보호 묶음 선택도 같은 쌍 기준

## 재리뷰 반영 (#68 P1 2건)
- **요청하지 않은 모델·항목의 연결 근거 제외:** 공통 부모 청크를 공유해도 연결 청크(각주·그림)는 자신이 실제로 받쳐 주는 (모델, 항목) 쌍(루트 레코드 쌍 ∩ 연결 대상 적용 모델)이 질문 요구와 겹칠 때만 보호. 예: A 전력만 질문 + 공통 행 + A 각주 fa + B 각주 fb → 보호는 row·fa만, limit=2에서도 정상 packing(불필요한 required_over_budget 없음). fb는 기존 Context 채우기로만 들어올 수 있음
- **구조 레코드 ↔ 실제 청크 정합성:** 근거로 쓰는 레코드마다 chunk_id, document_id, PDF 쪽 범위(pdf_page~pdf_page_end 안에 source_pages 전부), 적용 모델(레코드 모델 ⊆ 청크 applicable_models) 확인. 하나라도 어긋나면 fallback `structure_chunk_mismatch`, 원인은 `PackResult.mismatches`(`record:<id>|chunk:<id>|<필드>`)
  - 질문에 쓰이지 않는 레코드(예: B만 해당하는 레코드)는 검사 대상 아님 → 과차단 없음
  - 실제 구조 레코드 202개 × 1,824 청크(fingerprint c1e096e32a60) 점검: 불일치 0건
