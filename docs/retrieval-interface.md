# 검색 → 생성 인터페이스 (고나경 → 황지나)

`answer()`가 부르는 검색 쪽 함수는 두 개다. 계약 타입은 `src/common/schemas.py` 그대로이며 바꾸지 않았다.

```python
from src.retrieval.base import retrieve, get_chunks
from src.common.config import GENERATION

r = retrieve(question)                      # method="B_hybrid", k=20, models=None(질문에서 추출)
ids = [c.chunk_id for c in r.candidates]    # 순위 순서. Runner retrieved_chunk_ids에 그대로 (최대 20)
context = get_chunks(ids[: GENERATION["max_context_chunks"]])   # 상위 5개 → 프롬프트
for c in context:
    c.text, c.section, c.document_id, c.pdf_page, c.applicable_models, c.title, c.source_url
```

| 항목 | 약속 |
|---|---|
| `retrieve()` 반환 | `RetrievalResult`. `candidates`는 `rank` 1부터, 최대 `k`개 |
| 모델 필터 | `models=None`이면 `model_codes.extract(question)` (B03부터 경계 인식·유일한 축약형 확정, 자세히는 docs/query-understanding.md). 찾은 모델이 `applicable_models`에 있는 청크만 후보. 모델이 없으면 필터 없음. 범위 밖 모델만 있는 질문도 필터 없이 검색하므로 out_of_scope 판정은 생성 쪽에서 `extract_out_of_scope()`로 |
| 비교 질문 | 모델 2개 이상이면 모델별 후보를 번갈아 섞어 상위 5개에 각 모델 근거가 들어가게 한다 |
| `filter_models` | 실제로 적용한 모델 목록 (로그·화면용) |
| 후보 0개 | 오류 아님. `candidates=[]` → 생성 쪽 근거 부족 판단 |
| 오류 | 색인·청크 파일 없음/손상, 임베딩 API 실패 → `RetrievalError` (`src/common/errors.py`). 근거 부족으로 바꾸지 않는다 |
| `pdf_page` | PDF 첫 장부터 1로 센 쪽 = Runner `evidence[].pdf_page`. `printed_page`는 화면 보조 |
| 서버 시작 | `src.retrieval.runtime.warmup()`을 앱 시작 때 한 번 부르면 색인 검증·로딩과 질문 임베딩 클라이언트 준비를 미리 하고, 색인·키가 없으면 서버가 뜰 때 바로 실패한다 |
| 시간 예산 | 질문 임베딩은 타임아웃 8초 × 최대 2회 시도(약 17초가 최악). 정상은 0.2초 안팎. 나머지 시간은 생성(gpt-6-luna)에 쓴다. 비교 질문도 임베딩은 1회 |

샘플 (fixture 기준, 실제 값 아님):

```json
{"query_id": null, "method": "B_hybrid", "query": "DCP-T830DW 용지가 걸렸어요", "rewritten": null,
 "filter_models": ["DCP-T830DW"],
 "candidates": [{"chunk_id": "MAN-INKJET-CVT830#p321#01", "rank": 1, "score": 0.0325, "before_rank": null}],
 "latency_ms": 41.2}
```

진행 상태 (11/22): `retrieve()`(A_vector, B_hybrid, C_rerank)·`retrieve_detailed()`·`get_chunks()` 구현 완료.
공식 경로 기본값은 **B_hybrid**. C는 DEV 비교 결과를 보고 팀이 합의한 뒤 켠다.

### C_rerank를 쓸 때 (gpt-6-luna 재정렬)

```python
from src.retrieval.base import retrieve_detailed
out = retrieve_detailed(question, method="C_rerank")
out.result            # RetrievalResult — retrieve()와 같음 (candidates.score=재정렬 점수, before_rank=B 순위)
out.llm_usage         # 검색 중 실제로 쓴 gpt-6-luna 토큰 (SDK 값). as_dict() → model·input/output/total_tokens·calls
out.rerank            # fallback(실패 이유 또는 None)·latency_ms·prompt_version · skipped("comparison" 또는 "no_model"이면 재정렬 안 함)
```

