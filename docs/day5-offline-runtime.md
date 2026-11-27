# Isolated VERSION A runtime handoff

The existing #125 isolated CI checks out the exact candidate HEAD and runs the
locked Kiwi/BM25, Chroma and local pgvector regression suite. After tests pass
it builds an offline wheelhouse, installs it into a fresh venv with
`--no-index`, checks imports and exports a short-lived Actions artifact.
Only selected tracked source, public DEV questions/catalogs and dependency
wheels are packaged; no PDFs, extracted private chunks, private QA, index,
API keys, environment files, logs or deployment credentials are included.

Artifact: `version-a-offline-linux-py313` (Linux x86_64 Python 3.13).
Check SHA256SUMS.txt and HEAD.txt before use. Source archive is not a git
checkout; do not falsely claim git provenance for a source-only extraction.
For team execution use a clean isolated checkout of the exact HEAD, install
the wheelhouse in a new venv via pip --no-index, and use the private N07–N12
handoff with the correct HEAD pin and independently verified source hashes.
Never run the generic server rebuild against the production index.
The artifact is not a hosted live Agent and contains no real data/index;
real corpus retrieval and vector queries remain separately authorized checks.
No production activation, no API calls and no changes to main/Rev.
