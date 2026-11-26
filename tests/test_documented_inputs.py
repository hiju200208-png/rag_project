from types import SimpleNamespace

import pytest

from src.generation.answer import _numeric_pairs_are_supported, _supported_diagnostic_steps


def source(text):
    return SimpleNamespace(chunk_id="source", text=text, applicable_models=[])


@pytest.mark.parametrize(("answer", "expected"), [
    ("용지 평량은 65~110 g/m²", True),
    ("용지 평량은 65~115 g/m²", False),
    ("용지 평량은 65~110 kg", False),
])
def test_shared_unit_prose_range(answer, expected):
    assert _numeric_pairs_are_supported(answer, [source("용지 평량은 65에서 110 g/m2")]) == expected


@pytest.mark.parametrize(("time", "answer", "expected"), [
    ("오전 12시 05분", "00:05", True),
    ("오후 12시 05분", "12:05", True),
    ("오후 3시 27분", "15:27", True),
    ("오후 3시 27분", "15:28", False),
    ("오후 3시 27분에서 20분 뒤", "15:27", False),
])
def test_converting_requested_clock_time(time, answer, expected):
    chunk = source("시간 설정에서 24시간 형식으로 시간을 입력합니다.")
    assert _numeric_pairs_are_supported(f"{answer}를 입력한다", [chunk], question=f"24시간제로 {time} 예약하려면?") == expected


def test_uncertain_diagnosis_needs_source_and_independent_actions():
    chunk = source("케이블 문제가 아닐 수 있습니다. 전원 연결을 확인합니다.")
    text = "케이블 문제가 아닐 수 있습니다. [source]\n전원 연결을 확인합니다. [source]"
    assert _supported_diagnostic_steps("원인으로 단정할 수 있나요? 점검 방법은?", text, [], [chunk])
    assert not _supported_diagnostic_steps("정확한 수리비는?", text, [], [chunk])
    assert not _supported_diagnostic_steps("원인 판단과 점검은?", text.replace("전원 연결을 확인합니다. [source]", "교환하십시오."), [], [chunk])
