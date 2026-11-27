# Day 5 — STEP 4~6 offline connection rehearsal

Base: #108 at 14f684ed706e380df5de02350349142c044ffeb2 (stacked on #107, #106 merged).
This is a candidate for interface review, not an activated v3 runtime or API handoff.

## Changes

- STEP 4 / F03: source_spec_query.query_for_requirement removes competing labels of the one explicitly split measurement axis using the existing source-query vocabulary. The remaining original qualifiers and requested unit are preserved. Normal queries are unchanged. These are ranking queries only; no source fact is inferred.
- STEP 4: source_specs.select_spec takes a caller-reviewed ReviewedSpecBinding (existing B03 item/conditions mapped to an existing FactRequirement with exact source item path/condition/unit/document). No automatic mapping from generic B03 labels and no new persisted schema. Revalidates the source contract, checks authorized and ready docs, same requirement/model/item/conditions, exact requested unit, matching recognized measurement axes, corpus fingerprint and anchors' document/model/page coverage.
- Reuse existing structure_engine.find_structure_evidence, structure_matching and structure_relations. No duplicate engine, no numerical value invention, no page/answer-specific mapping. A candidate must be an exact table-cell group; required relation failure withholds the whole affected group. Legacy v2 and draft bundles remain unavailable.
- STEP 5~6 rehearsal: source_handoff.rehearse_source_handoff selects each specification group independently, preserving correct groups even when another source is missing or unready. It validates context chunk content/identity against the actual supplied corpus, calculates search/context RequirementEvidence separately, and distinguishes complete/partial/missing/not_ready/unresolved/not_applicable. A missing required footnote cannot be marked complete. Here search is offline structure-group selection, not evidence of live ranking. production_enabled always false in the returned rehearsal result.

## Local validation

Actual executed: tests/test_day5_source_query.py + tests/test_day5_source_hybrid.py + tests/test_day5_source_connection.py = 155 passed (0.41s; 73 + 59 + 23); existing #106 contract test = 76 passed (0.12s). The complete source-query/recognition/B03, full #106 schemas, ChunkStore, RRF, vector/remote adapters, existing structure matching/relations/engine and changed modules were used. Loader dataclasses were copied from the existing file; unused figure resolution, embedding, SQL/Chroma collection, BM25 and unused dependencies were replaced/blocked. base._search_one was an exact function excerpt, not the entire base module. This was not a full repository checkout or live DB test.

Installation attempted separately for kiwipiepy, rank-bm25, chromadb, psycopg[binary]; no distributions were available in this environment. The actual Kiwi/BM25/Chroma/pgvector integration and full pytest remain unverified. No API/DB request was made. The new fixture's values, pages and paths are synthetic, not original product specifications.

## Actual handoff gates (HOLD)

1. Data owner: v3 active metadata, validated parsed cells (including row/column semantics, conditions, units, model applicability, page spans, footnote edges) and verified index/manifest for both BRO documents. main still has the four v2 active records at review.
2. Agree reviewed query-to-item/condition mapping and a trusted atomic bundle format with data and generation owners. Current C08 loader accepts v2 legacy rows offline and explicitly disables G03 draft. Do not fake validated state, enable draft or reuse old evidence pins. Synthetic Bundle in tests is not a loadable production format.
3. Execute original PR tests with real project dependencies and actual source-scoped backends, including first-step guard, actual B03 and old retrieval regression.
4. Connect source queries, hybrid candidates, reviewed atomic groups and actual context packing in the runtime path with validated ready_document_ids; the offline handoff must NOT be passed as production evidence. The context rehearsal checks membership but does not implement context packing or invoke generation.
5. Agree consumer with generation owner: same per-requirement ID, source policy, condition/unit, original record and required anchors, final context state, actual 1-based PDF citation. Integrate the real consumer; replay the reported nine cases and confirm independent source dispositions. Real API calls only after approval.
6. Verify old and new evidence/answer regressions and API contract. Team merge and deployment only after separate approval.

No changes to main, #107/#108 branches, official API, generation code, scoring, existing structure loader, runtime configuration, raw PDFs or operating DB. No paid API.


## F02/F03 review follow-up
Reject negative/excluded measurement bindings even if reviewed labels contain the same positive tokens. Reuse evidence_fingerprint with asdict(Bundle) and independently supplied source hashes and expected digest (EvidencePin). This pins source/citation metadata, atomic records and edges, in addition to the existing ranking fingerprint. No pin or mismatch => not_ready. The caller must obtain the pin from independent approval; do not compute the expected digest from the runtime bundle and call that verification. Tests use explicit synthetic pins only. Actual reviewed binding, v3 loader/manifest and production authorization remain HOLD.
