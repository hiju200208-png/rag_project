"""두 모델 중 고르기 질문과 유선 연결 주장 (DEV10 리허설 DEV-06 진단). 합성 근거, 외부 API 없음."""
import pytest

from src.common.schemas import Chunk
from src.generation import answer as module

A, B = "HL-L2464DW", "MFC-L2805DW"
MODELS = [A, B]
SELECT_Q = f"{A}와 {B} 중 유선 LAN(이더넷)을 지원하는 모델은 무엇입니까?"


def chunk(cid: str, text: str, models) -> Chunk:
    return Chunk(chunk_id=cid, document_id="MAN-LASER-CVL2508", title="t", source_url="u", section="합성",
                 pdf_page=int(cid.split("#p")[1].split("#")[0]), text=text, applicable_models=list(models),
                 chunk_type="table_row", version="test", collected_at="2026-11-27")


# 모든 모델에 적용되는 공통 프로토콜 표 (어느 모델이 무엇을 지원하는지는 표에서 갈리지 않음)
SHARED = chunk("MAN-LASER-CVL2508#p628#03", "프로토콜 표(모델별로 다름): Ethernet 10Base-T/100Base-TX · 무선 LAN 802.11b/g/n",
               [A, "DCP-L2640DW", B])
# 유선 LAN 지원 모델 목록: B는 있고 A는 없음
WIRED_LIST = chunk("MAN-LASER-CVL2508#p627#15", "유선 LAN 지원 모델: DCP-L2640DW, MFC-L2805DW · 10Base-T/100Base-TX",
                   ["DCP-L2640DW", B])
CTX = [SHARED, WIRED_LIST]


def grounded(text: str, question: str = SELECT_Q, models=MODELS) -> bool:
    return module._claims_are_grounded(text, models, CTX, question=question)


@pytest.mark.parametrize("wired", ["유선 Ethernet(10Base-T/100Base-TX)", "유선 이더넷", "유선 LAN(이더넷)"])
def test_both_support_from_shared_protocol_table_is_rejected(wired):
    text = (f"- {A}: {wired}을 지원합니다. [{SHARED.chunk_id}]\n"
            f"- {B}: {wired}을 지원합니다. [{SHARED.chunk_id}]")
    assert not grounded(text)


def test_ethernet_claim_with_model_specific_list_is_accepted():
    assert module._claims_are_grounded(f"{B}는 이더넷(10Base-T/100Base-TX)을 지원합니다. [{WIRED_LIST.chunk_id}]",
                                       [B], CTX, question=f"{B}는 유선 이더넷을 지원합니까?")


@pytest.mark.parametrize("text", [
    f"유선 LAN을 지원하는 모델은 {B}입니다. [{WIRED_LIST.chunk_id}]",
    f"근거에서 직접 확인되는 모델은 {B}이며, LAN 10Base-T/100Base-TX를 지원합니다. [{WIRED_LIST.chunk_id}]",
])
def test_selection_answer_naming_one_model_passes_when_evidence_separates_them(text):
    assert grounded(text)


def test_selection_answer_needs_evidence_that_excludes_the_other_model():
    # 공통 표는 A에도 적용되므로 "B만"을 가를 수 없다
    assert not grounded(f"유선 LAN을 지원하는 모델은 {B}입니다. [{SHARED.chunk_id}]")


def test_negative_selection_question_still_needs_every_model():
    q = f"{A}와 {B} 중 유선 LAN을 지원하지 않는 모델은 무엇입니까?"
    assert not grounded(f"유선 LAN을 지원하는 모델은 {B}입니다. [{WIRED_LIST.chunk_id}]", question=q)


def test_non_selection_comparison_still_needs_every_model():
    q = f"{A}와 {B}의 유선 LAN 지원 여부를 각각 알려 주세요."
    assert not grounded(f"{B}는 유선 LAN을 지원합니다. [{WIRED_LIST.chunk_id}]", question=q)


def test_explicit_negative_line_for_the_other_model_still_passes():
    text = (f"{B}는 유선 LAN을 지원합니다. [{WIRED_LIST.chunk_id}]\n"
            f"{A}는 유선 LAN을 지원하지 않습니다. [{WIRED_LIST.chunk_id}]")
    assert grounded(text)
