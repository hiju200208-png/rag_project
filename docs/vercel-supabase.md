# Vercel + Supabase 서버 (브랜치 `ops/vercel-supabase`)

오라클 VM + ngrok 대신 **Vercel(API) + Supabase(색인·요청 기록)** 로 같은 서버를 띄우는 방법이다.
포털 등록 주소는 검증과 팀 합의가 끝날 때까지 **ngrok 그대로** 둔다 (`docs/server-setup.md`의 규칙이 우선).

## 1. 구조

| | VM (지금 공식 서버) | Vercel + Supabase |
|---|---|---|
| API | `uvicorn src.api:app` + ngrok | Vercel Function (`[tool.vercel] entrypoint = "src.api:app"`) |
| 청크·BM25 토큰 | `chunks.jsonl`, `index/bm25.pkl` | Supabase `<스키마>.chunks` (시작할 때 한 번 읽어 메모리에) |
| 벡터 검색 | Chroma (근사 HNSW) | pgvector `<스키마>.match_chunks` (정확 검색) |
| 색인 검증 | `index/manifest.json` | `<스키마>.index_meta` (fingerprint·청크 수·임베딩 모델·BM25 설정) |
| 요청 기록 | `logs/agent.jsonl` | `<스키마>.request_logs` (질문 원문 없음, 필드 같음) |
| Usage 보존(#62) | `logs/usage_audit.jsonl` | `<스키마>.usage_audit` (요청이 끝날 때 한 번에 insert, 질문 원문 없음) |
| `/health` commit | `git rev-parse` | `VERCEL_GIT_COMMIT_SHA` |

- 코드 분기는 `VECTOR_STORE["backend"]` 하나다. 서버에서만 환경 변수 `RAG_INDEX_BACKEND=supabase`. PC·VM은 기본값 `chroma` 그대로라 **지금 동작은 바뀌지 않는다.**
- 검색·생성 코드는 그대로다. `runtime.store()/bm25()/vector()`가 같은 인터페이스를 돌려준다 (`src/retrieval/remote_index.py`).
- BM25는 Postgres 한국어 검색을 쓰지 않고 지금처럼 함수 안에서 계산한다 (토큰은 PC의 `bm25.pkl` 값 그대로).
- 임베딩은 다시 만들지 않는다. Chroma에 저장된 벡터를 그대로 올린다 (비용 0, 같은 값).
- `<스키마>`는 환경 변수 `RAG_DB_SCHEMA` (기본 `rag`). 공용 Supabase에서 개인 스키마를 받았으면 그 이름 (예: `p3_yg920_rag`).
- 청크·색인 스키마는 Data API의 **Exposed schemas에 넣지 않는다**. 표에서 `anon`·`authenticated` 권한을 모두 뺐다 (RLS on, 정책 없음). 서버만 `SUPABASE_DB_URL`로 접속한다.
- 패키지: 서버 실행용만 `[project].dependencies`에 남기고 PDF·Chroma·Streamlit 등은 `local` 그룹으로 옮겼다. `local`은 기본 설치(`default-groups`)에서 뺐다 — Vercel이 기본 그룹을 설치하기 때문이다. 서버용만 깔면 약 240MB (Vercel 제한 500MB). **PC·VM은 `uv sync --all-groups`** (그냥 `uv sync`는 local 패키지를 지운다. `uv run`은 지우지 않는다).

## 2. Supabase 준비 (한 번)

필요한 권한: **스키마 소유자 + `extensions` 스키마 USAGE(pgvector)**. 데이터베이스 CREATE 권한은 필요 없다 (공용 Supabase 개인 계정 가능). 확인:

```sql
select has_schema_privilege('extensions', 'USAGE') as ext_usage,
       has_type_privilege('extensions.vector', 'USAGE') as vector_type,
       (select nspowner::regrole from pg_namespace where nspname = 'p3_yg920_rag') as schema_owner;
```

1. 지역: Vercel 함수 지역(`vercel.json`의 `regions`)을 Supabase와 같은 곳으로 둔다. 서울 `icn1`, 뭄바이(ap-south-1) `bom1`.
2. 스키마가 **Data API → Exposed schemas**에 없는지 확인한다 (공용 프로젝트면 관리자에게).
3. **Connect → Transaction pooler**(포트 6543) 연결 문자열을 PC `.env`에 넣는다 (커밋 금지).

```
SUPABASE_DB_URL=postgresql://<사용자>.<프로젝트ref>:<비밀번호>@aws-0-<지역>.pooler.supabase.com:6543/postgres
RAG_DB_SCHEMA=p3_yg920_rag
```

4. 표·함수 만들기 (여러 번 실행해도 된다):

```powershell
python -m src.ops.upload_index --setup
```

SQL Editor·DBeaver에서 직접 하려면 `supabase/migrations/`의 SQL 파일을 이름 순서대로 하나씩, `__SCHEMA__`를 스키마 이름으로 모두 바꾼 뒤 **스크립트 실행(Alt+X)**. 이미 만든 스키마에 `usage_audit` 표를 더하려면 `--setup`을 한 번 더 돌리면 된다.

## 3. 색인 올리기 (PC, 색인을 새로 만들 때마다)

```powershell
uv sync --all-groups                           # local(PDF·Chroma) 포함
uv run python -m src.data.build_index --check  # PC 색인이 정상인지 (평소처럼)
uv run python -m src.ops.upload_index          # PC 색인 → Supabase (확인 질문 후, 한 트랜잭션으로 교체)
uv run python -m src.ops.upload_index --verify --parity data/questions.json --parity data/questions_self_spec_v1.json
```

- `upload_index`는 PC 색인 검증(`indexing.check`)이 통과해야 올린다. 끝나면 DB에서 다시 읽어 fingerprint·청크·토큰·설정을 대조하고, 같은 벡터로 Chroma와 Supabase 검색 Top-20을 비교한다.
- `--parity`는 실제 질문으로 두 쪽 검색(A_vector·B_hybrid)을 비교한다. 질문 임베딩 API를 질문당 1~2회 부른다. Chroma는 근사 검색이라 유사도가 거의 같은 후보끼리 드물게 순서가 바뀔 수 있다 → 경고로만 보여 주고, 판단은 S7 리허설 점수로 한다.
- **공식 평가가 Vercel 서버를 부르는 동안에는 올리지 않는다.** 올린 뒤 Vercel에서 **Redeploy** 한다 (떠 있던 함수도 새 색인을 읽게).

## 4. Vercel 프로젝트 (한 번)

1. **Add New → Project → GitHub 저장소 import.** Root Directory는 저장소 루트.
   **Settings → Build and Deployment → Framework Preset이 `FastAPI`인지 확인** ("Other"로 잡히면 `functions`가 `api/` 폴더만 봐서 빌드가 실패한다).
   **Settings → Git → Ignored Build Step: "Only build production"** — PR 브랜치 preview 빌드를 끈다 (PR마다 실패 체크가 붙지 않게).
2. **Settings → Environment Variables** (Production·Preview 둘 다, 필수 4개 + 선택 1개)

| 이름 | 값 |
|---|---|
| `OPENAI_API_KEY` | VM `.env`와 같은 키 |
| `SUPABASE_DB_URL` | 2-3의 Transaction pooler 문자열 |
| `RAG_INDEX_BACKEND` | `supabase` |
| `RAG_DB_SCHEMA` | `.env`와 같은 스키마 이름 (예: `p3_yg920_rag`) |
| `CORS_ALLOW_ORIGINS` | (선택) 브라우저에서 우리 API를 부르는 외부 페이지 주소. 예: 운영진 검증 페이지 `https://xxx.vercel.app`. 쉼표로 여러 개, 비우면 CORS 꺼짐 (Runner 영향 없음) |

3. **Settings → Environments → Production → Branch Tracking: `release`** 로 바꾼다.
   Vercel은 기본으로 main에 push할 때마다 production을 바꾼다. 그러면 "제출 커밋 == 서버에서 실행 중인 코드" 규칙(`deploy.sh`와 같은 원칙)이 깨진다. production은 `release` 브랜치만 따라가게 하고, 제출할 커밋을 정했을 때만 옮긴다.

```powershell
git push origin <제출할 main 커밋>:release   # = production 배포. 그날 제출이 FINALIZED되기 전에는 움직이지 않는다
```

4. 다른 브랜치 push는 preview 배포가 된다. preview 주소는 Vercel 로그인 보호가 기본이라 **Runner가 부를 수 없다.** 포털·`check_endpoint`에는 production 주소(`https://<프로젝트>.vercel.app`)만 쓴다.

## 5. 확인 (전환 전, 포털 주소는 ngrok 그대로)

```powershell
uv run python -m src.ops.check_endpoint https://<프로젝트>.vercel.app
```

- `/health` commit이 `release` 커밋과 같은지, 응답 계약·usage가 PASS인지.
- S7 → 제출 리허설에서 서버 주소를 Vercel로 두고 DEV10 + 생성100을 VM과 **같은 커밋**으로 돌려 나란히 본다: Composite, Answer, Evidence, Hit@5, P95, 오류 0.
- 첫 요청(콜드 스타트)은 Supabase에서 청크를 읽고 Kiwi를 띄우느라 몇 초 더 걸린다 (로컬 측정: 시작 약 2초). 5분 이상 쉬었다가 한 번 불러 확인한다.
- 지역: `icn1`(서울)과 `iad1`(미국 동부)을 한 번씩 재 본다. 질문 하나에 OpenAI 호출이 여러 번이라 OpenAI에 가까운 쪽이 빠를 수도 있다. 바꾸면 Supabase도 같은 지역이어야 한다.
- 요청 기록: `python -m src.ops.request_log --supabase` (오늘 KST 기준 요약).
- Usage 보존 대조: `python -m src.ops.usage_audit_check --supabase --since <KST 시각+09:00>` (usage_audit ↔ request_logs 엄격 대조).

## 6. 전환과 되돌리기 (팀 합의 후)

1. 운영진 Q&A에 알린다: 외부 클라우드 승인 조건(대회 기간 한정, 청크·색인 외부 다운로드 불가, HTTPS, 비밀값은 서버 환경 변수에만)을 Vercel·Supabase에서도 같게 지킨다는 내용.
2. 그날 제출이 FINALIZED된 뒤 포털 Endpoint를 Vercel production 주소로 바꾸고 **사전 테스트를 다시** 돌려 PASS를 확인한다 (Endpoint를 바꾸면 사전 테스트가 STALE).
3. VM·ngrok은 11/30 결과 확정까지 켜 둔다. 문제가 생기면 포털 주소를 ngrok으로 되돌리고 사전 테스트를 다시 돌린다.

## 7. 문제 해결

| 증상 | 확인 |
|---|---|
| 빌드: `functions`의 `src/api.py`가 어떤 함수와도 맞지 않음 | Framework Preset이 "Other" → `FastAPI`로 바꾸고 다시 배포 |
| 빌드: 함수 크기 초과, 또는 첫 실행 로그에 `uv sync … No space left on device` | `torch`·`chromadb`가 설치됐으면 `local` 그룹이 기본 설치에 들어간 것 → `pyproject.toml`의 `default-groups`에 `local`이 없는지 확인 |
| `/health` 500 "실행 커밋 SHA" | Git 연동이 아닌 CLI 배포. 환경 변수 `GIT_COMMIT_SHA`를 넣는다 |
| 모든 요청 500, 로그에 `Supabase 색인 검증 실패` | PC에서 `upload_index` 다시 실행 → Redeploy |
| 로그에 `Supabase 접속 실패` | `SUPABASE_DB_URL` (Transaction pooler·비밀번호), Supabase 프로젝트가 일시 중지됐는지 |

## 8. 대회 후 삭제 (server-setup.md 5절 체크리스트에 추가)

- [ ] Supabase 프로젝트 삭제 (Settings → General → Delete project). 백업이 남지 않았는지 확인
- [ ] Vercel 프로젝트 삭제 (Settings → Advanced → Delete Project)와 환경 변수 확인
- [ ] PC `.env`의 `SUPABASE_DB_URL` 삭제, 필요하면 OpenAI 키 재발급
