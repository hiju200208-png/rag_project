# B09 — reranking budget and excerpt decision

## Policy
- Preserve the retrieval candidate pool (20 per list) independently of the number of candidates scored by the LLM. Unscored candidates remain in original relative order after scored candidates. The existing before-rank, tie, parse-error and failure behavior is retained.
- `score_candidates_limit=None` preserves the historical list-major union and default behavior. An explicit integer 1..candidates caps the global unique candidate set, interleaved across lists. Comparison/no-model/family skip remains unchanged; no new heuristic skip is activated.
- HEAD 300 remains the default. FOCUS 300 is an experimental option. 200/250 and new STRUCTURE excerpts are not adopted on current evidence.

## Offline audits (2026-11-25)
NIGHT04 E01–E08 required literal retention: HEAD 2/8 and FOCUS 3/8 at each of 200/250/300 chars. Literal retention is necessary, not sufficient, and neither mode is a full-evidence guarantee. Earlier paired public/scratch search experiment (25 rows, 24 answerable; commit 12365c9, fingerprint 092bc898189c):

| Mode | Hit@5 | Rerank tokens | P95 ms |
|---|---:|---:|---:|
| HEAD 300 A | 23/24 | 106480 | 8563.72 |
| HEAD 300 B | 23/24 | 106677 | 8397.50 |
| FOCUS 300 | 23/24 | 95869 | 9320.16 |
| HEAD 600 | 23/24 | 126724 | 7109.62 |

All paired Hit@5 gains/losses were zero. Older corpus, not current deployment evidence. Local B06 124 searches: 98 successful reranks, 26 skipped, 406580 reported rerank tokens; mean search 3947.98 ms and mean recorded rerank 3373.29 ms across all 124. This is an observational aggregate, not a controlled ablation.

## Verification and adoption gate
- Existing budget tests cover pool retention, ties, tail, fallback and invalid limits; additional tests cover strict types, global multi-list unique budget, legacy default, actual JSON parsing failure with reported usage, and empty candidates. Existing comparison and single-candidate skip tests are reused (NIGHT04 R08/R09).
- Evaluate 20/15/10 scoring budgets with identical verified corpus, reviewed public DEV questions, generation configuration and raw usage records. Measure B07 all-evidence/model coverage, Answer/Evidence/abstention, actual usage and P95. Retaining candidate 14 in the pool is not equivalent to retrieving it in top 5. Do not enable smaller budgets on mock results alone.
- Day-3 token adjustment uses the day's representative-team median and sum of two independent runs. Raw provider usage, request IDs and missing usage reasons require shared audit integration. Existing reranker returns normalized prompt/completion counts but does not preserve the entire original usage object. Do not report missing usage as true zero. No extra API calls are made by these tests. Actual performance and official score impact remain unverified.
- No official API, data schema, index or generation changes; the existing production default remains unchanged. Actual activation is a separate team decision.
