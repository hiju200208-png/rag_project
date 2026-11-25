"""PC의 검증된 색인을 Supabase에 그대로 올린다 (Vercel 서버용). 임베딩 API를 다시 부르지 않는다.

  python -m src.ops.upload_index --setup    # 처음 한 번: 스키마에 표·함수 만들기 (supabase/migrations, 여러 번 실행 가능)
  python -m src.ops.upload_index            # 확인 질문 후 올림
  python -m src.ops.upload_index --yes      # 묻지 않고 올림
  python -m src.ops.upload_index --verify   # 올리지 않고 DB 색인이 PC 색인과 같은지만 확인
  python -m src.ops.upload_index --verify --parity data/questions.json --parity data/questions_self_spec_v1.json
      # + 실제 질문으로 Chroma vs Supabase 검색(A_vector·B_hybrid) 비교. 질문 임베딩 API를 질문당 1~2회 부른다

순서
1. PC 색인 검증 (python -m src.data.build_index --check와 같은 indexing.check). 실패하면 아무것도 올리지 않는다.
2. 청크(chunks.jsonl 순서) + BM25 토큰(bm25.pkl) + 벡터(Chroma에 저장된 값)를 한 트랜잭션으로 교체.
   중간에 실패하면 DB는 이전 색인 그대로다.
3. 확인: DB에서 다시 읽어 fingerprint·청크 수·설정 대조 + 같은 벡터로 Chroma와 Supabase 검색 Top-20 비교.

주의
- 공식 평가가 Vercel 서버를 부르는 동안에는 올리지 않는다 (질문 도중 색인이 바뀜).
- 올린 뒤 Vercel에서 Redeploy 하면 이미 떠 있던 함수 인스턴스도 새 색인을 읽는다.
- 필요: .env의 SUPABASE_DB_URL (Supabase → Connect → Transaction pooler), RAG_DB_SCHEMA (기본 rag,
  공용 Supabase의 개인 스키마면 그 이름). 키는 출력하지 않는다.
"""
from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys

import numpy as np

from src.common import supabase_db as db
from src.common.config import BM25 as BM25_CONFIG
from src.common.config import ROOT
from src.common.errors import RetrievalError
from src.retrieval import indexing
from src.retrieval.bm25 import BM25Index
from src.retrieval.corpus import ChunkStore, chunks_fingerprint
from src.retrieval.remote_index import DIM, SupabaseVectorIndex, load_bundle, meta_problems, vector_literal
from src.retrieval.vector import VectorIndex

BATCH = 200
PARITY_SAMPLES = 40


def _git_head() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT,
                              timeout=5, check=True).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def setup() -> None:
    """마이그레이션 SQL 실행 (표·함수·권한). 스키마 소유자 + extensions USAGE면 된다."""
    import psycopg

    try:
        with db.connection().cursor() as cur:
            cur.execute(db.migration_sql())
    except psycopg.Error as e:
        raise RetrievalError(f"표 만들기 실패: {str(e).splitlines()[0][:200]} — 스키마 {db.schema()}의 소유자인지, "
                             "extensions 스키마 USAGE(pgvector)가 있는지 확인") from None
    rows = db.fetch("select string_agg(c.relname, ', ' order by c.relname) from pg_class c "
                    "join pg_namespace n on n.oid = c.relnamespace where n.nspname = %s and c.relkind = 'r'",
                    (db.schema(),))
    print(f"  [OK] {db.schema()} 표: {rows[0][0]}")


def local_index() -> tuple[dict, list, list[list[str]], np.ndarray, VectorIndex]:
    """(manifest, 청크, 청크 순서의 BM25 토큰, 청크 순서의 벡터 행렬, Chroma 색인). 검증 실패면 RetrievalError."""
    indexing.check()  # manifest·fingerprint·설정·실제 검색까지 (읽기 전용)
    manifest = json.loads(indexing.MANIFEST_PATH.read_text(encoding="utf-8"))
    chunks = ChunkStore.from_file().all()
    bm25 = BM25Index.load()
    tok = dict(zip(bm25.chunk_ids, bm25.tokens, strict=True))
    tokens = [tok[c.chunk_id] for c in chunks]
    vec = VectorIndex.load()
    ids = [c.chunk_id for c in chunks]
    got: dict[str, np.ndarray] = {}
    for s in range(0, len(ids), 500):
        part = vec._col.get(ids=ids[s:s + 500], include=["embeddings"])
        for cid, e in zip(part["ids"], part["embeddings"], strict=True):
            got[cid] = np.asarray(e, dtype=np.float32)
    missing = [i for i in ids if i not in got]
    if missing:
        raise RetrievalError(f"Chroma에 없는 청크 벡터 {len(missing)}개 (예: {missing[0]})")
    mat = np.stack([got[i] for i in ids])
    if mat.shape[1] != DIM:
        raise RetrievalError(f"벡터 차원 {mat.shape[1]} != {DIM}")
    return manifest, chunks, tokens, mat, vec


