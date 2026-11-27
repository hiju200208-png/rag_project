# 모델 인식·질문 이해 (B03)

기준: main `8a5fac6` · 색인 fingerprint `07cce650c928` (1,829청크) · 2026-11-24 · 담당 고나경

## 1. 무엇이 바뀌나

| 파일 | 내용 |
|---|---|
| `src/common/model_recognition.py` | `experiment/retrieval-v2`(0618b4a) 후보를 가져와 정식 경로에 연결. 상태(`status`)·`short_forms` 추가, 접두어 없는 축약형은 글자·숫자가 붙어 있을 때만 |
| `src/common/model_codes.py` | `extract`·`extract_out_of_scope`의 본체를 `recognize()`로 교체 + `recognition()` 추가. 검색·생성·화면이 같은 정책을 그대로 공유 |
| `src/retrieval/query_understanding.py` | 신규. 규칙 기반 질문 이해 `analyze()` → `QueryAnalysis` (LLM·임베딩 호출 없음) |
| `src/retrieval/base.py` | 확정 모델이 있으면 정식 코드로 바꾼 질문으로 검색, `SearchOutcome.query_analysis` 추가. 결과의 `query`는 원문 |

공식 API 응답·스키마(`src/api.py`, `src/common/schemas.py`)는 바꾸지 않았다.

## 2. 모델 인식 정책 (B03-04·06)

| 상태 | 예 | 확정 모델 | 검색 | 생성(기존 코드 그대로) |
|---|---|---|---|---|
| `single` | DCP-T830DW, dcp t830dw, **T830DW** | 1개 | 모델 필터 + C 재정렬 | 그 모델 기준 |
| `multiple` | T830DW와 MFC-T930DW | 2개 이상 | 모델별 하위 검색, 재정렬 생략 | 비교 |
| `out_of_scope` | DCP-T535DW, **T535DW**, MFC-L2880DWXL | 없음 | (생성이 먼저 보류) | OUT_OF_SCOPE |
| `incomplete` | T830, DCP-T830 | 없음 | 필터 없음 (기존과 같음) | 모델 미지정 |
| `unknown` | DCP-T999DW, MFC-T830DW, **DCP-T830DWXL**, DCP-T830DW-XL | 없음 | 필터 없음 | 모델 미지정 |
| `ambiguous` | 축약형이 카탈로그 두 코드에 해당 (현재 카탈로그엔 없음) | 없음 | 필터 없음 | 모델 미지정 |
| `mixed` | DCP-T830DW와 DCP-T999DW | 확정된 지정 모델만 | 확정 모델 필터 (기존과 같음), 질문은 원문 | 기존과 같음 |
| `unspecified` | 모델 언급 없음 | 없음 | 필터 없음 | 특정 모델을 고르지 않음 |

- 축약형은 지정 10종 + 범위 밖 카탈로그(metadata.json) 전체에서 **유일한 완전 접미부**일 때만 확정한다. 유사 매칭 없음.
- 기존 `model_codes`는 질문 전체에서 기호를 지운 뒤 부분 문자열로 찾아 `DCP-T830DWXL`·`XDCP-T830DW`·`DCP-T830DW-XL`·`DCP-T830DW2`를
  `DCP-T830DW`로 잘못 확정했다 → 이제 확정하지 않는다 (B03-02에서 확인한 실제 결함).
- 범위 밖·미해결 언급이 섞이면 질문을 일부만 고쳐 쓰지 않는다 (`normalized_query` = 원문).
- 모델 미지정 질문은 특정 모델을 고르지 않는다. `model_dependency_hint`(`model_dependent_likely`·`common_possible`)는
  **추정**이며 생성이 "모델마다 다름"을 밝힐지 판단할 재료일 뿐이다. 공식 평가 API에서 되묻지 않는다.

## 3. 질문 이해 인터페이스 (B03-07~11)

