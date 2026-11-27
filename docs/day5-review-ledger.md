# WORK 01 — review ledger (offline, not a fact approval)

Use the local #115 facts_review.json. No PDF, extracted text, filled ledger or derived facts in Git.

- Initialize: python -m src.data.day5_review_gate --draft <private>/facts_review.json --ledger <private>/review_ledger.json --init
- Check: python -m src.data.day5_review_gate --draft <private>/facts_review.json --ledger <private>/review_ledger.json
- Pending/hold returns exit 2. Ledger completion is a coverage check only; it is not source approval or permission to index.
- For each candidate, record reviewer, rationale and separate item/value/unit/condition/qualifier atoms, with explicit applies/not_applicable decisions for every detected note. Compare against original table headers, cells and full notes. Symbols/blank entries stay held or are explicitly excluded; positive or negative support from other sources requires a later verified evidence mapping, not inferred polarity.
- The ledger is tied to exact draft bytes; independent reviewer/source checks and trusted bundle pins remain required. It does not establish that typed atom text is semantically true, that all note markers were detected, or that exclusions are justified.
- Source table pages inspected in the project viewer: inkjet pp. 6–7, laser p. 5. Review priorities: paired measurement conditions, merged model columns, cross-page footnotes, list completeness, explicit negative support vs missing evidence. Raw files could not be materialized in this session; local facts_review.json and baseline exports unavailable. No actual candidate approvals or real-data run claimed.
- Isolated synthetic unit tests: 12 passed. Full repository and CI not run in this session.

No change to runtime, main, existing corpus or API. Rev5 excluded.
