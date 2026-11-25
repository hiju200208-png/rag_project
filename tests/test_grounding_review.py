"""Independent regressions for existing grounding and the offline typed check."""
from decimal import Decimal
from importlib import import_module

import pytest

from src.generation.grounding_review import CitedFact, DerivedClaim, Fact, Scope, check_derived, check_fact
from tests.test_generation_answer import chunk

g = import_module("src.generation.answer")
A, B = "MFC-L2805DW", "MFC-L2885DW"


def scope(item, *models, condition=()):
    return Scope(frozenset(models), item, frozenset(condition))


def value(item, number, unit, *models, condition=()):
    return Fact(scope(item, *models, condition=condition), "value", Decimal(number), unit)


@pytest.mark.parametrize("claim,models,text,applies,kind,old_result", [
    (f"{A} 인쇄 속도는 36 ppm입니다.", [A], "인쇄 속도: 36 ppm", [B], "table_row", False),
    (f"{A} 복사 속도는 36 ppm입니다.", [A], "인쇄 속도: 36 ppm", [A], "table_row", True),
    (f"{A} 중량은 11 mm입니다.", [A], "중량: 11 kg", [A], "table_row", False),
    (f"{A} 일반 모드 인쇄 소비 전력은 270 W입니다.", [A],
     "저소음 모드 인쇄 소비 전력: 270 W", [A], "table_row", True),
    (f"{A}는 자동 양면 인쇄를 지원합니다.", [A], "자동 양면 인쇄: 지원하지 않습니다.", [A], "table_row", True),
    ("두 모델 모두 메모리가 256 MB입니다.", [A, B],
     f"메모리 ({A}): 256 MB\nLCD ({B}): 2.7 인치", [A, B], "table_row", False),
    (f"{A} 무선 연결을 재설정하려면 드럼 카운터를 초기화합니다.", [A],
     "드럼 유니트를 교체한 뒤 드럼 카운터를 초기화합니다.", [A], "procedure", True),
    (f"{A} 드럼 리셋에서 확인을 누릅니다.", [A], "드럼을 교체한 뒤 확인을 누릅니다.", [B], "procedure", False),
])
def test_existing_grounding_replay(claim, models, text, applies, kind, old_result):
    source = chunk().model_copy(update={"applicable_models": applies, "text": text, "chunk_type": kind})
    assert g._claims_are_grounded(f"{claim} [{source.chunk_id}]", models, [source]) is old_result


@pytest.mark.parametrize("claim,source", [
    (value("print_speed", "36", "ppm", A), value("print_speed", "36", "ppm", B)),
    (value("copy_speed", "36", "ppm", A), value("print_speed", "36", "ppm", A)),
    (value("weight", "11", "mm", A), value("weight", "11", "kg", A)),
    (value("power", "270", "W", A, condition=("normal",)), value("power", "270", "W", A, condition=("quiet",))),
    (value("memory", "256", "MB", A, B), value("memory", "256", "MB", A)),
    (Fact(scope("duplex", A), "polarity", True), Fact(scope("duplex", A), "polarity", False)),
    (Fact(scope("network_reset", A), "procedure", ("reset counter",)),
     Fact(scope("drum_reset", A, condition=("replaced",)), "procedure", ("reset counter",))),
])
def test_typed_fact_rejects_scope_or_value_substitution(claim, source):
    assert check_fact(claim, (CitedFact("row", source),)) == "unsupported"
    assert check_fact(claim, (CitedFact("row", claim),)) == "supported"


def test_old_arithmetic_accepts_unrelated_rows_but_typed_check_requires_matching_operands():
    first = chunk().model_copy(update={"text": "본체 중량: 11 kg", "applicable_models": [A]})
    second = first.model_copy(update={"chunk_id": "unrelated", "text": "최대 용지 적재 무게: 6 kg"})
    claim = f"{A} 본체와 소모품의 중량 합계는 17 kg입니다. [{first.chunk_id}][{second.chunk_id}]"
    assert g._claims_are_grounded(claim, [A], [first, second])
    left = value("device_weight", "11", "kg", A)
    right = value("device_weight", "6", "kg", B)
    unrelated = value("paper_capacity_weight", "6", "kg", B)
    derived = DerivedClaim("sum", Decimal(17), "kg", (left, right))
    assert check_derived(derived, (CitedFact("a", left), CitedFact("b", unrelated))) == "unsupported"
    assert check_derived(derived, (CitedFact("a", left), CitedFact("b", right))) == "supported"
    difference = DerivedClaim("absolute_difference", Decimal(17), "kg", (left, right))
    assert check_derived(difference, (CitedFact("a", left), CitedFact("b", right))) == "unsupported"
