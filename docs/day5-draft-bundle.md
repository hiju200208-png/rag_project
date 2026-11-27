# DATA STEP 3B — offline Record/Edge draft

```bash
python -m src.data.day5_draft_bundle --chunks PRIVATE/v3-candidate/chunks.candidate.jsonl \
  --bindings PRIVATE/v3-candidate/atom_bindings.candidate.json \
  --catalog data/metadata.day5.draft.json --output PRIVATE/v3-candidate/structure.draft.json
```

Creates the existing C08 0.1-draft schema with atomic table cell and model-specific footnote records, required has_footnote relations, original page anchors and spans. Corpus bytes/fingerprint/evidence fingerprint must agree with candidate sidecar. C08 validates the output but returns disabled, including when trusted digests are supplied. This is deliberately not the reviewed atomic runtime format. No approved facts, real bundle or index created here. Actual source audit, independently authorized reviewed format and generation interface are still necessary. Keep derived files private; do not commit output.

First integration run: 552 passed, 2 failed, 1 skipped. Both failures arose from synthetic QSG metadata incorrectly marked manual; corrected fixture uses qsg, retains production catalog rejection. No real document behavior inferred.

## Reviewed schema candidate — separate independent decision

The integration branch proposes `day5-atomic-reviewed-v1` as an offline-only contract. There is deliberately no command to promote a draft. A separately reviewed artifact must explicitly record semantic approval, review_reference, verified/reviewed state and reviewer/reason for each record and edge; all three independent trusted digests are required at load time. Records must cover original anchor pages and edge spans must be on the endpoints' source pages. Existing v2 and disabled draft behavior is unchanged. The loader verifies structural consistency and authorized-byte matching, not human review truth or PDF semantics. The team must agree this contract and establish the independent review/pin workflow before use with real sources. It never enables production. Synthetic tests exercise exact fact and note relation matching; no actual source reviewed artifact exists.


## Unapproved correction overlay
A canonical private binding export may carry `draft_corrections` with schema
`day5-draft-corrections-v1`, original canonical bindings SHA-256, review reference,
`semantic_approval=false`, `production_enabled=false`, exact before/after record edits,
and explicit note scopes. Source atoms, source chain, chunks, IDs, anchors and spans
remain unchanged. Only removal of duplicated/misplaced qualifiers already present in
the source value, redundant embedded units, whitespace-only condition corrections,
and exact value-part footnote targets are accepted. The corrected binding SHA pins
the new draft, and the normal independent approval verifier reproduces that draft.
`applies_to` on a footnote edge is retained by the loader, evidence digest and offline
generation packet; absent/null remains whole-value scope. Legacy unscoped evidence
digests remain unchanged. Never upload private corrections or promote the draft
without human approval. This is not live generation wiring or production activation.

Whitespace-only item_path corrections are permitted with identical non-whitespace text and unchanged path shape; linked footnote records inherit the same corrected item path. Raw source atoms and evidence remain untouched. Meaning changes and malformed paths are rejected.
