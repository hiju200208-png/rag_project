import json
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest

from src.common.config import METADATA_PATH, ROOT
from src.data.chunk_candidates import diagram_branches, error_groups
from src.evaluation import readiness
from src.retrieval import adaptive, telemetry
from src.retrieval.context_packing import PackRequirement, pack_context
from src.retrieval.corpus import evidence_fingerprint
from src.retrieval.reviewed_structure import record_digest, resolve_conditional, reviewed_records
from tests.test_context_packing import C, lk
from tests.test_generation_answer import chunk

A = "MFC-L2805DW"


def test_reviewed_relations_pack_row_and_note_only_with_scope_and_budget():
    row = {"record_id": "r", "parent_chunk_id": "row", "content_type": "table_row",
           "applicable_models": [A], "document_id": "doc", "source_pages": [1], "scope_id": "scope",
           "item_path": ["전력 (평균)", "인쇄 (저소음 모드)"], "verified": False,
           "linked_record_ids": ["f"], "audit": {"problems": ["next_page_not_continuation"]}}
    note = {**row, "record_id": "f", "parent_chunk_id": "note", "content_type": "footnote",
            "source_pages": [2], "verified": True, "linked_record_ids": []}
    source = {"chunks_fingerprint": "corpus", "records": [row, note]}
    review = {"version": 1, "corpus_fingerprint": "corpus", "relations": [
        {"root": "r", "pdf_sha256": "pdf", "records": {"r": record_digest(row), "f": record_digest(note)}},
    ]}
    ranked = ["row", "unrelated", "note"]
    request = PackRequirement(A, "전력", ("저소음", "인쇄", "때"))
    unreviewed = reviewed_records(source, None, {})
    assert resolve_conditional([request], unreviewed, ranked, set())[0].reason == "condition_relation_not_reviewed"
    approved = reviewed_records(source, review, {"doc": "pdf"})
    link, requirements = resolve_conditional([request], approved, ranked, {"r"})
    assert link.state == "candidate"
    assert resolve_conditional([request], approved, ranked[:2], {"r"})[0].reason == "required_group_incomplete_in_pool"
    for conditions in [("저소음", "복사"), ("일반", "인쇄"), ("때",), ("저소음",)]:
        wrong = PackRequirement(A, "전력", conditions)
        assert resolve_conditional([wrong], approved, ranked, {"r"})[0].state == "fallback"
    lookup = lk(C("row", models=(A,)), C("unrelated", models=(A,)), C("note", models=(A,), page=2))
    for limit in (1, 2):
        packed = pack_context(ranked, ranked[:2], lookup, requirements=requirements, link=link, limit=limit)
        assert packed.chunk_ids == (("row", "note") if limit == 2 else ("row", "unrelated"))
    with pytest.raises(ValueError, match="provenance"):
        reviewed_records(source, review, {"doc": "changed"})
    changed = {**note, "source_pages": [3]}
    with pytest.raises(ValueError, match="provenance"):
        reviewed_records({**source, "records": [row, changed]}, review, {"doc": "pdf"})


def test_shared_row_signal_requires_one_explicit_value_for_all_listed_models():
    b = "MFC-L2885DW"
    c = chunk().model_copy(update={"chunk_type": "table_row", "applicable_models": [A, b]})
    req = SimpleNamespace(model=A)
    assert adaptive._row_scope(req, c, f"중량 ({A}, {b}): 11 kg")
    assert not adaptive._row_scope(req, c, f"중량 ({b}): 11 kg")
    assert not adaptive._row_scope(req, c, f"중량 ({A}, {b}): 11 kg / 12 kg")
    assert not adaptive._row_scope(req, c, f"중량 ({A}): 11 kg / ({b}): 12 kg")


def test_evidence_fingerprint_tracks_conditions_scope_and_structure():
    c = chunk()
    atomic = {"condition": "quiet", "required_relation": ["row", "note"]}
    digest = evidence_fingerprint([c], {"doc": "hash"}, structure=atomic)
    for field, value in [("text", "normal mode"), ("applicable_models", [A]), ("pdf_page", 1)]:
        assert evidence_fingerprint([c.model_copy(update={field: value})],
                                    {"doc": "hash"}, structure=atomic) != digest
    assert evidence_fingerprint([c], {"doc": "hash"},
                                structure={**atomic, "condition": "normal"}) != digest
    assert evidence_fingerprint([c], {"doc": "hash"},
                                structure={**atomic, "required_relation": []}) != digest


def test_error_rows_split_only_with_message_table_provenance():
    text = "오류 메시지 › 원인: 조치\n[장치 없음] › 원인: 조치\n[장치 없음] › 다른 원인: 조치\n[연결 실패] › 원인: 조치"
    c = chunk().model_copy(update={"chunk_type": "table_row", "section": "네트워크 > 오류 메시지", "text": text})
    groups = error_groups(c)
    assert len(groups) == 2 and groups[0].count("[장치 없음]") == 2
    assert "\n".join(groups) == text
    assert error_groups(c.model_copy(update={"section": "일반 사양"})) == [text]
    assert error_groups(c.model_copy(update={"pdf_page_end": c.pdf_page + 1})) == [text]


def test_qsg_diagram_scopes_from_verified_pdf():
    docs = json.loads(Path(METADATA_PATH).read_text(encoding="utf-8"))["documents"]
    src = next(d for d in docs if d["document_id"] == "QSG-INKJET-CVT830")
    path = ROOT / src["local_file"]
    if not path.is_file():
        pytest.skip("official QSG is unavailable")
    with pymupdf.open(path) as pdf:
        result = {row["label"]: (row["pdf_page"], row["models"]) for row in diagram_branches(src, pdf)}
    assert result == {"2-A": (1, ["DCP-T530DW", "DCP-T730DW"]),
                      "2-B": (2, ["DCP-T830DW", "DCP-T835DW", "MFC-T930DW"])}


def test_optional_dispatch_context_is_validated_and_has_no_inferred_attempts():
    with telemetry.capture() as trace:
        assert readiness.context_attempts(trace.snapshot().get("context_attempts")) is None
        for phase, ordinal in [("initial", 1), ("correction", 2), ("reconfirm", 3)]:
            telemetry.record_context_attempt(phase=phase, ordinal=ordinal, chunk_ids=["chunk"],
                                             rendered_context="withhold content", rendered_prompt=phase,
                                             policy="candidate", compressed=None)
    recorded = trace.snapshot()["context_attempts"]
    assert readiness.context_attempts(recorded) == recorded
    assert "withhold content" not in str(recorded)
    assert readiness.context_attempts(recorded[::-1]) is None
    assert readiness.context_attempts([{**recorded[0], "prompt_sha256": None}]) is None
