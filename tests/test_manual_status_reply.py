import pytest

from src.common.schemas import Candidate, RetrievalResult, Status
from src.generation import answer, manual_status_reply
from src.retrieval import base
from tests.chunk_index import patch_chunk_index
from tests.test_generation_number_forms import chunk, scripted

PRINTER = "HL-L2464DW"
FAX = "MFC-L2885DW"
TONER_Q = f'{PRINTER}의 LCD에 "토너 부족"이 표시됩니다. 인쇄를 계속할 수 있고 지금 무엇을 준비해야 하나요?'
BLOCK_Q = f"{FAX}의 전화 차단 목록에 저장할 수 있는 번호의 한도는 몇 개인가요?"
TONER = chunk("MAN-LASER-TEST#p3#01", "[토너 교체] › 수명이 다 되었습니다.: 토너를 교체하십시오.\n"
              "[토너 부족] › LCD에 이 메시지가 표시되면 인쇄를 계속할 수 있습니다. 토너 카트리지의 수명이 거의 다 되었습니다.: "
              "LCD에 [토너 교체]가 표시될 경우 교체용 토너 카트리지를 사용할 수 있도록 지금 새 토너 카트리지를 주문하십시오.",
              [PRINTER]).model_copy(update={"section": "문제 해결 > 오류 및 유지보수 메시지 › " + PRINTER, "chunk_type": "table_row"})
BLOCK = chunk("MAN-LASER-TEST#p9#02", "특정 번호의 팩스 또는 전화를 수신하지 않으려면 차단 목록에 해당 번호를 등록합니다. "
              "본 제품은 호출자 ID 메모리에 최대 73개의 팩스 또는 전화 번호를 등록할 수 있습니다.\n"
              "• 등록하려는 번호는 호출자 ID 메모리에 저장해야 합니다.", [FAX]).model_copy(
                  update={"section": "팩스 > 차단 목록에 번호 등록"})


@pytest.mark.parametrize("query, row, literal", [(TONER_Q, TONER, "새 토너 카트리지를 지금 주문"), (BLOCK_Q, BLOCK, "최대 73개")])
def test_grounded_status_recovered_on_real_answer_path(monkeypatch, query, row, literal):
    patch_chunk_index(monkeypatch, [row])
    monkeypatch.setattr(base, "retrieve", lambda *a, **kw: RetrievalResult(
        method="B_hybrid", query=query, filter_models=row.applicable_models,
        candidates=[Candidate(chunk_id=row.chunk_id, rank=1, score=1.0)]))
    monkeypatch.setattr(base, "get_chunks", lambda ids: [row] if row.chunk_id in ids else [])
    calls = scripted(monkeypatch, answer.LlmReply(answer.INSUFFICIENT_REPLY, 10, 1))
    result = answer.answer(query)
    assert result.status == Status.ANSWERED and literal in result.answer
    assert [c.chunk_id for c in result.citations] == [row.chunk_id]
    assert len(calls) == 1 and result.metrics.retry_count == 0


def test_status_requires_exact_warning_and_applicable_panel_and_request():
    certify = manual_status_reply.certify
    for bad in (TONER.model_copy(update={"text": TONER.text.replace("[토너 부족]", "[토너 없음]")}),
                TONER.model_copy(update={"section": TONER.section.replace(PRINTER, FAX)})):
        assert certify(TONER_Q, [PRINTER], [bad], []) is None
    assert certify(TONER_Q.replace("토너 부족", "토너 교체"), [PRINTER], [TONER], []) is None
    assert certify(TONER_Q + " 몇 장 더 인쇄되나요?", [PRINTER], [TONER], []) is None


def test_status_requires_a_limit_linked_to_blocked_numbers():
    certify = manual_status_reply.certify
    for bad in (BLOCK.model_copy(update={"section": "팩스 > 통화 기록"}),
                BLOCK.model_copy(update={"text": BLOCK.text.split(". ", 1)[-1]}),
                BLOCK.model_copy(update={"applicable_models": [PRINTER]})):
        assert certify(BLOCK_Q, [FAX], [bad], []) is None
    assert certify(BLOCK_Q + " 등록 메뉴도 알려주세요.", [FAX], [BLOCK], []) is None
