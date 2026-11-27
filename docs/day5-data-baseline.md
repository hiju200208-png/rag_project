# DATA STEP 0 — VERSION A baseline freeze and append-only guard

Temporary data owner: zciop-nk while data owner is absent. Scope H01/H02/H10/H12. No Rev5, no operations changes.

## Verified / HOLD

- Main inspected at 2afc01466f06dd8a0472a715745bf59f466c96b7; active metadata blob fabe8377f9f8b0272db920169b6dd54e43cc6aad; notice blob 863ab705c53643dd321873cd768696eda13aa507. #104 draft extends exactly four unchanged records with two BRO records. Notice reference only, final evaluation instructions not confirmed.
- Local PDF SHA-256 and actual page count verified again: MAN-INKJET-CVT830 466 / 8887de50224f50958ce4652873feb1761904176854e3f70517e6710a9d401287; MAN-LASER-CVL2508 633 / b53fe97856ebb4cf5c7c1a1f0c21893452bd70337363a4e16e4f5b64e0992280; BRO-INKJET-T830 8 / 9e91abc9a92ca6fa0e7ff5178b2228d5fa931732b4cde043a616051524f7adad; BRO-LASER-L2805 6 / 74f6a2f8f628ae346593f52b6d330a0cba95e2f8f9f4edc53d5f2c27e9988949.
- QSG files and actual original chunks.jsonl / index/manifest.json are unavailable in this execution environment. Existing 1836 / eb40072bd2dd is historical plan evidence, not a verified current runtime. No live DB access. Obtain read-only copies of the last approved four-source corpus, full manifest and QSG originals in an authorized team environment. Keep originals outside Git.
- #93 (daa0f8c) is separate: owner reports 1836 -> 1800, 114 changed, 38 removed, 2 added; full Day-3 regression not run in that PR. It changes parse_pdf, table_rows, chunk and prepare_server. Do not merge/import it into this brochure-only baseline without separate regression and explicit team decision.
- Existing parse_pdf.main skips QSG only; chunk.main uses qsg builder or generic manual builder. Do not activate draft metadata and run those default mains: BRO is not yet routed and existing output can be overwritten. Develop isolated brochure candidate producer next.
- #101 env and runtime manifest are separate server gates. No change to server config or official submission.

## Subsequent baseline verification (recorded in PR #112; not rerun in this revision)

- The later authorized local run recorded six PDF originals verified, 1,836 exported chunks (MAN inkjet 758 / MAN laser 1,032 / QSG inkjet 32 / QSG laser 14), no duplicate IDs, matching manifest fingerprint eb40072bd2dd…, and a separate local baseline pin.
- This supersedes the initial input-unavailable status above for that historical run only. The files and pin are not present in the current review environment. Physical vector contents, runtime and append-only brochure candidate remain unverified.

## New read-only guard

src/data/day5_baseline.py checks active/draft/notice consistency, PDF hashes/pages/byte counts, existing exported JSONL + manifest fingerprint and document counts, and append-only candidates with an independent baseline pin. Reuses existing Chunk, chunks_fingerprint and evidence_fingerprint. Full old JSONL line records and order must remain unchanged. Does not approve atomic structures or verify physical vector index data. Expected count 1836 is a historical baseline constraint; if actual approved baseline differs, stop and agree a new reference rather than bypassing it.

Example (authorized local copy, repository root):
```
python -m src.data.day5_baseline --active data/metadata.json --draft data/metadata.day5.draft.json --notice data/notices/2026-11-27.json --raw-dir data/raw --chunks data/processed/chunks.jsonl --manifest index/manifest.json
```
Save verified report separately and review it before candidate generation; use --candidate and --baseline-pin to compare an isolated candidate. The command does not write files or connect to services. HOLD / exit 2 if inputs unavailable, exceptions on mismatches; actual operation requires separately approved artifacts and actual runtime checks.

## Review hardening

- Enforce explicit paired CLI arguments: chunks + manifest, candidate + baseline pin; candidate verification also requires the first pair. A partial request fails before input reads.
- Require exact brochure IDs and per-document target/excluded model sets, rather than just membership in the original ten-model union.
- New synthetic regression cases cover incomplete CLI argument combinations and incorrect but otherwise in-scope brochure model assignments. No runtime approval is implied.

## Validation

Local pytest: 21 passed in 0.18s, synthetic inputs. Existing full Chunk schema and actual corpus module checked by git hash-object in isolated harness; not a complete repo or live backend. Original PDF checks independent of unit tests. Actual 1836 baseline freeze remains HOLD. No original PDF, source text, chunk export, embedding or credentials committed. No main merge, paid API, DB or deployment.
