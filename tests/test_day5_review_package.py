"""Approval package tests: synthetic external approval only."""
import json
from copy import deepcopy
import pytest

from src.common.schemas import Chunk
from src.data.day5_draft_bundle import build_draft_bundle,sha
from src.data.day5_review_package import verify_review_package
from src.retrieval.corpus import ChunkStore,chunks_fingerprint
from src.retrieval.source_specs import source_evidence_digest
from src.retrieval.structure_loader import validate_bundle
from test_day5_draft_bundle import generated
from test_day5_candidate_chunks import enc, scenario


@pytest.fixture
def package(generated):
    chunks,side,catalog=generated
    side["source_chain"]={"layout_sha256":"a"*64,"regions_sha256":"b"*64,"facts_sha256":side["draft_sha256"]}
    bindings=enc(side)
    draft=build_draft_bundle(chunks,bindings,catalog)
    reviewed=deepcopy(draft)
    reviewed.update(schema_version="day5-atomic-reviewed-v1",semantic_approval=True,review_reference="synthetic")
    for r in reviewed["records"]+reviewed["edges"]:
        r.update(verified=True,review_status="reviewed",reviewer="test",review_reason="test only")
    rows=[Chunk.model_validate_json(l) for l in chunks.splitlines()]
    docs={d["document_id"]:d for d in catalog["documents"]}
    hashes={d:x["sha256"] for d,x in docs.items()}
    fp=chunks_fingerprint(rows)
    raw=enc(reviewed)
    b=validate_bundle(raw,rows,corpus_fingerprint=fp,chunks_sha256=sha(chunks),documents=docs,
        trusted_structure_sha256=sha(raw),trusted_chunks_sha256=sha(chunks),trusted_corpus_fingerprint=fp)
    assert b.state=="validated"
    evidence=source_evidence_digest(ChunkStore(rows),b,hashes)
    registry=enc({"schema":"day5-reviewed-mapping-v1","production_enabled":False,
                  "evidence_fingerprint":evidence,"mappings":[]})
    files={"chunks":chunks,"bindings":bindings,"draft":enc(draft),"reviewed":raw,"registry":registry}
    manifest={"schema":"day5-review-approval-v1","production_enabled":False,"semantic_approval":True,
              "reviewer":"test","review_reference":"synthetic","sha256":{k:sha(v) for k,v in files.items()},
              "source_chain":side["source_chain"],"source_hashes":hashes,"corpus_fingerprint":fp,
              "evidence_fingerprint":evidence}
    return files,manifest,catalog


def verify(files,m,catalog):
    raw=enc(m)
    return verify_review_package(manifest_raw=raw,expected_manifest_sha256=sha(raw),
        chunk_bytes=files["chunks"],bindings_raw=files["bindings"],draft_raw=files["draft"],
        reviewed_raw=files["reviewed"],registry_raw=files["registry"],catalog=catalog)


def test_external_review_package_loads_offline_only(package):
    files,m,c=package
    bundle,pin,registry_sha=verify(files,m,c)
    assert bundle.state=="validated" and not bundle.production_enabled
    assert pin.expected_fingerprint==m["evidence_fingerprint"]
    assert registry_sha==m["sha256"]["registry"]


@pytest.mark.parametrize("fault",["unbound_bytes","source_chain","fact_changed","edge_removed","review_ref","registry"])
def test_review_package_rejects_even_when_files_rehashed(package,fault):
    files,m,c=deepcopy(package)
    if fault=="unbound_bytes":
        files["reviewed"]+=b" "
    elif fault=="source_chain":
        m["source_chain"]={}
    elif fault=="review_ref":
        m["review_reference"]="other"
    elif fault=="registry":
        d=json.loads(files["registry"]);d["evidence_fingerprint"]="0"*64
        files["registry"]=enc(d);m["sha256"]["registry"]=sha(files["registry"])
    else:
        d=json.loads(files["reviewed"])
        if fault=="fact_changed": d["records"][0]["value_text"]="tampered"
        else: d["edges"]=[]
        files["reviewed"]=enc(d);m["sha256"]["reviewed"]=sha(files["reviewed"])
    with pytest.raises(ValueError):
        verify(files,m,c)