```python
from src.retrieval.query_understanding import analyze
a = analyze("DCP-T830DW의 무선 설정 메뉴 경로는? 그리고 MFC-T930DW의 팩스 해상도는?")
a.as_dict()   # JSON 직렬화 가능
```

| 필드 | 의미 |
|---|---|
| `requested_models`, `model_recognition_status`, `unresolved_mentions` | 위 2장 정책 결과. 미해결 언급은 확정값으로 쓰지 않는다 |
| `normalized_query` | 축약형·표기 변형을 정식 코드로 (안전할 때만) |
| `question_intents` | spec·support·menu_path·how_to·setup·troubleshooting·maintenance·comparison·multi_item·condition_exception·numeric_range·feature_relation·evidence_risk (여럿 가능, 하나로 확정하지 않음) |
| `features` | function(print/copy/scan/fax)·connection(wired_lan/wireless_lan/wifi_direct/usb/nfc/mobile)·os·device·io. **질문 표현 분류일 뿐 모델 지원 여부가 아님** |
| `relation_types` | comparison·multi_item·multi_part(조각마다 적용 모델이 다름)·condition_variants(한 항목을 "A와 B … 각각")·concurrent_use·mutually_exclusive·alternative·conditional·model_plus_family_common |
| `requirements[]` | 필수 근거 단위. `requirement_id`, `model`(하나 또는 None), `scope_kind`(model_specific·inherited·family_common·unspecified), `item`, `features`, `intents`, `expected_evidence_type`(spec_table·support_statement·menu_path·procedure·troubleshooting·note_or_restriction), `answer_type`(value·yes_no·menu_path·steps·explanation), `attributes`(value·unit·range·max·min·direction·menu_name·menu_path·steps·pre_post_step·enable_disable·condition·limitation·support), `conditions`(원문 조각), `clause` |
| `coverage_key` | `(model, item)` — B04의 Model Coverage@K·All-Evidence Recall@K 단위. 고정 quota가 아니라 요구사항별 충족 판정용 |
| `confidence_status`, `fallback_required`, `fallback_reasons` | 모델 미해결·범위 밖·의도 미검출·요구사항 12개 초과면 `low` + fallback (= 기존 검색 동작 유지) |
| `source` | 항상 `rule_extraction` — 공식 문서로 검증된 사실이 아님 |

현재 검색은 `query_analysis`를 만들어 붙이기만 하고 순서·필터에 쓰지 않는다 (B04·B05에서 실험).
모델 특성(팩스 유무·조작부 유형·메뉴 경로)은 하드코딩하지 않았다.

## 4. 검증 (2026-11-24, 이 브랜치)

### 4.1 단위·회귀 테스트
- 전체 `pytest`: main 기준선 710 passed·4 skipped → 이 브랜치 830 passed·4 skipped (늘어난 120: 모델 인식 77 = 후보 59 재사용 + 18, model_codes +7, 질문 이해 34, 재정렬 +2)
- 기존 테스트 1건(`test_rerank.py`의 "T830DW 연결 방법 = no_model")은 옛 정책을 고정한 것이라 새 정책(단일 모델 → 재정렬)으로 바꿨다.
- Ruff(변경 파일)·`git diff --check` 통과.

### 4.2 모델 인식 정확도 (카탈로그에서 자동 생성한 527개 표기 변형, API 호출 0)
지정 10종·범위 밖 16종 × (정식·소문자·띄어쓰기·하이픈 없음·하이픈 앞뒤 공백·축약·축약 소문자) × 조사 유무 + 오인식 유도(XL·접두 X·-XL·숫자 접미·불완전) + 비교·혼합.

| 그룹 | n | main | 이 브랜치 |
|---|---|---|---|
| 지정 모델 | 140 | 100 (71.4%) | 140 (100%) |
| 범위 밖 모델 | 224 | 160 (71.4%) | 224 (100%) |
| 오인식 유도(확정하면 안 됨) | 159 | 56 (35.2%) | 158 (99.4%)* |
| 비교·혼합 | 4 | 1 | 4 |
| 전체 | 527 | 317 (60.2%) | 526 (99.8%) |

