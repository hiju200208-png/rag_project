import pytest

from src.common.schemas import Candidate, RetrievalResult, Status
from src.generation import answer, manual_panel_answers
from src.retrieval import base
from tests.chunk_index import patch_chunk_index
from tests.test_generation_number_forms import chunk, scripted


TOUCH = "MFC-L2885DW"
BUTTON = "MFC-L2805DW"
DRUM = "DCP-L2640DW"
COVER_Q = f"{TOUCH}의 팩스 표지 기능을 쓰려면 무엇을 먼저 설정하나요? 터치스크린 메뉴 경로는?"
HANDSET_Q = f"{TOUCH}의 수동 수신 모드에서 외선 송수화기를 드는 대신 어떤 버튼을 누르나요?"
DRUM_Q = (f"{DRUM}의 드럼 유니트를 교체한 후에도 [드럼 교체] 표시가 남습니다. "
          "원인과 제어판에서 처음 누를 버튼은 무엇인가요?")


def row(page, n, section, body, models, kind):
    return chunk(f"MAN-TEST#p{page}#{n:02}", body, models).model_copy(update={"section": section, "chunk_type": kind})


cover = row(5, 1, "팩스 송신 > 팩스에 표지 추가", "기지국 ID를 설정하지 않으면 이 기능은 작동되지 않습니다.",
            [TOUCH, BUTTON], "text")
station = row(33, 2, "일반 설정 > 기지국 ID 설정 › " + TOUCH,
              "1. [설정] > [초기화면] > [스테이션 ID] > [팩스]를 누릅니다.", [TOUCH], "procedure")
section = "수신 모드 설정 > 수신 모드 개요"
lead = row(18, 1, section, "팩스를 수동 모드에서 수신하려면 제품에 연결된 외선 전화의 송수화기를 들거나 테이블의 버튼을 누릅니다.",
           [TOUCH, BUTTON], "text")
table = row(18, 2, section, "적용 가능한 모델: 송수화기를 드는 다른 방법", [TOUCH, BUTTON], "table_row")
physical = row(18, 3, section, f"적용 가능한 모델 {BUTTON} › 송수화기를 드는 다른 방법: 온훅", [BUTTON], "table_row")
touch = row(18, 4, section, f"적용 가능한 모델 {TOUCH} › 송수화기를 드는 다른 방법: [후크]", [TOUCH], "table_row")
error = row(23, 1, "문제 해결 > 오류 및 유지보수 메시지 › " + DRUM,
            "[드럼 교체] › 드럼 유니트를 새 것으로 교체한 후에도 이 메시지가 표시될 경우 드럼 유니트 카운터가 재설정되지 않은 "
            "것입니다.: 드럼 유니트 카운터를 재설정하십시오. → 관련 정보: 드럼 카운터 재설정", [DRUM], "table_row")
warning = row(35, 1, "유지보수 > 드럼 카운터 재설정",
              "드럼 유니트를 교체하지 않을 경우 드럼 카운터를 재설정하지 마십시오.", [DRUM], "text")
drum_panel = row(35, 2, warning.section + " › " + DRUM, "1. 제품이 켜져 있는지 확인하십시오.\n"
                 "2. 제품의 커버가 닫혔는지 확인합니다.\n3. OK 및 a을 동시에 누릅니다.", [DRUM], "procedure")


@pytest.mark.parametrize("q,model,anchor,rows,expected,phrase", [
    (COVER_Q, TOUCH, cover, [cover, station], [cover, station], "[설정] > [초기화면] > [스테이션 ID] > [팩스]"),
    (HANDSET_Q, TOUCH, lead, [lead, table, physical, touch], [touch, lead], "[후크]"),
    (DRUM_Q, DRUM, error, [error, warning, drum_panel], [error, drum_panel], "OK와 위쪽(a) 버튼을 동시에"),
])
def test_manual_panel_recovers_full_refusal_from_applicable_linked_sources(monkeypatch, q, model, anchor, rows, expected, phrase):
    patch_chunk_index(monkeypatch, rows)
    monkeypatch.setattr(base, "retrieve", lambda *a, **kw: RetrievalResult(
        method="B_hybrid", query=q, filter_models=[model],
        candidates=[Candidate(chunk_id=anchor.chunk_id, rank=1, score=1.0)]))
    monkeypatch.setattr(base, "get_chunks", lambda ids: [r for r in rows if r.chunk_id in ids])
    calls = scripted(monkeypatch, answer.LlmReply(answer.INSUFFICIENT_REPLY, 10, 1))
    result = answer.answer(q)
    assert result.status == Status.ANSWERED and phrase in result.answer
    assert len(calls) == 1 and result.metrics.retry_count == 0
    assert [c.chunk_id for c in result.citations] == [s.chunk_id for s in expected]


def test_missing_prerequisite_mismatched_panel_and_extra_requests_cannot_be_certified():
    certify = manual_panel_answers.certify
    assert certify(COVER_Q, [TOUCH], [cover], [cover, station.model_copy(update={"version": "older"})]) is None
    assert certify(HANDSET_Q, [TOUCH], [lead], [lead, table, physical]) is None
    assert certify(HANDSET_Q, [TOUCH], [lead], [lead, table, physical, touch.model_copy(update={"section": "다른 표"})]) is None
    assert certify(DRUM_Q, [DRUM], [error], [error, warning, drum_panel.model_copy(update={"section": warning.section + " › " + TOUCH})]) is None
    assert certify(DRUM_Q, [DRUM], [error], [error, drum_panel]) is None
    assert not manual_panel_answers.requested(COVER_Q + " 추가로 보증 기간은?", [TOUCH])
    assert not manual_panel_answers.requested(HANDSET_Q.replace("수동 수신 모드", "수동 수신 모드가 아닌 자동 수신 모드"), [TOUCH])
    for circumstance in ("드럼 유니트를 교체한 줄 알았지만 아직 교체하지 않았는데",
                         "토너만 교체한 뒤 드럼 유니트를 교체하기 전인데"):
        q = DRUM_Q.replace("드럼 유니트를 교체한 후에도", circumstance)
        assert certify(q, [DRUM], [error], [error, warning, drum_panel]) is None
