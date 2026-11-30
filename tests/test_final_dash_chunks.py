"""FINAL '-' 표시 청크 덧붙이기: 합성 사실·검토 장부, 외부 API·비공개 파일 없음."""
import json

from src.data import final_dash_chunks

BASE = {"document_id": "BRO-INKJET-T830", "document_type": "pdf", "source_url": "u", "title": "t", "version": "v",
        "collected_at": "2026-11-26", "product_line": "inkjet", "chunk_type": "table_row", "section": "s",
        "pdf_page": 7, "pdf_page_end": None, "printed_page": None, "applicable_models": ["MFC-T930DW"]}


def line(cid: str, text: str) -> str:
    return json.dumps(dict(BASE, chunk_id=cid, text=text), ensure_ascii=False)


FACTS = {"cells": [
    {"candidate_id": "c1", "document_id": "BRO-INKJET-T830", "pdf_page": 7, "model": "DCP-T830DW",
     "item_path_raw": ["팩스 기능", "모뎀 속도"], "value_text_raw": "-"},
    {"candidate_id": "c2", "document_id": "BRO-INKJET-T830", "pdf_page": 7, "model": "DCP-T830DW",
     "item_path_raw": ["기능"], "value_text_raw": "인쇄, 스캔, 복사"},
    {"candidate_id": "c3", "document_id": "BRO-INKJET-T830", "pdf_page": 7, "model": "MFC-T930DW",
     "item_path_raw": ["팩스 기능", "모뎀 속도"], "value_text_raw": "14.4kbps"},
]}
LEDGER = {"reviews": [{"candidate_id": "c1", "decision": "excluded"},
                      {"candidate_id": "c3", "decision": "reviewed"}]}


def test_dash_chunk_is_appended_with_fixed_final_id_and_only_target_model_values():
    lines = [line("BRO-INKJET-T830#p7#01", "모뎀 속도: 14.4kbps")]
    out = final_dash_chunks.build(lines, FACTS, LEDGER)
    assert out[0] == lines[0] and len(out) == 2
    dash = json.loads(out[1])
    assert dash["chunk_id"] == "BRO-INKJET-T830#p7#81"
    assert dash["applicable_models"] == ["DCP-T830DW"]
    assert "모뎀 속도: '-'" in dash["text"] and "인쇄, 스캔, 복사" in dash["text"]
    assert "14.4" not in dash["text"]  # 다른 모델(MFC-T930DW) 값은 넣지 않는다
    assert dash["collected_at"] == "2026-11-27T00:39:00Z"  # data/metadata.json 값


def test_running_twice_does_not_duplicate():
    lines = [line("BRO-INKJET-T830#p7#01", "모뎀 속도: 14.4kbps")]
    once = final_dash_chunks.build(lines, FACTS, LEDGER)
    assert final_dash_chunks.build(once, FACTS, LEDGER) == once