def current_meta() -> dict | None:
    rows = db.fetch(f"select fingerprint, chunks, uploaded_at, uploaded_from from {db.schema()}.index_meta where id = 1")
    return dict(zip(("fingerprint", "chunks", "uploaded_at", "uploaded_from"), rows[0], strict=True)) if rows else None


def upload(manifest: dict, chunks: list, tokens: list[list[str]], mat: np.ndarray) -> None:
    conn = db.connection()
    with conn.transaction(), conn.cursor() as cur:
        sch = db.schema()
        cur.execute(f"delete from {sch}.chunks")
        cur.execute(f"delete from {sch}.index_meta")
        rows = [(i, c.chunk_id, json.dumps(c.model_dump(mode="json"), ensure_ascii=False), list(c.applicable_models),
                 tokens[i], vector_literal(mat[i])) for i, c in enumerate(chunks)]
        for s in range(0, len(rows), BATCH):
            cur.executemany(f"insert into {sch}.chunks (pos, chunk_id, data, applicable_models, bm25_tokens, embedding) "
                            "values (%s, %s, %s::jsonb, %s, %s, %s::extensions.vector)", rows[s:s + BATCH])
            print(f"  청크 {min(s + BATCH, len(rows))}/{len(rows)}", flush=True)
        bm = {k: BM25_CONFIG[k] for k in ("tokenizer", "k1", "b", "use_section")}
        cur.execute(
            f"insert into {sch}.index_meta (id, fingerprint, chunks, by_document, embedding_model, dim, bm25, built_at, "
            "git_commit, uploaded_from) values (1, %s, %s, %s::jsonb, %s, %s, %s::jsonb, %s, %s, %s)",
            (manifest["fingerprint"], len(chunks), json.dumps(manifest.get("by_document") or {}),
             manifest["embedding_model"], DIM, json.dumps(bm), manifest.get("built_at"), manifest.get("git_commit"),
             _git_head()))


def verify(chunks: list, tokens: list[list[str]], mat: np.ndarray, chroma: VectorIndex) -> list[str]:
    """DB 색인이 PC 색인과 같은지. 문제 목록 (빈 목록 = 같음)."""
    from src.retrieval import remote_index

    b = load_bundle()
    problems = meta_problems(b.meta, b.chunks, b.tokens)
    if [c.chunk_id for c in b.chunks] != [c.chunk_id for c in chunks]:
        problems.append("DB 청크 순서·ID가 chunks.jsonl과 다름")
    if chunks_fingerprint(b.chunks) != chunks_fingerprint(chunks):
        problems.append("DB 청크 내용이 chunks.jsonl과 다름")
    if [c.model_dump() for c in b.chunks] != [c.model_dump() for c in chunks]:
        problems.append("DB 청크 필드가 chunks.jsonl과 다름")
    if b.tokens != tokens:
        problems.append("DB BM25 토큰이 bm25.pkl과 다름")
    sup = SupabaseVectorIndex(b.meta)
    try:
        remote_index.check(b, BM25Index([c.chunk_id for c in b.chunks], b.tokens, k1=BM25_CONFIG["k1"],
                                        b=BM25_CONFIG["b"], use_section=BM25_CONFIG["use_section"],
                                        fingerprint=b.meta["fingerprint"]), sup)
    except RetrievalError as e:
        problems.append(str(e))
    # 같은 질문 벡터로 Chroma와 Supabase 검색 비교 (API 없이 청크 벡터를 질문으로 사용, 모델 필터 포함)
    rng = random.Random(7)
    diff = 0
    picks = rng.sample(range(len(chunks)), min(PARITY_SAMPLES, len(chunks)))
    for n, i in enumerate(picks):
        models = list(chunks[i].applicable_models[:1]) if n % 2 else None
        a = [cid for cid, _ in chroma.search_vector(mat[i], k=20, models=models)]
        s = [cid for cid, _ in sup.search_vector(mat[i], k=20, models=models)]
        if a != s:
            diff += 1
            if set(a) != set(s):
                print(f"  [차이] {chunks[i].chunk_id} models={models}: Chroma만 {sorted(set(a) - set(s))[:3]} · "
                      f"Supabase만 {sorted(set(s) - set(a))[:3]}")
    if diff:
        problems.append(f"벡터 검색 Top-20이 Chroma와 다른 질문 {diff}/{len(picks)}개 (순서만 다르면 동점·근사 검색 차이)")
    print(f"  벡터 검색 대조: {len(picks) - diff}/{len(picks)} 동일 (Top-20 순서까지)")
    return problems


