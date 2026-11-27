"""Connect independently approved artifacts to the real generation renderer, offline.

This is a pre-dispatch rehearsal, not answer() or /agent/invoke. The caller
supplies query vectors explicitly; there are no implicit provider calls.
"""
from pathlib import Path

from src.common.config import GENERATION
from src.generation.answer import _context, _prompt
from src.ops.day5_candidate_runtime import verify_isolated_index, _chunks, _forbid
from src.data.day5_review_package import verify_review_package
from src.retrieval.bm25 import BM25Index
from src.retrieval.corpus import ChunkStore
from src.retrieval.vector import VectorIndex
from src.retrieval.source_query import analyze_independent_sources
from src.retrieval.source_reviewed_registry import resolve_reviewed_bindings
from src.retrieval.source_consumer import prepare_source_consumer_candidate
from src.retrieval.source_generation_packet import prepare_generation_packet, verify_generation_packet


def render_reviewed_packet(candidate, question, *, estimate_tokens, max_prompt_tokens, max_citations=5):
    """Use generation owner's actual context and base prompt, not a surrogate."""
    models=list(candidate.analysis.legacy.requested_models)
    def render_prompt(context):
        return _prompt(GENERATION["prompt_version"]).format(
            models=", ".join(models) if models else "질문에 명시되지 않음",
            question=question,context=context)
    packet=prepare_generation_packet(candidate,render_context=_context,
        render_prompt=render_prompt,estimate_tokens=estimate_tokens,
        max_prompt_tokens=max_prompt_tokens,max_citations=max_citations)
    p=packet.prepared
    verify_generation_packet(packet,chunks=p.candidate.chunks,rendered_context=p.rendered_context,
        rendered_prompt=p.rendered_prompt,requirements_json=packet.requirements_json)
    return packet


def prepare_reviewed_rehearsal(question, *, index_path, index_manifest_sha256,
        approval_manifest_sha256, manifest_raw, bindings_raw, draft_raw, reviewed_raw,
        registry_raw, catalog, embed, estimate_tokens, max_prompt_tokens, max_chunks=8, k=20):
    """Fail closed on index/approval mismatch, then exercise actual scoped search.

    The index is independently pinned and physically verified. The caller must
    supply an independently authorized semantic package and locally provided
    embedding callback. This path never dispatches generation or enables runtime.
    """
    path=Path(index_path).resolve()
    m=verify_isolated_index(path,expected_manifest_sha256=index_manifest_sha256)
    raw=(path/"chunks.candidate.jsonl").read_bytes()
    bundle,pin,registry_sha=verify_review_package(manifest_raw=manifest_raw,
        expected_manifest_sha256=approval_manifest_sha256,chunk_bytes=raw,
        bindings_raw=bindings_raw,draft_raw=draft_raw,reviewed_raw=reviewed_raw,
        registry_raw=registry_raw,catalog=catalog)
    if m["source_hashes"]!=dict(pin.source_hashes) or m["corpus_fingerprint"]!=bundle.corpus_fingerprint:
        raise ValueError("approved bundle and physical index mismatch")
    store=ChunkStore(_chunks(raw))
    analysis=analyze_independent_sources(question,documents=catalog["documents"])
    if analysis.legacy_passthrough:
        raise ValueError("legacy query requires separate verified baseline path")
    bindings=resolve_reviewed_bindings(analysis,registry_raw,expected_sha256=registry_sha,
        bundle=bundle,store=store,pin=pin)
    candidate=prepare_source_consumer_candidate(analysis,bindings=bindings,bundle=bundle,
        store=store,ready_document_ids=tuple(m["source_hashes"]),
        bm25=BM25Index.load(path/"bm25.pkl"),vector=VectorIndex.load(path/"chroma",embed_fn=_forbid),
        embed=embed,max_chunks=max_chunks,k=k,pin=pin)
    return render_reviewed_packet(candidate,question,estimate_tokens=estimate_tokens,
        max_prompt_tokens=max_prompt_tokens)
