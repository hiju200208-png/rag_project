import pytest

from src.api import to_runner
from src.common.schemas import Candidate, RetrievalResult, Status
from src.generation import answer, print_history
from src.retrieval import base
from tests.chunk_index import patch_chunk_index
from tests.test_generation_number_forms import chunk, scripted

DEVICE = "DCP-T835DW"
QUESTION = f"저희 회사 {DEVICE}에서 어제 출력한 흑백 페이지가 몇 장인가요? 작업 로그가 없습니다."
PAGE = chunk("MAN-INKJET-CVT830#p7#01", "제품의 총 페이지 수를 확인할 수 있습니다.", [DEVICE])


@pytest.mark.parametrize("body", [
    f"어제 출력한 페이지 수는 확인할 수 없습니다. [{PAGE.chunk_id}]",
    f"어제 출력한 흑백 페이지는 50장입니다. [{PAGE.chunk_id}]",
    "INSUFFICIENT_EVIDENCE",
])
def test_unknown_historical_print_count_is_an_evidence_free_abstention(monkeypatch, body):
    patch_chunk_index(monkeypatch, [PAGE])
    monkeypatch.setattr(base, "retrieve", lambda *args, **kwargs: RetrievalResult(
        method="B_hybrid", query=QUESTION, filter_models=[DEVICE],
        candidates=[Candidate(chunk_id=PAGE.chunk_id, rank=1, score=1)]))
    monkeypatch.setattr(base, "get_chunks", lambda ids: [PAGE] if PAGE.chunk_id in ids else [])
    calls = scripted(monkeypatch, answer.LlmReply(body, 24, 9))
    result = answer.answer(QUESTION)
    assert result.status == Status.INSUFFICIENT_EVIDENCE and result.metrics.retry_count == 0
    wire = to_runner(result)
    assert wire.abstained and not wire.evidence and wire.answer == answer.INSUFFICIENT_REPLY
    assert len(calls) == 1 and wire.usage.total_tokens == 33


@pytest.mark.parametrize("question", [
    "작업 기록은 없는데 우리 프린터가 어제 몇 장 인쇄했나요?",
    "어제 이 프린터의 실제 컬러 출력 매수가 몇 장인가요? 작업 기록이 없습니다.",
    "09:00~11:00 사이 저희 프린터의 인쇄량은 얼마인가요? 작업 일지가 남지 않았습니다.",
    "오늘 오전 9시부터 11시까지 출력한 컬러 페이지는 몇 쪽인가요? 인쇄 기록이 없어요.",
])
def test_temporal_count_without_observations(question):
    assert print_history.unobserved_count(question)


@pytest.mark.parametrize("question", [
    QUESTION + " 제품의 페이지 카운터 확인 방법도 알려 주세요.",
    QUESTION + " 이 모델에서 지원하는 용지 무게도 궁금합니다.",
    QUESTION + " 시작 시 100, 종료 시 180으로 표시됐습니다.",
    QUESTION + " 3매씩 8건을 완료했습니다.",
    QUESTION.replace("없습니다", "없는 것이 아닙니다"),
    "작업 기록이 없습니다. 어제 출력한 페이지 수 확인 메뉴로 어떻게 들어가나요?",
    "지난 주에 인쇄한 브로슈어에 나오는 잉크 한 병의 인쇄 매수는 얼마인가요? 작업 기록은 없습니다.",
    "전후 카운터 값이 없는데 분당 20쪽으로 10분 동안 인쇄하면 몇 장을 출력할 수 있나요?",
])
def test_counters_other_observations_and_documented_tasks_stay_on_normal_path(question):
    assert not print_history.unobserved_count(question)
