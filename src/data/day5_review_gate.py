"""Offline review ledger for #115. Reports coverage; never approves production."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _unique(rows, key):
    result = {}
    for row in rows:
        value = row[key]
        if not isinstance(value, str) or not value or value in result:
            raise ValueError(f"invalid or duplicate {key}")
        result[value] = row
    return result


def template(raw):
    draft = json.loads(raw)
    if (draft.get("schema") != "day5-brochure-fact-review-draft"
            or draft.get("production_enabled") is not False):
        raise ValueError("expected inactive fact draft")
    cells = _unique(draft["cells"], "candidate_id")
    notes = _unique(draft["notes"], "note_id")
    if not cells:
        raise ValueError("empty candidate set")
    reviews = []
    for cid, cell in cells.items():
        if cell.get("verified") is not False or cell.get("review_status") != "pending":
            raise ValueError("unexpected candidate approval")
        links = cell["candidate_note_ids"]
        if len(links) != len(set(links)) or any(
            n not in notes or notes[n]["document_id"] != cell["document_id"] for n in links
        ):
            raise ValueError("invalid candidate note link")
        reviews.append({"candidate_id": cid, "decision": "pending", "reviewer": "",
                        "reason": "", "atoms": [], "note_decisions": {n: "pending" for n in links}})
    gaps = _unique(draft.get("coverage_gaps", []), "gap_id")
    return {"schema": "day5-review-ledger-v1", "draft_sha256": _sha(raw),
            "production_enabled": False, "reviews": reviews,
            "coverage_reviews": [{"gap_id": g, "decision": "pending", "reviewer": "",
                                  "reason": ""} for g in gaps]}


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def report(raw, ledger):
    expected = template(raw)
    if (ledger.get("schema") != expected["schema"] or ledger.get("draft_sha256") != expected["draft_sha256"]
            or ledger.get("production_enabled") is not False):
        raise ValueError("ledger source or schema mismatch")
    cells = _unique(json.loads(raw)["cells"], "candidate_id")
    reviews = _unique(ledger["reviews"], "candidate_id")
    if set(cells) != set(reviews):
        raise ValueError("incomplete candidate coverage")
    gap_expected = _unique(expected["coverage_reviews"], "gap_id")
    gap_reviews = _unique(ledger.get("coverage_reviews", []), "gap_id")
    if set(gap_expected) != set(gap_reviews):
        raise ValueError("incomplete geometry gap coverage")
    # An unresolved model-column mapping cannot be approved or dismissed by
    # the ledger alone. Correct extraction then regenerate and review.
    if any(g["decision"] != "pending" for g in gap_reviews.values()):
        raise ValueError("geometry gaps require corrected extraction")
    counts = dict.fromkeys(("pending", "hold", "excluded", "reviewed"), 0)
    atoms = 0
    for cid, cell in cells.items():
        r = reviews[cid]
        decision = r["decision"]
        if decision not in counts:
            raise ValueError("invalid decision")
        nd = r["note_decisions"]
        if set(nd) != set(cell["candidate_note_ids"]) or any(
            v not in {"pending", "applies", "not_applicable"} for v in nd.values()
        ):
            raise ValueError("incomplete or invalid note review")
        if decision != "pending" and not (_text(r["reviewer"]) and _text(r["reason"])):
            raise ValueError("reviewer and rationale required")
        if decision == "excluded":
            if r.get("exclusion_kind") not in {"duplicate", "not_a_fact", "out_of_scope"}:
                raise ValueError("explicit exclusion category required")
            if not cell["source_spans"] or not _text(r.get("exclusion_evidence")):
                raise ValueError("source-backed exclusion rationale required")
            if cell["notation"] in {"symbol", "blank"} and r["exclusion_kind"] == "not_a_fact":
                raise ValueError("ambiguous notation requires explicit source review")
        if decision == "reviewed":
            if (cell["notation"] != "text" or cell["unresolved_note_labels"]
                    or not cell["source_spans"] or "pending" in nd.values() or not r["atoms"]):
                raise ValueError("unresolved source evidence")
            seen = set()
            linked = set()
            for a in r["atoms"]:
                fields = ("item", "value", "unit", "condition", "qualifier")
                if not all(isinstance(a[k], str) for k in fields) or not _text(a["item"]) or not _text(a["value"]):
                    raise ValueError("invalid atomic fields")
                key = tuple(a[k] for k in fields)
                ids = a["note_ids"]
                if key in seen or len(ids) != len(set(ids)) or any(nd.get(n) != "applies" for n in ids):
                    raise ValueError("duplicate atom or unreviewed note")
                seen.add(key)
                linked.update(ids)
            if linked != {n for n, v in nd.items() if v == "applies"}:
                raise ValueError("applicable note omitted from atoms")
            atoms += len(r["atoms"])
        elif r["atoms"]:
            raise ValueError("non-reviewed candidate has atoms")
        counts[decision] += 1
    return {"cells": len(cells), **counts, "reviewed_atom_candidates": atoms,
            "geometry_gaps": len(gap_reviews),
            "state": "needs_review" if counts["pending"] or counts["hold"] or gap_reviews else "ledger_complete",
            "production_enabled": False, "semantic_approval": False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--draft", type=Path, required=True)
    p.add_argument("--ledger", type=Path, required=True)
    p.add_argument("--init", action="store_true")
    a = p.parse_args()
    raw = a.draft.read_bytes()
    if a.init:
        with a.ledger.open("x", encoding="utf-8") as f:
            json.dump(template(raw), f, ensure_ascii=False, indent=2)
    result = report(raw, json.loads(a.ledger.read_bytes()))
    print(json.dumps(result, ensure_ascii=False))
    return 2 if result["state"] == "needs_review" else 0


if __name__ == "__main__":
    raise SystemExit(main())
