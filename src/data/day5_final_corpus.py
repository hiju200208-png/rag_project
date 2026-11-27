"""Offline verification of the final v3 export: enriched specs + marketing.

Marketing chunks are separately pinned search candidates, not approved atoms.
No original PDF or derived text is embedded here; no runtime activation.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
import json
import re

from src.data.day5_baseline import check_append_only, read_records, validate_catalog
from src.data.day5_candidate_chunks import sha
from src.data.day5_draft_bundle import build_draft_bundle
from src.data.day5_enrichment_rebind import rebind_enriched


def bind_final_corpus(*, final_raw, index_manifest_raw, runtime_manifest_raw,
                      expected_final_sha256, expected_marketing_count=24, **args):
    """Reproduce enriched bindings, then verify exact appended marketing export.

    Manifest and file hashes must be supplied independently by the data owner.
    This checks file provenance, not physical indexes or PDF semantic review.
    """
    side,_ = rebind_enriched(**args)
    old,added = validate_catalog(args["active"],args["catalog"],args["notice"])
    docs = old | added
    enriched_raw=args["enriched_raw"]
    if not final_raw.startswith(enriched_raw) or sha(final_raw)!=expected_final_sha256:
        raise ValueError("final export prefix or independent digest mismatch")
    checked=check_append_only(args["baseline_raw"],final_raw,args["baseline_pin"],old,added)
    enriched=read_records(enriched_raw,docs)
    final=read_records(final_raw,docs)
    marketing=final[len(enriched):]
    if len(marketing)!=expected_marketing_count or expected_marketing_count<=0:
        raise ValueError("unexpected marketing count")
    seq=defaultdict(int)
    for c in enriched:
        match=re.fullmatch(r".+#p(\d+)#(\d+)",c.chunk_id)
        if match:
            seq[c.document_id,c.pdf_page]=max(seq[c.document_id,c.pdf_page],int(match[2]))
    for c in marketing:
        key=(c.document_id,c.pdf_page)
        seq[key]+=1
        d=added.get(c.document_id)
        if (d is None or c.chunk_id!=f"{key[0]}#p{key[1]}#{seq[key]:02d}"
                or c.chunk_type!="text" or not (c.section or "").startswith("제품 브로슈어 소개 > ")
                or not c.text.strip() or c.pdf_page_end is not None or c.printed_page is not None
                or c.title!=d["title"] or c.product_line!=d["product_line"]
                or c.document_type!="pdf"):
            raise ValueError("invalid marketing scope or identity")
    index=json.loads(index_manifest_raw)
    runtime=json.loads(runtime_manifest_raw)
    hashes={k:d["sha256"] for k,d in docs.items()}
    if (index.get("chunks")!=len(final) or index.get("by_document")!=checked["by_document"]
            or index.get("fingerprint")!=checked["corpus_fingerprint"]
            or index.get("embedding_model")!="text-embedding-3-small"
            or runtime.get("corpus_count")!=len(final)
            or runtime.get("corpus_fingerprint")!=checked["corpus_fingerprint"]
            or runtime.get("index_fingerprint")!=checked["corpus_fingerprint"]
            or runtime.get("evidence_fingerprint")!=checked["evidence_fingerprint"]
            or runtime.get("index_sha256")!=sha(index_manifest_raw)
            or runtime.get("pdf_sha256")!=hashes):
        raise ValueError("final manifest provenance mismatch")
    out=deepcopy(side)
    out["append_only"]=checked
    out["enrichment_rebind"]["spec_enriched_sha256"]=sha(enriched_raw)
    out["enrichment_rebind"]["enriched_sha256"]=sha(final_raw)
    out["final_export"]={"schema":"day5-final-export-v1","marketing_chunk_ids":[c.chunk_id for c in marketing],
        "index_manifest_sha256":sha(index_manifest_raw),"runtime_manifest_sha256":sha(runtime_manifest_raw),
        "physical_index_verified":False,"semantic_approval":False}
    raw=json.dumps(out,ensure_ascii=False,sort_keys=True).encode()
    return out,build_draft_bundle(final_raw,raw,args["catalog"])
