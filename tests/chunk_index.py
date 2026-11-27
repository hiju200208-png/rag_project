"""In-memory retrieval dependencies for generation tests with synthetic evidence."""

from src.retrieval import runtime
from src.retrieval.bm25 import BM25Index
from src.retrieval.corpus import ChunkStore


def patch_chunk_index(monkeypatch, chunks):
    store = ChunkStore(chunks)
    monkeypatch.setattr(runtime, "store", lambda: store)
    monkeypatch.setattr(runtime, "bm25", lambda: BM25Index.build(chunks))
