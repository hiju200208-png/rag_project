"""Replay the scoped Context policy on existing local ranked IDs, without paid calls.

Input JSONL rows: question, ranked_ids (or retrieved_chunk_ids),
optional case_id, context_limit, required_chunk_ids, required_text_fragments.
Use independently source-reviewed local cases; never commit the input or output.
This isolates ContextSelection, not subsequent generation, compression or scoring.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.common import config, usage_audit
from src.common.model_codes import extract
from src.common.schemas import ABSTAIN_STATUSES, ERROR_STATUSES
from src.generation import integration
from src.generation.answer import _context, _context_limit, _select_context
from src.retrieval import runtime, telemetry
from src.retrieval.corpus import chunks_fingerprint



def run_manifest(bundle):
    """Reproduce the active configuration without copying secrets or .env."""
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=config.ROOT,
                                       text=True, encoding="utf-8").strip()
    settings = config.GENERATION
    safe_keys = {"provider", "model", "prompt_version", "temperature", "timeout_s",
                 "max_completion_tokens", "max_context_chunks",
                 "max_context_chunks_comparison", "max_retries"}
    return {
        "git_sha": git("rev-parse", "HEAD"),
        "tracked_worktree_dirty": bool(git("status", "--porcelain", "--untracked-files=no")),
        "generation": {k: v for k, v in settings.items()
                       if (k in safe_keys or k.startswith(("day4_", "pr86_")))
                       and (v is None or type(v) in {str, bool, int, float})},
        "verified_evidence_pin": settings["verified_context_fingerprint"],
        "verified_bundle_fingerprint": bundle.fingerprint,
        "remote_pinned": os.environ.get("RAG_DAY4_REMOTE_PINNED") == "1",
        "retrieval": config.RETRIEVAL["B_hybrid"],
        "retrieval_method": "B_hybrid",
        "index_backend": runtime.backend(),
        "comparison_override": {"day4_scoped_context": [False, True]},
    }


def mock_dispatch(question, ids, store, models, limit, required, fragments):
    """Exercise the production answer path with fixed ranks and a fake SDK.

    Never persist the prompt or fabricate provider measurements. The fake
    response deliberately abstains; it is not an answer quality test.
    """
    answer_module = importlib.import_module("src.generation.answer")
    from src.retrieval import base

    prompts = []

    def fake_create(**kwargs):
        messages = kwargs["messages"]
        if len(messages) != 1 or messages[0]["role"] != "user":
            raise ValueError("unexpected SDK message contract")
        prompts.append(messages[0]["content"])
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=answer_module.INSUFFICIENT_MARKER),
                                     finish_reason="stop")],
            usage=SimpleNamespace(prompt_tokens=0, completion_tokens=0, total_tokens=0),
        )

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create)))
    client.with_options = lambda **kwargs: client
    retrieval = SimpleNamespace(candidates=[SimpleNamespace(chunk_id=cid) for cid in ids])
    detailed = SimpleNamespace(result=retrieval, llm_usage=SimpleNamespace(input_tokens=0, output_tokens=0),
                               context_decision=SimpleNamespace(context_k=limit))
    events = []
    with (patch.object(base, "retrieve", return_value=retrieval),
          patch.object(base, "retrieve_detailed", return_value=detailed),
          patch.object(base, "get_chunks", side_effect=store.get_many),
          patch.object(answer_module, "_context_limit", return_value=limit),
          patch.object(answer_module, "_client", return_value=client),
          telemetry.capture() as trace,
          usage_audit.capture("offline-mock", path=Path("unused"), store=events.extend)):
        result = answer_module.answer(question, config="B_hybrid")
    attempts = trace.context_attempts
    if result.status in ERROR_STATUSES:
        raise ValueError(f"mock production path failed: {result.status.value}")
    if not prompts and not attempts and result.status in ABSTAIN_STATUSES:
        return {"status": "no_dispatch_abstention", "answer_status": result.status.value,
                "attempts": []}
    if not prompts or len(prompts) != len(attempts):
        raise ValueError("mock SDK dispatch was not fully observed")
    if list(result.retrieved_chunk_ids) != list(ids):
        raise ValueError("production answer path changed fixed retrieval IDs")
    checks = []
    for prompt, attempt in zip(prompts, attempts, strict=True):
        if hashlib.sha256(prompt.encode("utf-8")).hexdigest() != attempt["prompt_sha256"]:
            raise ValueError("SDK prompt hash mismatch")
        # A fragment in the question is not evidence. Verify the exact
        # original Context text against the observed context hash and prompt.
        dispatched = store.get_many(attempt["chunk_ids"])
        rendered = _context(dispatched)
        exact = (hashlib.sha256(rendered.encode("utf-8")).hexdigest() == attempt["content_sha256"]
                 and rendered in prompt)
        shared = False
        scope_aliases = {}
        if not exact and attempt["policy"] in {"baseline", "ranked_continuation", "bounded_recheck"}:
            rendered = _context(dispatched, shared_scope=True)
            shared = (hashlib.sha256(rendered.encode("utf-8")).hexdigest() == attempt["content_sha256"]
                      and rendered in prompt)
            if shared and rendered.startswith("모델 범위\n"):
                scope_aliases = {scope: alias for alias, scope in (
                    line.split(": ", 1) for line in rendered.split("\n\n", 1)[0].splitlines()[1:]
                )}
        verified = exact or shared
        if not verified and attempt["policy"] in {"baseline", "ranked_continuation", "scoped_original",
                                                   "compound_ranked", "verified_conditional"}:
            raise ValueError("original Context hash or prompt inclusion mismatch")
        # Report individual original evidence blocks, including their model
        # metadata and text, not merely an ID or a keyword in the question.
        source_checks = []
        for cid in required:
            source = store.get_many([cid])[0]
            pos = attempt["chunk_ids"].index(cid) + 1 if cid in attempt["chunk_ids"] else None
            block = _context([source])
            scope = ", ".join(source.applicable_models)
            dispatched_block = (block.replace(f"적용 모델: {scope}\n", f"적용 모델: {scope_aliases[scope]}\n", 1)
                                if scope in scope_aliases else block)
            source_checks.append({
                "chunk_id": cid,
                "original_hybrid_rank": ids.index(cid) + 1 if cid in ids else None,
                "sdk_context_position": pos,
                "applicable_models": list(source.applicable_models),
                "original_block_sha256": hashlib.sha256(block.encode("utf-8")).hexdigest(),
                "full_original_block_in_sdk": bool(
                    pos is not None and dispatched_block in rendered and dispatched_block in prompt
                ) if verified else None,
            })
        checks.append({"phase": attempt["phase"], "chunk_ids": attempt["chunk_ids"],
                       "required_source_checks": source_checks,
                       "policy": attempt["policy"], "compressed": attempt["compressed"],
                       "prompt_sha256": attempt["prompt_sha256"],
                       "context_sha256": attempt["content_sha256"],
                       "exact_original_context_verified": exact,
                       "lossless_scope_context_verified": shared,
                       "required_ids_present": [cid in attempt["chunk_ids"] if verified else None for cid in required],
                       "required_fragments_present": [fragment in rendered if verified else None
                                                      for fragment in fragments]})
    return {"status": "dispatched", "answer_status": result.status.value, "attempts": checks}


def replay(row, store, *, check_dispatch=False):
    question = row["question"]
    ids = row.get("ranked_ids", row.get("retrieved_chunk_ids"))
    if (not isinstance(question, str) or not question.strip()
            or not isinstance(ids, list) or not 1 <= len(ids) <= 20
            or not all(isinstance(cid, str) for cid in ids) or len(set(ids)) != len(ids)):
        raise ValueError("each row requires a question and 1-20 distinct ranked IDs")
    models = extract(question)
    limit = row.get("context_limit", _context_limit(models))
    if type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError("context_limit must be 1-10")
    ranked = store.get_many(ids)
    baseline = _select_context(ranked, limit)
    required = row.get("required_chunk_ids", [])
    fragments = row.get("required_text_fragments", [])
    if not isinstance(required, list) or not isinstance(fragments, list):
        raise ValueError("required IDs and text fragments must be arrays")
    if not all(isinstance(x, str) and x for x in (*required, *fragments)):
        raise ValueError("required IDs and text fragments must be nonempty strings")
    store.get_many(required)
    original_flag = config.GENERATION["day4_scoped_context"]
    try:
        outputs = {}
        for enabled in (False, True):
            config.GENERATION["day4_scoped_context"] = enabled
            selected = integration.select(question, ranked, baseline, limit=limit,
                                          render=_context, models=models)
            chosen = [c.chunk_id for c in selected.chunks]
            rendered = _context(selected.chunks)
            outputs["on" if enabled else "off"] = {
                "policy": selected.policy,
                "reason": selected.reason,
                "context_ids": chosen,
                "direct_ids": [cid for cid in chosen if cid not in ids],
                "missing_required_ids": [cid for cid in required if cid not in chosen],
                "text_fragment_hits": [fragment in rendered for fragment in fragments],
                "context_bytes": len(rendered.encode("utf-8")),
                "protected_ids": list(selected.protected_ids),
                "fingerprint": selected.fingerprint,
            }
            if check_dispatch:
                outputs["on" if enabled else "off"]["mock_sdk"] = mock_dispatch(
                    question, ids, store, models, limit, required, fragments)
    finally:
        config.GENERATION["day4_scoped_context"] = original_flag
    if check_dispatch:
        for result in outputs.values():
            attempts = result["mock_sdk"]["attempts"]
            initial = next((a for a in attempts if a["phase"] == "initial"), None)
            result["initial_sdk_evidence_verified"] = (
                all(s["full_original_block_in_sdk"] is True for s in initial["required_source_checks"])
                and all(v is True for v in initial["required_fragments_present"])
            ) if initial is not None and (required or fragments) else None
    return {
        "case_id": row.get("case_id"),
        "models": models,
        "ranked_ids": ids,
        "required_original_ranks": {cid: ids.index(cid) + 1 if cid in ids else None for cid in required},
        **outputs,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--expected-fingerprint", required=True)
    parser.add_argument("--mock-dispatch", action="store_true", help="Use fake SDK; verify dispatched input, not answer quality.")
    args = parser.parse_args()
    if runtime.backend() != "chroma":
        raise SystemExit("Use the local Chroma corpus; remote backend not allowed in this replay.")
    if not integration.enabled() or not integration.packing_requested():
        raise SystemExit("Configure integration and the reviewed bundle before replay.")
    store = runtime.store()
    fingerprint = chunks_fingerprint(store.all())
    if fingerprint != args.expected_fingerprint:
        raise SystemExit("Corpus fingerprint mismatch; no replay performed.")
    bundle = integration.load_bundle()  # Verify the existing pin before selecting any source.
    manifest = run_manifest(bundle)
    if args.input.resolve() == args.output.resolve():
        raise SystemExit("Input and output paths must differ.")
    with args.input.open(encoding="utf-8") as src:
        rows = [replay(json.loads(line), store, check_dispatch=args.mock_dispatch) for line in src if line.strip()]
    if not rows:
        raise SystemExit("Empty replay input.")
    payload = {
        "run_manifest": manifest,
        "corpus_count": len(store),
        "corpus_fingerprint": fingerprint,
        "case_count": len(rows),
        "note": "Fixed ranked IDs; optional fake SDK dispatch; no paid calls, actual answer or token measurement.",
        "mock_dispatch": args.mock_dispatch,
        "rows": rows,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Replayed {len(rows)} cases; {args.output}")


if __name__ == "__main__":
    main()
