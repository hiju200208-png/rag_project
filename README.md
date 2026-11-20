# Brother 기술지원 RAG Agent

Brother 프린터·복합기 10개 모델의 기술지원 질문에 공식 한국어 설명서(PDF 2종)를 근거로 답하는 RAG Agent입니다.
과제 원문은 [docs/brief_notion.md](docs/brief_notion.md), 일정·역할은 [docs/PROJECT_PLAN.md](docs/PROJECT_PLAN.md)에 있습니다.

## 대상 모델

| 문서 | 모델 |
|---|---|
| 잉크젯 공통 PDF (466쪽) | DCP-T530DW · DCP-T730DW · DCP-T830DW · DCP-T835DW · MFC-T930DW |
| 흑백 레이저 공통 PDF (633쪽) | HL-L2464DW · DCP-L2605DW · DCP-L2640DW · MFC-L2805DW · MFC-L2885DW |

## 설치

```bash
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -e ".[llm,dev]"     # llm = openai, tiktoken
copy .env.example .env          # OPENAI_API_KEY 입력
```

## 사용 모델

- 사용 가능한 API 키는 **OpenAI만**입니다. 생성 모델 비교는 OpenAI 모델 2개 이상으로 합니다 ([configs/generation.yaml](configs/generation.yaml)).
- 임베딩: OpenAI `text-embedding-3-small` 기본, 비용 0의 로컬 모델(bge-m3)과 비교 가능 ([configs/retrieval.yaml](configs/retrieval.yaml)).
- 재정렬: 로컬 cross-encoder(bge-reranker-v2-m3) 기본. API 키가 필요 없습니다.
- 설명서 내용을 OpenAI로 보내기 전에 수업 정책과 자료 이용 조건을 확인합니다.

## 원본 자료 준비 (저장소에 포함되지 않음)

PDF·FAQ 본문·청크·색인은 재배포하지 않습니다. 아래 URL에서 받아 `data/raw/`에 넣고, [data/sources.csv](data/sources.csv)의 sha256과 일치하는지 확인하세요.

| document_id | 저장 파일명 | URL |
|---|---|---|
| inkjet_common_ko | `data/raw/inkjet_common_ko.pdf` | https://support.brother.com/g/s/id/htmldoc/mfc/cv_dcpt830dw/kor/PDF/PDF.pdf |
| laser_mono_common_ko | `data/raw/laser_mono_common_ko.pdf` | https://support.brother.com/g/s/id/htmldoc/mfc/cv_dcpl2508dw/kor/PDF/PDF.pdf |

## 실행 (단계별로 채워짐)

```bash
# 1일차: FAQ 목록 메타데이터 변환
python -m brother_rag.ingest.faq_catalog <Brother_FAQ_10_Models.xlsx 경로>

# 2일차: 파싱 → 청킹 → 색인
# 3일차: 화면
streamlit run app/streamlit_app.py
# 4일차: 실험
python scripts/run_eval.py ...

# 테스트
pytest
```

## 폴더 구조

```
configs/            모델·검색(A/B/C)·생성·평가 설정
data/sources.csv    PDF URL·버전·sha256·수집 일시 (커밋)
data/model_scope.csv 절·표·각주 → 적용 모델 대조표 (커밋)
data/faq/           FAQ 가용성 기록, faq_catalog.jsonl
data/raw|processed  원본 PDF·파싱 결과 (커밋 제외)
indexes/            벡터·BM25 색인 (커밋 제외)
src/brother_rag/
  schemas.py        Chunk · Candidate · Status · RunLog (팀 공통 형식)
  ingest/           수집·파싱·청킹·모델 태깅·FAQ 변환
  index/            벡터·BM25 색인
  retrieve/         A vector · B hybrid · C rerank
  generate/         프롬프트·답변·인용
  optimize/         캐싱 · 쿼리 리라이트
  pipeline.py       질문 → 검색 → 생성 → 로그
app/                Streamlit
scripts/            실험 실행 · 지표 계산
eval/               공개 개발셋 · 판정표 · 성공 기준
experiments/        원본 로그 · 비교 보고서 (커밋, scratch/·cache/ 제외)
docs/               설계 · 재실행 기록 · 시연 자료
```

## 역할

| 역할 | 담당자 | 주요 폴더 |
|---|---|---|
| 데이터 | | `data/`, `src/brother_rag/ingest/` |
| 검색 | | `src/brother_rag/index/`, `retrieve/` |
| 생성·인터페이스 | | `src/brother_rag/generate/`, `optimize/`, `app/` |
| 평가·재현 | | `eval/`, `scripts/`, `docs/reproduce.md` |

## 규칙

- API 키·`.env`·비공개 문항·정답표·PDF 원문·청크·색인은 커밋하지 않습니다.
- 작업은 브랜치 → PR → 팀원 1명 리뷰 후 머지합니다.
- 공식 실험은 `RunLog` 형식으로 `experiments/logs/`에 남기고 **커밋합니다**(평가 증빙). 실패·타임아웃도 지우지 않고, 청크 본문은 넣지 않습니다. 규칙은 [experiments/README.md](experiments/README.md)를 따릅니다.
- 문항당 60초, 네트워크·5xx 오류만 1회 재시도합니다.