| 항목 | 약속 |
|---|---|
| usage 합산 | `/agent/invoke`의 `usage.input_tokens`·`output_tokens`에 `out.llm_usage` 값을 **더해야** 한다 (공지: 한 요청의 모든 LLM 호출 토큰 합산, 추정 금지). A·B는 0 |
| 호출 수 | 지정 모델이 정확히 1개면 gpt-6-luna 최대 1회. **비교 질문(2개 이상)·모델 미지정(0개)은 0회** — `single_model_only`(기본 켬)로 B 순서·B 점수 그대로, `out.rerank["skipped"]`는 각각 `"comparison"`·`"no_model"`, 토큰 0. 끄면 비교·모델 미지정 질문도 재정렬 대상 |
| 실패 | 타임아웃(15초, 재시도 없음)·API 오류·응답 해석 실패 → **B 순서 그대로** 돌려주고 `out.rerank["fallback"]`에 이유. 오류로 올리지 않는다. 해석 실패라도 실제로 쓴 토큰은 `llm_usage`에 남는다 |
| 시간 | 질문 임베딩 최악 ~17초 + 재정렬 최악 15초(=32초) → 생성에 약 28초 남김. 실측 재정렬 지연 중앙 4.8초·최대 9.6초 (11/24 4종 색인 288회: 중앙 4.8초·P95 10.3초·최대 14.4초) |
| before_rank | 재정렬 전 **B_hybrid 최종 순위** (비교 질문도 모델별 지역 순위가 아니라 번갈아 섞은 최종 순위). k보다 크면 B top-k 밖에 있던 후보 |
| 필터 | 재정렬은 순서만 바꾼다. 모델 필터 밖 청크가 새로 들어오지 않는다 |

### 질문 이해 결과 (B03, 내부용)

`out.query_analysis` (`src.retrieval.query_understanding.QueryAnalysis`, `as_dict()`로 JSON) — 모델 인식 상태, 의도,
모델별·항목별 요구사항(`coverage_key=(model, item)`), fallback 여부. **검색 순서·필터·공식 API 응답은 바꾸지 않는다.**
규칙 기반 추출값이며 공식 문서로 검증된 사실이 아니다. 정책·필드: docs/query-understanding.md

색인 준비 (서버 PC):

```powershell
uv run python -m src.data.build_index          # chunks.jsonl → index/ (처음 1회 임베딩 약 1센트, 이후 캐시)
uv run python -m src.data.build_index --check  # 저장된 색인 검증만 (읽기 전용, API 호출 없음), 실패 시 종료 코드 1
```

**운영 규칙: Team Agent 서버가 켜져 있는 동안(특히 공식 평가 QUEUED·RUNNING 중) `build_index`를 실행하지 않는다.**
색인을 다시 만들 때는 서버 종료 → `build_index` → `--check` OK → 서버 시작 순서로 한다.

재색인 안전 장치 (`src/retrieval/indexing.py`):

| 상황 | 결과 |
|---|---|
| 임베딩 API 실패 | 저장된 색인·manifest 그대로, 잠금도 안 생김 (임베딩을 저장 전에 모두 끝냄) |
| 저장 도중 실패 (BM25·Chroma 쓰기, 검증 실패) | `index/manifest.json` 없음 + `index/.build.lock` 남음 → `--check`·서버 `warmup()`·공식 실험 모두 FAIL |
| 잠금이 이미 있음 | `build_index`가 API를 부르기 전에 멈춤 (종료 코드 1) |
| 정상 완료 | 검증 통과 후에만 manifest 기록 → 잠금 해제 |

잠금이 남았다면: 실행 중인 `build_index`가 없는지 확인 → 원인(출력 메시지) 확인 → `index/.build.lock` 삭제 → `build_index` 다시 실행.
이미 켜져 있는 서버가 재색인을 자동으로 막지는 못한다 (서버가 매 요청마다 잠금을 확인하려면 API 쪽 변경이 필요해 합의 후 진행).

질문 하나 검색 지연은 실측 약 150~300ms (질문 임베딩 API 1회 포함). 첫 호출은 색인 로딩이 붙으므로 서버 시작 때 `warmup()`.

## Day-5 출처 기반 검색 → 생성 계약 (후보, 운영 미연결)

