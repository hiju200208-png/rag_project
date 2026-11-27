# Day-5 search → generation consumer candidate (offline)

## Consumer boundary

Use prepare_source_consumer_candidate in src/retrieval/source_consumer.py on the stacked #109 branch, with existing SourceQuery and #106 RequirementSource/RequirementEvidence. No new public API fields. This is a callable integration candidate, not a deployed or approved runtime. The returned production_enabled is false. Never connect a synthetic validated Bundle to production.

Inputs: actual ChunkStore, BM25 and vector adapters, caller-supplied embed function, independently validated ready_document_ids, reviewed mapping from each requirement to exact FactRequirement, approved structure Bundle, explicit context chunk budget. Existing C08 cannot yet load a validated atomic v3 bundle; the data owner and consumers must agree a reviewed format and independent manifest before real integration. No fabricated bindings, automatic review promotion, or fallback to unrestricted search.

Output fields:
- analysis.requirements: exact requirement IDs, model, item, measurement conditions, requested unit, source policy and allowed documents.
- ranked: scoped candidates per requirement, or None if search could not safely start. Not verified facts.
- selections: verified-group candidates with fact.value_text/unit/condition_text, original source_spans/source_pages, records, relation edges and required anchor IDs. Group must have a root anchor in the scoped ranking; linked reviewed anchors can be included. Do not infer other facts from the same chunk.
- search/context: #106 RequirementEvidence aligned by requirement_id. Final context state is recomputed from actual included chunks. No result is an independent guarantee of answer correctness.
- chunks: original Chunk objects selected within max_chunks. Whole groups admitted in requirement order; shared anchors deduplicated. This is a chunk-count candidate, not the production prompt token budget.

## Generation owner integration review

Consume each requirement independently. Only context-complete groups may be considered for the verified specification path; still validate the answer's model/item/condition/value/unit, authorized document, original record provenance and citation. If a group is partial/missing/not_ready/not_applicable/unresolved, do not present its unsupported fact as verified. Preserve other complete groups. RetrievalError is an error, not absence of evidence. The consumer must check that its rendered context still contains the actual required anchors; the candidate's chunk budget does not guarantee a rendered token budget or the official maximum five citations.

A4/Letter swapped values, wrong document citation, missing linked footnote, context truncation, repeated citations and partial-source replies are regression cases. Use generation owner's nine reported original replay cases only for testing, never to encode answers in retrieval. Keep official /agent/invoke contract unchanged.

## Status and next gate

10 new synthetic tests plus #107~#109 = 165 passed (0.31s) in the existing isolated harness. New consumer tests inject ScopedSearch; no live backend claims. Existing B03 and structure engine used; actual packages and real v3 bundle unavailable. Actual generation rendering/validation, team runtime integration, independently validated reviewed bindings/bundle, real index and end-to-end API remain HOLD. No change to main, scoring, DB, generation code or API; no paid calls.

The generation owner may review the interface and exercise this candidate in isolation now. This is not an instruction to deploy or use it as proof that the connection is ready.
