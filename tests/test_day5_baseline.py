"""Synthetic baseline metadata / corpus only; no live DB or embedding."""
import json
from copy import deepcopy

import pytest

from src.common.schemas import Chunk
from src.data.day5_baseline import capture_baseline, check_append_only, validate_catalog, verify_pdf_files, validate_input_combination
from src.retrieval.corpus import chunks_fingerprint


@pytest.fixture
def inputs():
    def doc(i, kind):
        return {"document_id": f"{kind}-{i}", "kind": "brochure" if kind == "BRO" else "manual",
                "pages": 2, "sha256": "a"*64, "source_url": "https://example.invalid/"+str(i),
                "version": "test", "target_models": ["MFC-L2805DW"], "out_of_scope_models": []}
    old = [doc(i, "MAN" if i < 2 else "QSG") for i in range(4)]
    for d in old:
        d["target_models"] = ["DCP-T730DW", "DCP-T830DW", "MFC-T930DW", "MFC-L2805DW"]
    new = [
        doc(4, "BRO") | {"document_id": "BRO-INKJET-T830",
                         "target_models": ["DCP-T730DW", "DCP-T830DW", "MFC-T930DW"],
                         "out_of_scope_models": ["DCP-T236", "DCP-T436W", "DCP-T536DW", "MFC-T935DW"]},
        doc(5, "BRO") | {"document_id": "BRO-LASER-L2805",
                         "target_models": ["MFC-L2805DW"],
                         "out_of_scope_models": ["HL-L2400D"]},
    ]
    active, draft = {"documents": old}, {"documents": deepcopy(old+new)}
    notice = {"dataset": "BROTHER10-PUBLIC-v3", "documents": {d["document_id"]: {"pages": d["pages"], "sha256": d["sha256"]} for d in old+new}}
    return active, draft, notice


def corpus(docs):
    chunks = [Chunk(chunk_id=f"{k}#p1#01", document_id=k, applicable_models=d["target_models"],
                    source_url=d["source_url"], title="Synthetic", pdf_page=1,
                    version=d["version"], collected_at="2026-11-27", text="Synthetic record") for k,d in docs.items()]
    return chunks, b"".join((c.model_dump_json()+"\n").encode() for c in chunks)


@pytest.fixture
def baseline(inputs):
    old, added = validate_catalog(*inputs)
    chunks, raw = corpus(old)
    manifest = json.dumps({"chunks": len(chunks), "fingerprint": chunks_fingerprint(chunks),
                          "by_document": {k: 1 for k in old}, "embedding_model": "text-embedding-3-small"}).encode()
    pin = capture_baseline(raw, manifest, old, expected_count=4)
    _, new = corpus(added)
    return old, added, raw, manifest, pin, new


def test_append_preserves_every_record(baseline):
    old, added, raw, _, pin, new = baseline
    r = check_append_only(raw, raw+new, pin, old, added)
    assert r["existing_unchanged"] == 4 and r["added"] == 2


@pytest.mark.parametrize("fault", ["changed", "removed", "reordered", "duplicate", "no_brochure", "wrong_model", "wrong_page", "wrong_url"])
def test_append_rejects_unsafe_candidate(baseline, fault):
    old, added, raw, _, pin, new = baseline
    lines = raw.splitlines(keepends=True)
    if fault == "changed": candidate = raw.replace(b'Synthetic record', b'Mutated', 1)+new
    elif fault == "removed": candidate = b"".join(lines[1:])+new
    elif fault == "reordered": candidate = b"".join(reversed(lines))+new
    elif fault == "duplicate": candidate = raw+new+lines[0]
    elif fault == "no_brochure": candidate = raw
    elif fault == "wrong_model": candidate = raw+new.replace(b'MFC-L2805DW', b'OTHER')
    elif fault == "wrong_page": candidate = raw+new.replace(b'"pdf_page":1', b'"pdf_page":99')
    else: candidate = raw+new.replace(b'https://example.invalid/', b'https://changed.invalid/')
    with pytest.raises(ValueError): check_append_only(raw, candidate, pin, old, added)


@pytest.mark.parametrize("key,value", [("chunks", 99), ("fingerprint", "wrong"), ("by_document", {}), ("embedding_model", "wrong")])
def test_manifest_mismatch(baseline, key, value):
    old, _, raw, manifest, _, _ = baseline
    m = json.loads(manifest); m[key] = value
    with pytest.raises(ValueError, match="manifest mismatch"):
        capture_baseline(raw, json.dumps(m).encode(), old, expected_count=4)


