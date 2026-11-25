"""#65 구조 레코드 → G03 번들 어댑터. 합성 레코드만 쓴다 (PDF · 청크 파일 없이 돌아감)."""
import copy

import pytest

from src.data.structure_g03 import SCHEMA_VERSION, convert, validate

DOC = "MAN-INKJET-CVT830"
ROW = f"{DOC}#p61#05/L1"
FN1, FN3 = f"{ROW}/fn1", f"{ROW}/fn3"
MODELS = ["DCP-T830DW", "MFC-T930DW"]
CHUNKS = [
    {"chunk_id": f"{DOC}#p61#05", "document_id": DOC, "applicable_models": MODELS},
    {"chunk_id": f"{DOC}#p61#06", "document_id": DOC, "applicable_models": ["DCP-T530DW", *MODELS]},
]


def source(row_verified=True, problem="next_page_not_continuation"):
    def fn(fid, n, text):
        return {"record_id": fid, "parent_chunk_id": f"{DOC}#p61#06", "document_id": DOC,
                "content_type": "footnote", "applicable_models": list(MODELS),
                "item_path": ["용지함 용량", "다용도 용지함", f"각주 {n}"], "source_pages": [61],
                "scope_id": f"{DOC}#p61#fn1", "linked_record_ids": [], "verified": True,
                "audit": {"footnote_no": n, "footnote_text": text, "y": 780.6}}
    return {
        "version": 2, "chunks_fingerprint": "f" * 64,
        "records": [
            fn(FN1, 1, "80gsm 기준."), fn(FN3, 3, "광택지의 경우 다용도 용지함을 사용하는 것이 좋습니다."),
            {"record_id": ROW, "parent_chunk_id": f"{DOC}#p61#05", "document_id": DOC, "content_type": "table_row",
             "applicable_models": list(MODELS), "item_path": ["용지함 용량", "다용도 용지함"], "source_pages": [61],
             "scope_id": f"{DOC}#p61#fn1", "linked_record_ids": [FN3, FN1], "verified": row_verified,
             "audit": {"pdf_cell": "다용도 용지함", "markers": [1, 3], "y": 595.7,
                       "chunk_line": "다용도 용지함 3: 최대 80매 1",
                       "problems": [] if row_verified else [problem]}},
        ],
        "skipped": [],
    }


def test_convert_maps_rows_footnotes_and_edges():
    b = convert(source(), chunks_sha256="a" * 64, base_commit="abc")
    assert b["schema_version"] == SCHEMA_VERSION and b["production_enabled"] is False
    assert b["corpus_fingerprint"] == "f" * 64 and b["documents"][DOC]["pages"] == 466
    cell = next(r for r in b["records"] if r["record_id"] == ROW)
    assert cell["content_type"] == "table_cell" and cell["evidence_text"] == "다용도 용지함 3: 최대 80매 1"
    assert cell["required_relations"] == ["has_footnote:1", "has_footnote:3"]
    assert cell["anchor_chunk_ids"] == [f"{DOC}#p61#05"] and cell["source_pages"] == [61]
    note = next(r for r in b["records"] if r["record_id"] == FN3)
    assert note["content_type"] == "footnote" and note["footnote_label"] == "3"
    assert note["evidence_text"].startswith("광택지의 경우")
    assert {(e["from_record_id"], e["to_record_id"], e["relation_type"]) for e in b["edges"]} == {
        (ROW, FN3, "has_footnote"), (ROW, FN1, "has_footnote")}
    assert all(e["producer_verified"] and e["applicable_models"] == MODELS for e in b["edges"])
    # 계약 · #74 로더: verified=True는 독립 검토(reviewed)일 때만. 자동 대조 결과는 producer_verified로만 남긴다
    assert not any(r["verified"] for r in b["records"]) and not any(e["verified"] for e in b["edges"])
    assert all(r["review_status"] == "auto_checked" and r["audit"]["producer_verified"] for r in b["records"])
    assert validate(b, CHUNKS, fingerprint="f" * 64) == []


