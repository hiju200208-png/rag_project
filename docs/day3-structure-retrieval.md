# B08 — independent structure evidence policy

## Scope
- `table_signals` reads B03 requirements and existing table-row labels; returns candidate IDs, explicit model and matched query-side qualifiers. Full row text stays untouched. `pages` is the chunk's page extent, not verified fact-level provenance.
- `resolve_links` reads explicitly verified structure records. It checks document, structure scope, model coverage, one-hop target types, positive source pages, duplicate IDs, nested links and budget. Any invalid selected relationship produces no additions. `verified=True` must mean the record **and its outgoing edges** were verified against the original source by the data owner. The fixture sets it only for synthetic tests.
- Neither function establishes answerability or verifies model/value/condition entailment. Qualifier matches are lexical signals only. No arbitrary winner when multiple rows match. No inferred footnotes by number or adjacency. No online labels.
- Not wired into retrieval or generation. No configuration, official API, existing Chunk schema, index or ranking changes. The existing pipeline stays unchanged.

## Tests
`python -m pytest -q tests/test_structure.py`
NIGHT04 S01–S10 fixtures are reused; `fallback_or_bounded` is tightened to fallback and `no_signal_or_unknown` to unknown. Additional guards and a B03 contract test are included. Fixture query inputs are supplied separately from expected assertions; expected IDs are never used by production code.

## Before production integration
Agree on actual data contract with the data owner, check record and edge provenance against the current corpus, resolve exact parent chunk IDs and fact-level pages, wire bounded recovery into the existing search path and the existing generation selector, and compare B07 + E2E on identical verified data/settings. Current local corpus (1829, 07cce650c928) differs from the #57 expected corpus (1820, c2eaf4d7f651). Do not infer production parity or quality improvement from these tests. No new paid calls or reindexing required for independent tests.

## Review fixes (PR #60)

- **Shared rows with per-model footnotes (P1).** A footnote linked from a row shared by A/B is validated first (verified, document, scope, type, positive pages, no nested link, and its applicable models must be a subset of the row's). After validation it is included only if its models overlap the request: A → row + A footnote, B → row + B footnote, A/B comparison → row + both. A valid footnote for another model of the row is skipped. Invalid, unverified, cyclic or out-of-range links still fall back, including footnotes the request does not need.
- **Result size bound (P2).** `max_links` keeps its meaning (outgoing edges examined). The new `max_records` (default 20) bounds the unique records returned (seeds + links). Exceeding it falls back with `record_budget`; it never truncates. Duplicate seed IDs are de-duplicated; duplicate record IDs fall back. Non-int or bool budgets, or budgets below 1, fall back.
- **Integration note for B10.** Passing only `LinkResult.chunk_ids` to the generator lets `_select_context()` drop footnotes or figures by rank or count. Citations also use the parent `Chunk.pdf_page`, not `source_pages`. Packing a row together with its required footnotes, and preserving the real source page, must be verified separately with E2E.
