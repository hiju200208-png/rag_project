import pytest

from src.common.config import metadata
from src.common.schemas import Candidate, RetrievalResult, Status
from src.generation import answer, usb_cable_package
from src.retrieval import base
from tests.chunk_index import patch_chunk_index
from tests.test_generation_number_forms import chunk, scripted

MODEL = "DCP-T830DW"
QUESTION = (f"{MODEL} 브로슈어에는 USB 케이블이 동봉되나요? 빠른 설정 가이드의 국가별 구성품 차이와 "
            "권장 케이블 길이와 유형을 알려 주세요.")
DOCS = {d["kind"]: d for d in metadata()["documents"] if d.get("kind") in {"brochure", "qsg"}
        and MODEL in d["target_models"]}


def source(kind, page, section, text):
    doc = DOCS[kind]
    return chunk(f"{doc['document_id']}#p{page}#01", text, [MODEL]).model_copy(update={
        "section": section, "chunk_type": "table_row" if kind == "brochure" else "text",
        "source_url": doc["source_url"], "version": doc["version"]})


BRO = source("brochure", 3, "사양표 › 인터페이스", "인터페이스: USB (Hi-Speed 3.0, 케이블 포함), 무선 랜")
GUIDE = source("qsg", 2, "빠른 설정 가이드 > 제품 포장 풀기 및 구성품 점검",
               "• 상자에 포함된 구성품은 국가에 따라 다를 수 있습니다.\n"
               "• USB 케이블 1.5m 이하의 USB 3.0 케이블(유형 A/C)을 사용하는 것이 좋습니다.")


@pytest.mark.parametrize("initial", [
    "INSUFFICIENT_EVIDENCE",
    f"구성품은 국가마다 다릅니다. [{GUIDE.chunk_id}]",
    f"USB 케이블은 동봉되지 않으므로 반드시 구매해야 합니다. [{GUIDE.chunk_id}]",
])
def test_reply_binds_packaging_and_guidance_to_their_actual_pages(monkeypatch, initial):
    chunks = [GUIDE, BRO]
    patch_chunk_index(monkeypatch, chunks)
    monkeypatch.setattr(base, "retrieve", lambda *args, **kwargs: RetrievalResult(
        method="B_hybrid", query=QUESTION, filter_models=[MODEL],
        candidates=[Candidate(rank=i, chunk_id=c.chunk_id, score=1/i) for i, c in enumerate(chunks, 1)]))
    monkeypatch.setattr(base, "get_chunks", lambda ids: [c for c in chunks if c.chunk_id in ids])
    calls = scripted(monkeypatch, answer.LlmReply(initial, 14, 6))
    result = answer.answer(QUESTION)
    assert result.status == Status.ANSWERED and len(calls) == 1 and result.metrics.retry_count == 0
    lines = result.answer.splitlines()
    assert "케이블 포함" in lines[0] and lines[0].endswith(f"[{BRO.chunk_id}]")
    assert "국가에 따라" in lines[1] and "1.5m 이하의 USB 3.0 케이블(유형 A/C)" in lines[2]
    assert all(line.endswith(f"[{GUIDE.chunk_id}]") for line in lines[1:])
    assert [(c.document_id, c.pdf_page) for c in result.citations] == [(BRO.document_id, 3), (GUIDE.document_id, 2)]


@pytest.mark.parametrize("changes", [
    {"text": "인터페이스: USB (Hi-Speed 3.0), 이더넷 (케이블 포함)"},
    {"text": "인터페이스: USB (Hi-Speed 3.0, 케이블 미포함)"},
    {"text": "인터페이스: DCP-T730DW에만 USB (Hi-Speed 3.0, 케이블 포함)"},
    {"applicable_models": ["DCP-T730DW"]},
    {"source_url": "https://example.invalid/elsewhere.pdf"},
    {"pdf_page_end": 6},
    {"version": "different edition"},
])
def test_brochure_must_explicitly_include_usb_cable_for_the_model(changes):
    assert usb_cable_package.certify(QUESTION, [MODEL], [BRO.model_copy(update=changes), GUIDE]) is None


def test_conflicting_rows_missing_guide_limits_and_extra_questions_keep_normal_processing():
    assert usb_cable_package.certify(QUESTION, [MODEL], [BRO, BRO, GUIDE]) is None
    for text in ("구성품은 국가에 따라 다를 수 있습니다.", "구성품은 국가에 관계없이 동일합니다.",
                 GUIDE.text.replace("USB 3.0", "이더넷")):
        assert usb_cable_package.certify(QUESTION, [MODEL], [BRO, GUIDE.model_copy(update={"text": text})]) is None
    for q in (QUESTION + " 배송 예정일도 알려주세요.", QUESTION + " 5m 케이블을 써도 되나요?",
              QUESTION + " DCP-T730DW도 동일한가요?"):
        assert usb_cable_package.certify(q, [MODEL], [BRO, GUIDE]) is None
