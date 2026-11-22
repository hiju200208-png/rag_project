"""색인 만들기·검증 (BM25 + Vector). 입구: python -m src.data.build_index

만들기: chunks.jsonl → index/bm25.pkl + index/chroma/ + index/manifest.json
검증(--check): 다시 만들지 않고 저장된 색인을 실제로 불러와 청크 파일과 맞는지 확인

둘 다 문제가 있으면 RetrievalError → 종료 코드 1. 성공인 척하지 않는다 (PR #3 prepare_server가 이 종료 코드를 본다).
"""
from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from src.common.config import BM25 as BM25_CONFIG
from src.common.config import CHUNKS_PATH, INDEX_DIR, VECTOR_STORE
from src.common.errors import RetrievalError
from src.retrieval.bm25 import BM25Index
from src.retrieval.corpus import ChunkStore, chunks_fingerprint
from src.retrieval.embedding import EmbeddingCache, EmbedFn, model_name, openai_embed, openai_embed_query
from src.retrieval.vector import VectorIndex

log = logging.getLogger(__name__)
MANIFEST_PATH = INDEX_DIR / "manifest.json"


def _git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True,
                              timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def build(*, chunks_path: Path = CHUNKS_PATH, bm25_path: Path = BM25_CONFIG["path"],
          vector_path: Path = VECTOR_STORE["path"], manifest_path: Path = MANIFEST_PATH,
          embed_fn: EmbedFn = openai_embed, cache: EmbeddingCache | None = None) -> dict:
    t0 = time.perf_counter()
    store = ChunkStore.from_file(chunks_path)
    chunks = store.all()
    BM25Index.build(chunks).save(bm25_path)
    _, sent = VectorIndex.build(chunks, path=vector_path, embed_fn=embed_fn, cache=cache)
    manifest = {
        "fingerprint": chunks_fingerprint(chunks),
        "chunks": len(chunks),
        "by_document": {d: sum(c.document_id == d for c in chunks) for d in sorted({c.document_id for c in chunks})},
        "embedding_model": model_name(),
        "embedded_now": sent,
        "bm25": {k: v for k, v in BM25_CONFIG.items() if k != "path"},
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_commit": _git_commit(),
        "build_seconds": round(time.perf_counter() - t0, 1),
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    check(chunks_path=chunks_path, bm25_path=bm25_path, vector_path=vector_path, embed_fn=embed_fn)
    return manifest


def check(*, chunks_path: Path = CHUNKS_PATH, bm25_path: Path = BM25_CONFIG["path"],
          vector_path: Path = VECTOR_STORE["path"], embed_fn: EmbedFn = openai_embed_query) -> dict:
    """저장된 색인을 불러와 청크 파일·현재 설정과 일치하는지, 실제로 검색되는지 본다. API는 부르지 않는다."""
    store = ChunkStore.from_file(chunks_path)
    fp = chunks_fingerprint(store.all())
    bm25 = BM25Index.load(bm25_path)
    vec = VectorIndex.load(vector_path, embed_fn=embed_fn)  # 임베딩 모델 불일치는 여기서 RetrievalError
    problems = []
    for key in ("k1", "b", "use_section"):  # 설정을 바꾸고 색인을 다시 안 만든 경우
        saved, now = getattr(bm25, key), BM25_CONFIG[key]
        if saved != now:
            problems.append(f"BM25 {key} 색인={saved} / 현재 설정={now}")
    if bm25.fingerprint != fp:
        problems.append("BM25 색인이 현재 chunks.jsonl과 다름")
    if vec.fingerprint != fp:
        problems.append("벡터 색인이 현재 chunks.jsonl과 다름")
    if len(bm25.chunk_ids) != len(store):
        problems.append(f"BM25 문서 수 {len(bm25.chunk_ids)} != 청크 {len(store)}")
    if vec.count() != len(store):
        problems.append(f"벡터 문서 수 {vec.count()} != 청크 {len(store)}")
    missing = [i for i in bm25.chunk_ids if i not in store]
    if missing:
        problems.append(f"청크 파일에 없는 색인 ID {len(missing)}개 (예: {missing[0]})")
    if not problems:  # 실제 검색 확인 (API 없이)
        sample = store.all()[0]
        if not bm25.search(sample.text, k=5):
            problems.append(f"BM25 검색 결과 없음 (청크 {sample.chunk_id} 본문으로 검색)")
        try:
            vec.self_check()
        except RetrievalError as e:
            problems.append(str(e))
    if problems:
        raise RetrievalError("색인 검증 실패: " + "; ".join(problems) + " → python -m src.data.build_index 재실행")
    return {"chunks": len(store), "fingerprint": fp}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="BM25 + Vector 색인 만들기/검증")
    p.add_argument("--check", action="store_true", help="다시 만들지 않고 저장된 색인만 검증")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # 배치마다 찍히는 HTTP 줄 숨김
    try:
        if args.check:
            r = check()
            print(f"[OK] 색인 검증: 청크 {r['chunks']}개, fingerprint {r['fingerprint'][:12]}")
        else:
            m = build()
            print(f"[OK] 색인 생성: 청크 {m['chunks']}개 {m['by_document']}, 새로 임베딩 {m['embedded_now']}개,"
                  f" {m['build_seconds']}초 → {INDEX_DIR}")
        return 0
    except (RetrievalError, ValueError) as e:
        print(f"[실패] {e}", file=sys.stderr)
        return 1
