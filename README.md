# Brother 기술지원 RAG Agent

Brother 프린터·복합기 10개 모델의 기술지원 질문에 공식 한국어 설명서(PDF 2종)를 근거로 답하는 RAG Agent입니다.

- 서비스 기획안(최종 v1.4): [docs/service-plan-v1.4.md](docs/service-plan-v1.4.md)
- 일정·역할·병렬 작업: [docs/PROJECT_PLAN.md](docs/PROJECT_PLAN.md)
- 과제 원문: [docs/brief_notion.md](docs/brief_notion.md)
- 데이터 계약: [src/common/schemas.py](src/common/schemas.py)

## 대상 모델과 문서

| 문서 ID (운영 공지) | 문서 | 모델 |
|---|---|---|
| `MAN-INKJET-CVT830` | 잉크젯 공통 PDF (466쪽) | DCP-T530DW · DCP-T730DW · DCP-T830DW · DCP-T835DW · MFC-T930DW |
| `MAN-LASER-CVL2508` | 흑백 레이저 공통 PDF (633쪽) | HL-L2464DW · DCP-L2605DW · DCP-L2640DW · MFC-L2805DW · MFC-L2885DW |

설명서 표지에 함께 실린 범위 밖 모델은 [data/metadata.json](data/metadata.json)의 `out_of_scope_models`에 있고, 선택 목록과 답변 대상에서 제외합니다.

## 설치

```bash
uv sync --all-groups         # Python 3.13, 의존성은 pyproject.toml (그냥 uv sync는 PDF·Chroma·S7 패키지를 지움)
copy .env.example .env       # OPENAI_API_KEY 입력 (OpenAI 키만 사용)
```

## 원본 자료 준비 (저장소에 포함되지 않음)

PDF·청크·색인은 재배포하지 않습니다. 아래 URL에서 받아 이름을 바꿔 `data/raw/`에 넣고 해시를 확인하세요.

| document_id | 저장 파일명 | URL |
|---|---|---|
| MAN-INKJET-CVT830 | `data/raw/inkjet_common_ko.pdf` | https://support.brother.com/g/s/id/htmldoc/mfc/cv_dcpt830dw/kor/PDF/PDF.pdf |
| MAN-LASER-CVL2508 | `data/raw/laser_mono_common_ko.pdf` | https://support.brother.com/g/s/id/htmldoc/mfc/cv_dcpl2508dw/kor/PDF/PDF.pdf |
| QSG-INKJET-CVT830 (Day-2 추가) | `data/raw/QSG-INKJET-CVT830.pdf` | https://download.brother.com/welcome/doc101574/cv_dcpt830dw_kor_qsg_a.pdf |
| QSG-LASER-CVL2480 (Day-2 추가) | `data/raw/QSG-LASER-CVL2480.pdf` | https://download.brother.com/welcome/doc101432/cv_hll2480dw_kor_qsg.pdf |

QSG 2종은 BROTHER10-PUBLIC-v2 공지 값(SHA-256)과 같은지 직접 확인하세요. `metadata.json`·색인 반영 전에는 `verify_sources`가 QSG를 검사하지 않습니다.

```powershell
Get-FileHash data\raw\QSG-INKJET-CVT830.pdf -Algorithm SHA256   # 9c48b9b7…91c10 (7쪽, 8,463,180 bytes)
Get-FileHash data\raw\QSG-LASER-CVL2480.pdf -Algorithm SHA256   # 46ae3f93…ee43b (2쪽, 2,087,017 bytes)
```

## 실행 (명령 요약)

```bash
uv run python -m src.data.verify_sources          # PDF 해시 확인
uv run python -m src.data.build_index             # 파싱 → 청킹 → 색인
uv run uvicorn src.api:app --port 8000            # /health, /agent/invoke
uv run streamlit run src/app.py                   # 기본 화면
uv run streamlit run src/ui/app_local.py          # S1~S7 로컬 검증 화면 (아래 절)
uv run python -m src.evaluation.run --endpoint http://127.0.0.1:8000 --config B_hybrid
uv run pytest
```

일반 `/agent/invoke`는 Rev8 실측과 같은 정확도 프로필을 기본으로 쓴다. `RAG_REV6_COVERAGE_CONTEXT=1`은 복합 질문의 근거와 브로슈어 표 행을 보존하고 인용한 수치를 검증한다. `RAG_REV6_COMPACT_HEADER=1`은 생성 모델에 전달하는 근거의 중복 모델 범위를 줄인다. 각 기능은 서버 시작 전에 해당 환경 변수를 `0`으로 지정하면 끌 수 있다. 로컬에서 `.env`의 설정을 적용하려면 `uv run uvicorn src.api:app --env-file .env --port 8000`로 실행한다. 실측에 사용한 6종 문서와 2,015청크 색인 정보는 [Rev8 결과 보고서](docs/REV8_DAY5_MAX_OPTIMIZATION_REPORT.md)에 있다.

