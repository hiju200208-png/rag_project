"""Offline preflight: verify source PDFs and derive a candidate evidence pin.
No DB access, embedding, API call, file change, or activation. The printed pin
must be reviewed and set independently in the deployment configuration.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from src.common import config
from src.generation.integration import _source_hashes
from src.retrieval.corpus import ChunkStore, chunks_fingerprint, evidence_fingerprint
from src.retrieval.verified_context import prepare_bundle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", type=Path, default=config.ROOT / "data/structure/footnote_records.json")
    parser.add_argument("--review", type=Path, default=config.ROOT / "data/structure_review.json")
    args = parser.parse_args()
    chunks = ChunkStore.from_file().all()
    print("CORPUS_COUNT:", len(chunks), flush=True)
    print("CORPUS_FINGERPRINT:", chunks_fingerprint(chunks), flush=True)
    hashes = _source_hashes()
    structure = json.loads(args.records.read_text(encoding="utf-8"))
    review = json.loads(args.review.read_text(encoding="utf-8"))
    pin = evidence_fingerprint(chunks, hashes, structure={"structure": structure, "review": review})
    bundle = prepare_bundle(chunks, structure, review, hashes, expected_fingerprint=pin)
    print("SOURCE_PDFS_VERIFIED:", len(hashes))
    print("APPROVED_ROOTS:", len(bundle.reviewed_root_ids))
    print("CANDIDATE_EVIDENCE_PIN:", pin)
    print("PREFLIGHT_PASS (offline only; no deployment or approval)")


if __name__ == "__main__":
    main()
