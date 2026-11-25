-- Usage 보존(#62) 이벤트 (Vercel 서버용, logs/usage_audit.jsonl 역할). 여러 번 실행해도 된다.
--
-- 실행: python -m src.ops.upload_index --setup  (supabase/migrations의 SQL을 파일 이름 순서로 모두 실행)
-- 직접 돌릴 때는 20261125090000_rag_index.sql 다음에, __SCHEMA__를 스키마 이름으로 모두 바꿔 실행.
--
-- 1행 = 이벤트 1개 (request_started · call_started · call_finished · request_finished). record는 JSONL 한 줄과 같다.
-- 질문·답변 원문, 프롬프트, API 키는 들어가지 않는다 (src/common/usage_audit.py가 남기는 값: ID·모델·지연·원본 usage).
-- 서버는 요청이 끝날 때 그 요청의 이벤트를 한 문장으로 넣는다. 검증: python -m src.ops.usage_audit_check --supabase

create table if not exists __SCHEMA__.usage_audit (
  id            bigserial primary key,
  ts            timestamptz not null default now(),
  invocation_id text not null,
  request_id    text,
  event         text not null,
  record        jsonb not null
);
create index if not exists usage_audit_invocation_idx on __SCHEMA__.usage_audit (invocation_id);
create index if not exists usage_audit_ts_idx on __SCHEMA__.usage_audit (ts desc);

alter table __SCHEMA__.usage_audit enable row level security;

-- 정책 없음 = anon·authenticated는 읽기·쓰기 모두 불가. 소유자(서버 계정)만 접근.
do $$
declare r text;
begin
  foreach r in array array['public', 'anon', 'authenticated'] loop
    if r = 'public' or exists (select from pg_roles where rolname = r) then
      execute format('revoke all on table __SCHEMA__.usage_audit from %s', r);
      execute format('revoke all on sequence __SCHEMA__.usage_audit_id_seq from %s', r);
    end if;
  end loop;
end $$;
