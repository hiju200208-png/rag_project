"""Public specification cells with model/paper/mode and driver-option controls."""
from decimal import Decimal

import pytest

from src.common.schemas import Chunk
from src.generation.duplex_scan_workload import Job, adf_specification, certify, rate_claim_supported


OWNER = "MFC-L2805DW"
SIBLING = "MFC-L2885DW"
RATE = "스캔 속도 ( 흑백 / 컬러 ): [A4] 22.5 / 7.5 ipm\n[각주 i] ISO/IEC17991 기준"
OPTION = ("7. 양면 스캔 (MFC-L2885DW/MFC-L2880DW/MFC-L2880DWXL/MFC-L2920DW) "
          "문서의 양면을 스캔합니다. 자동 양면 스캔 기능을 사용하는 경우 긴쪽 바인딩 또는 짧은쪽 바인딩 "
          "옵션을 양면 스캔 드롭다운 목록에서 선택해서 페이지를 뒤집으면 페이지가 원하는 방향으로 됩니다.")


def source(doc, page, kind, section, owners, text):
    return Chunk(chunk_id=f"{doc}#p{page}#01", document_id=doc, document_type="pdf", pdf_page=page,
                 title="공개 사양", collected_at="2026-01-01", version="1", source_url="https://example.invalid",
                 applicable_models=owners, section=section, chunk_type=kind, text=text)


SPEED = source("BRO-LASER-L2805", 5, "table_row", "스캔 기능 › 스캔 속도", [OWNER], RATE)
DRIVER = source("MAN-LASER-CVL2508", 122, "procedure", "스캔 > 컴퓨터에서 스캔 > TWAIN 설정",
                [OWNER, SIBLING], OPTION)


@pytest.mark.parametrize("mode,seconds", [("흑백", "8초"), ("컬러", "24초")])
def test_inputs_use_images_per_minute_and_bind_the_paper_condition(mode, seconds):
    job = Job(OWNER, mode, None, 3)
    plan = certify(job, [SPEED, DRIVER])
    assert seconds in plan.answer()
    assert "용지 크기가 명시되지" in plan.answer() and "용지가 A4이고" in plan.answer()
    assert SPEED.chunk_id in plan.answer() and DRIVER.chunk_id in plan.answer()
    assert certify(Job(OWNER, mode, "letter", 3), [SPEED, DRIVER]) is None
    assert certify(Job(OWNER, mode, "a4", 3), [SPEED, DRIVER]).rate == plan.rate


def test_reordered_column_headings_and_paper_are_read_from_the_source():
    reordered = SPEED.model_copy(update={"text": RATE.replace("흑백 / 컬러", "컬러 / 흑백").replace("[A4]", "[Letter]")})
    plan = certify(Job(OWNER, "흑백", None, 3), [reordered, DRIVER])
    assert plan.rate == Decimal("7.5") and plan.paper == "Letter"


@pytest.mark.parametrize("changed", [
    {"text": RATE.replace("ipm", "ppm")}, {"text": RATE.replace("스캔 속도", "복사 속도")},
    {"text": RATE.replace("흑백 / 컬러", "흑백 / 흑백")}, {"text": RATE + "\n양면 모드 전용"},
    {"applicable_models": [SIBLING]}, {"document_type": "html"}, {"pdf_page": 7},
])
def test_wrong_brochure_cells_cannot_establish_the_measured_rate(changed):
    assert certify(Job(OWNER, "흑백", None, 3), [SPEED.model_copy(update=changed), DRIVER]) is None


@pytest.mark.parametrize("changed", [
    {"text": OPTION.replace("MFC-L2880DW/", f"{OWNER}/")},
    {"text": OPTION.replace("양면 스캔", "양면 인쇄")},
    {"text": OPTION + " 단, 일부 모델은 예외입니다."}, {"section": "자동 양면 복사"},
    {"applicable_models": [SIBLING]}, {"pdf_page_end": 123},
])
def test_pc_duplex_scan_exclusion_requires_the_named_manual_option(changed):
    assert certify(Job(OWNER, "흑백", "a4", 3), [SPEED, DRIVER.model_copy(update=changed)]) is None


