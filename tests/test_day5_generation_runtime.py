"""Offline generation packet, isolated indexes and read-only verification."""
from dataclasses import replace
import json

import numpy as np
import pytest

from src.common import config
from src.ops.day5_candidate_runtime import build_isolated_index,verify_isolated_index,rollback_candidate,sha
from src.retrieval.corpus import chunks_fingerprint,evidence_fingerprint
from src.retrieval.remote_index import DIM
from src.retrieval.source_generation_packet import prepare_generation_packet,verify_generation_packet,validated_citation_pages
from src.ops.day5_candidate_runtime import day5_candidate_preflight
from test_day5_source_connection import prepared,MAN,BRO
from test_day5_source_consumer import run,render_chunks,render_full


def test_packet_preserves_missing_facets_and_dispatch_boundary(prepared,monkeypatch):
    out,_=run(prepared,monkeypatch,ready=(MAN,))
    packet=prepare_generation_packet(out,render_context=render_chunks,render_prompt=render_full,
        estimate_tokens=lambda s:len(s.encode()),max_prompt_tokens=30000)
    p=packet.prepared
    rows=json.loads(packet.requirements_json)
    assert [r["evidence"]["state"] for r in rows]==["complete","not_ready"]
    assert packet.requirements_json in p.rendered_prompt
    args=dict(chunks=p.candidate.chunks,rendered_context=p.rendered_context,
              rendered_prompt=p.rendered_prompt,requirements_json=packet.requirements_json)
    verify_generation_packet(packet,**args)
    assert validated_citation_pages(packet,["a4","a4"])==((MAN,10),)
    with pytest.raises(ValueError,match="citation"):
        validated_citation_pages(packet,["bro"])
    with pytest.raises(ValueError):
        verify_generation_packet(packet,**(args|{"requirements_json":"[]"}))
    with pytest.raises(ValueError):
        verify_generation_packet(packet,**(args|{"rendered_prompt":"changed"}))


def test_page_budget_opt_in_is_separate(prepared,monkeypatch):
    from src.retrieval.source_rendered import pack_rendered_source_candidate
    # Synthetic same-page separate source chunks. This checks budget only.
    store,bundle=prepared
    out,_=run(prepared,monkeypatch,max_chunks=3)
    chunks=tuple(c.model_copy(update={"pdf_page":2}) if c.chunk_id=="note" else c for c in out.chunks)
    selection=out.selections[1];group=selection.group
    records=tuple(replace(r,source_pages=(2,),source_spans=tuple(replace(s,pdf_page=2) for s in r.source_spans))
                  if r.record_id=="r-note" else r for r in group.records)
    changed=replace(out,chunks=chunks,selections=(out.selections[0],replace(selection,group=replace(group,records=records))))
    kw=dict(render_context=render_chunks,render_prompt=render_full,estimate_tokens=lambda s:len(s.encode()),
            max_prompt_tokens=30000,max_citations=2)
    a=pack_rendered_source_candidate(changed,**kw)
    b=pack_rendered_source_candidate(changed,**kw,page_deduplicated_citations=True)
    assert [e.state for e in a.candidate.context]==["complete","missing"]
    assert [e.state for e in b.candidate.context]==["complete","complete"]
    assert len(b.citation_keys)==2


@pytest.fixture
def index_args(prepared):
    store,_=prepared
    rows=store.all()
    raw=b"".join((c.model_dump_json()+"\n").encode() for c in rows)
    hashes={MAN:"a"*64,BRO:"b"*64}
    v=np.zeros((len(rows),DIM),dtype="<f4")
    for i in range(len(rows)): v[i,i]=1
    export={"corpus_sha256":sha(raw),"corpus_fingerprint":chunks_fingerprint(rows),
            "evidence_fingerprint":evidence_fingerprint(rows,hashes),"chunk_ids":[c.chunk_id for c in rows],
            "embedding_model":config.EMBEDDING["model"],"vector_sha256":sha(v.tobytes()),"purpose":"synthetic"}
    b=json.dumps(export).encode()
    return dict(chunk_bytes=raw,source_hashes=hashes,vectors=v,vector_export=b,
                expected_export_sha256=sha(b),candidate_commit="a"*40)


def test_real_isolated_candidate_and_rollback(tmp_path,index_args):
    out=tmp_path/"candidate"
    m=build_isolated_index(out,**index_args)
    pin=sha((out/"manifest.json").read_bytes())
    assert verify_isolated_index(out,expected_manifest_sha256=pin)==m
    assert rollback_candidate(out,previous_manifest_sha256=pin)["state"]=="verified_previous_candidate"
    assert not day5_candidate_preflight(out,expected_manifest_sha256=pin,allowed_docs=[MAN,BRO])["may_invoke"]
    assert day5_candidate_preflight(out,expected_manifest_sha256=pin,allowed_docs=[MAN])["state"]=="blocked"
    with pytest.raises(FileExistsError):
        build_isolated_index(out,**index_args)
    (out/"chunks.candidate.jsonl").write_bytes(index_args["chunk_bytes"]+b"\n")
    with pytest.raises(ValueError):
        verify_isolated_index(out,expected_manifest_sha256=pin)


