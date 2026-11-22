"""Vector(Chroma)·임베딩 캐시·build_index 검증 테스트. 가짜 임베딩 함수를 써서 API를 부르지 않는다 (비용 0)."""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import numpy as np
import pytest

from src.common import config
from src.common.errors import RetrievalError
from src.retrieval import embedding
from src.retrieval.embedding import EmbeddingCache, embed_texts
from src.retrieval.indexing import build, check
from src.retrieval.tokenizer import tokenize
from src.retrieval.vector import VectorIndex, where_for_models

FIXTURE = Path(__file__).parent / "fixtures" / "chunks_fixture.jsonl"
DIM = 64


class FakeEmbed:
    """토큰을 해시해 64차원에 뿌린 벡터. 단어가 겹치면 가까워진다. 호출 횟수를 센다."""

    def __init__(self):
        self.calls = 0
        self.texts = 0

    def __call__(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        self.texts += len(texts)
        out = []
        for t in texts:
            v = np.zeros(DIM, dtype=np.float32)
            for tok in tokenize(t) or ["_"]:
                v[int(hashlib.md5(tok.encode()).hexdigest(), 16) % DIM] += 1
            out.append((v / np.linalg.norm(v)).tolist())
        return out


@pytest.fixture()
def paths(tmp_path):
    chunks = tmp_path / "chunks.jsonl"
    shutil.copy(FIXTURE, chunks)
    return {"chunks_path": chunks, "bm25_path": tmp_path / "bm25.pkl", "vector_path": tmp_path / "chroma",
            "manifest_path": tmp_path / "manifest.json", "lock_path": tmp_path / ".build.lock"}


@pytest.fixture()
def built(paths, tmp_path):
    fake = FakeEmbed()
    manifest = build(**paths, embed_fn=fake, cache=EmbeddingCache(tmp_path / "cache.npz"))
    return paths, fake, manifest


def test_build_writes_everything_and_checks(built):
    paths, fake, m = built
    assert m["chunks"] == 20 and m["embedded_now"] == 20
    assert m["embedding_model"] == "text-embedding-3-small"
    assert paths["bm25_path"].exists() and paths["vector_path"].exists() and paths["manifest_path"].exists()
    kw = {k: v for k, v in paths.items() if k != "manifest_path"}
    assert check(**kw, embed_fn=fake)["chunks"] == 20


def test_hash_ids_survive_reload_and_filter(built):
    paths, fake, _ = built
    vec = VectorIndex.load(paths["vector_path"], embed_fn=fake)  # 새 클라이언트로 다시 열기
    hits = vec.search("MFC-L2885DW 자동 양면 송신", k=5, models=["MFC-L2885DW"])
    assert hits[0][0] == "MAN-LASER-CVL2508#p625#01"
    hits_2805 = vec.search("MFC-L2805DW 자동 양면 송신", k=20, models=["MFC-L2805DW"])
    assert "MAN-LASER-CVL2508#p625#01" not in [i for i, _ in hits_2805]


def test_comparison_filter_returns_both_models(built):
    paths, fake, _ = built
    vec = VectorIndex.load(paths["vector_path"], embed_fn=fake)
    ids = [i for i, _ in vec.search("LCD 화면", k=20, models=["MFC-L2805DW", "MFC-L2885DW"])]
    assert "MAN-LASER-CVL2508#p622#03" in ids and "MAN-LASER-CVL2508#p622#04" in ids
    assert all(i.startswith("MAN-LASER") for i in ids)


def test_scores_sorted_and_k(built):
    paths, fake, _ = built
    hits = VectorIndex.load(paths["vector_path"], embed_fn=fake).search("용지 걸림", k=3)
    assert len(hits) == 3 and [s for _, s in hits] == sorted([s for _, s in hits], reverse=True)


def test_rebuild_uses_cache_and_no_duplicates(built, tmp_path):
    paths, _, _ = built
    fake2 = FakeEmbed()
    m = build(**paths, embed_fn=fake2, cache=EmbeddingCache(tmp_path / "cache.npz"))
    assert fake2.texts == 0 and m["embedded_now"] == 0  # 같은 청크면 API 0회
    assert VectorIndex.load(paths["vector_path"], embed_fn=fake2).count() == 20  # 재색인해도 20개 그대로


def test_check_fails_when_chunks_changed(built):
    paths, fake, _ = built
    lines = paths["chunks_path"].read_text(encoding="utf-8").splitlines()
    paths["chunks_path"].write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    kw = {k: v for k, v in paths.items() if k != "manifest_path"}
    with pytest.raises(RetrievalError, match="다름"):
        check(**kw, embed_fn=fake)


@pytest.mark.parametrize(("key", "value"), [("k1", 2.0), ("b", 0.5), ("use_section", False)])
def test_check_fails_when_bm25_config_changed(built, monkeypatch, key, value):
    """설정만 바꾸고 색인을 다시 안 만들면 --check가 FAIL이어야 한다 (PR #5 리뷰 P0-2)."""
    paths, fake, _ = built
    monkeypatch.setitem(config.BM25, key, value)
    kw = {k: v for k, v in paths.items() if k != "manifest_path"}
    with pytest.raises(RetrievalError, match=key):
        check(**kw, embed_fn=fake)


def test_vector_self_check(built):
    paths, fake, _ = built
    VectorIndex.load(paths["vector_path"], embed_fn=fake).self_check()  # 예외 없음


def test_check_does_not_call_embedding_api(built):
    paths, _, _ = built
    spy = FakeEmbed()
    kw = {k: v for k, v in paths.items() if k != "manifest_path"}
    check(**kw, embed_fn=spy)
    assert spy.calls == 0


def test_check_fails_without_index(paths):
    kw = {k: v for k, v in paths.items() if k != "manifest_path"}
    with pytest.raises(RetrievalError):
        check(**kw, embed_fn=FakeEmbed())


def test_cache_dedupes_same_text(tmp_path):
    fake = FakeEmbed()
    m, sent = embed_texts(["가", "나", "가"], embed_fn=fake, cache=EmbeddingCache(tmp_path / "c.npz"), batch_size=2)
    assert sent == 2 and m.shape == (3, DIM) and np.allclose(m[0], m[2])


def test_broken_cache_is_ignored(tmp_path):
    p = tmp_path / "c.npz"
    p.write_bytes(b"broken")
    assert len(EmbeddingCache(p)) == 0


def test_embedding_count_mismatch_is_error(tmp_path):
    with pytest.raises(RetrievalError):
        embed_texts(["a", "b"], embed_fn=lambda ts: [[0.0]], cache=EmbeddingCache(tmp_path / "c.npz"))


def test_non_official_model_rejected(monkeypatch):
    monkeypatch.setitem(config.EMBEDDING, "model", "text-embedding-3-large")
    with pytest.raises(RetrievalError, match="공식"):
        embedding.model_name()


def test_where_clause():
    assert where_for_models(None) is None
    assert where_for_models(["A"]) == {"m_A": True}
    assert where_for_models(["A", "B"]) == {"$or": [{"m_A": True}, {"m_B": True}]}
