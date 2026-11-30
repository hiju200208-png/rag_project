"""The linked warning and USB restriction must be proved in the same manual edition."""
import pytest

from src.common.schemas import Chunk
from src.generation.inkjet_manual_answers import certify, requested

MODEL = "DCP-T730DW"
OTHER = "MFC-T930DW"
MONO = f"{MODEL}의 흑백 인쇄만 경고에서 윈도우 드라이버 탭 설정과 전원 코드를 뽑는 조건은?"
USB = f"{MODEL}에서 PC 없이 USB 저장 장치를 사용해 미디어로 스캔이 가능한가요?"


def chunk(page, kind, section, text, owners=(MODEL, OTHER), doc="MAN-SAMPLE"):
    return Chunk(chunk_id=f"{doc}#p{page}#01", document_id=doc, pdf_page=page, text=text, section=section,
                 title="설명서", applicable_models=list(owners), chunk_type=kind, product_line="inkjet",
                 source_url="https://example.invalid/manual", version="1", collected_at="2026-01-01")


WARNING = chunk(41, "table_row", "오류 및 유지보수 메시지",
                "[흑백 인쇄만]: (Windows) 용지 종류를 일반 용지로 설정하고 프린터 드라이버에서 "
                "회색조를 선택한 경우 제품을 흑백 프린터로 사용할 수 있습니다.")
POWER = chunk(42, "table_row", WARNING.section, "다음 경우에는 잉크 탱크를 다시 채울 때까지 제품에서 모든 인쇄 작업이 "
              "중지되고 제품을 사용하지 못할 수도 있습니다. 제품 플러그를 뽑은 경우.")
MEDIA = chunk(8, "procedure", "프린터 드라이버 설정(Windows) › 기본 탭", "2. 용지타입 사용할 용지 종류를 선택합니다.")
GRAY = chunk(9, "procedure", MEDIA.section, "3. 컬러/회색조 컬러 또는 회색조 인쇄를 선택합니다.")
SETTINGS = [WARNING, POWER, MEDIA, GRAY]


def test_black_only_warning_requires_both_driver_controls_and_the_linked_power_condition():
    text, chunks = certify(MONO, [MODEL], [WARNING], SETTINGS)
    assert {c.chunk_id for c in chunks} == {c.chunk_id for c in SETTINGS}
    assert all(f"[{c.chunk_id}]" in text for c in chunks)
    assert "[기본] 탭" in text and "[일반 용지]" in text and "[회색조]" in text
    assert "다시 채울 때까지" in text and "못할 수도" in text


@pytest.mark.parametrize("index,change", [
    (0, {"text": WARNING.text.replace("일반 용지", "모든 용지")}),
    (1, {"section": "기타 오류"}),
    (1, {"text": POWER.text.replace("플러그를 뽑은", "온도가 낮은")}),
    (1, {"version": "이전 판"}),
    (1, {"pdf_page": None}),
    (2, {"section": "프린터 드라이버 설정(Windows) › 고급 탭"}),
    (3, {"applicable_models": [OTHER]}),
])
def test_black_only_avoids_unrelated_conditions_and_driver_settings(index, change):
    data = list(SETTINGS)
    data[index] = data[index].model_copy(update=change)
    assert certify(MONO, [MODEL], data[:1], data) is None


ANCHOR = chunk(55, "table_row", "부록 › USB 플래시 드라이브 사양", "미디어로 스캔 파일 형식: JPEG, PDF")
LIMIT = chunk(55, "text", ANCHOR.section, f"이 기능은 {OTHER}/MFC-T935DW에 사용할 수 있습니다.")
LIMIT = LIMIT.model_copy(update={"chunk_id": LIMIT.chunk_id[:-2] + "02"})
STEPS = chunk(31, "procedure", "스캔 > 스캔한 데이터를 USB 플래시 드라이브에 저장",
              "문서를 스캔한 다음 컴퓨터를 사용하지 않고 USB 플래시 드라이브에 직접 저장합니다.\n"
              "3. [미디어로 스캔]을 선택합니다.", (OTHER,))
DESTINATIONS = chunk(2, "table_row", "스캔 사양 › Scan To 기능", "Scan To 기능: 파일, OCR", (MODEL,), "BRO-SAMPLE")
SOURCES = [ANCHOR, LIMIT, STEPS, DESTINATIONS]


def test_usb_exclusion_requires_a_printed_list_and_a_distinct_model_brochure_column():
    text, chunks = certify(USB, [MODEL], [ANCHOR], SOURCES)
    assert {c.chunk_id for c in chunks} == {LIMIT.chunk_id, STEPS.chunk_id, DESTINATIONS.chunk_id}
    assert f"{OTHER}/MFC-T935DW" in text and "지원하지 않습니다" in text
    assert f"지원하지 않습니다. [{LIMIT.chunk_id}]" in text


@pytest.mark.parametrize("index,change", [
    (1, {"text": f"이 기능은 {MODEL}/{OTHER}에 사용할 수 있습니다."}),
    (1, {"text": f"예를 들어 {OTHER}에 사용할 수 있습니다."}),
    (2, {"version": "다른 판"}),
    (2, {"applicable_models": [MODEL]}),
    (3, {"text": "Scan To 기능: 파일, USB 메모리"}),
    (3, {"applicable_models": [OTHER]}),
])
def test_usb_refuses_mismatched_or_inconclusive_model_evidence(index, change):
    data = list(SOURCES)
    data[index] = data[index].model_copy(update=change)
    assert certify(USB, [MODEL], [ANCHOR], data) is None


def test_an_extra_capacity_request_or_second_model_is_outside_the_certified_answer():
    assert not requested(USB + " 최대 용량도?", [MODEL])
    assert not requested(MONO + f" {OTHER}와 비교해 주세요.", [MODEL, OTHER])
    assert not requested(USB + " 안 된다면 대체 방법도 알려주세요.", [MODEL])
    assert not requested(MONO + " 잉크가 떨어지기 전까지 몇 장 가능한가요?", [MODEL])
