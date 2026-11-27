"""Read-only manifest of the actual local runtime used by a preparation or health check."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from importlib import import_module
from pathlib import Path

from src.common import config
from src.data import structure_g03, structure_records
from src.data.verify_sources import sha256
from src.generation.sdk_options import generation_options
from src.retrieval import indexing, runtime
from src.retrieval.corpus import chunks_fingerprint, evidence_fingerprint
from src.retrieval.structure_loader import load_structure_bundle


def _git(*args: str) -> str | None:
    try:
        return subprocess.check_output(["git", *args], cwd=config.ROOT, text=True,
                                       stderr=subprocess.DEVNULL, timeout=5).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _settings(method: str, backend: str, prompt_hash: str) -> dict:
    base = config.RETRIEVAL[method].get("base", method)
    try:
        sdk_policy = {"state": "configured", "initial": generation_options(config.GENERATION, "initial"),
                      "followup": generation_options(config.GENERATION, "grounding_retry")}
    except ValueError:
        sdk_policy = {"state": "invalid_configuration"}
    return {
        "index": backend,
        "model": config.GENERATION["model"],
        "embedding_model": config.EMBEDDING["model"],
        "prompt_sha256": prompt_hash,
        "prompt_version": config.GENERATION["prompt_version"],
        "retrieval": {key: config.RETRIEVAL[key] for key in {method, base}},
        "generation": {key: val for key, val in config.GENERATION.items() if key != "models"},
        "generation_sdk_policy": sdk_policy,
        "embedding": {key: config.EMBEDDING[key] for key in ("query_timeout_s", "query_max_retries")},
        "cache": "answer_cache_off",
        "timeout_s": config.TIMEOUT_SECONDS,
        "retry_policy": {"http": list(config.RETRY_ON_HTTP), "connection": True, "max_retries": 1},
        "latency_scope": "runner_total",
        "currency": "USD",
    }


def snapshot() -> dict:
    """Verify local artifacts and the installed runtime. Supabase is held for a separate check."""
    issues = []
    git = _git("rev-parse", "HEAD")
    dirty = _git("status", "--porcelain", "--untracked-files=no")
    untracked = _git("ls-files", "--others", "--exclude-standard", "--directory")
    if not git or dirty is None or dirty:
        issues.append("git_dirty_or_unverified")
    generation = import_module("src.generation.answer")
    method = generation.AGENT_RETRIEVAL_CONFIG
    backend = runtime.backend()
    docs = {d["document_id"]: d for d in config.metadata()["documents"]}
    sources = {}
    for doc_id, doc in docs.items():
        path = config.ROOT / doc["local_file"]
        try:
            sources[doc_id] = sha256(path)
        except OSError:
            issues.append(f"pdf_unavailable:{doc_id}")
            continue
        if sources[doc_id] != doc["sha256"]:
            issues.append(f"pdf_mismatch:{doc_id}")
    prompt_path = config.PROMPT_DIR / f"answer_{config.GENERATION['prompt_version']}.txt"
    try:
        prompt_hash = hashlib.sha256(generation._prompt(config.GENERATION["prompt_version"]).encode()).hexdigest()
        # Text mode may normalize CRLF. Track disk bytes separately.
        disk_prompt_hash = sha256(prompt_path)
    except OSError:
        prompt_hash = disk_prompt_hash = None
        issues.append("prompt_unavailable")
    try:
        footnote_records_sha = sha256(structure_records.OUT_PATH)
    except OSError:
        footnote_records_sha = None
    data = {}
    structure = {"state": "unmeasured", "production_enabled": False}
    if backend != "chroma":
        issues.append("remote_index_unverified")
    else:
        try:
            checked = indexing.check()
            chunks = runtime.store().all()
            bm25, vector = runtime.bm25(), runtime.vector()
            corpus_fp = chunks_fingerprint(chunks)
            if (checked["fingerprint"] != corpus_fp or checked["chunks"] != len(chunks)
                    or bm25.fingerprint != corpus_fp or vector.fingerprint != corpus_fp
                    or len(bm25.chunk_ids) != len(chunks) or vector.count() != len(chunks)):
                issues.append("loaded_index_or_corpus_mismatch")
            index_doc = json.loads(indexing.MANIFEST_PATH.read_text(encoding="utf-8"))
            actual_counts = {}
            for chunk in chunks:
                actual_counts[chunk.document_id] = actual_counts.get(chunk.document_id, 0) + 1
            if index_doc.get("by_document") != actual_counts:
                issues.append("index_document_counts_mismatch")
            if index_doc["bm25"].get("tokenizer") != config.BM25["tokenizer"]:
                issues.append("index_tokenizer_mismatch")
            data = {"corpus_fingerprint": corpus_fp, "corpus_count": len(chunks),
                    "evidence_fingerprint": evidence_fingerprint(chunks, sources) if len(sources) == len(docs) else None,
                    "index_fingerprint": checked["fingerprint"], "index_sha256": sha256(indexing.MANIFEST_PATH),
                    "index_build_git": index_doc.get("git_commit")}
            if structure_g03.OUT_PATH.is_file():
                bundle = load_structure_bundle(structure_g03.OUT_PATH, config.CHUNKS_PATH, documents=docs)
                structure = {"state": bundle.state, "reason": bundle.reason,
                             "production_enabled": bundle.production_enabled, "sha256": sha256(structure_g03.OUT_PATH)}
                if bundle.state == "invalid":
                    issues.append("structure_bundle_invalid")
            else:
                issues.append("structure_bundle_unmeasured")
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            issues.append(f"index_check_failed:{type(exc).__name__}")
    settings = _settings(method, backend, prompt_hash)
    if settings["generation_sdk_policy"]["state"] == "invalid_configuration":
        issues.append("invalid_generation_sdk_options")
    from src.generation import claim_recovery, integration

    packing = integration.packing_requested()
    if packing:
        try:
            bundle = integration.load_bundle()
            settings["verified_context_loaded_fingerprint"] = bundle.fingerprint
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            issues.append(f"verified_context_invalid:{type(exc).__name__}")
    base = config.RETRIEVAL[method].get("base", method)
    if method == "C_rerank":
        from src.retrieval.rerank import load_prompt

        try:
            settings["rerank_prompt_sha256"] = hashlib.sha256(
                load_prompt(config.RETRIEVAL[method]["prompt_version"]).encode()).hexdigest()
        except OSError:
            issues.append("rerank_prompt_unavailable")
    return {
        "version": 1, "git_sha": git, "tracked_dirty": bool(dirty) if dirty is not None else None,
        "untracked_entries": len(untracked.splitlines()) if untracked is not None else None,
        "pdf_sha256": sources, **data,
        "structure": structure, "footnote_records_sha256": footnote_records_sha,
        "retrieval_config": method, "settings": settings,
        "prompt_file_sha256": disk_prompt_hash,
        "active": {"composed_reasoning": integration.enabled() and config.GENERATION.get("day4_composed_reasoning", False),
                   "source_scope": integration.enabled() and config.GENERATION.get("day4_source_scope", False),
                   "compact_verified": integration.enabled() and config.GENERATION.get("day4_compact_verified", False),
                   "packing": packing, "generation_dispatch": integration.enabled(),
                   "grounding_review": False, "atomic_review_shadow": integration.enabled(),
                   "scalar_claim_recovery": claim_recovery.enabled(),
                   "derived_reasoning": integration.enabled() and config.GENERATION.get("day4_derived_reasoning", False),
                   "condition_reasoning": integration.enabled() and config.GENERATION.get("day4_condition_reasoning", False),
                   "typed_tables": integration.enabled() and config.GENERATION.get("day4_typed_tables", False),
                   "local_lexical_coverage": integration.enabled() and config.GENERATION.get("day4_lexical_coverage", False),
                   "requirement_coverage": config.GENERATION.get("rev7_requirement_coverage") is True,
                   "shared_model_scope": config.GENERATION.get("rev7_shared_model_scope") is True,
                   "rerank": method == "C_rerank",
                   "query_decomposition": config.RETRIEVAL[base].get("query_decomposition", False),
                   "adaptive_retrieval": config.RETRIEVAL[base].get("adaptive_retrieval", False)},
        "issues": issues,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--questions", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    manifest = snapshot() | {"questions_sha256": sha256(args.questions)}
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(manifest, output, ensure_ascii=False, indent=2, sort_keys=True)
    print(json.dumps({"issues": manifest["issues"], "corpus_count": manifest.get("corpus_count"),
                      "retrieval_config": manifest["retrieval_config"]}))
    return 2 if manifest["issues"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
