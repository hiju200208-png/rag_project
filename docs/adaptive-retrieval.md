# B05 — Adaptive Retrieval (opt-in)

Base: PR #52 (c0f9399), itself dependent on #49. This is one development package for diagnosis, dynamic context, and bounded recovery.

## Runtime flow
1. Run the existing retrieval path. With adaptive_retrieval=False (default), no B05 diagnostic or recovery runs.
2. With the flag enabled for B/C and a full Top20 request, inspect candidate signals for B03 requirement IDs. Separate conditions are never collapsed by (model,item). A lexical candidate is not validated evidence; no_signal is not an absence/unsupported judgment; unknown must not trigger adaptation.
3. If a clear requirement has no candidate signal in the pool, reuse the B04 subquery plan and existing query embedding. Only search missing requirements, at most 3 distinct subqueries, with a cooperative 250ms recovery budget; skip if baseline search already took 8 seconds or the vector is not cached. No additional embedding or reranking call is introduced. B05 takes precedence over eager query_decomposition when both are enabled.
4. Use the current B04 weighted RRF merger. Retain a recovery only if its Top20 has an additional candidate signal, retains previous signals, and does not lose any candidate signal from the original context prefix. No forced ID promotion, quotas, gold pages or labels.
5. Run the normal reranking and existing procedure-first-step handling. Use the final order to choose the existing prefix (base 5, or up to 8/10 only when all requirements have candidate signals). If uncertain, retain baseline context. The generated answer's actual citations and grounded claims must still pass the generation module's validation.

## Limitations and safety
- v1 recognizes conservative lexical signals in explicit numeric table rows, menu paths, support statements and numbered procedures. It is not a semantic entailment checker; shared model rows without explicit single-model attribution, ambiguous conditions, simultaneous/exclusive/alternative relations, incomplete model/feature requests, and generic items are unknown or lack a candidate signal. Do not use this diagnostic as an evaluation gold label or to decide answer/abstention.
- No new API schema fields; SearchOutcome.context_decision and recovery are internal. The generation context uses the chosen prefix only in the enabled B/C path. Caller scope mismatches skip adaptation. If a separate comparison-context policy is adopted, B05 must never shrink that baseline. When integrating with #53, retain its deduplication/context loader and resolve the shared answer.py hunk by passing max(baseline_limit, adaptive_limit) to the single context selector. Do not stack two selectors. The official 20 retrieved ID and 5 citation limit remains unchanged. More context may introduce noise or more citations than the official evidence cap permits.
- Recovery budgets are cooperative between local operations, not hard interrupts. Optional recovery failures preserve original lists. Existing safety insertion is unchanged.
- Actual semantic precision and whole-answer accuracy are unverified. Keep both adaptive_retrieval and query_decomposition OFF until independent regression demonstrates improvement. Do not use the experimental feature for official submission without team approval.

## Validation
- python -m pytest -q tests/test_adaptive.py tests/test_adaptive_integration.py tests/test_multi_query.py tests/test_retrieve.py tests/test_generation_answer.py
- Full pytest and changed-file Ruff; verify default OFF results against #52.
- On unchanged local index (07cce650c928), compare fixed prefix 5/8/10, adaptive context alone, and adaptive recovery. Use identical evaluation conditions and cached query embeddings. Report actual selected context size, recovery reasons, candidate signal precision from independent evidence checks, full-answer accuracy, false answers, model attribution, abstention, Hit@5/MRR/Recall@20, P95 and tokens.
- Evaluate previously unseen but non-Hidden development variants (including shared model tables, condition variants, negative support, ambiguous feature and procedure questions). No tuning on final independent20/Hidden. No reindexing or private source upload.
