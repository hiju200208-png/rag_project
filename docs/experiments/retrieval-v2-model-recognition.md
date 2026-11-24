# Retrieval V2 — STEP 2 모델 인식 실험 (2026-11-24)

## 범위
기존 main 1c5bbe0, 실험 브랜치 b00fa8f 이후 독립 후보 모듈만 추가. 기존 extract/extract_out_of_scope, tokenizer, base, generation, API, UI 및 설정은 변경하지 않는다. #29/#30/#41은 작업 시작 시 미병합. #41 승인 완료, 병합/실서버 검증은 별도.

## 발견한 문제
- 기존 model_codes.py는 질문 전체의 공백/특수문자를 제거한 뒤 부분 문자열을 찾는다. T830DW 같은 축약형은 인식하지 못하고 등록되지 않은 더 긴 코드(DCP-T830DWXL)에서 짧은 정규 모델이 인식될 수 있다.
- 인식은 검색 필터뿐 아니라 생성의 요청 모델, 범위 밖 판정, UI 모델 결정에도 쓰이므로 새 정책을 한 곳에만 연결하면 불일치할 수 있다.

## 후보 구현
src/common/model_recognition.py의 recognize()는 정확한 전체 코드 또는 지정+범위 외 전체 카탈로그에서 유일한 완전 축약 코드만 매핑한다. 카탈로그는 기본적으로 기존 config 함수에서 읽고 테스트는 명시적으로 주입한다. 입력 원문 보존, 질문 순서 유지, 동일 모델 중복 제거. 결과는 targets/outside/unknown/ambiguous/incomplete/normalized_query. 인식한 범위 밖/미등록/모호/불완전 코드가 있는 경우 실험용 safe_to_apply 및 rerank_eligible은 false. 정상 모델 정확히 1개만 C 적용 후보; 모델 없음/비교는 C 확대하지 않는다. 이것은 실제 라우팅이 아니라 후보 판정이다.
- DCP-T830DW, dcp t830dw, T830DW → DCP-T830DW.
- T830, DCP-T830 → 불완전, 추측하지 않음.
- DCP-T830DWXL, DCP-T830DW-XL, T830DW123 → 미등록, 정상 모델로 잘라 인식하지 않음.
- MFC-L2880DWXL / L2880DWXL → 기존 범위 외 카탈로그에 있는 모델.
- T830DW와 MFC-T930DW → 두 모델, C 후보 아님.
- 대상과 미등록 모델 혼재 → 부분 재작성/실험 적용 금지.
- 향후 카탈로그 내 suffix 충돌 → 모호, 추측하지 않음.

## 검증
새 모듈 및 신규 테스트 파일만 로컬 격리 환경에 복제하여 Python 3.13.5, pytest 9.0.2로 59 passed (0.10s). 테스트의 지정 10종 및 범위 외 16종은 현재 metadata의 목록 기준. 이 실행은 카탈로그 주입 단위 테스트로서 전체 저장소 pytest/실제 config 파일 로딩/색인/LLM/임베딩/Ruff 검증은 아니다. 실제 검색 성능은 측정하지 않았다. 기존 서비스에는 미연결.
- 파일 Git blob: source 37f6c87557dc446887b703667438338b7dee1b28, tests efd4fba05e7f1ad1150ec514f3e62658b02e1a19.
- 실환경 재실행: uv run pytest -q tests/test_model_recognition.py tests/test_model_codes.py tests/test_rerank.py tests/test_generation_answer.py tests/test_ui_consult.py
- 모든 모델명 형태를 포괄하는 검출기가 아니다. 미등록 접두어, 잘못된 구두점, 부품 코드와 모델명 혼동 등 별도 독립 질문을 추가 검증한다. 검출되지 않은 토큰을 항상 unknown으로 분류한다고 가정하지 않는다.

## 남은 실험 / 적용 게이트
1. 동일 색인에서 기존 전체 모델 표기 B/C와 안전하게 정규화한 축약형 B/C의 검색 후보 및 생성 E2E를 비교.
2. 모델 미지정은 기존 B 유지. 미지정 C 실험은 분리하고 범위 혼입/정당 보류/시간·비용 회귀가 없는 경우에만 후보 채택.
3. 기존 대상/범위 외/미등록 혼재 처리 및 생성 requested_models, UI 결정, API 계약을 동일 정책으로 연동할지 협의. unresolved 입력의 공식 처리 계약은 임의 변경하지 않는다.
4. 기존 평가셋 및 독립 질문에서 원래 정상 모델 검색과 비교/보류가 유지될 때만 실험 기능 연결 검토. 색인 재생성 없이 진행.
5. 실제 실험 전까지 운영 기본값 변경·main 병합 금지. STEP 2는 후보 구현과 단위 검증 완료, 통합 및 실색인 검증 대기. 다음 독립 작업은 STEP 3 Query Understanding.