#104의 v3 공식 자료 범위와 실제 검증된 색인 범위를 구분한다. 기존 retrieve(), retrieve_detailed(), get_chunks(), Chunk, RetrievalResult 및 Runner API는 유지한다. 새 공통 타입은 schemas.py의 RequirementSource, RequirementEvidence. 현재는 이 타입과 합성 fixture만 제공하며 SearchOutcome이나 answer()에는 아직 연결하지 않는다.

- STEP 2에서 기존 Requirement와 RequirementSource를 requirement_id로 대응시킨다. 동일 모델·항목이라도 출처/측정 조건이 다르면 독립 ID를 부여한다. 기존 coverage_key를 변경하지 않는다.
- STEP 3~6에서 SearchOutcome에 선택적 requirement_evidence: list[RequirementEvidence] | None (None=미계측/기존 경로, 빈 목록=요구 없음) 추가 제안. stage=search. 후보 ID는 요구사항별로 허용된 검색 및 명시적 검증 복구 후보만 포함한다. 글로벌 Runner retrieved_chunk_ids는 실제 검색 순서/최대20 유지.
- 생성 담당은 추후 retrieve_detailed() 한 번으로 상세 결과를 받는다. ContextSelection 또는 좁은 연결부에서 stage=context 레코드를 다시 구성하며 available_chunk_ids는 실제 전달된 근거만 넣는다. 검색 complete가 최종 complete를 보장하지 않는다.
- complete는 원문 검증된 필수 그룹이 모두 해당 단계에 있고 누락 facet이 없는 경우. ID/스키마 검증은 의미적 근거 검증을 대신하지 않는다. partial은 일부 확보 + 누락 facet, missing은 현재 단계에서 사용 가능한 근거가 없음(available_chunk_ids=[]; 검색 후보나 확인된 필수 ID는 남을 수 있음), not_applicable은 지정 출처의 공식 적용 문서 없음, not_ready는 공식 자료가 있으나 미색인/미검증, unresolved는 요구 또는 관계가 불명확하여 available_chunk_ids=[]만 허용(진단용 후보는 보존 가능). 실제 검색 장애는 기존 RetrievalError.
- required_chunk_ids는 확인된 필수 그룹(아직 가져오지 못한 ID도 가능), available_chunk_ids는 후보 중 현재 단계에서 근거로 쓸 수 있는 ID, matched_record_ids는 검증된 구조 후보, missing_facets와 reason은 누락 및 원인. 값·단위·조건·모델·출처·각주 관계는 생산/소비 코드가 실제 원문과 검사한다.
- 지나: 최종 근거 검증 후 전체/부분/보류/명시 미지원 판정. 출처 지정 요구에 다른 문서 자동 대체 금지. 미색인과 자료 부재/장애 구분. 기존 AgentResult.Status 및 외부 API 유지. #70/#100의 문서·페이지 dedupe는 별도 생성 PR 검토. 5개 evidence 제한을 넘는 필수 페이지는 임의 누락하지 않고 정책 합의.
- 희주: 기존 Chunk 유지(document_type=pdf). metadata.kind로 brochure 구분, MAN은 kind 미기재 호환. 기존 Record의 item_path/value_text/unit/condition_text/anchor_chunk_ids/source_spans 및 Edge의 has_footnote 재사용 검토. 값·한정어·조건과 실제 적용 모델을 같은 사실로 유지. 동일 문서/scope, 모델 교집합과 실제 원문 근거로 각주 연결(역방향 페이지 포함). G03 0.1-draft 비활성 및 v2 원자 필드 한계 유지; 운영 검증 없이 verified 승격 금지. #104 인계 참조.
- 강: 합성 fixture와 기존 회귀 기준으로 검토, 최종 공지 전 외부 계약 변경 금지.

명시 출처의 문서 ID 접두어는 MAN-/QSG-/BRO- 중 해당 종류와 일치해야 한다. 공식 카탈로그 등록 여부 및 모델 적용 여부는 소비 경로에서 별도 확인한다. requirement_id와 reason은 공백-only 불가. 신규 RequirementSource/RequirementEvidence만 정의되지 않은 필드를 거부(extra=forbid)하며 기존 스키마 설정은 유지한다. 각 단계에는 요구사항 ID별 레코드를 정확히 하나씩 두고 stage를 일치시킨다. 합성 fixture의 R1은 동일 필수 근거 그룹에서 사양 행은 남고 각주만 빠져 complete → partial이 되는지, 합성 후보 및 연결 레코드가 오염되지 않는지 검증한다. 실제 단계별 레코드 검증과 원문·모델·문서 관계 검증은 STEP 5~6의 소비 경로에 적용한다. 합성 예시는 tests/fixtures/day5_contract_fixture.json, 검증은 tests/test_day5_contracts.py. 실제 PDF/정답/청크 본문 없음. 팀 리뷰 전 운영 경로 활성화 금지.


