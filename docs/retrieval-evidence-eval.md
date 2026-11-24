# B07 — Offline retrieval evidence evaluation

This is a separate, read-only evaluator for existing run_search JSONL logs. It never invokes retrieval or generation, never changes official Answer/Evidence/Hit@5 scoring, and never changes the approved #46 implementation. Do not feed labels to online ranking or context selection.

## Labels

Use a private local copy of the same question JSON list used to produce both runs. A reviewer must verify each group against the actual corpus and the question. The following example uses synthetic identifiers, not official answers.

```json
{
  "query_id": "synthetic-1",
  "question": "synthetic comparison",
  "answerable": true,
  "evidence_models": ["model-A", "model-B"],
  "evidence_groups": [
    {"id": "A-speed", "models": ["model-A"], "item": "speed",
     "alternatives": [["chunk-a"], ["chunk-b", "chunk-c"]]},
    {"id": "B-resolution", "models": ["model-B"], "item": "resolution",
     "alternatives": [["chunk-d"]]},
    {"id": "A-quiet", "models": ["model-A"], "condition": "quiet",
     "alternatives": [["chunk-e"]]}
  ]
}
```

All groups are required. At least one complete alternative set must be present for a group; partial sets from different alternatives cannot be pooled. Shared evidence can explicitly cover several models. A negative model claim can be supported by a reviewed explicit exclusion, so model attribution is established by reviewed labels, not guessed from applicable_models or runtime filter_models. Each declared model must have a group. A common requirement without a model uses models: []. Group IDs distinguish same-item conditions. Gold IDs must exist in the local corpus. Existence validation is not semantic label validation. Review labels independently before comparing results.

Explicit legacy gold_chunk_match all/any is supported. Unspecified flat lists are not guessed to be exhaustive. Legacy labels do not provide model coverage. Unanswerable and unreviewed questions are unscored; report their counts. A reviewer must ensure a legacy any label really describes sufficient alternatives before using it as a completeness label.

## Metrics

At each K (default 5, 8, 10, 20):
- All-Evidence Recall@K: fraction of scored questions whose every group has a complete alternative in the retrieved prefix.
- Mean Group Recall@K: macro-average fraction of required groups satisfied per question.
- Model Coverage@K: macro-average fraction of independently labeled requested models with at least one satisfied group; only model-labeled questions enter its denominator.
- Full Model Coverage@K: macro-average fraction of models with every associated group satisfied.
- Paired gains/losses in all-evidence success; group_losses counts questions losing at least one previously satisfied group.

These are retrieval diagnostics, not factual answer accuracy, not model/value grading, and not the actual context after generation deduplication. Model coverage is based on relevant reviewed evidence, not simply a mention. A single shared chunk may satisfy multiple requirements only if the reviewed labels explicitly establish that. Compare only the same reviewed question/label version. Report denominators and legacy versus explicit label coverage; low label coverage limits generalization.

## Execution (PowerShell, repository root)

```powershell
.\.venv\Scripts\python.exe -m src.retrieval.evidence_eval --questions results/scratch/reviewed_questions.json --baseline-log results/scratch/baseline.jsonl --baseline-run BASELINE_RUN_ID --candidate-log results/scratch/candidate.jsonl --candidate-run CANDIDATE_RUN_ID --k 5 8 10 20 --details
```

Replace paths and run IDs with real local values. Both logs must include exactly the same question IDs and text, one row per question, a single commit/method/config per run, verified index with matching full corpus fingerprint, and the official embedding model. Retrieval errors score as empty results, not omitted. Missing or duplicate records, invalid ranks, unknown IDs, corpus mismatch, or missing provenance abort comparison. Labels SHA-256 and both run configurations are reported. For a fair ablation change only the intended factor; code cannot infer experimental intent or verify a clean git worktree. Keep logs, reviewed private questions, and detailed results local in ignored scratch; do not use Hidden or final independent holdout for tuning. No new calls are needed to score saved runs.

## Verification

`python -m pytest -q tests/test_evidence_eval.py` and compileall were exercised on a synthetic local fixture; real corpus labels and actual saved logs still need local verification. Full suite and Ruff should run in the repository before adoption. The evaluator has no runtime imports until CLI corpus loading. No modifications to shared runner, scoring schemas, existing evaluation labels, or approved branches.
