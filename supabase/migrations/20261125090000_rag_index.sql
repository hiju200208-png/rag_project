-- RAG 색인 (Vercel 서버용). 여러 번 실행해도 된다.
--
-- 실행: PC에서  python -m src.ops.upload_index --setup
--       (__SCHEMA__를 환경 변수 RAG_DB_SCHEMA 값으로 바꿔 실행한다. 기본 rag)
-- SQL Editor·DBeaver에서 직접 돌릴 때는 __SCHEMA__를 스키마 이름(예: p3_yg920_rag)으로 모두 바꾼 뒤 스크립트 실행.
--
-- 필요한 권한 (공용 Supabase의 개인 계정도 가능):
--   스키마 소유자 + extensions 스키마 USAGE(pgvector). 데이터베이스 CREATE 권한은 스키마가 없을 때만 필요.
--
-- 왜 별도 스키마인가: Supabase는 Data API(REST)의 Exposed schemas에 든 스키마를 공개한다.
-- 청크·색인은 외부에서 받을 수 없어야 하므로(운영진 승인 조건) 이 스키마는 Exposed schemas에 넣지 않고,
-- anon·authenticated 권한을 모두 뺀다(RLS on, 정책 없음). 서버(Vercel)는 SUPABASE_DB_URL로 직접 접속한다.
--
-- 채우는 쪽: python -m src.ops.upload_index      읽는 쪽: src/retrieval/remote_index.py

do $$
begin
  if not exists (select from pg_extension where extname = 'vector') then
    create schema if not exists extensions;
    create extension vector with schema extensions;
  end if;
  if not exists (select from pg_namespace where nspname = '__SCHEMA__') then
    create schema __SCHEMA__;
  end if;
end $$;

-- 색인 한 벌의 정보 (index/manifest.json 역할). 행은 항상 1개.
create table if not exists __SCHEMA__.index_meta (
  id              smallint primary key default 1 check (id = 1),
  fingerprint     text        not null,   -- corpus.chunks_fingerprint (청크 ID·모델·검색용 글 해시)
  chunks          integer     not null,
  by_document     jsonb       not null default '{}'::jsonb,
  embedding_model text        not null,
  dim             integer     not null,
  bm25            jsonb       not null,   -- {"tokenizer","k1","b","use_section"} 색인을 만든 설정
  built_at        timestamptz,            -- PC에서 색인을 만든 시각 (manifest)
  git_commit      text,                   -- 색인을 만든 커밋 (manifest)
  uploaded_at     timestamptz not null default now(),
  uploaded_from   text                    -- 올린 PC의 작업 폴더 커밋
);

-- 청크 1행 = 검색 단위 1개. pos = chunks.jsonl 순서 (BM25 동점 순서·store 순서를 파일과 같게).
create table if not exists __SCHEMA__.chunks (
  pos               integer not null unique,
  chunk_id          text primary key,
  data              jsonb   not null,     -- Chunk 전체 (src/common/schemas.py)
  applicable_models text[]  not null,
  bm25_tokens       text[]  not null,     -- Kiwi 토큰 (bm25.pkl과 같은 값). 서버는 토크나이즈하지 않고 읽기만
  embedding         extensions.vector(1536) not null
);
create index if not exists chunks_models_idx on __SCHEMA__.chunks using gin (applicable_models);

-- 서버 요청 기록 (logs/agent.jsonl 역할). 질문 원문 없음 (sha 앞 16자·글자 수만).
create table if not exists __SCHEMA__.request_logs (
  id         bigserial primary key,
  ts         timestamptz not null default now(),
  request_id text,
  commit     text,
  record     jsonb not null
);
create index if not exists request_logs_ts_idx on __SCHEMA__.request_logs (ts desc);
create index if not exists request_logs_request_id_idx on __SCHEMA__.request_logs (request_id);

-- 벡터 검색 (Chroma VectorIndex.search_vector와 같은 뜻):
--   코사인 유사도 = 1 - 거리, 높은 순. models가 있으면 그중 하나라도 적용되는 청크만 (순위 매기기 전에 거름).
--   1,829행이라 인덱스 없이 전부 비교한다 (정확한 결과, 수 ms).
create or replace function __SCHEMA__.match_chunks(q extensions.vector(1536), k integer, models text[] default null)
returns table (chunk_id text, similarity double precision)
language sql stable
set search_path = __SCHEMA__, extensions, pg_catalog
as $$
  select c.chunk_id, 1 - (c.embedding <=> q) as similarity
  from __SCHEMA__.chunks c
  where models is null or c.applicable_models && models
  order by c.embedding <=> q, c.pos
  limit greatest(k, 0)
$$;

alter table __SCHEMA__.index_meta   enable row level security;
alter table __SCHEMA__.chunks       enable row level security;
alter table __SCHEMA__.request_logs enable row level security;

-- 정책을 만들지 않는다 = anon·authenticated는 읽기·쓰기 모두 불가. 소유자(서버 계정)만 접근.
do $$
declare r text;
begin
  foreach r in array array['public', 'anon', 'authenticated'] loop
    if r = 'public' or exists (select from pg_roles where rolname = r) then
      execute format('revoke all on schema __SCHEMA__ from %s', r);
      execute format('revoke all on all tables in schema __SCHEMA__ from %s', r);
      execute format('revoke all on all sequences in schema __SCHEMA__ from %s', r);
      execute format('revoke all on all functions in schema __SCHEMA__ from %s', r);
    end if;
  end loop;
end $$;
