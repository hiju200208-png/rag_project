"""Isolated, read-only-verifiable candidate index from precomputed vectors.

Never contacts an embedding provider, live database, or runtime cache. No live
switch, rollback mutation, or approval of a vector export is performed here.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np

from src.common import config
from src.common.schemas import Chunk
from src.retrieval.bm25 import BM25Index
from src.retrieval.corpus import chunks_fingerprint, evidence_fingerprint
from src.retrieval.remote_index import DIM
from src.retrieval.vector import VectorIndex, model_key


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _forbid(*args,**kwargs):
    raise RuntimeError("candidate index cannot call embedding API")


def _vectors(raw,count):
    v=np.asarray(raw,dtype="<f4")
    if v.shape!=(count,DIM) or not np.isfinite(v).all() or np.any(np.linalg.norm(v,axis=1)<=0):
        raise ValueError("invalid vector shape or values")
    return np.ascontiguousarray(v)


def _chunks(raw):
    rows=[Chunk.model_validate_json(l) for l in raw.splitlines()]
    if not rows or len({c.chunk_id for c in rows})!=len(rows):
        raise ValueError("empty or duplicate corpus")
    return rows


def _private(path):
    path=Path(path).resolve()
    # Refuse repo root and live data paths (including descendants).
    root=Path(config.ROOT).resolve()
    if path==root or root in path.parents or path in root.parents:
        raise ValueError("candidate index must be outside the repository")
    return path


def _read_vectors(index,rows):
    result=[]
    for start in range(0,len(rows),128):
        part=rows[start:start+128]
        got=index._col.get(ids=[c.chunk_id for c in part],include=["embeddings","metadatas"])
        by_id={cid:(v,m) for cid,v,m in zip(got["ids"],got["embeddings"],got["metadatas"],strict=True)}
        if set(by_id)!={c.chunk_id for c in part}:
            raise ValueError("vector IDs mismatch")
        for c in part:
            v,m=by_id[c.chunk_id]
            expected={"document_id":c.document_id,"pdf_page":c.pdf_page,
                      **{model_key(x):True for x in c.applicable_models}}
            if m!=expected:
                raise ValueError("vector metadata mismatch")
            result.append(v)
    return _vectors(result,len(rows))


def build_isolated_index(out, *, chunk_bytes, source_hashes, vectors,
                         vector_export, expected_export_sha256, candidate_commit):
    out=_private(out)
    if sha(vector_export)!=expected_export_sha256:
        raise ValueError("independent vector export digest mismatch")
    rows=_chunks(chunk_bytes)
    v=_vectors(vectors,len(rows))
    fp=chunks_fingerprint(rows)
    manifest=json.loads(vector_export)
    if (set(source_hashes)!={c.document_id for c in rows}
            or manifest.get("corpus_sha256")!=sha(chunk_bytes)
            or manifest.get("corpus_fingerprint")!=fp
            or manifest.get("evidence_fingerprint")!=evidence_fingerprint(rows,source_hashes)
            or manifest.get("chunk_ids")!=[c.chunk_id for c in rows]
            or manifest.get("embedding_model")!=config.EMBEDDING["model"]
            or manifest.get("vector_sha256")!=sha(v.tobytes())
            or manifest.get("purpose") not in {"synthetic","reviewed_export"}):
        raise ValueError("vector export does not bind to candidate corpus")
    if not isinstance(candidate_commit,str) or len(candidate_commit)!=40 or any(x not in "0123456789abcdef" for x in candidate_commit):
        raise ValueError("full candidate commit required")
    out.mkdir(parents=True,exist_ok=False)
    # An interrupted build has no manifest and is never selectable.
    (out/"chunks.candidate.jsonl").write_bytes(chunk_bytes)
    bm=BM25Index.build(rows)
    bm.save(out/"bm25.pkl")
    vi,sent=VectorIndex.build(rows,path=out/"chroma",vectors=v,embed_fn=_forbid)
    if sent!=0 or vi.count()!=len(rows) or not np.array_equal(_read_vectors(vi,rows),v):
        raise ValueError("candidate index contents mismatch")
    result={"schema":"day5-isolated-runtime-v1","production_enabled":False,
            "state":"candidate_only","purpose":manifest["purpose"],"git_sha":candidate_commit,
            "chunks":len(rows),"source_hashes":dict(source_hashes),
            "chunks_sha256":sha(chunk_bytes),"corpus_fingerprint":fp,
            "evidence_fingerprint":evidence_fingerprint(rows,source_hashes),
            "bm25_sha256":sha((out/"bm25.pkl").read_bytes()),
            "vector_sha256":sha(v.tobytes()),"vector_export_sha256":expected_export_sha256,
            "embedding_model":config.EMBEDDING["model"],"backend":"chroma","api_embeddings":0}
    (out/"manifest.json").write_text(json.dumps(result,sort_keys=True),encoding="utf-8")
    return result


def verify_isolated_index(path, *, expected_manifest_sha256):
    path=_private(path)
    raw=(path/"manifest.json").read_bytes()
    if sha(raw)!=expected_manifest_sha256:
        raise ValueError("candidate manifest pin mismatch")
    m=json.loads(raw)
    chunks=(path/"chunks.candidate.jsonl").read_bytes()
    rows=_chunks(chunks)
    if (m["schema"]!="day5-isolated-runtime-v1" or m["production_enabled"] is not False
            or m["state"]!="candidate_only" or m["backend"]!="chroma" or m["api_embeddings"]!=0
            or m["embedding_model"]!=config.EMBEDDING["model"]
            or m["chunks"]!=len(rows) or m["chunks_sha256"]!=sha(chunks)
            or m["corpus_fingerprint"]!=chunks_fingerprint(rows)
            or m["evidence_fingerprint"]!=evidence_fingerprint(rows,m["source_hashes"])
            or m["bm25_sha256"]!=sha((path/"bm25.pkl").read_bytes())):
        raise ValueError("candidate artifact mismatch")
    bm=BM25Index.load(path/"bm25.pkl")
    vi=VectorIndex.load(path/"chroma",embed_fn=_forbid)
    if (bm.fingerprint!=m["corpus_fingerprint"] or bm.chunk_ids!=[c.chunk_id for c in rows]
            or vi.fingerprint!=m["corpus_fingerprint"] or vi.count()!=len(rows)
            or sha(_read_vectors(vi,rows).tobytes())!=m["vector_sha256"]):
        raise ValueError("loaded candidate index mismatch")
    return m


def rollback_candidate(previous_path, *, previous_manifest_sha256):
    """Verify a prior candidate without modifying or switching any live pointer."""
    m=verify_isolated_index(previous_path,expected_manifest_sha256=previous_manifest_sha256)
    return {"state":"verified_previous_candidate","git_sha":m["git_sha"],
            "corpus_fingerprint":m["corpus_fingerprint"],"production_enabled":False}


def day5_candidate_preflight(path: Path, *, expected_manifest_sha256: str, allowed_docs: list[str]) -> dict:
    """Read-only candidate diagnostic; never authorizes actual API evaluation."""
    try:
        m=verify_isolated_index(path,expected_manifest_sha256=expected_manifest_sha256)
        if not allowed_docs or set(m["source_hashes"])!=set(allowed_docs):
            return {"state":"blocked","reason":"allowed_document_set_mismatch","may_invoke":False}
        return {"state":"candidate_verified","reason":"actual_runtime_and_team_approval_required",
                "git_sha":m["git_sha"],"corpus_fingerprint":m["corpus_fingerprint"],
                "may_invoke":False}
    except (OSError,ValueError,RuntimeError,KeyError,TypeError) as exc:
        return {"state":"blocked","reason":type(exc).__name__,"may_invoke":False}
