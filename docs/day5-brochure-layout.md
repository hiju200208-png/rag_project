# DATA STEP 1 — Brochure layout candidate (H03/H04)

The team manual parser and table_rows are specialized for unruled manual tables and font-based hierarchy. Keep them unchanged. The separate producer uses the installed PyMuPDF layout primitive for ruled brochure grids; the existing numeric forward footnote producer is unchanged. No new dependency, no active metadata or default parse/chunk dispatch change.

## Local validation
Actual PyMuPDF 1.26.7, official two PDFs hash, byte length and page count checked. Both documents extracted (14 pages, 2,701 text spans), visual rendering checked on the three detected specification table pages. 12 synthetic geometry tests passed in 0.14s. Test and source blob identities verified. Counts:

| document / PDF page | item rows | section rows | target-bearing physical value cells | target-model-cell incidences |
|---|---:|---:|---:|---:|
| BRO-INKJET-T830 / 6 | 36 | 9 | 36 | 36 |
| BRO-INKJET-T830 / 7 | 44 | 10 | 56 | 88 |
| BRO-LASER-L2805 / 5 | 43 | 8 | 43 | 43 |
| Total | 123 | 27 | 135 | 167 |

All three tables and item rows have layout_candidate state, not reviewed or approved facts. All target models belong to the source catalog; shared headers retain their out-of-scope models separately. Physical cells and model incidences are distinct counts, not independently validated atomic fact counts. A count matching a teammate report does not establish equivalent output. Report commit f6ea83dd0ff8 was not accessible on the team remote (422); no import or overwrite of teammate work.

## Use
At repository root, in an authorized local workspace, with the existing local dependency group installed:

```
python -m src.data.day5_brochure_layout --metadata data/metadata.day5.draft.json --raw-dir data/raw --output <private-review-dir>/brochure_layout.json
```

Explicit output must not exist. Original PDFs, extracted text/spans/rows and any review output must stay outside Git and outside public distribution. Do not write to the active corpus or index directories.

## Next review gate
DATA STEP 2: manually review row labels, original text, conditions and qualifier preservation, shared-model exceptions inside cells, symbols/legends and lists, roman/symbol footnote markers and links (including earlier pages), text outside tables, exact spans and source pages. Never infer missing support or promote layout candidates to reviewed records. DATA STEP 3: only after review, build append-only chunks and compatible records/edges with #112 verified baseline. Actual runtime loader and candidate index remain HOLD. No paid API, main merge, DB, deployment, official scoring, or Rev5.