def test_duplicate_or_conflicting_cells_are_ambiguous():
    other = SPEED.model_copy(update={"chunk_id": SPEED.chunk_id[:-2] + "02", "text": RATE.replace("22.5", "25")})
    assert certify(Job(OWNER, "흑백", "a4", 3), [SPEED, other, DRIVER]) is None


@pytest.mark.parametrize("claim,valid", [
    ("A4 기준 흑백 스캔 속도는 22.5 ipm입니다.", True),
    ("Letter 기준 흑백 스캔 속도는 22.5 ipm입니다.", False),
    ("흑백 스캔 속도는 22.5 ipm입니다.", False),
    ("A4 기준 컬러 스캔 속도는 22.5 ipm입니다.", False),
    ("A4 기준 흑백 스캔 속도는 22.5 ppm입니다.", False),
    ("A4에서 흑백 22.5 ipm, 컬러 7.5 ipm입니다.", True),
    ("[A4] 흑백/컬러 스캔 속도는 22.5/7.5 ipm입니다.", True),
    ("[A4] 흑백/컬러 스캔 속도는 30/7.5 ipm입니다.", False),
    ("A4 흑백 22.5 ipm입니다. 이 표에는 Letter 속도가 기재되어 있지 않습니다.", True),
])
def test_numeric_grounding_binds_the_entire_brochure_cell(claim, valid):
    assert rate_claim_supported(claim, [SPEED], [OWNER], None) is valid


def test_paper_explicit_in_question_can_supply_the_missing_axis():
    claim = "흑백 스캔 속도는 22.5 ipm입니다."
    assert rate_claim_supported(claim, [SPEED], [OWNER], "A4 기준")
    assert not rate_claim_supported(claim, [SPEED], [OWNER], "Letter 기준")


ADF_ROW = "자동 양면 스캔 (MFC-L2920DW, MFC-L2880DWXL, MFC-L2880DW, MFC-L2885DW): 가능 (ADF에서)"
ADF_SPEC = source(DRIVER.document_id, 313, "table_row", "부록 > 사양 › 스캐너 사양", [SIBLING], ADF_ROW)


def test_capability_citation_joins_the_driver_and_scanner_spec_without_changing_the_rate():
    job = Job(OWNER, "컬러", "a4", 12)
    plan = certify(job, [SPEED, DRIVER])
    spec = adf_specification(job, DRIVER, [ADF_SPEC])
    assert spec == ADF_SPEC
    before = plan.answer()
    after = plan.answer(adf_spec=spec)
    capability, handling, speed, estimate = after.splitlines()
    assert all(f"[{spec.chunk_id}]" in line for line in (capability, handling, estimate))
    assert DRIVER.chunk_id in capability and OWNER in capability
    assert speed == before.splitlines()[2] and "7.5 ipm" in speed and SPEED.chunk_id in speed
    assert "96초" in estimate and SPEED.chunk_id in estimate


@pytest.mark.parametrize("change", [
    {"section": "부록 > 사양 › 프린터 사양"},
    {"text": ADF_ROW.replace("자동 양면 스캔", "자동 양면 인쇄")},
    {"text": ADF_ROW.replace("가능 (ADF에서)", "불가능")},
    {"text": ADF_ROW.replace("MFC-L2880DWXL", OWNER)},
    {"text": ADF_ROW.replace("MFC-L2920DW, ", "")},
    {"applicable_models": [OWNER, SIBLING]},
    {"pdf_page_end": 314},
    {"version": "다른 판"},
    {"source_url": "https://example.invalid/other-manual"},
])
def test_unrelated_or_inconsistent_scanner_spec_does_not_get_cited(change):
    job = Job(OWNER, "흑백", "a4", 12)
    assert adf_specification(job, DRIVER, [ADF_SPEC.model_copy(update=change)]) is None


def test_scanner_spec_cannot_exclude_a_listed_model_or_resolve_duplicate_rows():
    assert adf_specification(Job(SIBLING, "흑백", "a4", 12), DRIVER, [ADF_SPEC]) is None
    second = source(DRIVER.document_id, 314, "table_row", ADF_SPEC.section, [SIBLING], ADF_ROW)
    assert adf_specification(Job(OWNER, "흑백", "a4", 12), DRIVER, [ADF_SPEC, second]) is None
