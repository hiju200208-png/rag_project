# Brother 기술지원 RAG Agent

Brother 프린터·복합기 10개 모델의 기술지원 질문에 공식 한국어 설명서(PDF 2종)를 근거로 답하는 RAG Agent입니다.

- 서비스 기획안(최종 v1.4): [docs/service-plan-v1.4.md](docs/service-plan-v1.4.md)
- 일정·역할·병렬 작업: [docs/PROJECT_PLAN.md](docs/PROJECT_PLAN.md)
- 과제 원문: [docs/brief_notion.md](docs/brief_notion.md)
- 데이터 계약: [src/common/schemas.py](src/common/schemas.py)
- 현재 작업 상태: [docs/PROJECT_STATE.md](docs/PROJECT_STATE.md)
- 채택된 기준선: [docs/BASELINE.md](docs/BASELINE.md)
- 주요 결정 기록: [docs/DECISIONS.md](docs/DECISIONS.md)
- 최근 인수인계: [docs/HANDOFF.md](docs/HANDOFF.md)

## 대상 모델과 문서

| 문서 ID (운영 공지) | 문서 | 모델 |
|---|---|---|
| `MAN-INKJET-CVT830` | 잉크젯 공통 PDF (466쪽) | DCP-T530DW · DCP-T730DW · DCP-T830DW · DCP-T835DW · MFC-T930DW |
| `MAN-LASER-CVL2508` | 흑백 레이저 공통 PDF (633쪽) | HL-L2464DW · DCP-L2605DW · DCP-L2640DW · MFC-L2805DW · MFC-L2885DW |

설명서 표지에 함께 실린 범위 밖 모델은 [data/metadata.json](data/metadata.json)의 `out_of_scope_models`에 있고, 선택 목록과 답변 대상에서 제외합니다.

## 설치

```bash
uv sync                      # Python 3.13, 의존성은 pyproject.toml
copy .env.example .env       # OPENAI_API_KEY 입력 (OpenAI 키만 사용)
```

## 원본 자료 준비 (저장소에 포함되지 않음)

PDF·청크·색인은 재배포하지 않습니다. 아래 URL에서 받아 이름을 바꿔 `data/raw/`에 넣고 해시를 확인하세요.

| document_id | 저장 파일명 | URL |
|---|---|---|
| MAN-INKJET-CVT830 | `data/raw/inkjet_common_ko.pdf` | https://support.brother.com/g/s/id/htmldoc/mfc/cv_dcpt830dw/kor/PDF/PDF.pdf |
| MAN-LASER-CVL2508 | `data/raw/laser_mono_common_ko.pdf` | https://support.brother.com/g/s/id/htmldoc/mfc/cv_dcpl2508dw/kor/PDF/PDF.pdf |

## 실행 (단계별로 채워짐)

```bash
uv run python -m src.data.verify_sources          # PDF 해시 확인 (1일차)
uv run python -m src.data.build_index             # 파싱 → 청킹 → 색인 (2일차)
uv run streamlit run src/app.py                   # 화면 (3일차)
uv run uvicorn src.api:app --port 8000            # /health, /agent/invoke
uv run python -m src.evaluation.run --config C    # 공개 10문항 평가 (4일차)
uv run pytest
```

## 폴더 구조

```
src/
  common/       schemas.py(데이터 계약) · config.py(설정값 한 곳) · errors.py · model_codes.py   공동
  data/         PDF 해시 확인 · 파싱 · 청킹 · 모델 태깅 · 색인 생성                         노희주
  retrieval/    A Vector · B Hybrid · 모델 필터,  reranker.py (C)                          고나경
  generation/   answer() 진입부 · 프롬프트 · 상태 판정 · 인용 연결                         황지나
  optimization/ 캐싱 · 질문 재작성                                                         황지나
  app.py · api.py   Streamlit 화면 · 공식 /agent/invoke                                    황지나
  evaluation/   지표 8종 · 공개 10문항 실행                                                 윤강
data/
  metadata.json    출처·해시·버전·모델 범위 (커밋, 원문 없음)
  questions.json   공개 10문항 (커밋)
  model_scope.csv  절·표·각주 → 적용 모델 대조표 (커밋)
  faq/             FAQ 가용성 기록
  raw/ processed/  원본 PDF · 청크 (커밋 제외)
index/             벡터·BM25 색인 (커밋 제외)
results/           검색·답변 로그, quality_scores.csv (커밋, scratch/·cache/ 제외)
docs/              기획안 · 데이터 처리 · 검색/모델 비교 · 평가 보고서 · 재실행 기록
```

의존 방향은 `data → retrieval → generation → evaluation` 한쪽으로만 둡니다(거꾸로 import 금지).

## 역할

| 담당 | 역할 | 주요 산출물 | 내 PR 리뷰어 |
|---|---|---|---|
| 노희주 | 데이터 수집·처리 | `src/data/`, `data/metadata.json`, `docs/data-processing.md` | 고나경 |
| 고나경 | 검색 구현·최적화 | `src/retrieval/`, `src/reranker.py`, `results/retrieval_results.jsonl`, `docs/search-comparison.md` | 황지나 |
| 황지나 | 답변 생성·인터페이스 | `src/generation/`, `src/app.py`, `src/api.py`, `src/optimization/`, `docs/model-comparison.md` | 윤강 |
| 윤강 | 실험·성능 평가·재현 | `data/questions.json`, `src/evaluation/`, `results/quality_scores.csv`, `docs/evaluation-report.md`, `README.md` | 노희주 |

## 브랜치 · PR

- **작업별 브랜치**: `<영역>/<이슈번호>-<요약>` — 예: `data/3-source-hashes`, `retrieve/9-hybrid-rrf`, `gen/11-citation-link`, `ui/16-s3-condition-card`, `eval/5-hit-at-5`, `docs/…`, `chore/…`
  - 한 브랜치 = 한 이슈 = 하루 안에 끝나는 크기. 매일 아침 최신 `main`에서 새로 따고, 합치면 삭제합니다.
- `main` 직접 push 금지. PR → 리뷰 1명(내 출력을 받는 사람, 위 표) → Squash merge.
- 커밋: Conventional Commits + 한국어 요약 (예: `feat: Hybrid 검색 RRF 결합 추가`)
- `schemas.py`(계약)를 바꾸는 PR은 받는 사람이 리뷰하고, PR 본문 "계약 변경"에 적습니다.
- 실험 기준 커밋 태그: `baseline`(2일차 A/B 첫 측정), `final`(제출).

## 커밋하지 않는 것

`.env`·API 키, 공식 PDF(`data/raw/`), 청크(`data/processed/`), 색인(`index/`), 비공개 문항·정답표.
공식 실험 로그는 `results/`에 남기고 **커밋합니다**(평가 증빙). 청크 본문은 넣지 않습니다 — [results/README.md](results/README.md).