\* 남은 1건은 생성기 오류: `L2880DWXL`에서 2글자를 뗀 `L2880DW`는 그 자체로 범위 밖 카탈로그 모델이라 "확정하면 안 됨" 라벨이 틀림.

### 4.3 기존 평가셋 회귀 (API 호출 0)
DEV10·자체29·QSG15·생성80(dev+val, holdout 제외 후 사용) 134문항 전부: `extract`·`extract_out_of_scope` 결과가 main과 **동일**,
`normalized_query`도 원문과 동일 → 이 문항들의 검색 입력(질의·필터)은 main과 같다. `analyze()` 평균 0.15~0.20ms/문항.

### 4.4 질문 유형 판정 (기존 `type` 라벨 대비, 규칙 판정)
| 세트 | 결과 | 비고 |
|---|---|---|
| DEV10 | 9/10 | 튜닝에 참고함 |
| 자체29 | 28/29 | 튜닝에 참고함 (compound 3/9 → 9/9) |
| QSG15 | 13/15 | 튜닝에 참고함 |
| 생성80 dev+val (판정 가능 48) | 42/48 | **튜닝에 쓰지 않음**. compound 6/12 → 12/12 (자체29에서 만든 일반 규칙이 그대로 일반화) |

미검출은 대부분 `insufficient_info`(근거 없음) — 규칙으로 알 수 없는 것이 정상이라 힌트(`evidence_risk`)로만 두고 보류 판단에 쓰지 않는다.

### 4.5 실색인 B_hybrid (DEV10·자체29·QSG15 54문항 + 모델 코드를 축약형으로 바꾼 54문항)
같은 색인 사본, 질문 임베딩은 디스크 캐시로 두 코드가 공유. **임베딩 API 108회(main 실행 시), 이 브랜치 0회 추가.** 생성·C_rerank 호출 0.

| 조건 | 페이지 Hit@5 | 전체 근거 페이지 Top5 | MRR(페이지) | 페이지 Recall@20 | 청크 Hit@5 |
|---|---|---|---|---|---|
| 원문 · main | 45/47 | 43/47 | 0.827 | 0.989 | 37/39 |
| 원문 · 이 브랜치 | 45/47 | 43/47 | 0.827 | 0.989 | 37/39 |
| 축약형 · main (모델 필터 0/54) | 40/47 | 38/47 | 0.670 | 0.957 | 33/39 |
| 축약형 · 이 브랜치 (필터 54/54) | 45/47 | 43/47 | 0.827 | 0.989 | 37/39 |

- 이 브랜치의 축약형 Top20은 원문 Top20과 54/54 동일.
- 원문 Top20 비교에서 SPEC-14·QSG-15가 13~20위에서 가끔 다름 → **같은 코드끼리 다시 돌려도** 같은 문항이 흔들려 기존 동점 순서 비결정성으로 판단 (Top5 지표 영향 없음).
- 검색 지연(캐시 임베딩, 질문당 5회 중 최소, 2회 반복): main 중앙 8.2/7.3ms·P95 16.5/16.1ms, 이 브랜치 7.6/8.4ms·P95 17.3/15.7ms → 차이 없음(잡음 범위).

### 4.6 측정하지 않은 것
- C_rerank·E2E(Answer·Evidence·Abstention·False Answer): 기존 평가셋은 검색 입력이 main과 같아 재실행하지 않았다. 축약형 질문의
  C 재정렬·생성 결과는 미측정 (새로 단일 모델 C 재정렬 대상이 되므로 해당 질문에서 재정렬 토큰이 생김: 기존 실측 약 4,500토큰/문항).
- 공식 Hidden·최종 독립20은 열람·사용하지 않았다.

