# DATA STEP 3A — private append-only chunk candidate

The producer consumes the actual reviewed fact draft and explicit ledger, verifies all six PDF originals in its CLI, and compares the existing export with its independently captured pin. It writes only a new private directory, never the normal processed corpus or live index.

```bash
python -m src.data.day5_candidate_chunks \
  --facts PRIVATE/facts_review.json --layout PRIVATE/layout_review.json --regions PRIVATE/note_regions_local.json --ledger PRIVATE/review_ledger.json \
  --active data/metadata.json --catalog data/metadata.day5.draft.json \
  --notice data/notices/2026-11-27.json --raw-dir data/raw \
  --baseline PRIVATE/chunks.jsonl --manifest PRIVATE/manifest.json \
  --baseline-pin PRIVATE/baseline-pin.json --output-dir PRIVATE/v3-candidate
```

Outputs: chunks.candidate.jsonl (old 1,836 records unchanged plus one source cell per reviewed model and separately anchored model-specific notes); atom_bindings.candidate.json (normalized atomic fields and source coordinates, with cross-page note anchors). No source-derived content belongs in Git. A complete ledger is required; a cell marked excluded or a reviewed atom is not automatically a verified semantic fact. Candidate metadata always states production_enabled=false and semantic_approval=false. Do not point the live retrieval configuration at these outputs. The actual approved Record/Edge bundle and independent fingerprints, semantic review, vector generation, and integration are separate gates.

## Joint API gate — generation feedback (2026-11-27)

Generation owner confirmed inspection of #113 (467 synthetic/backend tests) including missing facets in not-ready cases and #115 candidate cells/notes. This is not formal PR approval or actual API validation. After real v3 index and generation integration, supply one immutable candidate commit SHA, corpus/source/bundle fingerprints, backend, prompt/flag settings, runtime manifest and test invocation instructions.

Joint checks: existing internal cases 02/23 normal abstention; 07/30 model-specific support and PDF citations; compound questions with supported partial answer and explicit unsupported/missing facet. Treat IDs as regression inputs only, never branch on question number or encode expected answers in retrieval. Verify source page and model applicability, no invented facts, output schema, no unrelated evidence, and preserve supported parts. Generation owner runs/validates actual API in approved environment; QA runs independent regression and records usage/latency. No paid call or production deployment authorized by this document.

Current missing inputs: actual facts/layout review, note region profile, review ledger, old export/manifest and independent baseline pin. Existing local historical counts are not a substitute. This code was added as an offline candidate producer; no actual new chunks or approved atoms are claimed.

**#116 review update:** regenerate layout/facts with current code; CLI re-extracts original PDFs, validates exact source-chain reproduction, and blocks unresolved geometry gaps. The generated artifacts stay private.
