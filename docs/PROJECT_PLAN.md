# Brother RAG Agent — 프로젝트 구조 & 할 일

근거 자료: Notion 발제문, `Brother_RAG_Team_Brief.pdf`(14쪽), `Brother_FAQ_10_Models.xlsx`
작성일: 2026-11-20 (1일차)

---

## 0. 우리가 받은 자료 정리

| 자료 | 내용 | 쓰임 |
|---|---|---|
| 잉크젯 공통 PDF (466쪽) | DCP-T530DW · T730DW · T830DW · T835DW · MFC-T930DW | **필수 근거** |
| 흑백 레이저 공통 PDF (633쪽) | HL-L2464DW · DCP-L2605DW · DCP-L2640DW · MFC-L2805DW · MFC-L2885DW | **필수 근거** |
| `Brother_FAQ_10_Models.xlsx` | FAQ **목록 메타데이터**(본문 없음). 고유 FAQ ID 278건, 10모델 공통 57건, 모델×ID 1,363행, 2026-11-19 확인 | **선택**(도전 2) |
| 공개 개발 질문 10개 | 발제문·브리프에 문항 없음 → 운영진에게 받아야 함 | 개발·회귀 |

### FAQ 엑셀에서 알아둘 것
- 시트 4개: `앱에 넣을 리소스`(UI에 먼저 붙일 후보 15건) / `FAQ 통합 목록`(278건) / `모델별 수집 범위`(10행) / `모델별 출처`(1,363행).
- **본문이 아니라 ID·제목·URL·노출 모델만** 있음. 276건이 "상세 적용 범위 대조 전" → 답변 근거로 바로 쓰면 안 됨.
- 한국어 목록은 4개 모델(DCP-T730DW, DCP-T830DW, MFC-T930DW, MFC-L2805DW)뿐, 나머지 6개는 해외 영어 목록.
- "10개 목록 공통 노출 ≠ 기능 동일". 스캔·팩스·유선 LAN·소모품은 모델별로 다름.
- 활용 방안: ① 메타데이터로 `faq_catalog` 만들어 UI에 "관련 공식 FAQ 링크" 표시, ② 사용자 표현(“종이가 끼었어요”) ↔ 공식 용어 동의어 사전/쿼리 리라이트 힌트, ③ 본문은 이용이 허용될 때만 수동 열람. 미확보는 감점 없음.

---

## 1. 프로젝트 파일 구조 (제안)

```
brother-rag/
├── README.md                  # 설치·실행 명령·고정 버전·산출물 위치 (재현 핵심)
├── pyproject.toml / requirements.lock   # 의존성 버전 고정
├── .env.example               # 키 이름만 (실제 .env는 커밋 금지)
├── .gitignore                 # data/raw, data/processed, indexes, .env, logs/raw 제외
├── configs/
│   ├── models.yaml            # 지정 10개 모델 · 제품군 · 문서 매핑 · 별칭
│   ├── retrieval.yaml         # A/B/C 설정 (top_k, RRF k, reranker 등)
│   ├── generation.yaml        # 생성 모델 2개+ · 프롬프트 버전 · 단가/통화/기준일
│   └── eval.yaml              # 60초 타임아웃, 재시도 1회(네트워크·5xx만)
├── data/
│   ├── sources.csv            # ✅ 커밋: URL, 파일명, 버전, sha256, 수집 일시, 페이지 수
│   ├── faq/
│   │   ├── faq_availability.md   # ✅ 커밋: FAQ 가용성·403/CAPTCHA·미확보 범위
│   │   └── faq_catalog.jsonl     # 엑셀→정규화 (메타데이터만)
│   ├── raw/                   # ❌ 커밋 금지: 원본 PDF
│   ├── processed/             # ❌ 커밋 금지: 파싱 결과, 청크
│   └── model_scope.csv        # ✅ 커밋: 절/표/각주 → 적용 모델 대조표
├── eval/
│   ├── dev_questions.jsonl    # 공개 10문항 (id, type, model, question)
│   ├── dev_judgement.jsonl    # 정답 조건·핵심 사실·인정 근거·판정 사유
│   └── criteria.md            # 성공 기준·상태 정의 (1일차 합의 결과)
├── src/brother_rag/
│   ├── ingest/
│   │   ├── download.py        # PDF 수집 + 해시·버전 기록
│   │   ├── parse_pdf.py       # 텍스트·표·각주 추출, 페이지 매핑
│   │   ├── chunk.py           # 절/표행 단위 청킹 + 메타데이터
│   │   ├── model_tagger.py    # applicable_models 부여 (표 헤더·각주·절 제목)
│   │   └── faq_catalog.py     # xlsx → jsonl
│   ├── index/
│   │   ├── build_vector.py    # 임베딩 색인
│   │   └── build_bm25.py      # BM25 색인
│   ├── retrieve/
│   │   ├── vector.py          # A
│   │   ├── hybrid.py          # B (RRF + 중복 제거)
│   │   ├── rerank.py          # C
│   │   └── model_filter.py    # 질문의 모델코드 추출 → 메타데이터 필터
│   ├── generate/
│   │   ├── prompts/           # 버전 붙은 프롬프트 파일
│   │   ├── answer.py          # 근거 기반 답변 + 인용
│   │   └── status.py          # OK / INSUFFICIENT_EVIDENCE / RETRIEVAL_ERROR / GENERATION_ERROR
│   ├── optimize/
│   │   ├── cache.py           # 키: 질문+모델+문서버전+검색설정(+생성모델)
│   │   └── rewrite.py         # 모델코드·조건 보존 리라이트
│   ├── pipeline.py            # 질문 → 검색 → 생성 → 로그 한 번에
│   └── logging.py             # 질문별 원본 로그(JSONL) 스키마
├── app/
│   ├── streamlit_app.py       # 질문·모델별 답변·출처(페이지/절)·상태
│   └── api.py                 # (선택) FastAPI
├── scripts/
│   ├── run_eval.py            # A/B/C · 생성모델 · 최적화 실험 일괄 실행
│   └── metrics.py             # Answer/Evidence Acc, Hit@5, Abstention, P50/P95, 토큰, 비용
├── experiments/
│   ├── logs/                  # 질문별 원본 로그 (run_id별)
│   └── reports/               # 비교표·실패 사례·개선 전후
├── docs/
│   ├── data_design.md         # 청킹·메타데이터·모델 범위 설계
│   ├── reproduce.md           # 팀원 재실행 기록 (실행자·버전·결과·차이)
│   └── demo/                  # 발표·시연 자료
└── tests/                     # 청크→원문 역추적, 모델 필터, 지표 산식 단위테스트
```