## 5. 팀원 연동 (합의 필요, 이 PR에서 고치지 않음)
1. **생성(지나)**: `answer()`는 그대로 `extract`·`extract_out_of_scope`를 쓰므로 정책이 자동으로 같아진다. 바뀌는 동작:
   축약형(T830DW) 질문이 이제 그 모델로 답하고, 범위 밖 축약형(T535DW)은 OUT_OF_SCOPE.
   `unknown`·`incomplete`(DCP-T999DW, DCP-T830DWXL, T830)는 지금 "모델 미지정"으로 답하게 된다 — 보류·범위 밖으로 처리할지는 생성 쪽 결정
   (`recognition(question).status` 또는 `out.query_analysis.model_recognition_status`로 판단 가능).
2. **생성·완결성(지나·윤강)**: `query_analysis.requirements`를 답변 완결성 점검(모델별·항목별 빠진 값)에 쓸 수 있다. 프롬프트 연결은 별도 합의.
3. **화면(S7)**: `ui/consult.py`도 같은 `extract`를 쓰므로 축약형 모델명이 질문 속 모델로 잡힌다 (화면 파일은 수정하지 않음).

## 6. 병합 후 main 재검증 방법
```powershell
git checkout main; git pull
uv run pytest -q -p no:cacheprovider tests/test_model_recognition.py tests/test_model_codes.py tests/test_query_understanding.py tests/test_rerank.py tests/test_retrieve.py tests/test_generation_answer.py tests/test_ui_consult.py
uv run pytest -q -p no:cacheprovider
```
확인 항목: 전체 통과(이 브랜치 기준 830 passed·4 skipped에 병합 후 다른 PR의 테스트가 더해짐), DEV10·자체29·QSG15에서
`extract` 결과가 병합 전과 같음, B_hybrid Top5 지표(4.5 표의 원문 행)와 같음.

## 7. B04 인수인계
- 필수 근거 단위: `Requirement.coverage_key=(model, item)`. Model Coverage@K = 요구 모델 중 Top-K에 근거가 있는 모델 비율,
  All-Evidence Recall@K = 모든 coverage_key가 Top-K로 충족된 문항 비율로 정의하면 이 구조 그대로 계산 가능. 충족 판정(청크 ↔ 요구사항)은 B04에서.
- `multi_part`·`condition_variants`·`model_plus_family_common` 질문이 질문 전체 단일 필터·단일 질의의 약점이 드러나는 후보.
- 모델별 재정렬·Top5/8/10·Dynamic Top-K는 `fallback_required=False`인 질문에만 적용하고, True면 기존 경로 유지 권장.

## 8. B04-A 질의 분해·적용 범위 (`src/retrieval/multi_query.py`, 기본 끔)

- `plan(analysis, filter_models)`: 요구사항마다 하위 질의를 만든다. 글은 원래 조각에서 **다른 형제 요구사항의 표지(다른 항목 이름·다른 조건 변형·다른 모델 코드)만** 지운다 → 조건·부정·예외 표현 보존. 모델 요구사항은 그 모델 필터, 제품군 공통은 같은 설명서 지정 모델 전체 필터(metadata.json).
- 분해가 유효한 조건: 조건 변형("A와 B … 각각"), 접속 표현(와·과·및·,)으로 바로 나열된 사양 항목, 조각마다 모델이 다른 질문(multi_part), 제품군 공통 범위.
  불필요·위험한 조건(분해 안 함): 접속 없이 붙은 명사구("메모리 전송 용량"), 수식 관계("속도는 A4와 Letter 크기"), 더 긴 낱말 속 항목("저소음"의 "소음"), 항목·범위가 없는 조각("어떻게 해야 하나요"), 모델 미지정·fallback·호출자 필터와 다른 모델, 하위 질의 0개·6개 초과.
- `apply(...)`: 모델 그룹별 원래 목록 + 하위 질의 목록을 **가중 RRF**(원래 1.0, 하위 질의 합 1.0)로 합친다. 위치·quota 강제 없음. 하위 질의 벡터 검색은 원래 질문 임베딩 재사용.
- `run_subqueries(plan, search, only=…)`: B05 조건부 복구용. 합치지 않고 requirement_ids별 하위 질의 결과를 돌려준다 (정책 연결은 B05 확정 후).
- 연결: `RETRIEVAL["B_hybrid"]["query_decomposition"]`(C_rerank도 이 값을 따름), 결과는 `SearchOutcome.decomposition`.

