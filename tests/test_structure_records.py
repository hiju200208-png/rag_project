"""B08(#60) 구조 레코드(표 행 → 각주) 회귀 테스트.

data/structure/footnote_records.json이 있어야 돈다 (설명서 내용 포함이라 저장소에 없음).
만드는 법: python -m src.data.parse_pdf && python -m src.data.chunk && python -m src.data.structure_records
"""
import json

import pytest

from src.common.config import CHUNKS_PATH
from src.data.structure_records import OUT_PATH

pytestmark = pytest.mark.skipif(not (OUT_PATH.exists() and CHUNKS_PATH.exists()),
                                reason="구조 레코드 또는 청크 없음 (structure_records 먼저 실행)")

FIELDS = {"record_id", "parent_chunk_id", "document_id", "content_type", "applicable_models", "item_path",
          "source_pages", "scope_id", "linked_record_ids", "verified"}


@pytest.fixture(scope="module")
def data() -> dict:
    return json.loads(OUT_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def by_id(data) -> dict:
    return {r["record_id"]: r for r in data["records"]}


def test_records_match_b08_structure_record_fields(data):
    # #60 src/retrieval/structure.py StructureRecord와 같은 필드 (+ 사람 확인용 audit)
    for r in data["records"]:
        assert FIELDS <= set(r), r["record_id"]
        assert r["content_type"] in {"table_row", "footnote"}
        assert r["source_pages"] and all(type(p) is int and p > 0 for p in r["source_pages"])


def test_links_obey_b08_resolve_rules(by_id):
    # resolve_links 계약: 대상은 검증된 footnote, 같은 문서·scope, 적용 모델은 행의 부분집합, 중첩 연결 없음
    for r in by_id.values():
        for lid in r["linked_record_ids"]:
            f = by_id[lid]
            assert f["content_type"] == "footnote" and f["verified"] is True
            assert f["document_id"] == r["document_id"] and f["scope_id"] == r["scope_id"]
            assert set(f["applicable_models"]) <= set(r["applicable_models"])
            assert not f["linked_record_ids"]


def test_parent_chunks_exist_in_current_corpus(data):
    ids = {json.loads(x)["chunk_id"] for x in CHUNKS_PATH.read_text(encoding="utf-8").splitlines() if x.strip()}
    assert all(r["parent_chunk_id"] in ids for r in data["records"])


@pytest.mark.parametrize("row_id,value", [
    ("MAN-LASER-CVL2508#p630#02/L2", "약 1,200페이지"),   # 표준 토너 (첫 표)
    ("MAN-LASER-CVL2508#p630#02/L6", "약 1,200페이지"),   # 인박스 토너 (같은 값이 두 번 → 순서로 구분)
    ("MAN-LASER-CVL2508#p630#04/L5", "약 1,200페이지"),   # 둘째 표 인박스 (각주는 다음 쪽 p631)
])
def test_laser_630_supply_rows_link_iso_and_a4_footnotes(by_id, row_id, value):
    r = by_id[row_id]
    assert r["verified"] and value in r["audit"]["chunk_line"]
    notes = [by_id[lid]["audit"]["footnote_text"] for lid in r["linked_record_ids"]]
    assert any("ISO/IEC 19752" in t for t in notes) and any("A4/Letter 단면" in t for t in notes)


def test_footnote_page_follows_table_across_pages(by_id):
    # p630 둘째 표의 각주 목록은 p631 맨 위에 있다
    r = by_id["MAN-LASER-CVL2508#p630#04/L5"]
    assert r["scope_id"].endswith("#p631#fn1")
    assert all(by_id[lid]["source_pages"] == [631] for lid in r["linked_record_ids"])


def test_model_only_footnote_narrows_models(by_id):
    # 잉크젯 p60 머리 행 "팩스 ¹": 각주 1 "MFC-T930DW/MFC-T935DW만 해당" → 지정 모델 중 MFC-T930DW만
    r = by_id["MAN-INKJET-CVT830#p60#01/L1"]
    fn1 = by_id[f"{r['record_id']}/fn1"]
    assert fn1["applicable_models"] == ["MFC-T930DW"]


def test_generic_cells_are_not_verified(data):
    # "예"처럼 짧은 칸은 행렬표에서 어느 열의 표시인지 특정할 수 없어 검증하지 않는다
    generic = [r for r in data["records"] if r["content_type"] == "table_row"
               and "generic_cell_text" in r["audit"].get("problems", [])]
    assert generic and not any(r["verified"] for r in generic)
