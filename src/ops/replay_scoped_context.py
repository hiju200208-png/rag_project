"""Replay the scoped Context policy on existing local ranked IDs, without paid calls.

Input JSONL rows: question, ranked_ids (or retrieved_chunk_ids),
optional case_id, context_limit, required_chunk_ids, required_text_fragments.
Use independently source-reviewed local cases; never commit the input or output.
This isolates ContextSelection, not subsequent generation, compression or scoring.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from src.common import config
from src.common.model_codes import extract
from src.generation import integration
from src.generation.answer import _context, _context_limit, _select_context
from src.retrieval import runtime
from src.retrieval.corpus import chunks_fingerprint


def replay(row, store):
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
    required = tuple(row.get("required_chunk_ids", ()))
    fragments = tuple(row.get("required_text_fragments", ()))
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
    finally:
        config.GENERATION["day4_scoped_context"] = original_flag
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
    args = parser.parse_args()
    if runtime.backend() != "chroma":
        raise SystemExit("Use the local Chroma corpus; remote backend not allowed in this replay.")
    if not integration.enabled() or not integration.packing_requested():
        raise SystemExit("Configure integration and the reviewed bundle before replay.")
    store = runtime.store()
    fingerprint = chunks_fingerprint(store.all())
    if fingerprint != args.expected_fingerprint:
        raise SystemExit("Corpus fingerprint mismatch; no replay performed.")
    integration.load_bundle()  # Verify the existing pin before selecting any source.
    with args.input.open(encoding="utf-8") as src:
        rows = [replay(json.loads(line), store) for line in src if line.strip()]
    if not rows:
        raise SystemExit("Empty replay input.")
    payload = {
        "corpus_count": len(store),
        "corpus_fingerprint": fingerprint,
        "case_count": len(rows),
        "note": "Fixed ranked IDs, ContextSelection only; no SDK calls, no actual answer or token measurement.",
        "rows": rows,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Replayed {len(rows)} cases; {args.output}")


if __name__ == "__main__":
    main()
