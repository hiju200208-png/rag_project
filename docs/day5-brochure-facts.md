# DATA STEP 2A — source cell and footnote review draft

Based on #114. Do not treat extracted model-cell candidates as approved atomic facts. Source PDF and raw extracted material remain local. Existing Chunk/Record/Edge and loader unchanged.

## Reproduce locally

Use the hash-verified layout JSON from DATA STEP 1 and a local note-region profile. The profile is a mapping from document ID to a list of {scope, pdf_page, table_pages, bbox_pt, marker_x}. A reviewer selects note columns from the original page render, including full continuation text, and declares table pages sharing the same footnote list. Different lists on different pages use separate scopes. Coordinates are document layout metadata, not a retrieval rule for a question. Do not put PDF text or the generated review material in Git. Example of a synthetic region: {"BRO-SYNTHETIC":[{"scope":"spec","pdf_page":1,"table_pages":[2],"bbox_pt":[0,79,50,99],"marker_x":1}]}. Use the actual local reviewed layout profile with the real documents.

```
python -m src.data.day5_brochure_facts --layout <private>/layout_review.json --regions <private>/note_regions_local.json --output <private>/facts_review.json
```

## Actual local run
- Input layout SHA-256: 9e6efe02a709f5d7b8a2569b291b717e01830fb278f2e4f4a38770969797ff0a.
- Geometry profile SHA-256: 47bea73a14d5faff507bfe4c30fd552f231688ccce949271b4d19e354ab240f5.
- Review output SHA-256: e8c402979be203ee359bcb340228f618fa37d4becbc61ee9c7c25bd4d3c039c7. These are diagnostic fingerprints, not independent evidence approval.
- 167 target model-cell candidates (124 inkjet, 43 laser), 22 note definitions (15 inkjet, 7 laser), 31 candidate note associations across 28 model cells; zero unresolved labels among detected table references, zero cells without span IDs. Detection completeness and semantic correctness not proven by those counts. All 167 remain pending, verified=false. Inkjet footer contains full continuation of the ISO/IEC 24711-related disclaimer. Marketing note definitions are stored separately, not linked to specification tables.
- Local pytest: 24 passed in 0.16s (#114 12 + new 12). Actual local source and test Git blob hashes match. This is not full repo or real API test.

## Pending gates
Manually review label scope, conditional paired values, footnote semantics, list completeness and symbols. Atomize value/unit/conditions only when independently verified against source; do not infer negative support from absence or dash. Non-table text/marketing relations still pending. Geometry hints and page-scope association alone cannot establish exact semantic relation. Current draft does not authorize actual records/edges, independent pin, live retrieval or generation. Next DATA STEP 2B: review atomic mapping and exact source span/condition semantics before creating chunks and compatible bundle. No operational changes.