def test_changed_baseline_and_pin_rejected(baseline):
    old, added, raw, _, pin, new = baseline
    with pytest.raises(ValueError, match="export differs"):
        check_append_only(raw+b"\n", raw+new, pin, old, added)
    with pytest.raises(ValueError, match="corpus differs"):
        check_append_only(raw, raw+new, pin | {"evidence_fingerprint":"wrong"}, old, added)


@pytest.mark.parametrize("fault", ["old_metadata", "duplicate", "hash", "new_model", "notice", "excluded"])
def test_catalog_rejects_drift(inputs, fault):
    active, draft, notice = inputs
    if fault == "old_metadata": draft["documents"][0]["version"] = "changed"
    elif fault == "duplicate": draft["documents"].append(draft["documents"][-1])
    elif fault == "hash": draft["documents"][-1]["sha256"] = "b"*64
    elif fault == "new_model": draft["documents"][-1]["target_models"] = ["OTHER"]
    elif fault == "notice": notice["documents"].pop("BRO-INKJET-T830")
    else: draft["documents"][-1]["out_of_scope_models"] = ["MFC-L2805DW"]
    with pytest.raises(ValueError): validate_catalog(active,draft,notice)


def test_missing_pdf_is_not_verified(inputs):
    old, added = validate_catalog(*inputs)
    assert all(x["state"] == "missing" for x in verify_pdf_files(old|added, inputs[2], {}).values())


@pytest.mark.parametrize("flags", [
    (True, False, False, False),
    (False, True, False, False),
    (True, True, True, False),
    (True, True, False, True),
    (False, False, True, True),
    (True, False, True, True),
])
def test_incomplete_input_combinations_rejected(flags):
    args = dict(zip(("chunks", "manifest", "candidate", "baseline_pin"),
                    ("path" if flag else None for flag in flags)))
    with pytest.raises(ValueError):
        validate_input_combination(**args)


@pytest.mark.parametrize("flags", [
    (False, False, False, False),
    (True, True, False, False),
    (True, True, True, True),
])
def test_complete_input_combinations_allowed(flags):
    args = dict(zip(("chunks", "manifest", "candidate", "baseline_pin"),
                    ("path" if flag else None for flag in flags)))
    validate_input_combination(**args)


@pytest.mark.parametrize("fault", ["missing_target", "wrong_valid_model", "extra_valid_model",
                                   "missing_exclusion", "wrong_id"])
def test_official_brochure_scope_is_exact(inputs, fault):
    active, draft, notice = inputs
    ink, laser = draft["documents"][-2:]
    if fault == "missing_target":
        ink["target_models"].pop()
    elif fault == "wrong_valid_model":
        laser["target_models"] = ["DCP-T730DW"]
    elif fault == "extra_valid_model":
        ink["target_models"].append("MFC-L2805DW")
    elif fault == "missing_exclusion":
        ink["out_of_scope_models"].pop()
    else:
        laser["document_id"] = "BRO-OTHER"
        notice["documents"]["BRO-OTHER"] = notice["documents"].pop("BRO-LASER-L2805")
    with pytest.raises(ValueError, match="brochure"):
        validate_catalog(active, draft, notice)


@pytest.mark.parametrize("fault", [None, "hash", "pages", "bytes"])
def test_real_synthetic_pdf_verification(tmp_path, inputs, fault):
    import hashlib
    import pymupdf

    old, _ = validate_catalog(*inputs)
    doc_id = next(iter(old))
    path = tmp_path / "synthetic.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.new_page()
        pdf.save(path)
    raw = path.read_bytes()
    doc = old[doc_id] | {"sha256": hashlib.sha256(raw).hexdigest(), "pages": 2}
    official = {"documents": {doc_id: {"bytes": len(raw)}}}
    if fault == "hash":
        doc["sha256"] = "0" * 64
    elif fault == "pages":
        doc["pages"] = 3
    elif fault == "bytes":
        official["documents"][doc_id]["bytes"] += 1
    if fault:
        with pytest.raises(ValueError, match="PDF"):
            verify_pdf_files({doc_id: doc}, official, {doc_id: path})
    else:
        assert verify_pdf_files({doc_id: doc}, official, {doc_id: path})[doc_id]["state"] == "verified"
