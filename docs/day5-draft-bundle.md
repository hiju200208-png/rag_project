# DATA STEP 3B — offline Record/Edge draft

```bash
python -m src.data.day5_draft_bundle --chunks PRIVATE/v3-candidate/chunks.candidate.jsonl \
  --bindings PRIVATE/v3-candidate/atom_bindings.candidate.json \
  --catalog data/metadata.day5.draft.json --output PRIVATE/v3-candidate/structure.draft.json
```

Creates the existing C08 0.1-draft schema with atomic table cell and model-specific footnote records, required has_footnote relations, original page anchors and spans. Corpus bytes/fingerprint/evidence fingerprint must agree with candidate sidecar. C08 validates the output but returns disabled, including when trusted digests are supplied. This is deliberately not the reviewed atomic runtime format. No approved facts, real bundle or index created here. Actual source audit, independently authorized reviewed format and generation interface are still necessary. Keep derived files private; do not commit output.

First integration run: 552 passed, 2 failed, 1 skipped. Both failures arose from synthetic QSG metadata incorrectly marked manual; corrected fixture uses qsg, retains production catalog rejection. No real document behavior inferred.
