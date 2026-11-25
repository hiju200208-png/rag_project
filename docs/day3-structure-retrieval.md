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
