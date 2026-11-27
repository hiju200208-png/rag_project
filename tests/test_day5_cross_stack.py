"""Cross-stack synthetic check: private candidate -> actual scoped search.
No approved facts, paid embeddings, real data, production activation or API call.
"""
import numpy as np
import pytest

from src.data.day5_candidate_chunks import build_candidate
from src.retrieval.bm25 import BM25Index
from src.retrieval.corpus import ChunkStore, load_chunks
from src.retrieval.remote_index import DIM
from src.retrieval.source_query import analyze_sources
from src.retrieval.source_search import search_requirement_with
from src.retrieval.source_consumer import prepare_source_consumer_candidate
from src.retrieval.structure_loader import Bundle
from src.retrieval.vector import VectorIndex
from test_day5_candidate_chunks import scenario, enc

BRO = "BRO-LASER-L2805"
MODEL = "MFC-L2805DW"


@pytest.fixture
def cross_stack(scenario, tmp_path):
    draft, ledger, args = scenario
    raw, sidecar = build_candidate(enc(draft), enc(ledger), **args)
    path = tmp_path / "chunks.candidate.jsonl"
    path.write_bytes(raw)
    chunks = load_chunks(path)
    store = ChunkStore(chunks)
    bm25 = BM25Index.build(chunks)
    q = np.zeros(DIM, dtype=np.float32)
    q[0] = 1
    def forbid(*_a, **_kw):
        pytest.fail("paid embedding forbidden")
    vectors = np.stack([q for _ in chunks])
    vec, sent = VectorIndex.build(chunks, path=tmp_path / "chroma", vectors=vectors, embed_fn=forbid)
    assert sent == 0
    catalog = [d | {"kind": "qsg"} if d["document_id"].startswith("QSG-") else d
               for d in args["draft_catalog"]["documents"]]
    analysis = analyze_sources(f"{MODEL} 브로슈어 기준 인쇄 속도", documents=catalog)
    assert not analysis.reasons
    assert len(analysis.requirements) == 1
    return sidecar, store, bm25, vec, q, analysis


def test_candidate_export_to_actual_scoped_hybrid(cross_stack):
    sidecar, store, bm25, vec, q, a = cross_stack
    assert not sidecar["semantic_approval"]
    assert sidecar["append_only"]["existing_unchanged"] == 4
    result = search_requirement_with(a.requirements[0], ready_document_ids=[BRO],
        store=store, bm25=bm25, vector=vec, embed=lambda _: q, k=1)
    assert result.state == "candidates"
    c = store.get(result.hits[0][0])
    assert (c.document_id, c.applicable_models, c.pdf_page) == (BRO, [MODEL], 5)
    assert result.hits[0][0] in {x["anchor_chunk_id"] for x in sidecar["atom_bindings"]}
    assert not any(x["verified"] for x in sidecar["atom_bindings"])


def test_unready_candidate_and_unverified_bundle_never_approve(cross_stack):
    _, store, bm25, vec, q, a = cross_stack
    result = search_requirement_with(a.requirements[0], ready_document_ids=[],
        store=store, bm25=bm25, vector=vec, embed=lambda _: pytest.fail("unready search"), k=1)
    assert result.state == "not_ready" and not result.hits
    out = prepare_source_consumer_candidate(a, bindings={},
        bundle=Bundle(state="disabled", reason="no independent verified bundle"),
        store=store, ready_document_ids=[], bm25=bm25, vector=vec,
        embed=lambda _: pytest.fail("unverified evidence must not embed"), max_chunks=5)
    assert not out.production_enabled and not out.chunks
    assert all(e.state != "complete" for e in out.context)
