"""Combined candidate renderer and independently pinned index/review bridge."""
import json
import numpy as np
import pytest

from src.common.schemas import Chunk
from src.common import config
from src.ops.day5_candidate_runtime import build_isolated_index,sha
from src.ops.day5_reviewed_rehearsal import prepare_reviewed_rehearsal,render_reviewed_packet
from src.retrieval.corpus import chunks_fingerprint,evidence_fingerprint
from src.retrieval.remote_index import DIM
from test_day5_source_connection import prepared,MAN,BRO
from test_day5_source_consumer import run
from test_day5_review_package import package,generated
from test_day5_candidate_chunks import scenario


def test_actual_generation_renderer_preserves_reviewed_pages(prepared,monkeypatch):
    candidate,_=run(prepared,monkeypatch)
    q="Synthetic comparison"
    packet=render_reviewed_packet(candidate,q,estimate_tokens=lambda s:len(s.encode()),max_prompt_tokens=100000)
    assert q in packet.prepared.rendered_prompt
    assert packet.requirements_json in packet.prepared.rendered_prompt
    assert packet.prepared.citation_keys==((MAN,10),(BRO,2),(BRO,1))
    assert not packet.production_enabled


@pytest.fixture
def indexed_package(package,tmp_path):
    files,m,catalog=package
    raw=files["chunks"]
    rows=[Chunk.model_validate_json(l) for l in raw.splitlines()]
    v=np.zeros((len(rows),DIM),dtype="<f4")
    v[:,0]=1
    export=json.dumps({"corpus_sha256":sha(raw),"corpus_fingerprint":chunks_fingerprint(rows),
        "evidence_fingerprint":evidence_fingerprint(rows,m["source_hashes"]),
        "chunk_ids":[c.chunk_id for c in rows],"embedding_model":config.EMBEDDING["model"],
        "vector_sha256":sha(v.tobytes()),"purpose":"synthetic"}).encode()
    path=tmp_path/"rehearsal"
    build_isolated_index(path,chunk_bytes=raw,source_hashes=m["source_hashes"],vectors=v,
        vector_export=export,expected_export_sha256=sha(export),candidate_commit="a"*40)
    approval=json.dumps(m).encode()
    return dict(index_path=path,index_manifest_sha256=sha((path/"manifest.json").read_bytes()),
        approval_manifest_sha256=sha(approval),manifest_raw=approval,bindings_raw=files["bindings"],
        draft_raw=files["draft"],reviewed_raw=files["reviewed"],registry_raw=files["registry"],
        catalog=catalog,embed=lambda _:pytest.fail("no reviewed binding must not embed"),
        estimate_tokens=lambda s:len(s.encode()),max_prompt_tokens=100000)


def test_verified_index_with_no_mapping_does_not_guess(indexed_package):
    packet=prepare_reviewed_rehearsal("MFC-L2805DW 브로슈어 기준 인쇄 속도",**indexed_package)
    assert not packet.prepared.candidate.chunks
    assert all(e.state!="complete" for e in packet.prepared.candidate.context)


@pytest.mark.parametrize("field",["approval_manifest_sha256","index_manifest_sha256"])
def test_bad_pin_fails_before_generation(indexed_package,field):
    indexed_package[field]="0"*64
    with pytest.raises(ValueError,match="digest|pin"):
        prepare_reviewed_rehearsal("MFC-L2805DW 브로슈어 기준 인쇄 속도",**indexed_package)
