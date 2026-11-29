"""Public specification cells with model/paper/mode and driver-option controls."""
from decimal import Decimal
from hashlib import sha256

import pytest

from src.common.schemas import Chunk, Status
from src.generation import answer as agent
from src.generation.duplex_scan_workload import Job, adf_specification, certify, rate_claim_supported, request
from src.retrieval import telemetry
from tests.test_generation_answer import patch_retrieval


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


def workload_question(feeder, originals, mode="흑백", paper="A4"):
    return (f"{OWNER}에서 {feeder}로 PC에 스캔하려고 합니다. 대상은 {paper} 원고 {originals}이고 색상은 {mode}입니다. "
            "설명서의 자동 양면 스캔 지원 여부와 브로슈어 스캔 속도 기준 시간을 계산해 주세요.")


@pytest.mark.parametrize("feeder", ["ADF", "자동 문서 공급기"])
@pytest.mark.parametrize("originals", ["3장의 앞뒤 6면", "3장의 앞뒤"])
def test_equivalent_feeder_and_sides_produce_identical_cited_answer(feeder, originals):
    job = request(workload_question(feeder, originals), [OWNER])
    expected = Job(OWNER, "흑백", "a4", 6)
    assert job == expected
    plan = certify(job, [DRIVER, SPEED])
    spec = adf_specification(job, DRIVER, [ADF_SPEC])
    assert spec == ADF_SPEC
    answer = plan.answer(adf_spec=spec)
    assert answer == certify(expected, [SPEED, DRIVER]).answer(adf_spec=ADF_SPEC)
    assert plan.rate == Decimal("22.5") and "약 16초" in answer
    assert all(f"[{c.chunk_id}]" in answer for c in (SPEED, DRIVER, ADF_SPEC))


def test_implicit_sides_still_bind_the_quantity_mode_and_paper():
    question = workload_question("자동 문서 공급기", "5매의 앞뒤", mode="컬러")
    job = request(question, [OWNER])
    assert job == Job(OWNER, "컬러", "a4", 10)
    plan = certify(job, [SPEED, DRIVER])
    assert plan.rate == Decimal("7.5") and "약 80초" in plan.answer()
    letter = request(question.replace("A4", "Letter"), [OWNER])
    assert letter == Job(OWNER, "컬러", "letter", 10)
    assert certify(letter, [SPEED, DRIVER]) is None
    assert request(question, [SIBLING]) is None


@pytest.mark.parametrize("originals", [
    "3장의 앞면만", "3장 중 일부의 앞뒤", "3장의 앞뒤 중 앞면만",
    "3장의 앞뒤 중 일부만", "3장의 앞뒤와 다른 원고 2장의 앞면",
    "3장의 앞뒤 5면", "3장의 앞뒤 6면 중 앞면만", "최대 3장의 앞뒤",
])
def test_sided_workload_rejects_partial_mixed_or_inconsistent_counts(originals):
    assert request(workload_question("ADF", originals), [OWNER]) is None


def test_job_distinguishes_feeder_exclusion_from_manual_handling_time():
    q = workload_question("자동 문서 공급기", "3장의 앞뒤")
    assert request(q.replace("공급기로", "공급기 없이"), [OWNER]) is None
    assert request(q + " 사람이 원고를 뒤집는 시간은 제외합니다.", [OWNER]) == Job(OWNER, "흑백", "a4", 6)


def test_missing_ranked_driver_is_recovered_without_another_generation(monkeypatch):
    # The existing context has room for the verified driver option, but the
    # option itself is absent from the retrieval results.
    unrelated = source(DRIVER.document_id, 30, "text", "장치 관리", [OWNER],
                       "사용하기 전에 설명서에 있는 장치 관리 지침을 확인합니다. " * 12)
    patch_retrieval(monkeypatch, [SPEED.chunk_id, unrelated.chunk_id], [SPEED, unrelated, DRIVER, ADF_SPEC])
    prompts = []

    def initial_draft(prompt):
        prompts.append(prompt)
        return agent.LlmReply(agent.INSUFFICIENT_MARKER, 25, 2)

    monkeypatch.setattr(agent, "_call_llm", initial_draft)
    with telemetry.capture() as trace:
        answer = agent.answer(workload_question("자동 문서 공급기", "3장의 앞뒤"))
    assert len(prompts) == 1 and answer.metrics.retry_count == 0
    assert answer.status == Status.ANSWERED
    assert "22.5 ipm" in answer.answer and "약 16초" in answer.answer
    assert {c.chunk_id for c in answer.citations} == {SPEED.chunk_id, DRIVER.chunk_id, ADF_SPEC.chunk_id}
    assert DRIVER.chunk_id not in answer.retrieved_chunk_ids
    assert trace.context["direct_sources"] == [
        {"chunk_id": DRIVER.chunk_id, "document_id": DRIVER.document_id, "pdf_page": DRIVER.pdf_page,
         "sha256": sha256(DRIVER.model_dump_json().encode()).hexdigest()}
    ]