## 내 PC에서 검증 환경 띄우기 (팀원 4명 공통)

공식 운영 서버(ngrok)를 복제하지 않고, 각자 PC의 localhost에서 같은 커밋을 돌려 결과를 비교합니다. 다른 PC끼리는 같은 포트(8000·8501)를 써도 충돌하지 않습니다.

**1. 준비 (처음 한 번)**

```powershell
uv sync --all-groups --python 3.13
Copy-Item .env.example .env        # 본인 OPENAI_API_KEY만 입력. 키는 커밋·공유하지 않기
# 위 '원본 자료 준비' 표대로 PDF를 data/raw/에 넣기
uv run python -m src.data.verify_sources        # [일치]가 문서 수만큼 나와야 함
```

**2. 청크·색인** — 저장소에 없으므로 각자 만듭니다. 순서: 파싱 → 청킹 → 색인. 색인을 처음 만들 때만 임베딩 API 비용이 듭니다.

```powershell
uv run python -m src.data.parse_pdf             # PDF → data/processed/<문서ID>/pages.jsonl (API 호출 없음)
uv run python -m src.data.chunk                 # → data/processed/chunks.jsonl (API 호출 없음)
uv run python -m src.data.build_index           # → index/ (BM25 + Vector, 임베딩 API 호출)
uv run python -m src.data.build_index --check   # 검증만: [OK] 청크 수 · fingerprint
```

`--check`의 청크 수·fingerprint가 팀원과 같으면 같은 색인입니다. 다르면 PDF·커밋부터 맞춰 주세요.

**3. 로컬 API** (터미널 1, 켜 둔 채로)

```powershell
uv run uvicorn src.api:app --host 127.0.0.1 --port 8000
```

**4. 계약 검사·평가** (터미널 2). 문항마다 LLM 호출 비용이 듭니다.

```powershell
uv run python -m src.ops.check_endpoint http://127.0.0.1:8000 --local
uv run python -m src.evaluation.run --endpoint http://127.0.0.1:8000 --config B_hybrid --note <내이름>
uv run python -m src.evaluation.run --endpoint http://127.0.0.1:8000 --config B_hybrid --note <내이름> --questions data/questions_self_spec_v1.json
```

- `--config B_hybrid`는 결과에 붙이는 **이름**이고 API의 검색 구성을 바꾸지 않습니다. A/B/C 검색 비교는 `uv run python -m src.retrieval.run_search`.
- 생성 모델이 temperature 1이라 같은 코드도 회차마다 1~2점 달라집니다. 개선 전후 비교는 2~3회씩 돌려 평균으로 봅니다.
- 결과는 `results/eval_runs/`에 쌓입니다. 비교할 때는 커밋 SHA와 색인 fingerprint를 같이 적어 주세요.

**5. 화면** (터미널 3)

```powershell
uv run streamlit run src/ui/app_local.py
```

- 상담 화면(S1~S6): http://localhost:8501 — 로컬 API(3번)의 `/agent/invoke`로 답변을 받습니다(공식 평가와 같은 경로). 상담 요청도 `logs/agent.jsonl`에 `ui-…` request_id로 남습니다.
- 팀 검증(S7): http://localhost:8501/s7 — 메뉴에 없습니다. 로컬 API(3번)가 켜져 있어야 날짜별 검증·평가 실행이 됩니다.

**6. 테스트**

```powershell
uv run pytest -q --basetemp=.pytest_tmp    # Windows에서 임시 폴더 권한 오류(PermissionError)가 나면 --basetemp 지정
```

**막힐 때**

| 증상 | 확인 |
|---|---|
| `verify_sources`가 [없음]·[불일치] | 파일 이름이 위 표와 같은지, 공식 URL에서 다시 받았는지 |
| 서버가 뜨자마자 RetrievalError | `build_index --check` 결과. 색인과 청크가 안 맞으면 다시 생성 |
| `/agent/invoke`가 500 | 터미널 1 로그, `logs/agent.jsonl`(질문 원문은 남지 않음) |
| S7 '로컬 API' 검사 FAIL | 3번 서버가 켜져 있는지, 주소가 `http://127.0.0.1:8000`인지 |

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
