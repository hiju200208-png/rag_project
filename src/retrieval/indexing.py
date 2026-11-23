"""색인 만들기·검증 (BM25 + Vector). 입구: python -m src.data.build_index

만들기: chunks.jsonl → index/bm25.pkl + index/chroma/ + index/manifest.json
검증(--check): 다시 만들지 않고 저장된 색인을 실제로 불러와 청크 파일과 맞는지 확인 (읽기 전용, 파일을 쓰지 않음)

둘 다 문제가 있으면 RetrievalError → 종료 코드 1. 성공인 척하지 않는다 (PR #3 prepare_server가 이 종료 코드를 본다).

재색인 안전 장치 (운영 규칙: **Team Agent 서버가 켜져 있는 동안 build_index를 실행하지 않는다**)
1. 임베딩(API)을 먼저 모두 끝낸다. API가 실패하면 저장된 색인·manifest는 그대로다.
2. 저장 단계 시작 시 index/.build.lock을 만들고(이미 있으면 시작하지 않음) manifest를 지운다.
   → 저장 도중 실패하면 manifest가 없고 잠금이 남아, check()·warmup()·공식 실험이 모두 FAIL한다.
3. BM25 저장 → Chroma 재생성 → check() 통과 → manifest 기록 → 잠금 해제. manifest는 "검증을 통과한 색인"의 표시다.
4. 실패 후 잠금이 남으면 원인을 확인한 뒤 index/.build.lock을 지우고 다시 만든다 (자동으로 풀지 않는다).

한계: 이미 실행 중인 서버는 시작 때 읽은 BM25를 메모리에 들고 있지만 Chroma는 디스크를 직접 읽는다. 서버가 켜진 채
재색인하면 그 사이 질문이 RetrievalError가 될 수 있다. 서버 쪽이 잠금을 확인하려면 API 담당과 합의가 필요하다.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from src.common.config import BM25 as BM25_CONFIG
from src.common.config import CHUNKS_PATH, INDEX_DIR, VECTOR_STORE
from src.common.errors import RetrievalError
from src.retrieval.bm25 import BM25Index
from src.retrieval.corpus import ChunkStore, chunks_fingerprint, index_text
from src.retrieval.embedding import (
    EmbeddingCache,
    EmbedFn,
    embed_texts,
    model_name,
    openai_embed,
    openai_embed_query,
)
from src.retrieval.vector import VectorIndex

log = logging.getLogger(__name__)
MANIFEST_PATH = INDEX_DIR / "manifest.json"
LOCK_PATH = INDEX_DIR / ".build.lock"
# manifest 필드 → 허용 타입. git_commit은 git이 없는 PC에서 만든 경우 null일 수 있다.
MANIFEST_REQUIRED: dict[str, tuple[type, ...]] = {
    "fingerprint": (str,), "chunks": (int,), "embedding_model": (str,), "built_at": (str,),
    "git_commit": (str, type(None)), "bm25": (dict,),
}


def _acquire_lock(lock_path: Path) -> None:
    """원자적으로 잠금 파일을 만든다 (open 'x'). 이미 있으면 다른 생성이 진행 중이거나 이전 생성이 중간에 실패한 것."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(lock_path, "x", encoding="utf-8") as f:
            f.write(json.dumps({"pid": os.getpid(), "started_at": datetime.now(UTC).isoformat(timespec="seconds")}))
    except FileExistsError:
        raise RetrievalError(
            f"색인 생성 잠금이 있음: {lock_path} — 다른 build_index가 실행 중이거나 이전 생성이 중간에 실패했습니다. "
            "실행 중인 생성이 없는지 확인한 뒤 이 파일을 지우고 다시 실행하세요.") from None


def assert_not_building(lock_path: Path = LOCK_PATH) -> None:
    """읽기 전용 확인. 생성 중(또는 실패 후 잠금이 남은) 색인은 쓰지 않는다."""
    if lock_path.exists():
        raise RetrievalError(
            f"색인 생성 잠금이 있음 ({lock_path}): 색인 생성 중이거나 이전 생성이 실패한 상태라 색인을 쓸 수 없습니다. "
            "실행 중인 build_index가 없는지 확인한 뒤 이 파일을 지우고 build_index를 다시 실행하세요.")


