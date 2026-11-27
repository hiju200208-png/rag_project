# Offline private QA retrieval diagnostic (VERSION A)

No provider call, no official score, no hidden data, no production index replacement. Use team-private draft files, independently check the archive/manifest hashes; the draft pin proves identity only, not human approval. Existing 100-question and DEV/Day3/Day4 sets remain separate. Actual fact/answer scoring and independent QA review remain with the team.

```powershell
python -m src.evaluation.day5_private_retrieval --chunks PRIVATE/chunks.v3.jsonl --labels PRIVATE/qa_fact_labels.draft.json --questions PRIVATE/qa_questions.draft.json --pin PRIVATE/qa_manifest.draft.json --output PRIVATE/kiwi_bm25_diagnostic.json
```

This builds the real existing Kiwi/BM25 in memory, not Chroma or hybrid retrieval. Explicit query-derived model/source scope only; does not use gold to rank. Optional --replay accepts observed ordered chunk IDs (max 20) as a JSON query-id mapping; replay origin is unverified, so pin the external run/commit separately. Report any/all exact chunk recall, complete groups, page coverage and scope violations at 5/20, excludes pending missing-anchor cases from complete-page denominator. No-gold rows are NOT scored for answerability. Human review is required for raw '-' observations, marketing note provenance and actual answers. Do not commit input or result files. Use a fresh output path; no API calls.


## QA v2.2 draft compatibility

The same read-only diagnostic accepts `day5-private-qa-v2.2-pin` and the exact full draft label/question files (`qa_fact_labels.v2.2.draft.json`, `qa_questions.v2.2.draft.json`, `qa_manifest.v2.2.draft.json`). It verifies the existing archive hashes, corpus identity, counts and case states; do not rewrite the pin or rename a filtered subset to bypass checks. HOLD cases retain their individual diagnostic rows but are excluded from aggregate gold retrieval metrics; observation-review cases remain explicitly tagged. None of these results grants H11 or label approval.

**Recovery caution:** the generic `prepare_server` regeneration path can rebuild the original four-document chunks rather than the pinned six-document export. For this rehearsal do not run it in rebuild mode; use the data-owner's verified private export and an isolated environment, and run `python -m src.data.build_index --check` on the existing physical indexes. Never replace an active deployment or rebuild using a paid provider without approval. Capture a fresh runtime manifest after checking the actual HEAD, questions, six source PDFs, corpus and index. A disabled/missing H11 remains pending; do not suppress the issue.


## Existing private server bundle mode

On a trusted, isolated copy outside the repo, pass the normal full private QA
inputs and add `--saved-index-dir <copy/index> --index-manifest-sha256 <full SHA from owner> --bm25-sha256 <full SHA from owner>`.
Do not calculate a trust pin from an untrusted pickle and then treat it as
independent authorization. This uses the team's existing physical index
check (including stored-vector self-query), verifies BM25 order, and ranks
with the saved Kiwi/BM25 tokens; no rebuild or embedding provider call.
Use only a disposable copy because opening Chroma may update internal
database state. Keep output outside repo/index. This is lexical diagnostic,
not real question-vector/Hybrid retrieval or generation, and no H11 approval.
