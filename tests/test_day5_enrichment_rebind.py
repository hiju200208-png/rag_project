"""Synthetic #118 enrichment compatibility. No private data or API."""
from collections import defaultdict
from copy import deepcopy
import json

import pytest

from src.common.schemas import Chunk
from src.data.day5_candidate_chunks import build_candidate, sha
from src.data.day5_draft_bundle import build_draft_bundle
from src.data.day5_enrichment_rebind import rebind_enriched
from test_day5_candidate_chunks import scenario, enc


@pytest.fixture
def sample(scenario):
    facts,ledger,args=deepcopy(scenario)
    facts["notes"][0]["label"]="i"
    ledger["draft_sha256"]=sha(enc(facts))
    # Same cell, two facts, only one uses the note.
    second=deepcopy(ledger["reviews"][0]["atoms"][0])
    second.update(item="other",note_ids=[])
    # Existing ledger requires all applicable notes per atom. Instead keep
    # the separate laser fact, which has no note, to exercise scope isolation.
    chunks,side=build_candidate(enc(facts),enc(ledger),**args)
    side["source_chain"]={"layout_sha256":"a"*64,"regions_sha256":"b"*64,"facts_sha256":sha(enc(facts))}
    out=[]; ids={}; seq=defaultdict(int)
    for line in chunks.splitlines():
        c=json.loads(line)
        if not c["document_id"].startswith("BRO-"):
            out.append(line); continue
        key=(c["document_id"],c["pdf_page"]); seq[key]+=1
        cid=f"{key[0]}#p{key[1]}#{seq[key]:02d}"
        ids[c["chunk_id"]]=cid
        c["chunk_id"]=cid; c["section"]="제품 브로슈어 사양표 > "+c["section"]
        if c["chunk_type"]=="footnote": c["text"]="[각주 i] "+c["text"]
        elif c["document_id"]=="BRO-INKJET-T830": c["text"]+="\n[각주 i] Synthetic note"
        out.append(enc(c))
    return dict(candidate_raw=chunks,enriched_raw=b"\n".join(out)+b"\n",bindings_raw=enc(side),
                id_map_raw=enc(ids),facts_raw=enc(facts),ledger_raw=enc(ledger),
                active=args["active"],catalog=args["draft_catalog"],notice=args["notice"],
                baseline_raw=args["baseline_raw"],manifest_raw=args["manifest_raw"],
                baseline_pin=args["baseline_pin"],expected_count=4)


def test_rebind_preserves_real_note_page_and_source_only_record(sample):
    side,draft=rebind_enriched(**sample)
    assert not side["semantic_approval"] and not draft["production_enabled"]
    assert side["append_only"]["existing_unchanged"]==4
    assert side["append_only"]["candidate_sha256"]==sha(sample["enriched_raw"])
    root=next(r for r in draft["records"] if r["required_relations"])
    note=next(r for r in draft["records"] if r["content_type"]=="footnote")
    assert root["source_pages"]==[7] and note["source_pages"]==[6]
    assert root["anchor_chunk_ids"]==["BRO-INKJET-T830#p7#01"]
    assert note["anchor_chunk_ids"]==["BRO-INKJET-T830#p6#01"]
    assert "[각주" not in root["evidence_text"] and note["evidence_text"]=="Synthetic note"
    assert len(draft["edges"])==1
    assert draft==build_draft_bundle(sample["enriched_raw"],json.dumps(side,ensure_ascii=False,sort_keys=True).encode(),sample["catalog"])
    assert rebind_enriched(**sample)==(side,draft)


@pytest.mark.parametrize("fault",["map_missing","map_duplicate","map_swap","old_bytes","extra_text","wrong_model",
    "wrong_page","note_missing","note_label","wrong_section","reordered","stale_chain","tampered_binding","wrong_pin","extra_chunk"])
def test_rebind_fail_closed(sample,fault):
    args=deepcopy(sample)
    mapping=json.loads(args["id_map_raw"])
    rows=[json.loads(l) for l in args["enriched_raw"].splitlines()]
    bro=rows[4:]; original=list(mapping)
    if fault=="map_missing": mapping.pop(original[0])
    elif fault=="map_duplicate": mapping[original[0]]=mapping[original[1]]
    elif fault=="map_swap": mapping[original[0]],mapping[original[1]]=mapping[original[1]],mapping[original[0]]
    elif fault=="old_bytes": args["enriched_raw"]=args["enriched_raw"].replace(b"Old synthetic",b"Old altered",1)
    elif fault=="stale_chain":
        s=json.loads(args["bindings_raw"]);s["source_chain"]["facts_sha256"]="0"*64;args["bindings_raw"]=enc(s)
    elif fault=="tampered_binding":
        s=json.loads(args["bindings_raw"]);s["atom_bindings"][0]["atom"]["value"]="changed";args["bindings_raw"]=enc(s)
    elif fault=="wrong_pin": args["baseline_pin"]["chunks"]=99
    else:
        root=next(c for c in bro if c["document_id"]=="BRO-INKJET-T830" and c["chunk_type"]=="table_row")
        note=next(c for c in bro if c["chunk_type"]=="footnote")
        if fault=="extra_text": root["text"]+=" extra"
        elif fault=="wrong_model": root["applicable_models"]=["DCP-T830DW"]
        elif fault=="wrong_page": note["pdf_page"]=7
        elif fault=="note_missing": bro.remove(note)
        elif fault=="note_label": note["text"]="[각주 ii] Synthetic note"
        elif fault=="wrong_section": root["section"]="wrong"
        elif fault=="reordered": bro.reverse()
        elif fault=="extra_chunk": bro.append(dict(root,chunk_id="extra"))
        args["enriched_raw"]=args["baseline_raw"]+b"".join(enc(c)+b"\n" for c in bro)
    args["id_map_raw"]=enc(mapping)
    with pytest.raises(ValueError):
        rebind_enriched(**args)
