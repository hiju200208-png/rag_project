"""Offline reproduction of a private v3 handoff with the repository adapter.

The supplied independent pins establish input identity only, not semantic
approval, PDF re-extraction, physical index readiness, or deployment.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from src.data.day5_baseline import verify_pinned_baseline_export, validate_catalog
from src.data.day5_candidate_chunks import sha
from src.data.day5_enrichment_rebind import _json
from src.data.day5_final_corpus import bind_final_corpus


def recover_baseline(candidate_raw: bytes, old: dict, pin: dict, *, expected_count: int) -> bytes:
    """Recover only the exact original prefix, without inventing line endings."""
    if type(expected_count) is not int or expected_count < 1 or pin["chunks"] != expected_count:
        raise ValueError("unexpected original count")
    lines = candidate_raw.splitlines(keepends=True)
    if len(lines) <= expected_count:
        raise ValueError("candidate does not contain an appended corpus")
    raw = b"".join(lines[:expected_count])
    # The candidate builder may have appended one delimiter to an original
    # export that lacked a trailing newline. Accept only a pinned exact match.
    variants = [raw]
    if raw.endswith(b"\n"):
        variants.append(raw[:-1])
    matched = [v for v in variants if sha(v) == pin["chunks_sha256"]]
    if len(matched) != 1:
        raise ValueError("original candidate prefix does not match independent baseline pin")
    verify_pinned_baseline_export(matched[0], old, pin, expected_count=expected_count)
    return matched[0]


def reproduce(*, candidate_raw, enriched_raw, final_raw, bindings_raw, id_map_raw,
              facts_raw, ledger_raw, layout_raw, regions_raw, baseline_report_raw,
              index_manifest_raw, runtime_manifest_raw, active, catalog, notice,
              expected_baseline_report_sha256, expected_final_sha256,
              expected_index_manifest_sha256, expected_runtime_manifest_sha256,
              historical_manifest_raw=None, expected_count=1836,
              expected_marketing_count=24, expected_unmarked_count=1, unmarked_format="target_model_only",
              allow_missing_manifest=False, allow_lf_normalization=False):
    for raw, pin in ((baseline_report_raw,expected_baseline_report_sha256),
                     (final_raw,expected_final_sha256),
                     (index_manifest_raw,expected_index_manifest_sha256),
                     (runtime_manifest_raw,expected_runtime_manifest_sha256)):
        if sha(raw) != pin:
            raise ValueError("independent handoff pin mismatch")
    old,added=validate_catalog(active,catalog,notice)
    report=_json(baseline_report_raw)
    if report.get("production_enabled") is not False or report.get("state")!="baseline_files_verified":
        raise ValueError("expected verified baseline export report")
    baseline_pin=report["baseline"]
    baseline=recover_baseline(candidate_raw,old,baseline_pin,expected_count=expected_count)
    chain={"layout_sha256":sha(layout_raw),"regions_sha256":sha(regions_raw),"facts_sha256":sha(facts_raw)}
    if (_json(bindings_raw).get("source_chain")!=chain
            or _json(facts_raw).get("layout_sha256")!=chain["layout_sha256"]):
        raise ValueError("source-chain file digest mismatch")
    # No re-extraction claim: raw PDFs were not supplied here.
    side,draft=bind_final_corpus(candidate_raw=candidate_raw,enriched_raw=enriched_raw,
        final_raw=final_raw,bindings_raw=bindings_raw,id_map_raw=id_map_raw,facts_raw=facts_raw,
        ledger_raw=ledger_raw,active=active,catalog=catalog,notice=notice,
        baseline_raw=baseline,manifest_raw=historical_manifest_raw,baseline_pin=baseline_pin,
        expected_count=expected_count,allow_missing_manifest=allow_missing_manifest,
        allow_lf_normalization=allow_lf_normalization,index_manifest_raw=index_manifest_raw,
        runtime_manifest_raw=runtime_manifest_raw,expected_final_sha256=expected_final_sha256,
        expected_marketing_count=expected_marketing_count,expected_unmarked_count=expected_unmarked_count,
        unmarked_format=unmarked_format)
    # Serialize EXACTLY as build_draft_bundle did inside bind_final_corpus.
    side_raw=json.dumps(side,ensure_ascii=False,sort_keys=True).encode()
    draft_raw=json.dumps(draft,ensure_ascii=False,sort_keys=True).encode()
    if draft["candidate_bindings_sha256"]!=sha(side_raw):
        raise ValueError("output serialization does not reproduce draft")
    audit={"state":"repository_adapter_reproduced_draft_only","production_enabled":False,
        "semantic_approval":False,"source_pdf_reextracted":False,"physical_index_verified":False,
        "historical_manifest_verified":historical_manifest_raw is not None,
        "baseline_count":expected_count,"final_count":sum(side["append_only"]["by_document"].values()),
        "corpus_fingerprint":side["append_only"]["corpus_fingerprint"],
        "evidence_fingerprint":side["append_only"]["evidence_fingerprint"],
        "final_sha256":sha(final_raw),"bindings_sha256":sha(side_raw),"draft_sha256":sha(draft_raw),
        "records":len(draft["records"]),"edges":len(draft["edges"]),
        "source_chain":chain,"runtime_issues":_json(runtime_manifest_raw).get("issues",[])}
    return baseline,side_raw,draft_raw,audit


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("input-dir","active","catalog","notice","output-dir","index-manifest","runtime-manifest"):
        p.add_argument("--"+name,type=Path,required=True)
    for name in ("baseline-report","final","index-manifest","runtime-manifest"):
        p.add_argument("--expected-"+name+"-sha256",required=True)
    p.add_argument("--historical-manifest",type=Path)
    p.add_argument("--allow-missing-manifest",action="store_true")
    p.add_argument("--allow-lf-normalization",action="store_true")
    p.add_argument("--expected-count",type=int,default=1836)
    p.add_argument("--expected-marketing-count",type=int,default=24)
    p.add_argument("--expected-unmarked-count",type=int,default=1)
    p.add_argument("--unmarked-format",choices=["target_model_only","legacy_mixed"],default="target_model_only")
    a=p.parse_args()
    # Always write to a fresh private directory outside the repository.
    repo=Path(__file__).resolve().parents[2]
    output=a.output_dir.resolve()
    if output==repo or repo in output.parents:
        raise ValueError("private output directory must be outside repository")
    def read(n):return (a.input_dir/n).read_bytes()
    baseline,side,draft,audit=reproduce(candidate_raw=read("chunks.candidate.jsonl"),
        enriched_raw=read("chunks.enriched.jsonl"),final_raw=read("chunks.v3.jsonl"),
        bindings_raw=read("atom_bindings.candidate.json"),id_map_raw=read("id_map.json"),
        facts_raw=read("facts_review.json"),ledger_raw=read("review_ledger.json"),
        layout_raw=read("layout_review.json"),regions_raw=read("note_regions_local.json"),
        baseline_report_raw=read("baseline_report.json"),index_manifest_raw=a.index_manifest.read_bytes(),
        runtime_manifest_raw=a.runtime_manifest.read_bytes(),active=_json(a.active.read_bytes()),
        catalog=_json(a.catalog.read_bytes()),notice=_json(a.notice.read_bytes()),
        expected_baseline_report_sha256=a.expected_baseline_report_sha256,
        expected_final_sha256=a.expected_final_sha256,expected_index_manifest_sha256=a.expected_index_manifest_sha256,
        expected_runtime_manifest_sha256=a.expected_runtime_manifest_sha256,
        historical_manifest_raw=a.historical_manifest.read_bytes() if a.historical_manifest else None,
        expected_count=a.expected_count,expected_marketing_count=a.expected_marketing_count,
        expected_unmarked_count=a.expected_unmarked_count,unmarked_format=a.unmarked_format,
        allow_missing_manifest=a.allow_missing_manifest,
        allow_lf_normalization=a.allow_lf_normalization)
    output.mkdir(parents=True,exist_ok=False)
    for name,raw in (("chunks.v2.recovered.jsonl",baseline),("atom_bindings.v3.reproduced.json",side),
                     ("structure.v3.reproduced.draft.json",draft),
                     ("reproduction.audit.json",json.dumps(audit,ensure_ascii=False,sort_keys=True).encode())):
        with (output/name).open("xb") as out:out.write(raw)
    print(json.dumps(audit,ensure_ascii=False))
    return 0

if __name__=="__main__":
    raise SystemExit(main())
