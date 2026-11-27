import json

import pytest

from src.common.schemas import Chunk
from src.generation import manual_footnotes
from src.retrieval.corpus import ChunkStore, chunks_fingerprint


@pytest.fixture
def source(tmp_path, monkeypatch):
    model = "DCP-T830DW"
    fields = dict(document_id="MAN-SYN", applicable_models=[model], pdf_page=3, section="재료 시험",
                  title="시험", source_url="https://example.invalid", version="1", collected_at="2026-01-01")
    row = Chunk(**fields, chunk_id="MAN-SYN#p3#03", chunk_type="table_row", text="압축 강도 2: 70")
    note = Chunk(**fields, chunk_id="MAN-SYN#p3#04", chunk_type="text", text="2 건조한 시편에서.")
    store = ChunkStore([row, note])
    meta = dict(document_id="MAN-SYN", applicable_models=[model], source_pages=[3], scope_id="scope",
                item_path=["압축 강도 2"], verified=True)
    root = dict(meta, record_id="row", content_type="table_row", parent_chunk_id=row.chunk_id,
                linked_record_ids=["note"], audit=dict(markers=[2], problems=[], chunk_line=row.text))
    target = dict(meta, record_id="note", content_type="footnote", parent_chunk_id=note.chunk_id,
                  linked_record_ids=[], audit=dict(footnote_no=2, footnote_text="건조한 시편에서."))
    data = dict(version=2, chunks_fingerprint=chunks_fingerprint(store.all()), records=[root, target])
    path = tmp_path / "records.json"
    monkeypatch.setattr(manual_footnotes, "_PATH", path)
    return model, row, note, store, path, data


def test_complete_original_row_or_note_without_replacing_existing_evidence(source):
    model, row, note, store, path, data = source
    path.write_text(json.dumps(data), encoding="utf8")
    def extend(chunks, *, question="압축 강도의 측정 조건은?", models=(model,), cap=2):
        return manual_footnotes.extend(question, models, chunks, store=store, cap=cap)
    assert extend([row]) == [row, note]
    assert extend([note]) == [note, row]
    assert extend([row], cap=1) == [row]
    assert extend([row], models=("MFC-T930DW",)) == [row]
    assert extend([row], question="접착 강도의 측정 조건은?") == [row]


@pytest.mark.parametrize("problem", ["missing", "stale", "marker", "body", "scope"])
def test_invalid_relation_preserves_selected_sources(source, problem):
    model, row, _, store, path, data = source
    if problem == "stale":
        data["chunks_fingerprint"] = "stale"
    elif problem == "marker":
        data["records"][1]["audit"]["footnote_no"] = 9
    elif problem == "body":
        data["records"][1]["audit"]["footnote_text"] = "다른 각주."
    elif problem == "scope":
        data["records"][1]["applicable_models"] = ["MFC-T930DW"]
    if problem != "missing":
        path.write_text(json.dumps(data), encoding="utf8")
    assert manual_footnotes.extend("압축 강도 측정 조건은?", [model], [row], store=store, cap=2) == [row]