def query_parity(paths: list[str]) -> list[str]:
    """실제 질문으로 두 backend의 검색 결과(재정렬 전 A_vector·B_hybrid Top-20) 비교.

    질문 임베딩은 한 번만 받아 두 backend에 같이 쓴다. Supabase는 정확 검색, Chroma는 근사(HNSW)라
    유사도가 거의 같은 후보끼리 드물게 순서가 바뀔 수 있다 → 차이 문항은 목록으로 보여 준다.
    """
    from pathlib import Path

    from src.common import config
    from src.retrieval import base, runtime
    from src.retrieval.embedding import openai_embed_query

    questions = []
    for path in paths:
        questions += [q["question"] for q in json.loads(Path(path).read_text(encoding="utf-8")) if q.get("question")]
    memo: dict[str, list[float]] = {}

    def embed(texts: list[str]) -> list[list[float]]:
        new = [t for t in texts if t not in memo]
        if new:
            for t, v in zip(new, openai_embed_query(new), strict=True):
                memo[t] = v
        return [memo[t] for t in texts]

    def run(backend: str, method: str) -> dict[str, list[str]]:
        config.VECTOR_STORE["backend"] = backend
        runtime.reset()
        runtime.vector()._embed_fn = embed
        return {q: [c.chunk_id for c in base.retrieve_detailed(q, method=method).result.candidates] for q in questions}

    original = config.VECTOR_STORE["backend"]
    problems = []
    try:
        for method in ("A_vector", "B_hybrid"):
            a, s = run("chroma", method), run("supabase", method)
            same = [q for q in questions if a[q] == s[q]]
            top5 = [q for q in questions if a[q][:5] == s[q][:5]]
            print(f"  {method}: Top-20 동일 {len(same)}/{len(questions)} · Top-5 동일 {len(top5)}/{len(questions)}")
            for q in questions:
                if a[q][:5] != s[q][:5]:
                    print(f"    [Top-5 차이] {q[:50]} | Chroma {a[q][:5]} | Supabase {s[q][:5]}")
            if len(top5) != len(questions):
                problems.append(f"{method} Top-5가 다른 질문 {len(questions) - len(top5)}개 — S7 리허설 점수로 영향 확인")
    finally:
        config.VECTOR_STORE["backend"] = original
        runtime.reset()
    return problems


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    p = argparse.ArgumentParser(description="PC 색인 → Supabase (Vercel 서버용)")
    p.add_argument("--yes", action="store_true", help="확인 없이 올림")
    p.add_argument("--setup", action="store_true", help="스키마에 표·함수 만들기만 (처음 한 번)")
    p.add_argument("--verify", action="store_true", help="올리지 않고 DB가 PC 색인과 같은지만 확인")
    p.add_argument("--parity", action="append", default=[], metavar="QUESTIONS_JSON",
                   help="이 질문 파일로 Chroma vs Supabase 검색 비교 (여러 번 지정 가능, 질문 임베딩 API 사용)")
    args = p.parse_args(argv)
    try:
        if args.setup:
            print(f"[setup] 스키마 {db.schema()}에 표·함수 만들기")
            setup()
            return 0
        print(f"[0] 대상: Supabase 스키마 {db.schema()}")
        print("[1] PC 색인 검증")
        manifest, chunks, tokens, mat, chroma = local_index()
        print(f"  [OK] 청크 {len(chunks)}개 · fingerprint {manifest['fingerprint'][:12]} · 벡터 {mat.shape}")
        if not args.verify:
            cur = current_meta()
            print("[2] Supabase 현재 색인: " + (f"fingerprint {cur['fingerprint'][:12]} · {cur['chunks']}개 · "
                                             f"{cur['uploaded_at']:%Y-%m-%d %H:%M} 업로드 (PC {cur['uploaded_from']})"
                                             if cur else "없음"))
            if cur and cur["fingerprint"] == manifest["fingerprint"]:
                print("  같은 fingerprint가 이미 있어요. 다시 올려도 결과는 같아요.")
            if not args.yes and input("  교체할까요? 공식 평가 중이면 안 됩니다 [y/N] ").strip().lower() != "y":
                print("취소")
                return 1
            print("[3] 업로드 (한 트랜잭션)")
            upload(manifest, chunks, tokens, mat)
        print("[4] 확인 (DB에서 다시 읽어 대조)")
        problems = verify(chunks, tokens, mat, chroma)
        if args.parity:
            print("[5] 실제 질문 검색 비교 (Chroma vs Supabase)")
            # 경고만: Chroma(근사)와 정확 검색의 드문 순서 차이는 실패가 아니다. 판단은 S7 리허설 점수로
            for w in query_parity(args.parity):
                print(f"  [경고] {w}")
        if problems:
            for x in problems:
                print(f"  [실패] {x}")
            return 1
        print(f"[OK] Supabase 색인 = PC 색인 (청크 {len(chunks)}개 · fingerprint {manifest['fingerprint'][:12]})")
        if not args.verify:
            print("다음: Vercel 대시보드에서 Redeploy (떠 있던 함수도 새 색인을 읽게)")
        return 0
    except (RetrievalError, ValueError) as e:
        print(f"[실패] {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
