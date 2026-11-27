"""Synthetic coordinate/footnote review tests. No real product facts."""
from copy import deepcopy

import pytest

from src.data.day5_brochure_facts import build_draft, extract_notes


def span(text, x, y, size=8):
    return {"text":text,"origin":[x,y],"bbox":[x,y-2,x+1,y+1],"size":size}


def sample():
    note = {"pdf_page":1,"spans":[span("(i)",1,80,4),span("first condition",5,81),
            span("continuation",5,86),span("(ii)",1,90,4),span("second condition",5,91)],"tables":[]}
    cell = {"text":"maximum 123 ppm (i)","bbox_pt":[10,10,30,30],
            "header_models":["A","B","outside"],"target_models":["A","B"]}
    row = {"state":"layout_candidate","row":1,"section":"Print","label":"Rate",
           "label_bbox_pt":[0,10,10,30],"cells":[cell]}
    table = {"state":"layout_candidate","rows":[row]}
    page = {"pdf_page":2,"spans":[span("Rate",1,20),span("maximum 123 ppm",12,20),span("(i)",18,20,4)],"tables":[table]}
    layout = {"schema":"day5-brochure-layout-draft","production_enabled":False,"documents":[
        {"document_id":"BRO-SYNTHETIC","source_sha256":"a"*64,"pages":[note,page]}]}
    regions = {"BRO-SYNTHETIC":[{"scope":"spec","pdf_page":1,"table_pages":[2],
                  "bbox_pt":[0,79,50,99],"marker_x":1}]}
    return layout,regions


def test_reverse_page_note_and_model_cell_separation():
    layout,regions = sample()
    out=build_draft(layout,regions)
    assert len(out["notes"])==2 and len(out["cells"])==2
    assert out["notes"][0]["text"]=="first condition\ncontinuation"
    assert {c["model"] for c in out["cells"]}=={"A","B"}
    for c in out["cells"]:
        assert c["candidate_note_ids"]==[out["notes"][0]["note_id"]]
        assert c["unit_hints"]==["ppm"]
        assert c["value_text_raw"]=="maximum 123 ppm (i)"
        assert c["pdf_page"]==2 and out["notes"][0]["pdf_page"]==1
        assert c["review_status"]=="pending" and not c["verified"] and not c["production_enabled"]


def test_followup_text_and_inline_symbol_marker():
    p={"pdf_page":1,"spans":[span("* first",1,80),span(" part",8,80),span("continued",5,86)]}
    r={"bbox_pt":[0,79,50,99],"marker_x":1}
    notes=extract_notes(p,r)
    assert notes[0]["text"]=="first part\ncontinued"
    assert len(notes[0]["source_spans"])==3


@pytest.mark.parametrize("raw", ["-","X","✓",""])
def test_ambiguous_support_not_decided(raw):
    layout,regions=sample()
    layout["documents"][0]["pages"][1]["tables"][0]["rows"][0]["cells"][0]["text"]=raw
    out=build_draft(layout,regions)
    assert all(c["notation"] in {"blank","symbol"} and not c["verified"] and "supported" not in c for c in out["cells"])


def test_wrong_scope_is_not_filled():
    layout,regions=sample()
    regions["BRO-SYNTHETIC"][0]["table_pages"]=[]
    out=build_draft(layout,regions)
    assert all(c["unresolved_note_labels"]==["i"] and not c["candidate_note_ids"] for c in out["cells"])


@pytest.mark.parametrize("fault", ["duplicate_marker","empty_note","duplicate_region","unknown_scope_page","overlapping_scope"])
def test_invalid_region_is_rejected(fault):
    layout,regions=sample()
    p=layout["documents"][0]["pages"][0]
    r=regions["BRO-SYNTHETIC"][0]
    if fault=="duplicate_marker": p["spans"][3]["text"]="(i)"
    elif fault=="empty_note": p["spans"].pop()
    elif fault=="duplicate_region": regions["BRO-SYNTHETIC"].append(deepcopy(r))
    elif fault=="unknown_scope_page": r["table_pages"]=[99]
    else:
        extra=deepcopy(r);extra["scope"]="other";extra["bbox_pt"]=[0,89,50,99]
        r["bbox_pt"]=[0,79,50,89]
        regions["BRO-SYNTHETIC"].append(extra)
    with pytest.raises(ValueError): build_draft(layout,regions)