def _git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True,
                              timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def build(*, chunks_path: Path = CHUNKS_PATH, bm25_path: Path = BM25_CONFIG["path"],
          vector_path: Path = VECTOR_STORE["path"], manifest_path: Path = MANIFEST_PATH,
          embed_fn: EmbedFn = openai_embed, cache: EmbeddingCache | None = None,
          lock_path: Path = LOCK_PATH) -> dict:
    t0 = time.perf_counter()
    assert_not_building(lock_path)  # 잠금이 있으면 API도 부르지 않고 바로 멈춘다
    store = ChunkStore.from_file(chunks_path)
    chunks = store.all()
    # 1) 저장 파일을 건드리기 전에 메모리에서 모두 준비 (API 실패·토큰화 실패 → 기존 색인 그대로)
    vectors, sent = embed_texts([index_text(c) for c in chunks], embed_fn=embed_fn, cache=cache)
    bm25 = BM25Index.build(chunks)
    # 2) 저장 단계: 잠금 → manifest 삭제 → BM25 → Chroma → 검증 → manifest → 잠금 해제
    _acquire_lock(lock_path)
    succeeded = False
    try:
        manifest_path.unlink(missing_ok=True)
        bm25.save(bm25_path)
        VectorIndex.build(chunks, path=vector_path, embed_fn=embed_fn, vectors=vectors)
        # 잠금은 이 함수가 들고 있고 manifest는 아직 없으므로(검증 통과 후 기록) 이 두 확인만 건너뛴다
        check(chunks_path=chunks_path, bm25_path=bm25_path, vector_path=vector_path, embed_fn=embed_fn,
              lock_path=None, manifest_path=None)
        manifest = {
            "fingerprint": chunks_fingerprint(chunks),
            "chunks": len(chunks),
            "by_document": {d: sum(c.document_id == d for c in chunks)
                            for d in sorted({c.document_id for c in chunks})},
            "embedding_model": model_name(),
            "embedded_now": sent,
            "bm25": {k: v for k, v in BM25_CONFIG.items() if k != "path"},
            "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "git_commit": _git_commit(),
            "build_seconds": round(time.perf_counter() - t0, 1),
        }
        tmp = manifest_path.with_name(manifest_path.name + ".tmp")
        tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(manifest_path)  # 검증을 통과한 뒤에만, 한 번에 바꿔 쓴다
        succeeded = True
    finally:
        if succeeded:
            lock_path.unlink(missing_ok=True)
        # 실패하면 잠금을 남긴다 → 사람이 원인 확인 후 지울 때까지 서버 시작·--check·공식 실험이 FAIL
    return manifest


def manifest_problems(manifest_path: Path, *, fingerprint: str, chunk_count: int) -> list[str]:
    """manifest가 '검증을 통과한 이 색인'을 가리키는지 확인한다 (읽기 전용). 문제 목록을 돌려준다.

    build()는 check() 통과 후에만 manifest를 쓰므로, manifest가 없거나·깨졌거나·다르면
    생성이 끝나지 않았거나 색인·청크·설정이 그 뒤에 바뀐 것이다.
    """
    if not manifest_path.exists():
        return [f"manifest 없음: {manifest_path} (build_index가 끝나지 않았거나 실패)"]
    try:
        m = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"manifest JSON 형식 오류: {manifest_path} ({e})"]
    if not isinstance(m, dict):
        return [f"manifest 형식 오류: JSON 객체가 아님 ({type(m).__name__})"]
    problems = []
    for key, types in MANIFEST_REQUIRED.items():
        if key not in m:
            problems.append(f"manifest 필수 필드 없음: {key}")
        elif isinstance(m[key], bool) or not isinstance(m[key], types):  # bool은 int로 취급하지 않음
            problems.append(f"manifest 필드 형식 오류: {key}={m[key]!r}")
    if problems:
        return problems
    if m["fingerprint"] != fingerprint:
        problems.append(f"manifest fingerprint {m['fingerprint'][:12]} != 현재 청크 {fingerprint[:12]}")
    if m["chunks"] != chunk_count:
        problems.append(f"manifest 청크 수 {m['chunks']} != 현재 청크 {chunk_count}")
    if m["embedding_model"] != model_name():
        problems.append(f"manifest 임베딩 모델 {m['embedding_model']} != 현재 설정 {model_name()}")
    for key in ("k1", "b", "use_section"):
        if m["bm25"].get(key) != BM25_CONFIG[key]:
            problems.append(f"manifest BM25 {key}={m['bm25'].get(key)} != 현재 설정 {BM25_CONFIG[key]}")
    return problems


def check(*, chunks_path: Path = CHUNKS_PATH, bm25_path: Path = BM25_CONFIG["path"],
          vector_path: Path = VECTOR_STORE["path"], embed_fn: EmbedFn = openai_embed_query,
          lock_path: Path | None = LOCK_PATH, manifest_path: Path | None = MANIFEST_PATH) -> dict:
    """저장된 색인을 불러와 청크 파일·현재 설정·manifest와 일치하는지, 실제로 검색되는지 본다.

    읽기 전용: 파일을 만들거나 바꾸지 않고 API도 부르지 않는다. 생성 잠금이 있으면 바로 FAIL.
    --check와 서버 warmup()은 manifest가 없거나 손상·불일치면 FAIL이다.
    lock_path=None·manifest_path=None은 build() 내부 검증(manifest 기록 전) 전용이다.
    """
    if lock_path is not None:
        assert_not_building(lock_path)
    store = ChunkStore.from_file(chunks_path)
    fp = chunks_fingerprint(store.all())
    problems = []
    if manifest_path is not None:
        problems += manifest_problems(manifest_path, fingerprint=fp, chunk_count=len(store))
    bm25 = BM25Index.load(bm25_path)
    vec = VectorIndex.load(vector_path, embed_fn=embed_fn)  # 임베딩 모델 불일치는 여기서 RetrievalError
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
