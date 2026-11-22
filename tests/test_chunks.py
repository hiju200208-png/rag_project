"""실제 청크 회귀 테스트 (PR #2 리뷰 4번).

data/processed/chunks.jsonl이 있어야 돈다. PDF·청크는 저장소에 없으므로 없으면 건너뛴다.
만드는 법: python -m src.data.parse_pdf && python -m src.data.chunk
"""
import json

import pytest

from src.common.config import PROCESSED_DIR, metadata, target_model_codes

CHUNKS = PROCESSED_DIR / "chunks.jsonl"
pytestmark = pytest.mark.skipif(not CHUNKS.exists(), reason="chunks.jsonl 없음 (parse_pdf → chunk 먼저 실행)")

INK, LASER = "MAN-INKJET-CVT830", "MAN-LASER-CVL2508"


@pytest.fixture(scope="module")
def chunks() -> list[dict]:
    with open(CHUNKS, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def on_page(chunks, doc, page):
    return [c for c in chunks if c["document_id"] == doc and c["pdf_page"] == page]


def text_on(chunks, doc, page):
    return "\n".join(c["text"] for c in on_page(chunks, doc, page))


# ---- 공통 메타데이터 (PR #1 리뷰 후속 2번)
def test_every_chunk_has_valid_models_and_page(chunks):
    targets = set(target_model_codes())
    pages = {d["document_id"]: d["pages"] for d in metadata()["documents"]}
    for c in chunks:
        assert c["applicable_models"], c["chunk_id"]
        assert set(c["applicable_models"]) <= targets, c["chunk_id"]
        assert 1 <= c["pdf_page"] <= pages[c["document_id"]], c["chunk_id"]


def test_chunk_ids_unique(chunks):
    ids = [c["chunk_id"] for c in chunks]
    assert len(ids) == len(set(ids))


# ---- 한국어 공백 보존 (리뷰 3번)
def test_space_kept_at_line_break(chunks):
    text = text_on(chunks, INK, 14)
    assert "인쇄할 수 있습니다" in text
    assert "용지에 팩스를" in text
    assert "수있습니다" not in text


def test_split_word_rejoined(chunks):
    text = text_on(chunks, INK, 320)
    assert "걸린 용지를 제거합니다" in text
    assert "걸 린" not in text


# ---- 모델군 구간 (320 → 321쪽)
def test_model_group_boundary_on_inkjet_320_321(chunks):
    top = on_page(chunks, INK, 320)[0]
    assert top["applicable_models"] == ["DCP-T530DW", "DCP-T730DW"]
    condition = next(c for c in on_page(chunks, INK, 320) if "Paper Jam" in c["text"])
    assert condition["applicable_models"] == ["DCP-T830DW", "DCP-T835DW"]
    first_step = next(c for c in on_page(chunks, INK, 321) if "1. 전기 콘센트에서 제품의 플러그를 뽑습니다." in c["text"])
    assert first_step["applicable_models"] == ["DCP-T830DW", "DCP-T835DW"]


# ---- 범위 밖 모델 제외
def test_out_of_scope_models_never_tagged(chunks):
    out = {m for d in metadata()["documents"] for m in d["out_of_scope_models"]}
    assert not any(out & set(c["applicable_models"]) for c in chunks)


def test_laser_278_wireless_excludes_mfc_l2800dw(chunks):
    wireless = [c for c in on_page(chunks, LASER, 278) if "무선 네트워크 설정을 기록" in c["text"]]
    assert wireless and wireless[0]["applicable_models"] == ["HL-L2464DW", "DCP-L2605DW", "DCP-L2640DW", "MFC-L2805DW"]