**청크 필수 메타데이터:** `document_id, chunk_id, applicable_models, document_type, source_url, title, page(뷰어/인쇄 구분), section, version, collected_at` (+ 권장: `chunk_type: text|table_row|footnote|procedure`, `product_line`)

**질문별 로그 필드:** `run_id, qid, question, model_code, config(A/B/C, 생성모델, 프롬프트 버전, cache/rewrite), candidates[{chunk_id, rank, score}], rerank_before/after, citations, answer, status, failed_stage, error, retries, latency_ms, input/output_tokens, cost, cache_hit`

---

## 2. 역할 (4인 기준, 브리프 13~14쪽)

| 역할 | 맡는 것 |
|---|---|
| 데이터 | PDF 확보·해시·파싱·표/각주·청킹·모델 범위표, FAQ 가용성 |
| 검색 | A/B/C, 모델 필터, 후보 로그, 재정렬 전후 분석 |
| 생성·인터페이스 | 프롬프트·인용·상태 4종, 최적화, 생성모델 2개 비교, Streamlit/API |
| 평가·재현 | 성공 기준·판정표, 로그 스키마, 지표 산식, README·교차 재실행 |

3인이면: 데이터 / 검색·생성 / 인터페이스·평가

---

## 3. ⭐ 1일차 할 일 (오늘)

**끝날 때 남길 것:** 지정 모델, 공식 파일·버전·해시, 평가와 기록 기준

### A. 팀 전체 (오전, ~2시간)
- [ ] 역할 분담 확정 (위 표)
- [ ] GitHub 저장소 생성 + 위 폴더 뼈대 + `.gitignore`(raw/processed/index/.env) + PR 규칙
- [ ] 운영 공지 확인: **공개 개발 질문 10개 받기**, 사용 가능한 생성 모델·예산, 외부 모델로 자료 전송 허용 여부
- [ ] 기술 스택 결정: 파서(PyMuPDF/pdfplumber), 임베딩(한국어 지원), 벡터DB(Chroma/FAISS), BM25(rank_bm25 + 한국어 토크나이저), reranker, 생성 모델 2개
- [ ] **성공 기준·상태 정의 합의** → `eval/criteria.md`
  - 성공: 모델 일치 + 조건 일치 + 사양/절차/주의사항을 공식 근거로 설명 + 제목·URL·페이지/절 인용
  - 상태 4종: `OK` / `INSUFFICIENT_EVIDENCE`(검색 완료·근거 부족) / `RETRIEVAL_ERROR` / `GENERATION_ERROR`
  - 기준 맞추기 예시: “MFC-L2805DW 용지 걸림, 뭐부터?” 로 4명이 같은 판정을 내리는지 확인

