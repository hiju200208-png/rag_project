# VERSION A combined rehearsal (not deployment)

Pinned inputs: main 357c83e08b527afd8cc59e0c935b6f3102650bac; #116 329db32155b3191cacc8663e017d952974043aca; #118 8b4f88f92509fc8496a5561336873deb6472decb; #121 31585f49d08594d9d37774ae19b5a1ad9dc8cb64. Complete tree comparison against main showed zero overlapping changed blob paths across the three PRs. This branch imports #118 and #121 exact blobs, adds the four-document metadata snapshot from main and targeted cross-PR checks. No production flags, private corpus, reviewed labels, secrets or paid calls. Existing #116 source-aware path remains offline; #118 active catalog is not proof of runtime readiness.

For the original four-document catalog in private reproduction, pass --active data/metadata.day5.baseline.json and --catalog data/metadata.json. Do not treat an activated six-document catalog as the historical four-document baseline. Pending: corrected export, review approval, real private reproduction, actual runtime integration, full evaluation and team GO/HOLD. The default answer path is not automatically protected by the candidate quarantine. Do not merge or deploy this rehearsal without team review.

## Second rehearsal update

#121 advanced to 62756461dfbb648a716e9c985d807da54b770032; exact new blobs imported and its selection/network tests included. A model applicability tag alone is not a closed-world unsupported claim; the selection change still needs independent semantic review, especially for generic brochure marketing and negative support conclusions. No generation-owner code altered by this integration update.

`src.ops.day5_reviewed_rehearsal.prepare_reviewed_rehearsal` connects a separately pinned physical Chroma/BM25 index and semantic review package to per-requirement actual ranking and the real generation owner's prompt/context renderer. It returns an offline packet, not an API answer. Explicit supplied query embeddings and token estimator required; unreviewed or legacy queries are not promoted. Synthetic tests only; private data approval and actual runtime dispatch remain pending.
