"""Offline tests for the explicit, pinned Supabase evidence loader."""
import hashlib
import json
import sys
from types import ModuleType, SimpleNamespace

import pytest

from src.common import config
from src.common.schemas import Chunk
from src.generation import integration
from src.retrieval.corpus import chunks_fingerprint, evidence_fingerprint
from src.retrieval.reviewed_structure import record_digest


@pytest.fixture
def bundle(monkeypatch, tmp_path):
    import src.retrieval as retrieval
    pdf = tmp_path / "manual.pdf"
    pdf.write_bytes(b"synthetic source")
    digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "metadata", lambda: {"documents": [
        {"document_id": "doc", "local_file": "manual.pdf", "sha256": digest}]})
    def chunk(cid, page, kind):
        return Chunk(chunk_id=cid, document_id="doc", applicable_models=["A"],
                     source_url="https://example.test", title="Synthetic", version="test",
                     collected_at="test", pdf_page=page, chunk_type=kind, text=cid)
    chunks = [chunk("row", 1, "table_row"), chunk("note", 2, "footnote")]
    row = {"record_id": "r", "parent_chunk_id": "row", "document_id": "doc",
           "content_type": "table_row", "applicable_models": ["A"], "item_path": ["power"],
           "source_pages": [1], "scope_id": "table", "linked_record_ids": ["f"],
           "verified": False, "audit": {"problems": ["next_page_not_continuation"]}}
    note = {**row, "record_id": "f", "parent_chunk_id": "note", "content_type": "footnote",
            "source_pages": [2], "linked_record_ids": [], "verified": True}
    fp = chunks_fingerprint(chunks)
    structure = {"chunks_fingerprint": fp, "records": [row, note]}
    review = {"version": 1, "corpus_fingerprint": fp, "relations": [{"root": "r",
        "pdf_sha256": digest, "records": {"r": record_digest(row), "f": record_digest(note)}}]}
    pin = evidence_fingerprint(chunks, {"doc": digest}, structure={"structure": structure, "review": review})
    records_path, review_path = tmp_path / "records.json", tmp_path / "review.json"
    records_path.write_text(json.dumps(structure), encoding="utf-8")
    review_path.write_text(json.dumps(review), encoding="utf-8")
    state = SimpleNamespace(backend="chroma", chunks=chunks, pdf=pdf, pin=pin, review_path=review_path)
    fake = ModuleType("src.retrieval.runtime")
    fake.backend = lambda: state.backend
    fake.store = lambda: SimpleNamespace(all=lambda: state.chunks)
    monkeypatch.setitem(sys.modules, "src.retrieval.runtime", fake)
    monkeypatch.setattr(retrieval, "runtime", fake, raising=False)
    monkeypatch.setitem(config.GENERATION, "verified_context_records", str(records_path))
    monkeypatch.setitem(config.GENERATION, "verified_context_review", str(review_path))
    monkeypatch.setitem(config.GENERATION, "verified_context_fingerprint", pin)
    monkeypatch.delenv("RAG_DAY4_REMOTE_PINNED", raising=False)
    integration._bundle.cache_clear()
    yield state
    integration._bundle.cache_clear()


def test_local_still_requires_pdf(bundle):
    assert integration.load_bundle().fingerprint == bundle.pin
    bundle.pdf.unlink()
    integration._bundle.cache_clear()
    with pytest.raises(FileNotFoundError):
        integration.load_bundle()


def test_remote_requires_explicit_approval_then_validates_pin(bundle, monkeypatch):
    assert integration.load_bundle().fingerprint == bundle.pin
    bundle.backend = "supabase"
    bundle.pdf.unlink()
    with pytest.raises(ValueError, match="explicit pinned-bundle approval"):
        integration.load_bundle()
    monkeypatch.setenv("RAG_DAY4_REMOTE_PINNED", "1")
    assert integration.load_bundle().fingerprint == bundle.pin
    monkeypatch.setitem(config.GENERATION, "verified_context_fingerprint", "b" * 64)
    with pytest.raises(ValueError, match="reviewed evidence fingerprint"):
        integration.load_bundle()


def test_remote_rejects_wrong_corpus(bundle, monkeypatch):
    bundle.backend = "supabase"
    monkeypatch.setenv("RAG_DAY4_REMOTE_PINNED", "1")
    bundle.chunks[0].text = "changed"
    with pytest.raises(ValueError, match="structure corpus fingerprint"):
        integration.load_bundle()


def test_remote_rejects_present_changed_pdf(bundle, monkeypatch):
    bundle.backend = "supabase"
    monkeypatch.setenv("RAG_DAY4_REMOTE_PINNED", "1")
    bundle.pdf.write_bytes(b"changed")
    with pytest.raises(ValueError, match="official PDF hash mismatch"):
        integration.load_bundle()


def test_remote_rejects_changed_review(bundle, monkeypatch):
    bundle.backend = "supabase"
    monkeypatch.setenv("RAG_DAY4_REMOTE_PINNED", "1")
    bundle.pdf.unlink()
    review = json.loads(bundle.review_path.read_text())
    review["relations"][0]["review"] = "changed"
    bundle.review_path.write_text(json.dumps(review))
    with pytest.raises(ValueError, match="reviewed evidence fingerprint"):
        integration.load_bundle()
