# Offline private QA retrieval diagnostic (VERSION A)

No provider call, no official score, no hidden data, no production index replacement. Use team-private draft files, independently check the archive/manifest hashes; the draft pin proves identity only, not human approval. Existing 100-question and DEV/Day3/Day4 sets remain separate. Actual fact/answer scoring and independent QA review remain with the team.

```powershell
python -m src.evaluation.day5_private_retrieval --chunks PRIVATE/chunks.v3.jsonl --labels PRIVATE/qa_fact_labels.draft.json --questions PRIVATE/qa_questions.draft.json --pin PRIVATE/qa_manifest.draft.json --output PRIVATE/kiwi_bm25_diagnostic.json
```

This builds the real existing Kiwi/BM25 in memory, not Chroma or hybrid retrieval. Explicit query-derived model/source scope only; does not use gold to rank. Optional --replay accepts observed ordered chunk IDs (max 20) as a JSON query-id mapping; replay origin is unverified, so pin the external run/commit separately. Report any/all exact chunk recall, complete groups, page coverage and scope violations at 5/20, excludes pending missing-anchor cases from complete-page denominator. No-gold rows are NOT scored for answerability. Human review is required for raw '-' observations, marketing note provenance and actual answers. Do not commit input or result files. Use a fresh output path; no API calls.
