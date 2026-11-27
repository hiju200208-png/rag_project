# DAY 5 STABLE — STEP 1 개발 기준선

작성일: 2026-11-27
범위: 나경 Retrieval Engineering & Integration, VERSION A 독립 개발.
상태: 개발 코드/설정 기준 확정, 실제 런타임 및 성능 검증 HOLD. 운영 배포/병합 승인 아님.

## 1. 변경 기준

- main: 8d423668e7055231b1a485244433bc55415e5242 (#102)
- 개발 브랜치: retrieve/day5-stable
- PRE-STEP #104 (237523aeab81471ca77c5326073e446e3a9b8a97)는 별도 Draft로 유지. 현재 브랜치에 병합하지 않음.
- data/metadata.json은 기존 v2 4종. v3 공지 6종/1122쪽/10모델과 실제 색인을 구분한다.
- 기존 1836청크/eb40072bd2dd는 저장소 운영 계획의 과거 기록이며 이번 STEP의 실측이 아니다.
- Day 5 공지 notice_status=reference; 최종 출제/채점/제출 조건 미확정.
- docs/day5-step01-profile.json은 개발 비교용 설정과 Git blob을 고정한 문서이며 자동 로딩되지 않는다.

## 2. PR 결정

| PR | 결정 | 이유/담당 |
|---|---|---|
| #101 | 설정 채택, 병합 별도 | 최신 main에 패치 문맥 1회 정확히 일치. 기존 9개 기능을 명시적 env로 재현. 중복 코드 작성 없음. 실제 활성/성능 미검증 |
| #100 | 전체 병합 보류 | main과 answer.py 변경 겹침 및 mergeable=false. 기존 성능 개선 후보이나 Day 5 독립 기능과 Rev5 중복 |
| #99 | 보류 | 기존 근거 순위 교체의 일반화/회귀 필요. STEP 6에서 출처 근거만 검토 |
| #93 | 희주 | 표 파싱/청킹 변경, 기존 청크 및 평가 매핑 검증 후 판단 |
| #70 | 지나 | #100의 문서·페이지 인용 중복 제거와 중복. 생성에서 전체 유효 인용 보존 및 API 최대 5개 페이지, 로그 일치 테스트 함께 검토 |
| #47 | 지나 | 모델별 grounding 검토, 브로슈어에 대한 검증은 별도 |
| #22 | 참고 | 과거 문서 체계, 현재 main/자료 기준으로 재검토 |
| #104 | 유지 | 비활성 신규 메타데이터 및 데이터 인계, 별도 리뷰 |

#100 변경 단위: API 페이지 dedupe 및 request_log 일치(#70와 중복)는 지나에게 전달할 후보. manual_terms ID 카드 동의어는 Day 5 사양 검색에서 필요성이 입증되면 기존 패치 재사용 검토. complete_section/add_linked_continuation은 범용 복구와 겹쳐 이전 대상. replacement_state와 단일 수치/실제 식별값 보류 판정은 Day 4/생성 후보로 별도 검토. _context(shared_scope), v2_compact, 교정 프롬프트와 부분 답변 회복, telemetry.observe 계측 및 replay 변경은 Rev5/생성 영역으로 분리. 이 STEP에서는 #100의 코드나 테스트를 복사하지 않는다.

## 3. 검색 기준

B_hybrid, BM25 20/Vector 20/RRF k=20/최종 20. 모델 필터 유지, Kiwi, 기존 사양 절 prefix와 k=3, 동의어, 가족 비교, 첫 단계 보장 window=5 유지. query_decomposition, adaptive_retrieval, next_step, comparison_drop_other_codes, error_message_expansion, LLM rerank는 기본 OFF. 기존 질의 분해/근거 보호는 STEP 5/6에서 출처 도메인 확장만 한다. 생성 gpt-6-luna / embedding text-embedding-3-small / prompt v2 / Context 5, 비교 10 유지. API/채점기 변경 없음.

## 4. 활성 설정과 근거 번들

동일 main에서 두 개발 프로필 사용:
- control_off_no_bundle: 14개 boolean env 모두 0.
- candidate_on_no_bundle: #101의 9개 ON, 나머지 5개 OFF. RAG_PROMPT_VERSION=v2, Chroma 격리 개발 기준. manifest 조회는 RAG_RUNTIME_MANIFEST=1에서만 허용.
- 두 프로필의 RAG_DAY4_STRUCTURE_RECORDS, RAG_DAY4_REVIEWED_LINKS, RAG_DAY4_EVIDENCE_FINGERPRINT는 빈 값으로 명시. remote pinned=0. 기존 환경값 상속에 의한 설정 오염을 방지한다. 운영용 .env 수정 없음.

중요: integration.packing_requested()는 integration ON + 세 설정 중 하나라도 truthy이면 True다. 실제 load_bundle()은 세 설정 전부 필요하며 fingerprint 및 원문/색인 일치를 검증한다. 따라서 세 개 모두 비우거나 실제 검증된 세 값을 함께 설정해야 한다. 일부만 채우면 실패 위험. no_bundle 프로필은 #101의 과거 bundle-on 점수 재현이 아니다. 특히 compound/verified packing은 번들이 없으면 활성 플래그만으로 동작을 증명할 수 없다.

기존 data/structure/day4_candidate/evidence_pin.txt는 과거 자료 지문이다. v3 신규 번들에 재사용 금지. 희주가 H01~H10 산출물 및 v3 corpus/source/structure 검증을 완료하면 실제 세 값으로 동일 코퍼스에서 OFF/ON 비교를 수행한다. Supabase는 별도 remote_index 검증 및 pinned-bundle 승인 필요. runtime_manifest 자체의 remote_index_unverified 이슈를 무시하지 않는다.

기존 Day 4 source_scope 등 고정 청크 ID/해시 기반 인증 경로는 출처·자료 버전 의존성, 일반화 및 대회 규칙 적합성을 검토한다. 특정 평가 문항이나 정답 페이지에 맞춘 분기는 금지. ON은 실험 후보이지 운영 승인 아님.

## 5. 검증 기준

고정 파일: data/questions.json(10), data/questions_readiness_dev_v2.json(10), data/questions_qsg_draft_v1.json(15), data/questions_self_spec_v1.json(29). Git blob은 profile 참조. DEV와 readiness가 서로 독립인 20문항이라고 가정하지 않는다. 팀 로컬 day3-integrated30/day3-advanced30/day4-reasoning30/Day5_internal_eval_100/고정 30 토큰 세트는 실파일과 질문 SHA·gold 라벨을 확인 후 고정. 이번 STEP에서 로컬 스냅샷을 확인하거나 수정하지 않음.

- 우선 무료: 기존 pytest, mock, 저장 벡터 replay(저장 순위와 실제 검색을 구분), source filter/모델 범위 테스트. pytest 테스트 예: test_query_understanding.py, test_bm25.py, test_vector_index.py, test_multi_query.py, test_adaptive_integration.py, test_day4_runtime_candidate.py, test_verified_integration_candidates.py, test_manifest_check.py.
- 기존 src.ops.runtime_manifest / src.evaluation.readiness / S7 / go_no_go 재사용. 새 범용 기준선 검증 체계 개발 안 함.
- 실제 비교는 같은 질문 스냅샷, gold, 코드 기반, 모델, 프롬프트, backend, 색인, 번들, 캐시, timeout에서 한 변수씩. v2→v3는 의도적 데이터 변경으로 별도 기록하고 기존 근거 대응을 검증. Runtime manifest에 실제 git SHA, 원문 해시, 색인/코퍼스 fingerprint, 설정/active, 구조 번들 상태, prompt hash, 문제 SHA 기록. 시작/끝 불일치 및 미검증은 HOLD.
- 유료 호출은 승인 전 금지. 공식 비공개 질문/채점기/평가셋 변경 금지. SDK 토큰과 추정 토큰 구분, P95는 Runner 전체 시간. #101/#100 보고값은 참고만 하고 이번 실측으로 표시하지 않는다.
- 측정: Hit@5/20, MRR, 필수 근거 recall, 모델/출처 위반, context 근거 손실, 정답·필수 근거 회귀, API 오류, SDK 토큰, P95. 기존 정답/필수 근거 손실 0 및 False Answer 0, API 계약 오류 0 우선. Composite >=90(도전100), 고정30 SDK <=50000, P95 <=3초는 내부 목표. 실제 측정/공식 기준 아님.

## 6. STEP 1 종료 판단

완료: 최신 main/PR 대조, #101 패치 문맥 및 9개 플래그 일치 정적 검증, #100 파일별 범위 분리, 개발 브랜치/설정 프로필/회귀 비교 기준 기록.
미완료: 실제 Python 전체 테스트/팀 런타임 manifest/유료 API 평가/팀 로컬 스냅샷/v3 색인/구조 번들/최종 공지/팀 리뷰. 운영 승격 HOLD.
다음 STEP 2에서는 기존 query_understanding.py와 document_for_model()을 필요한 범위만 확장하고 모의 메타데이터/청크로 검증한다. 실제 코드 변경은 별도 단계 승인 후 진행. main 자동 병합 금지.
