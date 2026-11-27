"""Validate #118 enrichment and rebind private Day-5 candidate anchors.

No PDF/ledger semantic approval, index creation, remote calls or live activation.
The old candidate is rebuilt from the pinned baseline and exact facts/ledger.
Only the documented #118 changes are allowed; no arbitrary ID or text changes.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from copy import deepcopy
import json
from pathlib import Path

from src.data.day5_baseline import check_append_only, read_records, validate_catalog
from src.data.day5_candidate_chunks import build_candidate, sha
from src.data.day5_draft_bundle import build_draft_bundle

SECTION_PREFIX = "제품 브로슈어 사양표"


def _json(raw):
    def pairs(items):
        out = {}
        for k, v in items:
            if k in out:
                raise ValueError("duplicate JSON key")
            out[k] = v
        return out
    return json.loads(raw, object_pairs_hook=pairs)


def rebind_enriched(*, candidate_raw, enriched_raw, bindings_raw, id_map_raw,
                    facts_raw, ledger_raw, active, catalog, notice, baseline_raw,
                    manifest_raw, baseline_pin, expected_count=1836, allow_missing_manifest=False, allow_lf_normalization=False):
    old, added = validate_catalog(active, catalog, notice)
    docs = old | added
    side = _json(bindings_raw)
    facts = _json(facts_raw)
    id_map = _json(id_map_raw)
    chain = side.get("source_chain", {})
    if (set(chain) != {"layout_sha256", "regions_sha256", "facts_sha256"}
            or chain["facts_sha256"] != sha(facts_raw)
            or any(not isinstance(v,str) or len(v)!=64 or any(c not in "0123456789abcdef" for c in v)
                   for v in chain.values())):
        raise ValueError("missing or mismatched source chain")
    rebuilt, original = build_candidate(facts_raw, ledger_raw, active=active,
        draft_catalog=catalog, notice=notice, baseline_raw=baseline_raw,
        manifest_raw=manifest_raw, baseline_pin=baseline_pin, expected_count=expected_count,
        allow_missing_manifest=allow_missing_manifest)
    if candidate_raw != rebuilt or {k:v for k,v in side.items() if k!="source_chain"} != original:
        raise ValueError("original candidate or bindings do not reproduce pinned inputs")
    # Confirm the original anchors and record/edge structure before remapping.
    build_draft_bundle(candidate_raw, bindings_raw, catalog)
    prefix = baseline_raw + (b"" if baseline_raw.endswith(b"\n") else b"\n")
    normalized = not enriched_raw.startswith(prefix)
    if normalized and (not allow_lf_normalization
            or not enriched_raw.startswith(prefix.replace(b"\r\n",b"\n"))):
        raise ValueError("baseline bytes changed")
    checked = check_append_only(baseline_raw,enriched_raw,baseline_pin,old,added)
    source = read_records(candidate_raw,docs)
    final = read_records(enriched_raw,docs)
    if len(source)!=len(final):
        raise ValueError("enriched chunk count changed")
    bro = {c.chunk_id:c for c in source if c.document_id in added}
    if (not isinstance(id_map,dict) or set(id_map)!=set(bro)
            or any(not isinstance(v,str) for v in id_map.values())
            or len(set(id_map.values()))!=len(bro)):
        raise ValueError("ID map must bijectively cover brochure chunks only")
    by_note = {n["note_id"]:n for n in facts["notes"]}
    attached = defaultdict(dict)
    note_owners = defaultdict(set)
    for b in side["atom_bindings"]:
        cid = b["anchor_chunk_id"]
        by_id = {n["note_id"]:n for n in b["notes"]}
        # #118 preserves the ledger's atom note_ids order, not the sorted
        # detached anchor order produced by the candidate generator.
        for nid in b["atom"]["note_ids"]:
            n = by_id[nid]
            entry = attached[cid].setdefault(nid, {"note_id":nid,
                "chunk_id":id_map[n["chunk_id"]], "pdf_page":n["pdf_page"],
                "label":by_note[nid]["label"], "atom_ids":[]})
            entry["atom_ids"].append(b["atom_id"])
            note_owners[n["chunk_id"]].add(nid)
    seq = defaultdict(int)
    provenance = {}
    for a,b in zip(source,final,strict=True):
        if a.document_id not in added:
            if a != b:
                raise ValueError("baseline chunk changed")
            continue
        key = (a.document_id,a.pdf_page)
        seq[key] += 1
        expected_id = f"{a.document_id}#p{a.pdf_page}#{seq[key]:02d}"
        if id_map[a.chunk_id] != expected_id or b.chunk_id != expected_id:
            raise ValueError("ID map or final sequence mismatch")
        section = f"{SECTION_PREFIX} > {a.section}" if a.section else SECTION_PREFIX
        text = a.text
        notes = list(attached[a.chunk_id].values())
        label = None
        if a.chunk_type == "table_row":
            extra = [f"[각주 {n['label']}] " + by_note[n["note_id"]]["text"].replace("\n"," ") for n in notes]
            if extra:
                text = text.rstrip()+"\n"+"\n".join(extra)
        elif a.chunk_type == "footnote":
            # #118 locates the label by doc/page/text; reject ambiguity rather
            # than accepting a label from a different footnote on that page.
            matches = [n for n in facts["notes"] if n["document_id"]==a.document_id
                and n["pdf_page"]==a.pdf_page and n["text"].strip()==a.text.strip()]
            owners = note_owners[a.chunk_id]
            if not owners or not owners <= {n["note_id"] for n in matches} or len({n["label"] for n in matches})!=1:
                raise ValueError("ambiguous or missing footnote label")
            label = matches[0]["label"]
            if label:
                text = f"[각주 {label}] {text}"
        else:
            raise ValueError("unexpected brochure chunk type")
        expected = a.model_copy(update={"chunk_id":expected_id,"section":section,"text":text})
        if b != expected:
            raise ValueError("unexpected enrichment: text, metadata or model/page changed")
        provenance[expected_id] = {"source_text":a.text, "source_pdf_page":a.pdf_page,
                                    "inline_notes":notes, "footnote_label":label}
    # Preserve atom IDs, source spans, values, conditions and relations; change
    # ONLY chunk references and corpus pin. Separate note anchors remain at
    # their own PDF pages even when inline search text includes their contents.
    out = deepcopy(side)
    for atom in out["atom_bindings"]:
        atom["anchor_chunk_id"] = id_map[atom["anchor_chunk_id"]]
        for n in atom["notes"]:
            n["chunk_id"] = id_map[n["chunk_id"]]
    out["append_only"] = checked
    out["enrichment_rebind"] = {"schema":"day5-enrichment-rebind-v1",
        "candidate_sha256":sha(candidate_raw),"original_bindings_sha256":sha(bindings_raw),
        "id_map_sha256":sha(id_map_raw),"enriched_sha256":sha(enriched_raw),
        "source_provenance":provenance,"semantic_approval":False,
        "baseline_line_endings_normalized":normalized,
        "historical_index_manifest_verified":manifest_raw is not None}
    # This remains a disabled draft, with source-only text in the records.
    draft = build_draft_bundle(enriched_raw, json.dumps(out,ensure_ascii=False,sort_keys=True).encode(), catalog)
    return out, draft


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("candidate","enriched","bindings","id-map","facts","ledger","active",
                 "catalog","notice","baseline","manifest","baseline-pin","output-dir"):
        p.add_argument("--"+name,type=Path,required=True)
    a=p.parse_args()
    out,draft=rebind_enriched(candidate_raw=a.candidate.read_bytes(),enriched_raw=a.enriched.read_bytes(),
        bindings_raw=a.bindings.read_bytes(),id_map_raw=a.id_map.read_bytes(),
        facts_raw=a.facts.read_bytes(),ledger_raw=a.ledger.read_bytes(),active=_json(a.active.read_bytes()),
        catalog=_json(a.catalog.read_bytes()),notice=_json(a.notice.read_bytes()),
        baseline_raw=a.baseline.read_bytes(),manifest_raw=a.manifest.read_bytes(),
        baseline_pin=_json(a.baseline_pin.read_bytes())["baseline"])
    a.output_dir.mkdir(parents=True,exist_ok=False)
    for name,value in (("atom_bindings.enriched.json",out),("structure.enriched.draft.json",draft)):
        (a.output_dir/name).write_bytes(json.dumps(value,ensure_ascii=False,sort_keys=True).encode())
    print(json.dumps({"state":"draft_only","production_enabled":False,
        "append_only":out["append_only"],"records":len(draft["records"]),"edges":len(draft["edges"])}))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