@pytest.mark.parametrize("fault",["digest","shape","zero","wrong_order"])
def test_invalid_candidate_vectors_do_not_write(tmp_path,index_args,fault):
    if fault=="digest": index_args["expected_export_sha256"]="0"*64
    elif fault=="shape": index_args["vectors"]=index_args["vectors"][:,:2]
    elif fault=="zero": index_args["vectors"][:]=0
    else:
        data=json.loads(index_args["vector_export"]);data["chunk_ids"].reverse()
        raw=json.dumps(data).encode()
        index_args.update(vector_export=raw,expected_export_sha256=sha(raw))
    out=tmp_path/"candidate"
    with pytest.raises(ValueError):
        build_isolated_index(out,**index_args)
    assert not out.exists()


def test_packet_exposes_exact_fact_and_linked_note_not_entire_cell(prepared,monkeypatch):
    out,_=run(prepared,monkeypatch)
    packet=prepare_generation_packet(out,render_context=render_chunks,render_prompt=render_full,
        estimate_tokens=lambda s:len(s.encode()),max_prompt_tokens=30000)
    rows=json.loads(packet.requirements_json)
    b=rows[1]["reviewed_group"]
    group=out.selections[1].group
    assert b["root_record_id"]==group.fact.record_id
    root=next(r for r in b["records"] if r["record_id"]==b["root_record_id"])
    note=next(r for r in b["records"] if r["content_type"]=="footnote")
    assert "evidence_text" not in root
    assert root["value_text"]==group.fact.value_text and root["unit"]==group.fact.unit
    assert root["condition_text"]==group.fact.condition_text
    assert root["source_pages"]==[2] and note["source_pages"]==[1]
    assert note["anchor_chunk_ids"]==["note"]
    assert any(e["from_record_id"]==root["record_id"] and e["to_record_id"]==note["record_id"]
               for e in b["relations"])


def test_packet_does_not_expose_unadmitted_atom(prepared,monkeypatch):
    out,_=run(prepared,monkeypatch,max_chunks=2)
    packet=prepare_generation_packet(out,render_context=render_chunks,render_prompt=render_full,
        estimate_tokens=lambda s:len(s.encode()),max_prompt_tokens=30000)
    rows=json.loads(packet.requirements_json)
    assert rows[0]["reviewed_group"] is not None
    assert rows[1]["evidence"]["state"]!="complete"
    assert rows[1]["reviewed_group"] is None


def test_packet_rejects_unreviewed_record_in_complete_group(prepared,monkeypatch):
    out,_=run(prepared,monkeypatch)
    selection=out.selections[1];group=selection.group
    root=replace(group.fact,verified=False)
    records=tuple(root if r.record_id==root.record_id else r for r in group.records)
    changed=replace(out,selections=(out.selections[0],replace(selection,group=replace(group,fact=root,records=records))))
    with pytest.raises(ValueError,match="reviewed record"):
        prepare_generation_packet(changed,render_context=render_chunks,render_prompt=render_full,
            estimate_tokens=lambda s:len(s.encode()),max_prompt_tokens=30000)


def test_packet_rejects_quarantined_observation_even_if_ranked(prepared,monkeypatch):
    out,_=run(prepared,monkeypatch)
    chunk=out.chunks[1].model_copy(update={"section":"제품 브로슈어 사양표 > '-' 표시 항목"})
    out=replace(out,chunks=(out.chunks[0],chunk,*out.chunks[2:]))
    with pytest.raises(ValueError,match="quarantined observation"):
        prepare_generation_packet(out,render_context=render_chunks,render_prompt=render_full,
            estimate_tokens=lambda s:len(s.encode()),max_prompt_tokens=30000)


def test_packet_carries_note_application_scope(prepared,monkeypatch):
    out,_=run(prepared,monkeypatch)
    selection=out.selections[1]
    group=selection.group
    edge=group.edges[0]
    target=group.fact.value_text
    assert target
    scoped=replace(edge,applies_to=target)
    changed=replace(out,selections=(out.selections[0],replace(selection,
        group=replace(group,edges=(scoped,*group.edges[1:])))))
    kw=dict(render_context=render_chunks,render_prompt=render_full,
        estimate_tokens=lambda s:len(s.encode()),max_prompt_tokens=30000)
    packet=prepare_generation_packet(changed,**kw)
    rows=json.loads(packet.requirements_json)
    assert any(e.get("applies_to")==target for e in rows[1]["reviewed_group"]["relations"])
    bad=replace(scoped,applies_to="not-in-value")
    changed=replace(out,selections=(out.selections[0],replace(selection,
        group=replace(group,edges=(bad,*group.edges[1:])))))
    with pytest.raises(ValueError,match="footnote application scope"):
        prepare_generation_packet(changed,**kw)
