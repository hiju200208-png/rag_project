# VERSION A — isolated cross-stack integration candidate

Inputs: main 357c83e08b527afd8cc59e0c935b6f3102650bac, retrieval #113 dfe389ec3805e39fa9b11ae2e6849f140c7eb405, data #115 6ef6fdcaefa7dc7d28b3c193b1d14b37dabe20d2. This branch joins both code stacks only. Existing PRs remain independent; do not merge this aggregate PR into main in parallel with the underlying PRs.

The combined CI exercises the real dependency retrieval tests and synthetic data pipeline together, including candidate-export -> ChunkStore -> real BM25/Chroma with deterministic synthetic vectors. A scoped retrieval candidate is not an approved fact. Missing reviewed structure bundle/ready manifest must not produce a complete generation context. No real corpus, API, index deployment or paid embedding.

Next: independent semantic review and source-bound Record/Edge bundle, mixed brochure/manual procedures, actual candidate index, generation-owner connection, S7 and manifest. Actual API regression must cover 02/23 normal abstention, 07/30 model support and PDF citation, compound partial answers. No hardcoded question IDs in runtime. Never transfer source PDFs or derived text to Git.