### B. 데이터 담당
- [ ] PDF 2종 다운로드 → `data/sources.csv`에 URL·파일명·버전·sha256·수집 일시·페이지 수 기록 (팀원 1명이 따로 받아 해시 일치 확인)
- [ ] PDF 표지·목차에서 수록 모델 확인 → **범위 밖 모델 목록** 작성 (색인 제외 대상)
- [ ] 모델별로 갈리는 위치 샘플 조사: 사양표 행/열, 각주(“~모델만”), 모델명 포함 절 → `data/model_scope.csv` 초안
- [ ] 뷰어 페이지 vs 인쇄 페이지 번호 차이 확인 → 인용 기준 결정
- [ ] FAQ 엑셀 → `faq_catalog.jsonl` 변환, `faq_availability.md`(한국어 4모델/해외 6모델, 본문 미확보, 403 기록) 작성

### C. 검색 담당
- [ ] 파서 2~3개로 표가 많은 페이지 몇 장 시험 추출 → 표·각주 깨짐 비교 (데이터 담당과 함께)
- [ ] 임베딩 모델·BM25 한국어 토크나이저 후보 선정, 모델코드(“DCP-T830DW”) 토큰이 쪼개지지 않는지 확인
- [ ] `configs/retrieval.yaml` 초안 (top_k, RRF k=60, rerank 후보 수)

### D. 생성·인터페이스 담당
- [ ] 사용할 **OpenAI** 생성 모델 2개 후보 + 단가·통화·기준일 기록 (`configs/generation.yaml`) — API 키는 OpenAI만 사용 가능
- [ ] 답변 프롬프트 v0: “검색된 청크만 근거, 모델 불일치 청크 인용 금지, 근거 없으면 거부, 인용 형식”
- [ ] Streamlit 화면 와이어프레임: 질문 / 모델 선택 / 답변 / 출처(제목·URL·페이지) / 상태 배지 / 관련 FAQ 링크

### E. 평가·재현 담당
- [ ] 공개 10문항 → `dev_questions.jsonl` + 문항별 정답 조건·인정 근거(PDF 페이지)·유형 → `dev_judgement.jsonl`
- [ ] 질문별 로그 JSONL 스키마 확정 (위 필드) — 2일차부터 모두가 이 형식으로 기록
- [ ] `metrics.py` 산식 뼈대: 분모 규칙(오류·타임아웃 포함, 정답형 부당 거부=오답, Hit@5는 정답형만)
- [ ] README 뼈대 (설치·실행 명령 자리)

### 1일차 완료 체크
- [ ] `data/sources.csv`에 PDF 2종 해시가 있고, 두 사람이 받은 해시가 같다
- [ ] 10개 모델 ↔ PDF 매핑 + 범위 밖 모델 목록이 있다
- [ ] `eval/criteria.md`로 4명이 같은 예시를 같은 기준으로 판정한다
- [ ] 로그 스키마·폴더 구조가 저장소에 올라가 있다

---

## 4. 2~5일차 요약

| 일차 | 할 일 | 끝날 때 남길 것 |
|---|---|---|
| 2 | 파싱·청킹·모델 태깅·임베딩, **A·B 검색** | 원문·모델로 역추적되는 청크, A/B 결과 로그 |
| 3 | **C 재정렬**, 근거 답변·상태 4종, 최적화 1개(캐싱 또는 리라이트), Streamlit | A/B/C 로그, 인용·상태 표시, 최적화 전후 로그 |
| 4 | 공개 10문항 전체 실험, **생성 모델 2개 비교**(같은 검색결과·프롬프트) | 질문별 후보·순위·답변·인용, 품질·지연·토큰·비용 비교표 |
| 5 | 실패 분석(타모델 인용·검색 누락·부당 거부·근거 없는 단정) → 개선 전후, **다른 팀원 재실행**, 제출·시연 | 개선 전후, 재실행 기록, 발표 자료 |

## 5. 놓치기 쉬운 규칙
- Answer Accuracy < 0.40 → 효율성 15점 0점. **정확도 먼저.**
- 정답형을 거부하면 오답. 거부는 진짜 근거가 없을 때만.
- 문항당 60초, 재시도는 네트워크·5xx만 1회, 재시도 비용·시간 포함.
- PDF·청크·색인·FAQ 본문·API 키·.env는 저장소에 올리지 않음 → URL·버전·해시·재현 절차로 대체.
- 최종 평가 중 인터넷 검색·문항별 수동 보정 금지.
- 캐시 키에 모델 코드 포함 (DCP-T830DW 결과를 MFC-T930DW에 재사용 금지).