### 8.1 실측 (2026-11-24, B_hybrid, 같은 코드에서 끔/켬, 임베딩 캐시)

생성80 MRR 하락 원인(1차 구현, 동일 가중 RRF): ① 명사구·수식 관계를 항목으로 잘못 나눔(메모리 전송 용량, A4와 Letter 크기), ② 하위 질의 2~3개가 원래 질의와 같은 무게라 다수결로 원래 1위 근거를 밀어냄(1위 → 3위), ③ 내용 없는 조각도 하위 질의가 됨. → 위 분해 조건 + 가중 RRF로 수정.

| 세트 | 1차 (동일 가중) MRR 끔 → 켬 | 2차 (현재) 분해 문항 | 2차 MRR 끔 → 켬 | Top5 근거·Recall@20 |
|---|---|---|---|---|
| DEV10 | 0.698 → 0.760 (1문항) | 0 | 0.698 → 0.698 | 불변 |
| 자체29 | 0.891 → 0.897 (7문항) | 6 | 0.891 → 0.897 | 불변 (필수 청크 전체 24/26) |
| QSG15 | 불변 | 0 | 0.779 → 0.779 | 불변 |
| 생성80 dev+val | 0.861 → 0.853 (12문항) | 6 | 0.861 → 0.861 | 불변 (필수 청크 전체 42/55) |

- 생성80은 2차에서 원인 분석에 썼으므로 더 이상 튜닝 미사용 셋이 아니다.
- 하위 질의 가중치 합 0.5: 전 세트 불변(효과 없음). 하위 질의 벡터 제외(1차): 생성80 페이지 Hit@5 1건 하락.
- 하위 질의 자체 임베딩(임베딩 24회, 승인 후 실행): 생성80 분해 문항 MRR 1.000 → 0.917, 분해 문항 지연 중앙 약 30 → 330ms → 불채택, 원문 벡터 재사용 유지.
- 적용 범위(실색인, 합성 질문 5개, 0벡터로 범위만 확인): 하위 질의 결과 325건 중 지정 범위 밖 청크 0건. 기능 지원 조각은 `support_statement`, 절차 조각은 `procedure`·`menu_path`로 구분해 전달(순위 반영은 안 함).
- #49 축약형 질문의 C_rerank: DEV10·자체29·QSG15 54문항을 축약형으로 바꿔도 재정렬 프롬프트·필터·생략 판정이 정식 코드 질문과 54/54 동일(가짜 LLM, 호출 0) → C 결과는 정식 코드 질문과 같음(LLM 응답 비결정성 제외). 실제 C 호출 결과는 미측정.
- 검색 지연: 분해 문항 중앙 약 +17ms(BM25 하위 검색), 임베딩·LLM 추가 0.
- 결론: MRR 회귀는 없앴지만 Top5 필수 근거 확보가 늘지 않아 **기본 끔 유지**.

## 9. 제품군 비교 범위·절차 다음 단계 (11/24, 미확보 근거 분석 후속)

미확보 필수 근거 19건 분석(Top20 밖 8건 중 6건은 생성80 라벨 문제, 실제 검색 실패 2건) 후 실제 실패 유형 2개를 구현했다.

| 기능 | 설정 (기본) | 동작 | 실측 (B_hybrid, 134문항, 끔 → 켬) | 결정 |
|---|---|---|---|---|
| 제품군 비교 범위 | `family_comparison_scope` (False) | "MFC-T930DW … DCP 모델과 다른 점"처럼 확정 모델과 다른 모델군을 비교 대상으로 지목하면, 같은 설명서의 그 모델군을 별도 그룹으로 찾아 번갈아 섞는다. `filter_models`(결과 계약)는 그대로, 비교 질문처럼 재정렬·1단계 보장 생략 | QSG-06 필수 근거 Top5 1/2 → 2/2, 나머지 133문항 결과 동일 | **기본 켬** (아래 E2E 확인) |
| 절차 다음 단계 보장 | `procedure_next_step.window` (0) | 질문이 순서("~한 다음")를 물을 때, 상위 window 절차 청크의 같은 절차 다음 청크를 바로 뒤에 넣는다 | window 5: 근거 이득 0, 생성80 MRR 0.861 → 0.859. window 10: QSG-05 Top5 불변 | 효과 없음, 끔 |

