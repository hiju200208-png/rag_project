# VERSION A opt-in request-path candidate

Explicit resolved multi-source / multi-model requirements only (2–4, distinct source/model scopes). Default OFF, B_hybrid only. Require independent corpus and evidence pins and both loaded index fingerprints/count/order. Runtime consistency check, not source semantic approval or full physical-index attestation. Normal startup preflight remains mandatory. Search each requirement with scoped BM25/vector, cache identical query embeddings, reserve first candidate per requirement and fill Top20 round-robin. Existing generator and grounding retained. No claim of verified fact groups; H11 remains separate. Other questions retain legacy behavior. Extra embeddings may increase latency and usage. No live activation or paid calls. Env: RAG_DAY5_SCOPED_CANDIDATE=1, RAG_DAY5_CORPUS_PIN, RAG_DAY5_EVIDENCE_PIN (full independent SHA-256 values). Keep OFF until evaluated.


## Optional single-brochure specification experiment

An explicitly requested brochure can be absent from the generator's context
even when ordinary retrieval finds it further down the ranking. The original
scoped candidate only admits multiple independent source/model scopes.
`RAG_DAY5_SINGLE_BROCHURE_CANDIDATE=1` is a separate opt-in extension for one
resolved specification/numeric requirement, one exact model, and one
explicit applicable brochure document. It also requires
`RAG_DAY5_SCOPED_CANDIDATE=1` and the existing independent corpus/evidence
pins. Both switches remain default OFF. No broadened route for ambiguous,
negated, source-unspecified or manual-only requests; no H11 approval or
production enablement. The existing per-scope search, quarantine, reservation
and grounding still apply. Synthetic tests check admission and reservation;
real ranking/context quality and API impact need paired evaluation.
