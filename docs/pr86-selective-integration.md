# PR #86 selective replacement

Reference: #86 (`0f00910058a2a46a04912245cdc2508372d5daba`), validated Day-4 runtime `612bbdd89bab88c3b02f5985a0043559a31de0c2`.

| #86 item | Final disposition |
|---|---|
| Abstention recheck / v2 prompt | Existing Day-4 bounded recheck and v2 option retained; measured run uses v1 and recheck off. |
| Soft grounding pass | Not adopted; use existing exact source certification and strict grounding. |
| Citation normalization / missing value | Existing Day-4 checked citation layout and missing-value processing retained. |
| Page dedup/sorting, same-value spec augmentation | Not adopted: may remove a separate fact on the same page or cite a coincidentally equal number. |
| Compact rendering | Not adopted: measured runtime uses existing full rendering with context deduplication. |
| Scope rules | Selective candidate, narrower mixed/method guard, `RAG_PR86_SCOPE_RULES=1` opt-in only. |
| LCD message lexical expansion | Selective candidate, `RAG_PR86_ERROR_MESSAGE_EXPANSION=1` opt-in only. No forced rank insertion. |
| Footnote/row supplementation | Offline review discovery only; no automatic append. Fixed-ID diagram notes excluded because corpus changed. |
| Server prepare hook | Not adopted: there is no production supplements dependency. Existing manifest/verified-corpus gates retained. |
| reasoning_effort fallback | Not adopted: no extra provider retry or generation setting change. |

Both opt-in flags default OFF. The 90-question live results belong to the prior validated commit/configuration, not a new live run. Revalidate independently before enabling either flag. Full regression tests are still required on the actual workstation.

Optional review discovery (no embeddings/LLM): `uv run --offline --no-sync python -m src.data.context_supplements --chunks <isolated-chunks.jsonl> --out results/scratch/pr86-review.json`. Official PDF identity must match. Output requires human validation of page, model, row, marker and condition; do not treat candidates as evidence or commit the output. No server hook, no index change, no fixed-ID figure overlay.

After replacement PR is available, close #86 without merging, explaining omitted/deferred policies explicitly. Retain its remote branch for traceability.