- QU 비교 의도에 "다른가·달라·다릅" 추가 (기존 "다르"·"다른 점"만으로는 "어떻게 다른가요"를 못 잡음).
- QSG-06은 이 기능 설계에 쓴 문항이라 독립 검증이 아니다.

### 9.1 제품군 비교 범위 E2E (C_rerank, 승인 후 실행)

| 문항 | 끔 | 켬 |
|---|---|---|
| QSG-06 | 근거 부족 보류 (토큰 5,739+895, 13.8초) | 정답: MFC "예" / DCP "[On (설정)]", 모델별 인용 정확 (3,924+1,009, 12.5초) |
| 합성 1 (DCP-T830DW ↔ MFC 모델) | 근거 부족 보류 (6,152+686, 8.8초) | 정답, 모델별 인용 정확 (1,551+214, 3.5초) |

- 호출: 생성 4회, 재정렬 2회(끔 상태만), 질문 임베딩 1회.
- 끔 상태에서는 비교 대상 모델군 근거가 검색되지 않아 부당 보류. 켬 상태는 재정렬을 생략해 토큰·지연도 감소.
- 한계: 2문항(그중 QSG-06은 설계에 쓴 문항, 합성 문항은 같은 유형) 확인이다. 다른 질문 133개는 검색 결과 동일.

## Day-5 출처 요구사항 (계약 후보, 아직 analyze() 미변경)

기존 Requirement의 model/item/conditions/clause 및 coverage_key 유지. 공통 RequirementSource를 requirement_id 기준으로 연결하는 방식으로 STEP 2에서 구현한다. source_policy=any(출처 미지정), explicit(출처 지정), unresolved(연결 불명확). source_kind=manual/qsg/brochure 또는 null. allowed_document_ids는 공식 적용 문서 목록이며 색인 상태와 별개. null은 미계산/미확정으로 무제한 검색을 허용하지 않는다. []는 적용 문서 없음. explicit은 출처 종류와 목록이 필요하고 unresolved는 검색 허용 목록을 만들지 않는다. 질문에 명시된 requested_unit과 기존 conditions를 유지하며 조건별 요구사항을 분리한다. 기존 coverage_key만으로 서로 다른 출처·조건을 병합하지 않는다. 실제 모델/출처/조건 추출·검색 필터·운영 연동은 후속 STEP.

### STEP 2 독립 후보: source_query.analyze_sources

