import re

import pytest

from src.common.config import ROOT, metadata
from src.common.schemas import Status
from src.generation import answer, fax_duplex_scope
from tests.test_generation_answer import chunk, patch_retrieval

A, B = "MFC-L2805DW", "MFC-L2885DW"
MODELS = [A, B]
GUIDE = next(d for d in metadata()["documents"] if d["document_id"] == "MAN-LASER-CVL2508")
QUESTION = f"{A}와 {B}의 수신 팩스 양면 인쇄와 ADF 자동 양면 팩스 송신 지원 여부를 알려 주세요."


def row(page, index, text, models):
    cid = f"{GUIDE['document_id']}#p{page}#{index:02d}"
    return chunk(cid).model_copy(update={
        "document_id": GUIDE["document_id"], "pdf_page": page, "chunk_type": "table_row",
        "section": "부록 > 사양 › 팩스 사양", "text": text, "version": GUIDE["version"],
        "source_url": GUIDE["source_url"], "applicable_models": models,
    })


RECEIVE = row(11, 2, f"양면 인쇄 수신 ({A}/{B}): Yes (예)", MODELS)
SEND = row(11, 3, f"자동 양면 송신 ({A}): 가능 (ADF에서)", [A])


def test_compare_closed_scopes_uses_printed_membership_for_each_direction(monkeypatch):
    patch_retrieval(monkeypatch, [RECEIVE.chunk_id, SEND.chunk_id], [RECEIVE, SEND])
    wrong = f"{B}의 ADF 자동 양면 팩스 송신은 확인되지 않습니다. [{SEND.chunk_id}]"
    monkeypatch.setattr(answer, "_call_llm", lambda p: answer.LlmReply(wrong, 13, 20))
    result = answer.answer(QUESTION)
    assert result.status == Status.ANSWERED and result.metrics.retry_count == 0
    assert result.answer.count("수신한 팩스의 자동 양면 인쇄를 지원합니다.") == 2
    assert f"{A} 모델은 ADF 원고의 자동 양면 팩스 송신을 지원합니다. [{SEND.chunk_id}]" in result.answer
    assert f"{B} 모델은 설명서의 ADF 자동 양면 팩스 송신 적용 모델 목록에서 제외됩니다. [{SEND.chunk_id}]" in result.answer
    assert {c.chunk_id for c in result.citations} == {SEND.chunk_id, RECEIVE.chunk_id}


@pytest.mark.parametrize("changes", [
    {"text": "자동 양면 송신: 가능 (ADF에서)"}, {"text": f"자동 양면 송신 ({A}/{B}): 가능 (ADF에서)"},
    {"applicable_models": [B]}, {"version": "other"}, {"section": "부록 > 사양 › 복사 사양"},
    {"chunk_type": "text"}, {"pdf_page": 12}, {"source_url": "fixture://other"},
])
def test_incomplete_projection_and_other_scopes_cannot_exclude_model(changes):
    assert fax_duplex_scope.certify(QUESTION, MODELS, [RECEIVE, SEND.model_copy(update=changes)]) is None


def test_other_operations_extra_requests_and_conflicting_rows_use_normal_generation():
    for q in (QUESTION + " 송신 속도도 알려 주세요.", QUESTION.replace("팩스 송신", "복사"),
              QUESTION.replace("ADF 자동", "스캐너 유리 자동"), QUESTION.replace("양면 인쇄", "단면 인쇄")):
        assert fax_duplex_scope.certify(q, MODELS, [RECEIVE, SEND]) is None
    assert fax_duplex_scope.certify(QUESTION, MODELS, [RECEIVE, SEND, SEND]) is None
    assert fax_duplex_scope.certify(QUESTION, MODELS, [SEND]) is None


def test_legacy_projection_is_reproducible_from_printed_fax_headings():
    path = ROOT / GUIDE["local_file"]
    if not path.is_file():
        pytest.skip("Original Brother PDF is required to audit the legacy projection")
    pdf = pytest.importorskip("pymupdf")
    from src.data.verify_sources import sha256
    assert sha256(path) == GUIDE["sha256"]
    with pdf.open(path) as source:
        page = source[624].get_text()
    rows = []
    for idx, label, value in ((5, "양면 인쇄 수신", "Yes (예)"), (6, "자동 양면 송신", "가능 (ADF에서)")):
        headings = re.findall(re.escape(label) + r"\s*\(([^)]+)\)\s*" + re.escape(value), page)
        assert len(headings) == 1
        codes = re.sub(r"\s", "", headings[0]).split("/")
        owners = [model for model in GUIDE["target_models"] if model in codes]
        rows.append(row(625, idx, f"{label}: {value}", owners))
    assert fax_duplex_scope.certify(QUESTION, MODELS, rows)
    truncated = rows[1].model_copy(update={"applicable_models": []})
    assert fax_duplex_scope.certify(QUESTION, MODELS, [rows[0], truncated]) is None