def test_no_value_unit_condition_invented():
    for r in convert(source())["records"]:
        assert not {"value_text", "unit", "condition_text"} & set(r)
        assert all(s["bbox_pt"] is None for s in r["source_spans"])


def test_unverified_row_makes_edges_unverified_and_keeps_reason():
    b = convert(source(row_verified=False))
    cell = next(r for r in b["records"] if r["record_id"] == ROW)
    assert cell["audit"]["producer_verified"] is False
    assert cell["audit"]["problems"] == ["next_page_not_continuation"]
    assert b["edges"] and not any(e["producer_verified"] for e in b["edges"])
    assert b["review_candidates"] == []
    assert validate(b, CHUNKS) == []


@pytest.mark.parametrize("problem", ["cell_count_differs_between_pdf_and_chunk", "generic_cell_text"])
def test_uncertain_row_attribution_goes_to_review_not_edges(problem):
    # 칸 대응이 불확실하면 위첨자가 다른 행에 붙었을 수 있다 (레이저 622쪽 '인쇄 방법' ↔ ENERGY STAR 각주)
    b = convert(source(row_verified=False, problem=problem))
    assert b["edges"] == []
    assert {(c["to_record_id"], c["footnote_label"], c["reason"]) for c in b["review_candidates"]} == {
        (FN3, "3", "row_cell_attribution_uncertain"), (FN1, "1", "row_cell_attribution_uncertain")}
    assert all(c["problems"] == [problem] for c in b["review_candidates"])
    assert any(r["record_id"] == ROW for r in b["records"])  # 레코드 · audit 이유는 남긴다
    assert validate(b, CHUNKS) == []


def test_base_and_producer_commit_are_separate():
    b = convert(source(), base_commit="6dc3a91", producer_commit="01d4154")
    assert (b["base_commit"], b["producer_commit"]) == ("6dc3a91", "01d4154")


def test_edge_models_are_intersection():
    s = source()
    s["records"][0]["applicable_models"] = ["MFC-T930DW"]  # 각주 1: 한 모델 전용
    b = convert(s)
    e = next(e for e in b["edges"] if e["to_record_id"] == FN1)
    assert e["applicable_models"] == ["MFC-T930DW"]


def _broken(mutate):
    b = convert(source())
    mutate(b)
    return " | ".join(validate(b, CHUNKS, fingerprint="f" * 64))


def rec(b, rid):
    return next(r for r in b["records"] if r["record_id"] == rid)


@pytest.mark.parametrize("mutate, expected", [
    (lambda b: b["records"].append(copy.deepcopy(b["records"][0])), "duplicate record_id"),
    (lambda b: rec(b, ROW).update(anchor_chunk_ids=[f"{DOC}#p999#01"]), "not in chunks"),
    (lambda b: rec(b, ROW).update(applicable_models=[*MODELS, "DCP-T530DW"]), "not in anchor"),
    (lambda b: rec(b, FN1).update(applicable_models=["MFC-T935DW"]), "non-official models"),
    (lambda b: rec(b, ROW)["source_spans"][0].update(pdf_page=467), "page out of range"),
    (lambda b: rec(b, FN3).update(scope_id=f"{DOC}#p61#fn2"), "document/scope mismatch"),
    (lambda b: b["edges"][0].update(applicable_models=["DCP-T530DW"]), "outside intersection"),
    (lambda b: b["edges"][0].update(verified=True), "verified edge with unverified end"),
    (lambda b: rec(b, ROW).update(verified=True), "verified=true requires review_status=reviewed"),
    (lambda b: b["edges"][0].update(verified=True, review_status="auto_checked"), "requires review_status=reviewed"),
    (lambda b: b["edges"].append({**b["edges"][0], "to_record_id": "nope"}), "missing end record"),
    (lambda b: b.update(corpus_fingerprint="0" * 64), "corpus_fingerprint"),
    (lambda b: b.update(production_enabled=True), "production_enabled"),
    (lambda b: b.update(schema_version="0.2"), "schema_version"),
])
def test_validate_rejects_contract_violations(mutate, expected):
    assert expected in _broken(mutate)


def test_unknown_source_version_rejected():
    with pytest.raises(ValueError):
        convert({**source(), "version": 1})
