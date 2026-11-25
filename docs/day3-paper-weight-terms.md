# Day-3 paper-weight vocabulary aliases

Public Brother manuals use the labels “용지 무게” and “중량” for paper specifications (for example, inkjet manual PDF page 64 and laser manual PDF page 625). Add only explicit lexical equivalents: 평량, grammage, 용지/종이 중량. No numeric values, unit conversion, page routing, model capability, or inferred answer. General body/product mass, document load and thickness remain unchanged. Excluded explicit terms do not add this alias; an independent positive mention can still trigger it.

The existing BM25 expansion pipeline adds unique tokens not present in the original question. Original text, vector query, model filters, candidate scoring, generation, and index remain unchanged. No new API calls or embeddings. Lexical matching may alter BM25 and downstream candidate rank; ranking improvement is not asserted without same-corpus offline comparison. No official hidden items or labels are used for implementation or tests.

## Offline validation results

- Base: d389d224a066434a2d9c925d24be01771567d213
- Corpus: 1820 chunks
- Fingerprint: a8ae9aecff7b85e4141c5f5f51efe888165816b6290af5b1ba0e7c3eff548f57
- Related pytest: 181 passed
- Full pytest: 1238 passed, 1 skipped
- Ruff and git diff check: passed
- API calls: 0

### BM25 comparison

Same corpus, same BM25 index, same model filter.
Only the manual lexical expansion policy differs.

| Case | Before signal rank | After signal rank |
|---|---:|---:|
| P01 | Outside top 20 | 1 |
| P02 | Outside top 20 | 3 |
| P03 | Outside top 20 | 2 |
| P04 | 1 | 1 |

Four negative controls retained identical expansion tokens,
rankings and scores.

### Limitations

Paper-weight lexical signals are not independently reviewed
gold evidence. ADF document weight and print media weight
must be distinguished. Device mass can still rank higher
than paper-weight evidence.

No claim of hybrid retrieval, answer accuracy or official
evaluation improvement is made.

Item, unit and condition matching remains a separate
structure retrieval task. No ranking policy, production
index, vector query or generation changes were made.
