"""Public brochure cells and unit guards, with no archived evaluation inputs."""
import pytest

from src.generation.copy_rate_operands import _read_cell
from src.generation.copy_workload import requires_sheet_assumption


PAPER_ROW = "복사 속도 (A4/Letter): 최대 34/36 cpm"
ESAT_ROW = "복사 속도 (ESAT/sESAT): 최대 11.0 ipm(흑백) 및 8.0 ipm(컬러)"


def test_preserve_axis_and_unit_from_brochure_cells():
    assert _read_cell(PAPER_ROW, "paper", "a4") == "34"
    assert _read_cell(PAPER_ROW, "paper", "letter") == "36"
    assert _read_cell(ESAT_ROW, "ESAT", "흑백") == "11.0"
    assert _read_cell(ESAT_ROW, "ESAT", "컬러") == "8.0"


@pytest.mark.parametrize("row, metric, axis", [
    (PAPER_ROW.replace("cpm", "ppm"), "paper", "a4"),
    (ESAT_ROW.replace("ipm", "cpm"), "ESAT", "흑백"),
    (ESAT_ROW.replace("컬러", "흑백"), "ESAT", "흑백"),
    (PAPER_ROW.replace("복사", "인쇄"), "paper", "letter"),
])
def test_other_measurements_cannot_certify_copy_rate(row, metric, axis):
    assert _read_cell(row, metric, axis) is None


@pytest.mark.parametrize("wording, required", [
    ("몇 매", True),
    ("단면 모드인지 모를 때의 매수", True),
    ("단면으로 설정했는지 불명인 경우의 매수", True),
    ("단면으로 복사할 경우의 매수", False),
    ("이론 복사 면수", False),
])
def test_ipm_sheet_conversion_requires_an_explicit_simplex_condition(wording, required):
    assert requires_sheet_assumption(wording) is required
