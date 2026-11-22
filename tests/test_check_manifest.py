"""check()·warmup()의 manifest 검증 테스트 (PR #5 P1). fixture 청크 + 가짜 임베딩, API 호출 없음."""
from __future__ import annotations

import hashlib
import json
import shutil

import pytest

from src.common import config
from src.common.errors import RetrievalError
from src.retrieval import indexing, runtime
from src.retrieval.embedding import EmbeddingCache
from src.retrieval.indexing import build, check
from tests.test_vector_index import FIXTURE, FakeEmbed


@pytest.fixture()
def built(tmp_path):
    chunks = tmp_path / "chunks.jsonl"
    shutil.copy(FIXTURE, chunks)
    p = {"chunks_path": chunks, "bm25_path": tmp_path / "bm25.pkl", "vector_path": tmp_path / "chroma",
         "manifest_path": tmp_path / "manifest.json", "lock_path": tmp_path / ".build.lock"}
    fake = FakeEmbed()
    build(**p, embed_fn=fake, cache=EmbeddingCache(tmp_path / "cache.npz"))
    return p, fake


def manifest(p):
    return json.loads(p["manifest_path"].read_text(encoding="utf-8"))


def rewrite(p, data):
    p["manifest_path"].write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def snapshot(root):
    return {f.relative_to(root).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted(root.rglob("*")) if f.is_file()}


def test_valid_manifest_passes(built):
    p, fake = built
    assert check(**p, embed_fn=fake)["chunks"] == 20


def test_missing_manifest_fails(built):
    p, fake = built
    p["manifest_path"].unlink()
    with pytest.raises(RetrievalError, match="manifest 없음"):
        check(**p, embed_fn=fake)
    assert not p["manifest_path"].exists()  # 읽기 전용: 다시 만들지 않음


@pytest.mark.parametrize(("raw", "msg"), [("{", "JSON 형식 오류"), ("", "JSON 형식 오류"),
                                         ("[]", "객체가 아님"), ("null", "객체가 아님")])
def test_broken_manifest_fails(built, raw, msg):
    p, fake = built
    rewrite(p, raw)
    with pytest.raises(RetrievalError, match=msg):
        check(**p, embed_fn=fake)


@pytest.mark.parametrize("field", list(indexing.MANIFEST_REQUIRED))
def test_missing_field_fails(built, field):
    p, fake = built
    rewrite(p, {k: v for k, v in manifest(p).items() if k != field})
    with pytest.raises(RetrievalError, match=f"필수 필드 없음: {field}"):
        check(**p, embed_fn=fake)


@pytest.mark.parametrize(("field", "bad"), [("chunks", "20"), ("chunks", True), ("fingerprint", 0),
                                            ("bm25", []), ("built_at", None)])
def test_wrong_field_type_fails(built, field, bad):
    p, fake = built
    rewrite(p, manifest(p) | {field: bad})
    with pytest.raises(RetrievalError, match=f"필드 형식 오류: {field}"):
        check(**p, embed_fn=fake)


@pytest.mark.parametrize(("change", "msg"), [
    ({"fingerprint": "0" * 64}, "fingerprint"),
    ({"chunks": 19}, "청크 수"),
    ({"embedding_model": "text-embedding-3-large"}, "임베딩 모델"),
])
def test_manifest_mismatch_fails(built, change, msg):
    p, fake = built
    rewrite(p, manifest(p) | change)
    with pytest.raises(RetrievalError, match=msg):
        check(**p, embed_fn=fake)


def test_manifest_bm25_settings_mismatch_fails(built):
    p, fake = built
    m = manifest(p)
    rewrite(p, m | {"bm25": m["bm25"] | {"k1": 9.9}})
    with pytest.raises(RetrievalError, match="manifest BM25 k1"):
        check(**p, embed_fn=fake)


def test_git_commit_null_is_ok(built):
    p, fake = built
    rewrite(p, manifest(p) | {"git_commit": None})
    check(**p, embed_fn=fake)


def test_check_stays_read_only_on_failure(built, tmp_path):
    p, fake = built
    rewrite(p, "{")
    before = snapshot(tmp_path)
    with pytest.raises(RetrievalError):
        check(**p, embed_fn=fake)
    assert snapshot(tmp_path) == before


def test_build_internal_check_skips_manifest(built, tmp_path):
    """build()는 manifest를 쓰기 전에 검증하므로, 기존 manifest가 없어도 다시 만들 수 있어야 한다."""
    p, fake = built
    p["manifest_path"].unlink()
    build(**p, embed_fn=fake, cache=EmbeddingCache(tmp_path / "cache.npz"))
    assert p["manifest_path"].exists()
    check(**p, embed_fn=fake)


def _point_defaults_to(monkeypatch, p, fake):
    """check()의 기본 경로를 임시 폴더로 바꿔 warmup()/main()이 실제 index/를 보지 않게 한다."""
    monkeypatch.setattr(indexing.check, "__kwdefaults__", {**indexing.check.__kwdefaults__, **p, "embed_fn": fake})


def test_warmup_fails_without_manifest(built, monkeypatch):
    p, fake = built
    _point_defaults_to(monkeypatch, p, fake)
    p["manifest_path"].unlink()
    runtime.reset()
    with pytest.raises(RetrievalError, match="manifest 없음"):
        runtime.warmup()


def test_warmup_fails_with_broken_manifest(built, monkeypatch):
    p, fake = built
    _point_defaults_to(monkeypatch, p, fake)
    rewrite(p, "not json")
    runtime.reset()
    with pytest.raises(RetrievalError, match="JSON 형식 오류"):
        runtime.warmup()


@pytest.mark.parametrize("state", ["ok", "missing", "broken"])
def test_main_check_exit_code(built, monkeypatch, state):
    p, fake = built
    _point_defaults_to(monkeypatch, p, fake)
    if state == "missing":
        p["manifest_path"].unlink()
    elif state == "broken":
        rewrite(p, "{")
    assert indexing.main(["--check"]) == (0 if state == "ok" else 1)


def test_bm25_config_change_reported_from_manifest_too(built, monkeypatch):
    p, fake = built
    monkeypatch.setitem(config.BM25, "b", 0.5)
    with pytest.raises(RetrievalError) as e:
        check(**p, embed_fn=fake)
    assert "manifest BM25 b" in str(e.value) and "BM25 b 색인" in str(e.value)
