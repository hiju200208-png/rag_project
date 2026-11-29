import pytest

from src.common.schemas import Status
from src.generation import answer, driver_slider
from tests.test_generation_number_forms import chunk, patch_search, scripted


MODEL = "DCP-T730DW"
Q = f"{MODEL}의 Windows 드라이버에서 농도 옵션을 어떻게 설정하고 조정하나요?"
SOURCE = chunk("MAN-INKJET-CVT830#p12#01",
               "3. 농도 옵션 체크 박스를 선택합니다.\n"
               "4. 강조 수준 슬라이더를 사용하여 원하는 레벨을 선택합니다. 설정에 따라 농도가 달라집니다.",
               [MODEL]).model_copy(update={"section": "인쇄 > 농도 변경(Windows)", "chunk_type": "procedure"})
REF = f"[{SOURCE.chunk_id}]"
AFTER = f"강조 수준 슬라이더를 사용하여 원하는 레벨을 선택합니다. {REF}"


@pytest.mark.parametrize("control", ["**농도 옵션** 체크 박스를 켭니다", "[농도 옵션] 확인란을 선택합니다",
                                     "농도 옵션을 체크합니다"])
def test_inserts_only_the_cited_successor_and_keeps_layout(control):
    route = f"- {control}. {REF}"
    suffix = f"농도는 설정에 따라 달라집니다. {REF}"
    draft = route + "\r\n" + suffix
    expected = route + "\r\n" + AFTER + "\r\n" + suffix
    assert driver_slider.complete(Q, [MODEL], draft, [SOURCE]) == expected
    assert driver_slider.complete(Q, [MODEL], expected, [SOURCE]) == expected


def test_requires_an_unambiguous_cited_windows_route_and_enabled_control():
    draft = f"농도 옵션 확인란을 선택합니다. {REF}"
    for q, text, sources in (
        (Q.replace("Windows", "macOS"), draft, [SOURCE]),
        (Q.replace("농도 옵션", "급지 설정"), draft, [SOURCE]),
        (Q.replace(MODEL, "HL-L2464DW"), draft, [SOURCE]),
        (Q, draft.replace(REF, "[MAN-EXAMPLE#p19#01]"), [SOURCE]),
        (Q, draft.replace("선택합니다", "선택하지 않습니다"), [SOURCE]),
        (Q, draft, [SOURCE.model_copy(update={"applicable_models": ["DCP-T530DW"]})]),
        (Q, draft, [SOURCE.model_copy(update={"section": "농도 변경(Mac)"})]),
        (Q, draft, [SOURCE.model_copy(update={"text": SOURCE.text.replace("4.", "5.")})]),
        (Q, draft, [SOURCE, SOURCE.model_copy(update={"chunk_id": "MAN-INKJET-CVT830#p12#02"})]),
    ):
        assert driver_slider.complete(q, [MODEL], text, sources) == text


def test_grounded_driver_answer_includes_adjacent_slider_without_model_retry(monkeypatch):
    patch_search(monkeypatch, SOURCE)
    draft = f"농도 옵션 체크 박스를 선택합니다. {REF}"
    calls = scripted(monkeypatch, answer.LlmReply(draft, 20, 5))
    result = answer.answer(Q)
    assert result.status == Status.ANSWERED and len(calls) == 1 and result.metrics.retry_count == 0
    assert result.answer == draft + "\n" + AFTER
    assert [c.chunk_id for c in result.citations] == [SOURCE.chunk_id]
