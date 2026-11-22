"""재색인 안전 장치 테스트 (PR #5 안정화 TASK 1). fixture 청크 + 가짜 임베딩, API 호출 없음."""
from __future__ import annotations

import hashlib
import json
import shutil

import pytest

from src.common.errors import RetrievalError
from src.retrieval import indexing
from src.retrieval.embedding import EmbeddingCache
from src.retrieval.indexing import build, check
from tests.test_vector_index import FIXTURE, FakeEmbed


@pytest.fixture()
def p(tmp_path):
    chunks = tmp_path / "chunks.jsonl"
    shutil.copy(FIXTURE, chunks)
    return {"chunks_path": chunks, "bm25_path": tmp_path / "bm25.pkl", "vector_path": tmp_path / "chroma",
            "manifest_path": tmp_path / "manifest.json", "lock_path": tmp_path / ".build.lock"}


def ck(p, **kw):
    return {k: v for k, v in p.items() if k != "manifest_path"} | kw


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(root):
    return {f.relative_to(root).as_posix(): sha(f) for f in sorted(root.rglob("*")) if f.is_file()}


def first_build(p, tmp_path):
    fake = FakeEmbed()
    build(**p, embed_fn=fake, cache=EmbeddingCache(tmp_path / "cache.npz"))
    return fake


class Boom(Exception):
    pass


def test_success_writes_manifest_and_releases_lock(p, tmp_path):
    fake = first_build(p, tmp_path)
    assert not p["lock_path"].exists()
    m = json.loads(p["manifest_path"].read_text(encoding="utf-8"))
    assert m["chunks"] == 20 and m["embedding_model"] == "text-embedding-3-small"
    assert check(**ck(p), embed_fn=fake)["chunks"] == 20


def test_embedding_failure_leaves_existing_index_untouched(p, tmp_path):
    """API가 실패하면 저장된 BM25·manifest를 건드리지 않고 잠금도 만들지 않는다."""
    fake = first_build(p, tmp_path)
    before = {k: sha(p[k]) for k in ("bm25_path", "manifest_path")}

    def failing(texts):
        raise RetrievalError("임베딩 API 실패: APITimeoutError")

    with pytest.raises(RetrievalError):
        build(**p, embed_fn=failing, cache=EmbeddingCache(tmp_path / "new_cache.npz"))  # 빈 캐시 → API 필요
    assert {k: sha(p[k]) for k in ("bm25_path", "manifest_path")} == before
    assert not p["lock_path"].exists()
    check(**ck(p), embed_fn=fake)  # 기존 색인 그대로 사용 가능


def test_failure_while_writing_keeps_lock_and_removes_manifest(p, tmp_path, monkeypatch):
    """저장 도중 실패하면 manifest가 없고 잠금이 남아, 검증·서버 시작이 모두 FAIL한다."""
    fake = first_build(p, tmp_path)

    def broken_vector_build(*a, **k):
        raise Boom("Chroma 쓰기 실패 흉내")

    monkeypatch.setattr(indexing.VectorIndex, "build", broken_vector_build)
    with pytest.raises(Boom):
        build(**p, embed_fn=fake, cache=EmbeddingCache(tmp_path / "cache.npz"))
    assert p["lock_path"].exists()
    assert not p["manifest_path"].exists()
    with pytest.raises(RetrievalError, match="생성 중이거나"):
        check(**ck(p), embed_fn=fake)


def test_failure_in_verification_keeps_lock(p, tmp_path, monkeypatch):
    fake = first_build(p, tmp_path)

    def failing_check(**k):
        raise RetrievalError("검증 실패 흉내")

    monkeypatch.setattr(indexing, "check", failing_check)
    with pytest.raises(RetrievalError):
        build(**p, embed_fn=fake, cache=EmbeddingCache(tmp_path / "cache.npz"))
    assert p["lock_path"].exists() and not p["manifest_path"].exists()


def test_existing_lock_blocks_build_before_any_api_call(p, tmp_path):
    p["lock_path"].write_text("{}", encoding="utf-8")
    spy = FakeEmbed()
    with pytest.raises(RetrievalError, match="잠금"):
        build(**p, embed_fn=spy, cache=EmbeddingCache(tmp_path / "cache.npz"))
    assert spy.calls == 0
    assert not p["bm25_path"].exists() and not p["manifest_path"].exists()


def test_manual_unlock_then_rebuild_succeeds(p, tmp_path, monkeypatch):
    fake = first_build(p, tmp_path)
    monkeypatch.setattr(indexing.VectorIndex, "build", lambda *a, **k: (_ for _ in ()).throw(Boom("x")))
    with pytest.raises(Boom):
        build(**p, embed_fn=fake, cache=EmbeddingCache(tmp_path / "cache.npz"))
    monkeypatch.undo()
    p["lock_path"].unlink()  # 운영자가 원인 확인 후 직접 지움
    build(**p, embed_fn=fake, cache=EmbeddingCache(tmp_path / "cache.npz"))
    assert not p["lock_path"].exists() and p["manifest_path"].exists()
    check(**ck(p), embed_fn=fake)


def test_check_is_read_only(p, tmp_path):
    """--check는 색인·manifest·잠금 어느 파일도 만들거나 바꾸지 않는다."""
    fake = first_build(p, tmp_path)
    before = snapshot(tmp_path)
    check(**ck(p), embed_fn=fake)
    check(**ck(p), embed_fn=fake)
    assert snapshot(tmp_path) == before
    assert not p["lock_path"].exists()


def test_lock_is_exclusive(tmp_path):
    lock = tmp_path / ".build.lock"
    indexing._acquire_lock(lock)
    data = json.loads(lock.read_text(encoding="utf-8"))
    assert "pid" in data and "started_at" in data
    with pytest.raises(RetrievalError):
        indexing._acquire_lock(lock)


def test_main_returns_1_when_locked(monkeypatch, tmp_path):
    lock = tmp_path / ".build.lock"
    lock.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(indexing, "LOCK_PATH", lock)
    monkeypatch.setattr(indexing.check, "__kwdefaults__", {**indexing.check.__kwdefaults__, "lock_path": lock})
    assert indexing.main(["--check"]) == 1
