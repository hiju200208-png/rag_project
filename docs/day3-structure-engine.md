# Day-3 structured retrieval engine (C08/C04/C05/C06)

## C08 — offline loader

- `structure_loader.load_structure_bundle` reads the exact JSONL bytes it hashes and validates each line with the existing `Chunk` contract. It computes the existing corpus fingerprint from those same chunks.
- `validate_bundle` is the pure validation/adapter entry point. The caller must supply the actual corpus fingerprint, chunk-byte SHA256, and trusted document metadata (`document_id` keyed mappings with `sha256`, `pages`, `target_models`).
- Supported producer shape: #65 `version: 2`, `chunks_fingerprint`, `records`, `skipped`. It preserves row and footnote records, producer verification flags, source pages and explicit links; no fabricated cell values, conditions or bounding boxes.
- Supported draft inspection shape: G03 `schema_version: 0.1-draft`. Valid drafts always return `disabled`, with no usable records or edges. Draft activation is forbidden; a final G03 schema must be agreed and explicitly implemented before it can be used.
- A v2 bundle is only `validated` for offline consumption if independent trusted manifest values for structure file SHA256, chunk file SHA256 and corpus fingerprint are all provided and match. Do not derive these expected values from an untrusted file during runtime. The current #65 producer does not emit that manifest. Its records are producer-verified, not an independent PDF audit by this loader.
- Reject malformed/duplicate IDs, wrong version/fingerprint/hash, invalid pages, unknown documents/models, missing or incompatible anchors, invalid edges, and cross-document/scope/model mismatches. The v2 source page must fall inside the parent chunk page range; data with unresolved page mismatches fails closed. G03 anchors are lookup hints, not fact-page proof.
- The original fingerprint does not include page metadata; the separate byte hash is necessary. Actual PDF byte verification, trusted manifest issuance and integration with the running index are separate C03/C07 deployment gates. Bounding boxes are checked for basic numeric geometry only, not against actual PDF page dimensions.
- `Bundle.production_enabled` is always false. A `validated` bundle can still contain unverified records/edges; consumers must explicitly filter verification and prove complete required relationships. `invalid` or `disabled` returns no usable records or edges. No ranking, index or generation changes.

Tests: synthetic legacy and G03 examples; malformed input, scope/model/page checks, manifest mismatches, draft activation and a real Chunk contract file-loader test (page-only mutation changes byte hash while leaving fingerprint unchanged). No official Hidden examples or API calls.

## C04 — atomic fact matching (offline)

- `FactRequirement` identifies a model, complete item path, explicit condition, optional exact unit, and optional document/scope. `match_facts` matches each requirement against one independently reviewed atomic record; model/item associations are never merged across records.
- No partial path matching, guessing, unit conversion, or rank tie-break. Omitted conditions are not wildcards. Missing or ambiguous facts return fallback without partial matches.
- A candidate retains the original record and source spans; required relationships still need C05/C06 validation. Current v2 row records and G03 draft are not eligible for atomic matching. Tests use synthetic reviewed records to exercise the future contract. Query adapter and actual approved G03 schema remain integration gates. No online activation.

## C05 — explicit relation lookup (offline)

- `resolve_relations` uses a validated bundle, root record ID, and one requested model. Supports row/cell to footnote, figure to caption, and incoming header to cell. Same document and scope, model subset, verified endpoints and edge, source spans, unique labels and bounded one-hop lookup are required. No proximity-based inference.
- Required relations use exact names or `has_footnote:<label>`; for other supported relations a suffix names the linked record ID. Every declared obligation must be found. Applicable explicit edges are kept; unrelated model edges are not added. Missing, ambiguous, unverified, unsupported, nested or over-budget relationships fail closed with no partial evidence.
- Legacy v2 is producer-verified row/footnote evidence only; it does not prove complete cell facts. Draft G03 stays disabled. Figure-label-to-value and bounded combined graph traversal are C06 work, not silently accepted here. Source spans and original records are retained; no generation, ranking, or index changes.
- Synthetic tests cover same-number ambiguity, cross-document/scope/model relations, missing required notes, shared headers, deterministic ordering, verification and budget failures. No official Hidden examples.

## C06 — figure label to table value (offline)

- `resolve_figure_value` requires a unique C04 cell, an explicit reviewed `label_to_value` edge, matching exact symbol and full item path, same document/scope, and compatible model membership. Cell condition and unit are checked by C04; no visual inference or unit conversion.
- Resolve the label's caption and cell's notes/headers through C05 after checking the bridge. A required bridge on either endpoint must refer to the actual counterpart. Preserve original records, obligations, and source spans. Total examined links and unique records are bounded; missing, ambiguous, unreviewed, unsupported or over-budget evidence returns atomic fallback.
- Only reviewed synthetic bundles are exercised here. Legacy v2 and G03 draft are unavailable for this operation; production and actual G03 integration remain disabled. No API calls or indexing.
- Synthetic tests cover direction and symbol confusion, cross-scope/model/document links, incomplete notes, verification, ambiguity, deterministic order and total budgets.

## Integrated offline engine

- `find_structure_evidence` composes C04 exact fact matches, C05 explicit relations and C06 diagram bridges over a C08 bundle. It preserves every requirement-to-record association, original evidence spans, and anchor IDs; the baseline is always returned separately and unchanged. Anchor chunks are lookup hints, not independently verified whole-chunk facts.
- Any missing, ambiguous or incomplete fact/relation/provenance fails atomically, without partial groups. Limits apply to unique returned records, edges and anchors across groups; each relation lookup separately bounds examined edges. Shared anchors never erase distinct fact records.
- Only synthetic reviewed atomic bundles currently exercise the full engine. Legacy v2 row/footnote lookup remains available through C05 independently; G03 draft is disabled. No production activation, B03 adapter, B10 adapter, rank mutation or generation changes. Actual reviewed G03 schema, manifest issuance and original-PDF verification remain integration gates.
- Synthetic integrated tests cover mixed table and diagram requests, missing links, cross-model facts, shared anchors, deterministic ordering, budgets, and baseline identity.
