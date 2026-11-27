"""Synthetic review hardening; never real source data."""
import json
import pytest
from copy import deepcopy

from src.data import day5_candidate_chunks as cc
from src.data.day5_brochure_facts import build_draft
from src.data.day5_review_gate import report, template
from test_day5_brochure_facts import sample
from test_day5_review_gate import draft, reviewed


def enc(x):
    return json.dumps(x, sort_keys=True).encode()


def test_partial_geometry_preserves_good_rows_and_blocks_export():
    layout, regions = sample()
    table = layout["documents"][0]["pages"][1]["tables"][0]
    table.update(state="unresolved", columns=[{"models":["A"]}])
    table["rows"].append({"state":"unresolved", "row":2})
    d = build_draft(layout, regions)
    assert len(d["cells"]) == 2 and len(d["coverage_gaps"]) == 1
    raw = enc(d)
    l = template(raw)
    assert report(raw,l)["geometry_gaps"] == 1
    assert report(raw,l)["state"] == "needs_review"
    l["coverage_reviews"][0]["decision"] = "excluded"
    with pytest.raises(ValueError, match="geometry"):
        report(raw,l)


@pytest.mark.parametrize("fault", [None, "layout", "facts", "regions", "hash"])
def test_source_chain_reproduces_candidate(monkeypatch, fault):
    layout, regions = sample()
    doc = layout["documents"][0]
    did = doc["document_id"]
    monkeypatch.setattr(cc, "extract_document", lambda *_: deepcopy(doc))
    raw = enc(layout)
    facts = build_draft(layout, regions)
    facts["layout_sha256"] = cc.sha(raw)
    if fault == "layout":
        layout = deepcopy(layout)
        layout["documents"][0]["pages"][1]["spans"][0]["text"] = "changed"
        raw = enc(layout)
    elif fault == "facts": facts["cells"][0]["value_text_raw"] = "changed"
    elif fault == "regions": regions[did][0]["table_pages"] = []
    elif fault == "hash": facts["layout_sha256"] = "a"*64
    args = dict(docs={did:{}}, paths={did:None})
    if fault:
        with pytest.raises(ValueError):
            cc.verify_source_chain(raw, enc(regions), enc(facts), **args)
    else:
        assert cc.verify_source_chain(raw, enc(regions), enc(facts), **args)["layout_sha256"] == cc.sha(raw)


def test_exclusion_requires_explicit_source_rationale():
    raw = draft()
    l = reviewed(raw)
    r = l["reviews"][0]
    r.update(decision="excluded",atoms=[])
    with pytest.raises(ValueError, match="exclusion"):
        report(raw,l)
    r.update(exclusion_kind="duplicate",exclusion_evidence="synthetic duplicate source")
    assert report(raw,l)["excluded"] == 1
