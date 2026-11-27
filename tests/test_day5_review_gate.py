import json

import pytest

from src.data.day5_review_gate import report, template


def draft():
    return json.dumps({"schema": "day5-brochure-fact-review-draft", "production_enabled": False,
        "notes": [{"note_id": "n", "document_id": "d"}], "cells": [{"candidate_id": "c",
        "document_id": "d", "verified": False, "review_status": "pending", "notation": "text",
        "candidate_note_ids": ["n"], "unresolved_note_labels": [], "source_spans": [{"pdf_page": 1}]}]}).encode()


def reviewed(raw):
    ledger = template(raw)
    ledger["reviews"][0].update(decision="reviewed", reviewer="test", reason="synthetic review",
        note_decisions={"n": "applies"}, atoms=[{"item": "rate", "value": "12", "unit": "ppm",
        "condition": "A4", "qualifier": "max", "note_ids": ["n"]}])
    return ledger


def test_pending_is_not_approval():
    raw = draft()
    out = report(raw, template(raw))
    assert out["pending"] == 1 and out["state"] == "needs_review"
    assert not out["production_enabled"] and not out["semantic_approval"]


def test_reviewed_is_not_approval():
    raw = draft()
    out = report(raw, reviewed(raw))
    assert out["reviewed_atom_candidates"] == 1 and out["state"] == "ledger_complete"
    assert not out["production_enabled"] and not out["semantic_approval"]


@pytest.mark.parametrize("fault", ["missing", "duplicate", "stale", "note_pending", "note_missing", "no_reviewer", "duplicate_atom", "symbol", "unresolved", "no_span"])
def test_reject_incomplete_or_unbound_review(fault):
    raw = draft()
    if fault in {"symbol", "unresolved", "no_span"}:
        data = json.loads(raw)
        key, val = {"symbol": ("notation", "symbol"), "unresolved": ("unresolved_note_labels", ["x"]), "no_span": ("source_spans", [])}[fault]
        data["cells"][0][key] = val
        raw = json.dumps(data).encode()
    ledger = reviewed(raw)
    r = ledger["reviews"][0]
    if fault == "missing": ledger["reviews"] = []
    elif fault == "duplicate": ledger["reviews"].append(r)
    elif fault == "stale": raw += b" "
    elif fault == "note_pending": r["note_decisions"]["n"] = "pending"
    elif fault == "note_missing": r["atoms"][0]["note_ids"] = []
    elif fault == "no_reviewer": r["reviewer"] = ""
    elif fault == "duplicate_atom": r["atoms"].append(r["atoms"][0])
    with pytest.raises(ValueError):
        report(raw, ledger)
