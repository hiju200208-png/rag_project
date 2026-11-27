import json

from src.data.day5_brochure_marketing import _unmarked_rows


def _cell(cid, model, path, value):
    return {"candidate_id": cid, "document_id": "BRO-X", "pdf_page": 7, "model": model,
            "item_path_raw": path, "value_text_raw": value}


def test_dash_cell_chunk_keeps_only_target_model_values():
    facts = {"cells": [
        _cell("BRO-X:p7:t0:r1:c0:DCP-A", "DCP-A", ["팩스 기능", "모뎀 속도"], "-"),
        _cell("BRO-X:p7:t0:r1:c1:MFC-B", "MFC-B", ["팩스 기능", "모뎀 속도"], "14.4kbps"),
        _cell("BRO-X:p7:t0:r0:c0:DCP-A", "DCP-A", ["기능"], "인쇄, 스캔, 복사"),
        _cell("BRO-X:p7:t0:r0:c1:MFC-B", "MFC-B", ["기능"], "인쇄, 스캔, 복사, 팩스"),
    ]}
    ledger = {"reviews": [{"candidate_id": "BRO-X:p7:t0:r1:c0:DCP-A", "decision": "excluded"},
                          {"candidate_id": "BRO-X:p7:t0:r1:c1:MFC-B", "decision": "reviewed"}]}
    template = {"BRO-X": {"chunk_id": "t", "document_id": "BRO-X", "text": "", "title": "t"}}
    out = [json.loads(x) for x in _unmarked_rows(facts, ledger, template, {})]
    assert len(out) == 1
    c = out[0]
    assert c["applicable_models"] == ["DCP-A"]
    assert "모뎀 속도: '-'" in c["text"] and "기재되어 있지 않습니다" in c["text"]
    assert "인쇄, 스캔, 복사" in c["text"]
    # 다른 모델의 값·이름이 이 모델 전용 청크에 섞이지 않는다
    assert "MFC-B" not in c["text"] and "14.4kbps" not in c["text"] and "팩스\n" not in c["text"]
    assert "지원하지 않" not in c["text"]  # '-'를 미지원으로 확정하지 않는다