def test_short_context_is_preserved_when_gathering_ranked_proof_after_generation(monkeypatch):
    monkeypatch.setitem(agent.GENERATION, "max_context_chunks", 1)
    patch_retrieval(monkeypatch, [SPEED.chunk_id, DRIVER.chunk_id], [SPEED, DRIVER, ADF_SPEC])
    original_context = agent._context([SPEED], requested_models=[OWNER])
    assert len(original_context.encode()) < len(agent._context([SPEED, DRIVER], requested_models=[OWNER]).encode())
    calls = []

    def original_draft(prompt):
        calls.append(prompt)
        return agent.LlmReply(agent.INSUFFICIENT_MARKER, 25, 2)

    monkeypatch.setattr(agent, "_call_llm", original_draft)
    with telemetry.capture() as trace:
        answer = agent.answer(workload_question("자동 문서 공급기", "3장의 앞뒤"))
    assert len(calls) == 1 and answer.metrics.retry_count == 0
    assert original_context in calls[0] and DRIVER.chunk_id not in calls[0]
    assert trace.context["chunk_ids"] == [SPEED.chunk_id]
    assert trace.context["content_sha256"] == sha256(original_context.encode()).hexdigest()
    assert answer.status == Status.ANSWERED and "22.5 ipm" in answer.answer and "약 16초" in answer.answer
    sources = {c.chunk_id for c in answer.citations}
    assert sources == {SPEED.chunk_id, DRIVER.chunk_id, ADF_SPEC.chunk_id}
    assert any(step["phase"] == "after_generation" and set(step.get("source_ids", ())) == sources
               for step in trace.claim_recovery)


@pytest.mark.parametrize("manuals", [
    [ADF_SPEC], [DRIVER],
    [DRIVER.model_copy(update={"applicable_models": [SIBLING]}), ADF_SPEC],
    [DRIVER, ADF_SPEC.model_copy(update={"version": "다른 판"})],
    [DRIVER, DRIVER.model_copy(update={"pdf_page": 123, "chunk_id": f"{DRIVER.document_id}#p123#01"}), ADF_SPEC],
])
def test_missing_ranked_driver_needs_a_unique_corroborated_option(manuals):
    job = Job(OWNER, "흑백", "a4", 6)
    assert certify(job, [SPEED], manual_fallback=lambda: manuals) is None


def test_manual_fallback_cannot_replace_missing_ambiguous_or_contradictory_ranked_evidence():
    job = Job(OWNER, "흑백", "a4", 6)
    wrong_rate = SPEED.model_copy(update={"applicable_models": [SIBLING]})
    conflicting = SPEED.model_copy(update={"text": RATE.replace("22.5", "25"), "chunk_id": "BRO-LASER-L2805#p5#02"})
    conflicting_driver = DRIVER.model_copy(update={"text": OPTION.replace("MFC-L2880DW/", f"{OWNER}/")})

    def unexpected_lookup():
        pytest.fail("No fallback search is needed for these ranked inputs")

    verified = certify(job, [SPEED, DRIVER], manual_fallback=unexpected_lookup)
    assert verified is not None
    assert certify(job, [SPEED], manual_fallback=lambda: [DRIVER, ADF_SPEC]) == verified
    for ranked in ([DRIVER], [wrong_rate], [SPEED, conflicting], [SPEED, conflicting_driver]):
        assert certify(job, ranked, manual_fallback=unexpected_lookup) is None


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