### Day-5 STEP 3: 요구사항별 문서·모델 제한 검색 (독립 후보)

`search_requirement_with(scoped, ready_document_ids=..., store=..., bm25=..., vector=..., embed=...)`는 STEP 2의 ScopedRequirement 하나만 받아 기존 B_hybrid를 호출한다. ready_document_ids는 실제 검증된 런타임 자료 목록이어야 하며 공식 카탈로그나 단순 청크 존재로 대체하지 않는다. 여러 요구사항을 합치는 것은 STEP 5 범위. 기존 retrieve()/search_with() 호출은 변경하지 않는다.

- 문서 None/미확정 → unresolved (새 경로에서 전체 검색 금지), [] → not_applicable, 공식 허용 문서가 검증 준비되지 않음 → not_ready. 빈 교집합/후보 없음 → missing. 검증되었다는 문서가 store에 없거나 필터 밖 ID 반환 → RetrievalError.
- BM25 allowed=문서∩모델 청크 ID; 기존 사양절 보조 목록도 동일 교집합. Chroma where는 모델 OR와 document_id를 AND로 결합. Supabase는 기존 JSONB document_id와 applicable_models 배열을 WHERE에 결합한 파라미터 SQL, ORDER BY/LIMIT 이전 적용. 기존 match_chunks RPC와 마이그레이션은 변경하지 않음.
- 필터 검증 실패를 결과 삭제/전체 검색 재시도로 숨기지 않는다. scoped 경로에서는 전체 코퍼스 기반 오류 메시지 확장을 사용하지 않는다. 기존 RRF와 절차 첫 단계 보장은 재사용하고 최종 범위 재확인. Top-K 후보는 의미 검증된 근거가 아니므로 complete 판정하지 않음. RequirementEvidence·생성 연동은 후속 단계.
- 공식 카탈로그·모의 데이터 테스트만 사용. 실제 Chroma/Supabase(v3) 및 전체 회귀 검증 전 운영 활성화 금지.

### STEP 3 자체 리뷰 보완

- explicit은 해당 요구사항의 허용 문서가 모두 준비된 경우만 검색한다. any(출처 미지정 또는 STEP 2의 제한된 OR)는 허용 목록과 검증 완료 자료의 교집합만 검색한다. 준비된 문서가 없으면 not_ready. 일부 미준비 상태에서 후보를 확보해도 ranked_not_verified_partial_source_availability로 표시하고 검색한 문서와 미준비 문서를 ScopedSearch.searched_document_ids/unready_document_ids에 별도로 보존한다. 일부 미준비 상태에서 후보가 없으면 missing으로 단정하지 않는다. OR 목록 바깥은 검색 금지.
- Chroma 색인 count/빈 색인/질의/응답 파싱 장애는 RetrievalError를 유지한다. 명시 빈 범위는 count·검색·임베딩 전에 종료한다. 실제 pgvector/Chroma 실행은 후속 검증 대상이다.
- 조건별 질의 및 원문 사양/각주 근거 차별화는 STEP 4 (108-F03). 실제 전달 경계 검증은 STEP 5~6 (F04). 공통 계약 및 공식 API 미변경.

### STEP 3 최종 범위 보완 (F04)

- Supabase의 색인 메타데이터 청크 수가 0 이하 또는 변환 불가이면 기존 RPC 및 명시 문서 SQL을 호출하기 전에 RetrievalError. BM25 후보만 남겨 정상 검색으로 반환하지 않는다. 명시 빈 문서 범위/0 검색 예산은 정상 무호출 종료를 유지한다. 실제 DB의 양수 메타데이터와 실데이터 불일치는 기존 런타임 검증 및 STEP 7에서 확인한다.
- STEP 2의 신규 출처 부정 및 모델별 항목 연결 반례를 기존 B03 → 요구사항 → 검색 모의 백엔드 통합 테스트에 포함한다.
