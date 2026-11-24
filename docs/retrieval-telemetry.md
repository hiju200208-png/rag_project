# B06 — Retrieval efficiency and observability

Independent main-based changes, no ranking, API contract, models, index or generation policy change.

- `telemetry.capture()` isolates a request using ContextVar. The retrieval runner and API local request log include a versioned `retrieval_trace` field. Direct callers can use the context manager; without it search behavior is unchanged.
- Each search records requested method, actual base, status, latency, candidate count, stage calls/errors/ms (embedding, vector, BM25, spec BM25, RRF, first step). Rerank status is not_attempted, skipped, success or fallback with reason, reported latency and actual LLM usage. Future B05 SearchOutcome fields are read if available.
- `embedding` counts vector.embed invocations; `embedding_reuses` counts in-request reuse through the baseline closure; `embedding_sdk` counts SDK create calls, not transport retries. Token count sums provider-reported total_tokens only; null means no reported usage. The embedding stage includes the SDK stage, so do not add nested timings. B04/B05 direct cached-vector reuse is not included in the closure's reuse counter unless the integration explicitly instruments that path. B05 recovery counts/reason and proposed context size are read from SearchOutcome, not inferred. Context size is not the actual generation context after deduplication.
- API `usage` and its cache_hit meaning stay unchanged. No new provider call or persistent query cache. No query, response or chunk body added to server trace. Existing search experiment log remains governed by public DEV/scratch rules. No new log of Hidden content.
- Stage counters are attempts; SDK retries and actual billed cost cannot be inferred. No estimated tokens or cost are presented as real usage. Missing timing for a stage means it was not measured, not zero.
- Integration: reconcile the small base.py changes with #49/#52/#54 (retain new model recognition, weighted RRF, recovery, original candidate order). #51 bm25.py/rerank.py remain untouched. For B05 direct cached vector path, add telemetry.embedding_reuse() at the actual reuse point and measure the recovery policy call if desired, without changing policy. Verify latest merged code before deployment.

Local verification:
`python -m pytest -q tests/test_retrieval_telemetry.py tests/test_retrieve.py tests/test_embedding.py tests/test_search_log.py tests/test_api_v0.py`
Run full pytest and Ruff. Compare trace on/off with identical cached embeddings and mock reranker; candidate IDs, scores, API response, actual usage must remain unchanged. Verify errors and simultaneous requests produce independent traces. Inspect a DEV search run in scratch and a local API log for stage counts and missing fields. Compare P95 using same corpus, same method, same input, no overlapping server load. No new paid API calls without approval.

## Integration update
- B03/B04/B05 and family comparison are preserved. B04's embedding closure records cache reuse, and B05's cached-only recovery path now records each vector reuse without a new embedding call. All other B06 files retain their reviewed implementation.
- Full real-index/fixture/API regression remains required before production merge. Isolated telemetry tests do not establish end-to-end safety.
