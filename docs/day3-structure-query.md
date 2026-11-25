# Day-3 B03 — explicit structure question hints

## Scope
Add a versioned `QueryAnalysis.extra["structure"]` field only for explicit structure
questions. Existing `qu_v1` requirements, model recognition, coverage keys, fallback,
rank, B04/B05 behavior and API contracts remain unchanged. This is query extraction,
not evidence verification. The flag `production_enabled` is always false.

Hints preserve per-clause requirement IDs, models/items, explicit figure/footnote
numbers, symbols, directions, condition fragments, units, menu segments, and requested
evidence types. No inferred symbol→dimension mapping, model capability, answer value,
page, citation or PDF relation. Vertical is not equated with depth or height.
Unresolved models, ambiguous multi-model binding or truncated requirements disable
eligibility. A figure-only query may have an offline hint despite legacy fallback;
no existing consumer may bypass that fallback.

## Integration
Future B08 must verify corpus version, document, applicable model, item and explicit
source relationship before matching. B10 must keep complete required groups and actual
pages. Missing/unverified/ambiguous evidence falls back to baseline. A consumer must
not interpret the hint as an answer. No loader, ranking policy, index or generation
change is made here. Synonym expansion changes BM25 and will be evaluated separately.

## Verification
Synthetic tests cover explicit figure/note labels vs measurements, symbol/direction
separation, panels, conditions, table structure, hierarchy, multipart and ambiguity.
Run existing B03/rewrite/B04/B05 retrieval regression as well. No official hidden
questions or answers, no provider calls, no new embeddings.