사용법: `analyze_sources(question, documents=official_metadata["documents"])` → SourceQuery. 공식 적용 문서 목록은 호출자가 전달한다(현재 v3는 #104 비활성 등록 후보). 반환 legacy는 기존 B03 진단, requirements는 Requirement + RequirementSource의 쌍. 출처 없는 일반 질문은 legacy_passthrough=True로 원래 요구사항을 보존한다. 단일 명시 출처, 여러 문서의 공통 항목, 접속어로 분리된 문서별 질문, 단일 비교 조건 축(ESAT/에코, A4/Letter 등)을 지원한다. 출처/모델/조건/단위 결합이 모호하면 reasons와 unresolved를 반환하며 무제한 검색으로 연결하면 안 된다. []는 공식 적용 문서 없음, 실제 색인 준비 여부와 구분한다. 검색/생성 호출부는 미연결. 다중 조건 축, 복잡한 자연어 문장 및 실제 신규 자료 검색은 후속 테스트와 팀 리뷰 필요.

출처 없는 일반 절차는 그대로 legacy passthrough. 명시 측정 조건이 있는 사양 질문만 별도 해석하며 복수 항목과 조건의 대응을 확정할 수 없으면 보류한다. 단위 표기는 질문의 원문 그대로 유지한다.

### STEP 2 자체 리뷰 보완

- 출처 제외 표현(말고/제외/아닌 등)은 긍정 출처 제약으로 바꾸지 않는다. 현재 제외 집합을 확정하지 않고 unresolved로 보류한다.
- 여러 조각에서 출처를 명시하면 유일한 선행 출처 그룹만 후속 조각에 상속한다. 선행 출처 없음/복수 필수 출처 이후 무지정 조각은 unresolved. 암묵적으로 전체 검색하지 않는다.
- 또는/혹은/아니면의 단순 공유 항목은 하나의 요구사항 및 지정 문서 합집합(source_policy=any, 계산된 allowed_document_ids)으로 나타낸다. AND/비교는 독립 ID. 혼합 논리/슬래시/선택+비교는 보류. any의 계산된 목록은 여전히 강제 검색 범위이며 null과 구별한다.
- 공식/브라더 수식어의 붙여쓰기 및 빠른 설치 가이드 표현을 지원한다. 일반 자연어의 모든 변형을 지원하는 것은 아니다.

### STEP 2 최종 범위 보완 (F05/F06)

- 출처 역할(조사·기준/근거/참고 등)과 바로 이어지는 검색·답변·인용 등의 부정 표현을 함께 검사한다. 상품 기능 자체의 부정은 출처 제외로 간주하지 않는다. 제외 출처 집합의 완전한 해석은 지원하지 않으며 해당 범위는 unresolved로 유지한다.
- 복수 모델은 공식 카탈로그로 정규화한 코드 앞 접속어에서만 분리 후보를 만들고, 기존 B03가 각 조각에서 모델 하나와 실제 항목을 연결할 수 있는지 확인한다. 동일 사양의 모델 목록은 유지하고, 불명확한 복수 모델·복수 항목 교차 조합은 unresolved. 모델별 단위·측정 조건은 조각별로 추출한다. 일반 질문 legacy 경로와 B03 본체는 수정하지 않는다.


### Day-5 추가 리뷰 F01
측정 조건의 부정·제외 표현(A4가 아닌/말고/제외/이외, 양면이 아닌 등)은 긍정 조건으로 추출하지 않고 사양 요구사항을 unresolved 처리한다. 명시적 단일 축의 긍정 비교는 유지한다. 이 규칙은 전체 자연어 부정 관계를 해석하는 엔진이 아니며 복잡한 표현을 임의로 보완하지 않는다. 신규 반례를 추가했고 전체 실물 CI 검증은 후속 스택에서 확인한다.


### Day-5 생성 담당 피드백: 모델별 지원 여부 담화 연결
앞 문장이 하나의 기능에 대한 선언이고 뒤 문장이 모델 목록 및 명시적 지원 여부 질문인 경우만 단일 출처로 결합한다. 팩스 송신/수신 및 직접 스캔 저장 대상의 명확한 범위에 한정한다. 출처 위치·모델 순서를 바꿔도 의미 유지, 제외된 기능을 긍정 검색하지 않고 USB 메모리 저장 대상과 프린터 메모리 용량을 구분한다. 모호한 여러 기능·방향·저장 대상·출처는 unresolved. 기존 B03 원문 분석과 일반 경로는 변경하지 않는다. 공유된 07/30은 회귀 입력으로만 사용하며 모델별 지원 판정·정답·페이지는 코드에 포함하지 않는다. 이 변경은 질문 분석에 한정되며 실제 v3 색인, 지원 여부 근거 소비 및 생성 API 호출 연결은 별도 검증 대상이다. 실제 B03 격리 검증: 기존 83 + 신규 17 = 100 질문 분석 테스트, 검색 59 포함 159 passed. 전체 실제 CI 재실행 필요.
