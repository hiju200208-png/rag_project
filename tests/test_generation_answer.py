from types import SimpleNamespace

import pytest

from src.common.errors import GenerationError, RetrievalError
from src.common.schemas import Candidate, Chunk, RetrievalResult, Status
from src.generation import answer as module
from tests.chunk_index import patch_chunk_index


def chunk(cid="MAN-LASER-CVL2508#p622#02"):
    return Chunk(
        chunk_id=cid,
        document_id="MAN-LASER-CVL2508",
        applicable_models=["MFC-L2885DW"],
        source_url="https://example.test/manual.pdf",
        title="레이저 설명서",
        section="제품 사양 > LCD",
        pdf_page=622,
        version="v1",
        collected_at="2026-11-22T00:00:00+09:00",
        text="MFC-L2885DW의 LCD는 2.7인치 TFT 컬러 터치스크린입니다.",
    )


def test_context_omits_repeated_source_metadata_but_keeps_citation_fields():
    c = chunk()
    context = module._context([c])

    assert f"[{c.chunk_id}]" in context
    assert "문서: MAN-LASER-CVL2508 / PDF 622쪽" not in context
    assert "절: 제품 사양 > LCD" in context
    assert "적용 모델: MFC-L2885DW" in context
    assert c.text in context
    citation = module._citation(c, 1)
    assert (citation.chunk_id, citation.document_id, citation.pdf_page) == (
        c.chunk_id, c.document_id, c.pdf_page
    )


def test_single_missing_measure_is_an_abstention_in_runner(monkeypatch):
    from src.api import to_runner

    c = chunk()
    c.text = "보관 중에는 덮개를 닫습니다. 보관 시간 상한은 지정하지 않습니다."
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    reply = f"MFC-L2885DW는 덮개를 닫아 보관합니다. 보관 시간 상한은 지정하지 않습니다. [{c.chunk_id}]"
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(reply, 14, 9))
    response = to_runner(module.answer("MFC-L2885DW의 보관 상한은 몇 시간인가요?"))
    assert response.abstained and response.evidence == []
    assert (response.usage.input_tokens, response.usage.output_tokens) == (14, 9)


@pytest.mark.parametrize(("question", "reply"), [
    ("작업 번호를 어디서 확인하고 몇 시간 보관하나요?", "번호는 설정 화면에서 확인합니다. 시간은 지정하지 않습니다."),
    ("상한은 몇 시간인가요?", "별도 보관 주기는 지정하지 않습니다. 상한은 두 시간입니다."),
    ("최대 몇 장까지 가능한가요?", "이 기능은 지원되지 않습니다."),
    ("보관법을 설명해 주세요. 최대 몇 시간인가요?", "덮개를 닫습니다. 시간은 지정하지 않습니다."),
])
def test_missing_measure_preserves_independent_claims(question, reply):
    assert not module._declines_only_requested_measure(question, reply)


@pytest.mark.parametrize("during_correction", [False, True])
@pytest.mark.parametrize("question", [
    "보관할 때 덮개를 닫아야 하나요, 보관 상한은 몇 시간인가요?",
    "보관 시 덮개를 닫아야 하는지와 보관 상한은 몇 시간인지 알려 주세요?",
])
def test_compound_with_one_question_mark_keeps_documented_action(monkeypatch, question, during_correction):
    c = chunk()
    c.text = "보관할 때는 덮개를 닫습니다. 보관 시간 상한은 지정하지 않습니다."
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setitem(module.GENERATION, "day4_fast_recovery", False)
    good = f"{c.text} [{c.chunk_id}]"
    answers = iter(["덮개는 913시간 둡니다.", good] if during_correction else [good])
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(next(answers), 10, 6))
    result = module.answer(f"MFC-L2885DW {question}")
    assert result.status == Status.ANSWERED and result.answer == good
    assert [s.chunk_id for s in result.citations] == [c.chunk_id]
    assert result.metrics.retry_count == int(during_correction)


@pytest.mark.parametrize(("question", "reply", "declined"), [
    ("다음 작업의 다섯 자리 번호를 알려 주세요.", "그 번호는 기록 없이 확인할 수 없습니다.", True),
    ("다음 작업의 다섯 자리 번호를 알려 주세요.", "이전 번호는 확인할 수 없지만 현재 번호는 04567입니다.", False),
    ("이 장비의 실제 주소를 알려 주세요.", "주소는 확인할 수 없습니다. 새 설정의 주소는 fe80::a입니다.", False),
    ("실제 파일명을 알려 주세요.", "예전 파일명은 확인할 수 없지만 새 파일명은 PRINT.CFG입니다.", False),
    ("준비 순서를 설명해 주세요. 실제 번호를 알려 주세요.", "전원을 켭니다. 번호는 확인할 수 없습니다.", False),
    ("덮개를 닫아야 하나요, 실제 번호를 알려 주세요.", "덮개를 닫습니다. 번호는 확인할 수 없습니다.", False),
    ("두 자리 번호를 알려 주세요.", "이전 번호는 확인할 수 없지만 현재 번호는 02입니다.", False),
])
def test_single_literal_decline(question, reply, declined):
    assert module._declines_requested_literal(question, reply) is declined


def test_runner_returns_five_distinct_pages_in_original_order():
    from src.api import to_runner
    from src.common.schemas import AgentResult

    citations = []
    for i, page in enumerate([1, 1, 2, 3, 4, 5, 6], 1):
        c = chunk(f"MAN-LASER-CVL2508#p{page}#{i}")
        c.pdf_page = page
        citations.append(module._citation(c, i))
    result = AgentResult(status=Status.ANSWERED, answer="확인했습니다.", citations=citations)
    assert [e.pdf_page for e in to_runner(result).evidence] == [1, 2, 3, 4, 5]
    assert not to_runner(result.model_copy(update={"status": Status.INSUFFICIENT_EVIDENCE})).evidence


def test_context_preserves_explicit_source_for_noncanonical_chunk_id():
    c = chunk("legacy-622-02")

    assert "문서: MAN-LASER-CVL2508 / PDF 622쪽" in module._context([c])


def test_adf_question_input_calculation_passes_without_correction(monkeypatch):
    model = "DCP-T830DW"
    row = chunk("MAN-INKJET-CVT830#p459#08")
    note = chunk("MAN-INKJET-CVT830#p459#10")
    for c in (row, note):
        c.document_id = "MAN-INKJET-CVT830"
        c.pdf_page = 459
        c.section = "부록 > 사양 › 문서 크기 사양"
        c.applicable_models = [model]
    row.text = f"문서 크기 › ADF 길이 1 ({model}): 148 - 355.6mm"
    note.text = "1 297mm보다 큰 문서는 한 번에 한 페이지만 급지해야 합니다."
    patch_retrieval(monkeypatch, [row.chunk_id, note.chunk_id], [row, note])
    calls = []

    def generate(prompt):
        calls.append(prompt)
        cites = f"[{row.chunk_id}] [{note.chunk_id}]"
        return module.LlmReply(
            f"{model} ADF 문서 길이 상한 355.6mm에서 질문의 입력 300mm를 빼면 "
            f"여유는 55.6mm입니다. {cites}\n"
            f"{model} ADF에서 한 번에 1장만 급지합니다. {cites}", 20, 10,
        )

    monkeypatch.setattr(module, "_call_llm", generate)
    result = module.answer(
        f"{model}에서 길이 300mm 문서를 ADF로 급지할 때 상한까지 여유는 얼마이며 한 번에 몇 장 급지합니까?"
    )
    assert result.status == Status.ANSWERED
    assert result.metrics.retry_count == 0
    assert len(calls) == 1


@pytest.mark.parametrize("gap", ["", " "])
def test_usb_cable_question_input_preserves_both_answers_without_correction(monkeypatch, gap):
    model = "DCP-L2605DW"
    cable = chunk("QSG-LASER-CVL2480#p1#02")
    hub = chunk("MAN-LASER-CVL2508#p628#02")
    for c in (cable, hub):
        c.applicable_models = [model]
    cable.text = "USB 케이블 2m 이하의 USB 2.0 케이블(유형 A/B)을 사용하는 것이 좋습니다."
    hub.text = "타사 USB 허브 장치는 지원되지 않습니다."
    patch_retrieval(monkeypatch, [cable.chunk_id, hub.chunk_id], [cable, hub])
    calls = []

    def generate(prompt):
        calls.append(prompt)
        return module.LlmReply(
            f"케이블: 준비한 1.5{gap}m USB 2.0 유형 A/B 케이블은 2m 이하 조건에 맞으므로 "
            f"승인할 수 있습니다. [{cable.chunk_id}]\n"
            f"타사 USB 허브: 지원되지 않으므로 승인할 수 없습니다. [{hub.chunk_id}]", 20, 10,
        )

    monkeypatch.setattr(module, "_call_llm", generate)
    result = module.answer(
        f"{model} 설치팀이 1.5 m USB 2.0 유형 A/B 케이블과 타사 USB 허브를 준비했습니다. "
        "케이블 구매 규격과 허브 사용을 각각 승인할 수 있나요?"
    )
    assert result.status == Status.ANSWERED
    assert result.metrics.retry_count == 0
    assert len(calls) == 1
    assert "케이블:" in result.answer and "타사 USB 허브:" in result.answer
    assert {c.chunk_id for c in result.citations} == {cable.chunk_id, hub.chunk_id}


def retrieval(ids):
    return RetrievalResult(
        method="B_hybrid",
        query="MFC-L2885DW LCD 크기는?",
        filter_models=["MFC-L2885DW"],
        candidates=[Candidate(chunk_id=cid, rank=i, score=1 / i) for i, cid in enumerate(ids, 1)],
    )


@pytest.fixture(autouse=True)
def _b_path_by_default(monkeypatch, request):
    """이 파일은 생성 · 근거 검증 로직 테스트라 검색은 B 경로(retrieve)를 흉내 낸다.
    운영 기본값(config.AGENT_RETRIEVAL_CONFIG = C_rerank)은 test_default_config_* 테스트가 따로 확인한다."""
    if "default_config" not in request.node.name:
        monkeypatch.setattr(module, "AGENT_RETRIEVAL_CONFIG", "B_hybrid")


def patch_retrieval(monkeypatch, ids, chunks=None):
    from src.retrieval import base

    patch_chunk_index(monkeypatch, [chunk()] if chunks is None else chunks)
    monkeypatch.setattr(base, "retrieve", lambda *a, **k: retrieval(ids))


def test_answer_uses_b_hybrid_and_real_usage(monkeypatch):
    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(f"2.7인치입니다. [{c.chunk_id}]", 20, 7),
    )

    result = module.answer("MFC-L2885DW LCD 크기는?")

    assert result.status == Status.ANSWERED
    assert result.retrieved_chunk_ids == [c.chunk_id]
    assert result.citations[0].pdf_page == 622
    assert result.metrics.input_tokens == 20
    assert result.metrics.output_tokens == 7


def test_empty_candidates_are_insufficient(monkeypatch):
    patch_retrieval(monkeypatch, [], [])
    result = module.answer("MFC-L2885DW 가격은?")
    assert result.status == Status.INSUFFICIENT_EVIDENCE
    assert result.citations == []


def test_retrieval_error_is_not_abstention(monkeypatch):
    from src.retrieval import base

    monkeypatch.setattr(base, "retrieve", lambda *a, **k: (_ for _ in ()).throw(RetrievalError("broken")))
    result = module.answer("MFC-L2885DW LCD 크기는?")
    assert result.status == Status.RETRIEVAL_ERROR
    assert result.failed_stage == "retrieval"


def test_generation_error_is_separate(monkeypatch):
    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(module, "_call_llm", lambda prompt: (_ for _ in ()).throw(GenerationError("bad")))
    result = module.answer("MFC-L2885DW LCD 크기는?")
    assert result.status == Status.GENERATION_ERROR
    assert result.failed_stage == "generation"


def test_generation_timeout_is_separate(monkeypatch):
    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(module, "_call_llm", lambda prompt: (_ for _ in ()).throw(TimeoutError("slow")))
    result = module.answer("MFC-L2885DW LCD 크기는?")
    assert result.status == Status.TIMEOUT
    assert result.failed_stage == "timeout"


def test_missing_inline_citation_remains_generation_error(monkeypatch):
    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply("2.7인치입니다.", 20, 7))
    result = module.answer("MFC-L2885DW LCD 크기는?")
    assert result.status == Status.GENERATION_ERROR
    assert result.failed_stage == "generation"
    assert result.citations == []


def test_grounding_failure_is_corrected_once_and_usage_is_summed(monkeypatch):
    c = chunk()
    c.text = "피크 소비 전력: 약 920 W"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    replies = iter(
        [
            module.LlmReply(f"피크 소비 전력은 999W입니다. [{c.chunk_id}]", 20, 7),
            module.LlmReply(f"피크 소비 전력은 920W입니다. [{c.chunk_id}]", 24, 8),
        ]
    )
    prompts = []

    def call(prompt):
        prompts.append(prompt)
        return next(replies)

    monkeypatch.setattr(module, "_call_llm", call)

    result = module.answer("MFC-L2885DW의 피크 소비 전력은 얼마입니까?")

    assert result.status == Status.ANSWERED
    assert result.metrics.retry_count == 1
    assert result.metrics.input_tokens == 44
    assert result.metrics.output_tokens == 15
    assert len(prompts) == 2
    assert "검증 실패 답변" in prompts[1]
    assert "피크 소비 전력은 999W입니다" in prompts[1]


def test_second_grounding_failure_remains_generation_error(monkeypatch):
    c = chunk()
    c.text = "피크 소비 전력: 약 920 W"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(f"피크 소비 전력은 999W입니다. [{c.chunk_id}]", 20, 7),
    )

    result = module.answer("MFC-L2885DW의 피크 소비 전력은 얼마입니까?")

    assert result.status == Status.GENERATION_ERROR
    assert result.failed_stage == "generation"
    assert result.citations == []
    assert result.metrics.retry_count == 1
    assert result.metrics.input_tokens == 40
    assert result.metrics.output_tokens == 14
    assert module.is_grounding_failure(result)  # API에서 500이 아니라 보류로 바뀐다


@pytest.mark.parametrize(
    ("retry_error", "expected_status", "failed_stage"),
    [
        (GenerationError("retry failed"), Status.GENERATION_ERROR, "generation"),
        (TimeoutError("retry slow"), Status.TIMEOUT, "timeout"),
    ],
)
def test_grounding_retry_failure_keeps_its_error_status(
    monkeypatch, retry_error, expected_status, failed_stage
):
    c = chunk()
    c.text = "피크 소비 전력: 약 920 W"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    calls = 0

    def call(prompt):
        nonlocal calls
        calls += 1
        if calls == 1:
            return module.LlmReply(f"피크 소비 전력은 999W입니다. [{c.chunk_id}]", 20, 7)
        raise retry_error

    monkeypatch.setattr(module, "_call_llm", call)

    result = module.answer("MFC-L2885DW의 피크 소비 전력은 얼마입니까?")

    assert result.status == expected_status
    assert result.failed_stage == failed_stage
    assert not module.is_grounding_failure(result)  # 교정 호출 자체의 장애는 그대로 오류
    assert result.metrics.retry_count == 1
    assert result.metrics.input_tokens == 20
    assert result.metrics.output_tokens == 7


def test_grounding_retry_is_skipped_when_time_budget_is_low(monkeypatch):
    c = chunk()
    c.text = "피크 소비 전력: 약 920 W"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    calls = []

    def call(prompt):
        calls.append(prompt)
        return module.LlmReply(f"피크 소비 전력은 999W입니다. [{c.chunk_id}]", 20, 7)

    clock = iter([0.0, module.GROUNDING_RETRY_START_DEADLINE_S, 25.1])
    monkeypatch.setattr(module, "_call_llm", call)
    monkeypatch.setattr(module.time, "perf_counter", lambda: next(clock))

    result = module.answer("MFC-L2885DW의 피크 소비 전력은 얼마입니까?")

    assert result.status == Status.GENERATION_ERROR
    assert result.failed_stage == "generation"
    assert result.metrics.retry_count == 0
    assert len(calls) == 1
    assert module.is_grounding_failure(result)


def test_partial_or_unbracketed_chunk_id_is_not_a_valid_citation(monkeypatch):
    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    replies = [
        f"2.7인치입니다. {c.chunk_id}",
        f"2.7인치입니다. [{c.chunk_id[:-1]}]",
        f"2.7인치입니다. [prefix-{c.chunk_id}]",
    ]
    for text in replies:
        monkeypatch.setattr(module, "_call_llm", lambda prompt, text=text: module.LlmReply(text, 20, 7))
        result = module.answer("MFC-L2885DW LCD 크기는?")
        assert result.status == Status.GENERATION_ERROR
        assert result.citations == []


def test_exact_citations_are_deduplicated_in_first_mention_order(monkeypatch):
    first = chunk("MAN-LASER-CVL2508#p623#01")
    second = chunk("MAN-LASER-CVL2508#p623#02")
    first.applicable_models = ["DCP-L2640DW"]
    second.applicable_models = ["HL-L2464DW"]
    patch_retrieval(monkeypatch, [first.chunk_id, second.chunk_id], [first, second])
    text = (
        f"HL-L2464DW는 A입니다. [{second.chunk_id}] "
        f"DCP-L2640DW는 B입니다. [{first.chunk_id}] C [{second.chunk_id}]"
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer("HL-L2464DW와 DCP-L2640DW의 중량은?")

    assert result.status == Status.ANSWERED
    assert [citation.chunk_id for citation in result.citations] == [second.chunk_id, first.chunk_id]


def test_comparison_requires_a_grounded_claim_for_each_model(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p627#01")
    c.applicable_models = ["MFC-L2805DW", "DCP-L2640DW"]
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(f"MFC-L2805DW는 유선 LAN을 지원합니다. [{c.chunk_id}]", 20, 7),
    )

    result = module.answer("HL-L2464DW와 MFC-L2805DW 중 유선 LAN 지원 모델은?")

    assert result.status == Status.GENERATION_ERROR
    assert result.citations == []


def test_comparison_rejects_unrelated_chunks_even_with_valid_ids(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p622#04")
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = (
        f"HL-L2464DW는 10.1 kg입니다. [{c.chunk_id}]\n"
        f"DCP-L2640DW는 11.4 kg입니다. [{c.chunk_id}]"
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer("HL-L2464DW와 DCP-L2640DW의 본체 중량은 각각 얼마입니까?")

    assert result.status == Status.GENERATION_ERROR


def test_scan_unscannable_area_is_a_spec_label_not_an_unsupported_feature():
    c = chunk("MAN-INKJET-CVT830#p67#02")
    c.document_id = "MAN-INKJET-CVT830"
    c.pdf_page = 67
    c.section = "페이지 프린트 방식 > 문서 공급 > 스캔 불가능 영역"
    c.applicable_models = ["DCP-T530DW", "DCP-T730DW", "DCP-T830DW", "DCP-T835DW", "MFC-T930DW"]
    c.chunk_type = "table_row"
    c.text = (
        "용도 › 문서 크기 › 상단 (1) 하단 (3): 왼쪽 (2) 오른쪽 (4)\n"
        "팩스 1 › A4 › 3mm: 3mm 2\n"
        "팩스 1 › Letter: 4mm\n"
        "복사 › 모든 용지 크기 › 3mm: 3mm\n"
        "스캔 › 1mm: 1mm"
    )
    model = "DCP-T830DW"
    assert module._claims_are_grounded(
        f"{model}의 스캔 불가능 영역은 1mm입니다. [{c.chunk_id}]", [model], [c],
    )
    assert not module._claims_are_grounded(
        f"{model}의 스캔 불가능 영역은 9mm입니다. [{c.chunk_id}]", [model], [c],
    )
    assert not module._claims_are_grounded(
        f"{model}은 스캔할 수 없습니다. [{c.chunk_id}]", [model], [c],
    )
    heading = chunk("MAN-INKJET-CVT830#p67#01")
    heading.document_id = c.document_id
    heading.pdf_page = c.pdf_page
    heading.section = c.section
    heading.applicable_models = c.applicable_models
    heading.text = (
        "페이지의 스캔 불가능 영역은 사용 중인 응용 프로그램의 설정에 따라 다릅니다. "
        "아래 그림은 일반적인 스캔 불가능 영역을 나타냅니다."
    )
    assert not module._claims_are_grounded(
        f"{model}은 스캔할 수 없습니다. [{heading.chunk_id}]", [model], [heading],
    )


def test_model_exclusion_list_can_support_an_explicit_negative_claim(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p627#15")
    c.applicable_models = ["MFC-L2805DW"]
    c.text = "LAN (MFC-L2805DW): 10Base-T/100Base-TX"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = (
        f"MFC-L2805DW는 유선 LAN을 지원합니다. [{c.chunk_id}]\n"
        f"HL-L2464DW는 적용 모델 목록에 포함되지 않아 지원하지 않습니다. [{c.chunk_id}]"
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer("HL-L2464DW와 MFC-L2805DW 중 유선 LAN을 지원하는 모델은?")

    assert result.status == Status.ANSWERED


@pytest.mark.parametrize(
    "negative",
    ["이 단계는 해당하지 않습니다", "이 단계는 해당되지 않습니다", "이 단계는 적용되지 않습니다"],
)
def test_comparison_accepts_explicit_non_applicability_wording(monkeypatch, negative):
    c = chunk("QSG-INKJET-CVT830#p5#02")
    c.applicable_models = ["MFC-T930DW"]
    c.text = "MFC 모델: 날짜 및 시간을 설정합니다."
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = (
        f"MFC-T930DW에는 날짜 및 시간 설정 단계가 있습니다. [{c.chunk_id}]\n"
        f"DCP-T830DW에는 {negative} [{c.chunk_id}]"
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer("DCP-T830DW와 MFC-T930DW 중 날짜 및 시간 설정 단계가 있는 모델은?")

    assert result.status == Status.ANSWERED
    assert [citation.chunk_id for citation in result.citations] == [c.chunk_id]


def test_negative_wording_for_other_model_does_not_validate_positive_claim(monkeypatch):
    c = chunk("QSG-INKJET-CVT830#p5#02")
    c.applicable_models = ["MFC-T930DW"]
    c.text = "MFC 모델: 날짜 및 시간을 설정합니다."
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = (
        f"DCP-T830DW에는 날짜 및 시간 설정 단계가 있습니다. "
        f"MFC-T930DW에는 해당되지 않습니다. [{c.chunk_id}]"
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer("DCP-T830DW와 MFC-T930DW 중 날짜 및 시간 설정 단계가 있는 모델은?")

    assert result.status == Status.GENERATION_ERROR


def test_missing_requested_value_abstains_even_when_related_value_is_cited(monkeypatch):
    c = chunk("MAN-INKJET-CVT830#p460#01")
    c.applicable_models = ["DCP-T830DW"]
    c.text = "교체용 잉크병의 대략적인 출력량: 검정 7,500페이지"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = (
        "기본 제공 잉크의 인쇄 가능 페이지 수는 설명서에 명시되어 있지 않습니다. "
        f"교체용 검정 잉크병은 약 7,500페이지입니다. [{c.chunk_id}]"
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer("DCP-T830DW 기본 제공 잉크로 몇 페이지 인쇄할 수 있나요?")

    assert result.status == Status.INSUFFICIENT_EVIDENCE
    assert result.citations == []


def test_missing_requested_value_on_separate_line_still_abstains(monkeypatch):
    c = chunk("MAN-INKJET-CVT830#p460#01")
    c.applicable_models = ["DCP-T830DW"]
    c.text = "교체용 잉크병의 대략적인 출력량: 검정 7,500페이지"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = (
        "기본 제공 잉크의 인쇄 가능 페이지 수는 설명서에 명시되어 있지 않습니다.\n"
        f"교체용 검정 잉크병은 약 7,500페이지입니다. [{c.chunk_id}]"
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer("DCP-T830DW 기본 제공 잉크로 몇 페이지 인쇄할 수 있나요?")

    assert result.status == Status.INSUFFICIENT_EVIDENCE
    assert result.citations == []


def test_word_ending_in_gwa_does_not_open_partial_value_answer(monkeypatch):
    c = chunk("MAN-INKJET-CVT830#p460#01")
    c.applicable_models = ["DCP-T830DW"]
    c.text = "교체용 잉크병의 대략적인 출력량: 검정 7,500페이지"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = (
        "기본 제공 잉크의 인쇄 가능 페이지 수는 설명서에 명시되어 있지 않습니다.\n"
        f"교체용 검정 잉크병은 약 7,500페이지입니다. [{c.chunk_id}]"
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer(
        "DCP-T830DW 기본 제공 잉크로 인쇄한 결과 몇 페이지까지 나옵니까?"
    )

    assert result.status == Status.INSUFFICIENT_EVIDENCE
    assert result.citations == []


def test_explicit_unsupported_feature_is_not_mistaken_for_missing_value():
    answer_text = "HL-L2464DW는 지원 모델 목록에 명시되어 있지 않아 미지원입니다."
    cleaned, models = module._without_missing_value_lines(
        "HL-L2464DW는 유선 LAN을 지원하나요?",
        answer_text,
        ["HL-L2464DW"],
    )
    assert cleaned == answer_text
    assert models == ["HL-L2464DW"]


def test_partial_missing_value_keeps_supported_model_answer(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p626#01")
    c.applicable_models = ["MFC-L2805DW"]
    c.text = "MFC-L2805DW 팩스 메모리 전송: 최대 400페이지"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = (
        f"MFC-L2805DW: 최대 400페이지입니다. [{c.chunk_id}]\n"
        "HL-L2464DW: 설명서에 명시되어 있지 않습니다."
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer(
        "MFC-L2805DW와 HL-L2464DW의 팩스 메모리 전송은 각각 얼마입니까?"
    )

    assert result.status == Status.ANSWERED
    assert "400페이지" in result.answer
    assert "HL-L2464DW" not in result.answer
    assert [citation.chunk_id for citation in result.citations] == [c.chunk_id]


def test_partial_missing_value_keeps_supported_item_for_same_model(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p626#01")
    c.applicable_models = ["MFC-L2805DW"]
    c.text = "MFC-L2805DW 팩스 메모리 전송: 최대 400페이지"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = (
        f"팩스 메모리 전송: 최대 400페이지입니다. [{c.chunk_id}]\n"
        "팩스 보관 기간: 설명서에 명시되어 있지 않습니다."
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer(
        "MFC-L2805DW의 팩스 메모리 전송 페이지 수와 팩스 보관 기간은 각각 얼마입니까?"
    )

    assert result.status == Status.ANSWERED
    assert "400페이지" in result.answer
    assert "보관 기간" not in result.answer
    assert [citation.chunk_id for citation in result.citations] == [c.chunk_id]


def test_troubleshooting_file_not_found_is_not_treated_as_missing_value():
    question = "MFC-T930DW에서 USB 메모리의 사진을 찾을 수 없다고 나오면?"
    answer_text = "[파일을 찾을 수 없습니다]가 표시되면 USB 메모리를 다시 연결합니다."

    cleaned, models = module._without_missing_value_lines(
        question, answer_text, ["MFC-T930DW"]
    )

    assert cleaned == answer_text
    assert models == ["MFC-T930DW"]


def test_comma_connected_opposite_claims_do_not_share_negative_predicate(monkeypatch):
    c = chunk("QSG-INKJET-CVT830#p5#02")
    c.applicable_models = ["MFC-T930DW"]
    c.text = "MFC-T930DW: 날짜 및 시간을 설정합니다."
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = (
        "DCP-T830DW에는 날짜 및 시간 설정 단계가 있고, "
        f"MFC-T930DW에는 해당되지 않습니다. [{c.chunk_id}]"
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer(
        "DCP-T830DW와 MFC-T930DW 중 날짜 및 시간 설정 단계가 있는 모델은?"
    )

    assert result.status == Status.GENERATION_ERROR


def test_negative_predicate_before_model_is_grounded(monkeypatch):
    c = chunk("QSG-INKJET-CVT830#p5#02")
    c.applicable_models = ["MFC-T930DW"]
    c.text = "MFC-T930DW: 날짜 및 시간을 설정합니다."
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = (
        f"MFC-T930DW에는 설정 단계가 있습니다. [{c.chunk_id}]\n"
        f"적용되지 않는 모델: DCP-T830DW [{c.chunk_id}]"
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer(
        "DCP-T830DW와 MFC-T930DW 중 날짜 및 시간 설정 단계가 있는 모델은?"
    )

    assert result.status == Status.ANSWERED


def test_negative_prefix_applies_to_all_models_in_a_list(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p627#15")
    c.applicable_models = ["MFC-L2805DW"]
    c.text = "유선 LAN 적용 모델: MFC-L2805DW, 10Base-T/100Base-TX"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = (
        f"적용되지 않는 모델: DCP-L2605DW, DCP-L2640DW [{c.chunk_id}]\n"
        f"MFC-L2805DW는 유선 LAN을 지원합니다. [{c.chunk_id}]"
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer(
        "DCP-L2605DW, DCP-L2640DW 및 MFC-L2805DW 중 유선 LAN 지원 모델은?"
    )

    assert result.status == Status.ANSWERED


def test_negative_list_rejects_model_that_positive_chunk_applies_to(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p627#15")
    c.applicable_models = ["MFC-L2805DW"]
    c.text = "유선 LAN 적용 모델: MFC-L2805DW, 10Base-T/100Base-TX"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = (
        "적용되지 않는 모델: DCP-L2605DW, "
        f"MFC-L2805DW [{c.chunk_id}]"
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer(
        "DCP-L2605DW와 MFC-L2805DW 중 유선 LAN 지원 모델은?"
    )

    assert result.status == Status.GENERATION_ERROR


def test_negative_claim_for_applicable_model_requires_explicit_negative_source(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p627#15")
    c.applicable_models = ["HL-L2464DW"]
    c.text = "유선 LAN (HL-L2464DW): 지원하지 않음"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = f"HL-L2464DW는 유선 LAN을 지원하지 않습니다. [{c.chunk_id}]"
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer("HL-L2464DW는 유선 LAN을 지원하나요?")

    assert result.status == Status.ANSWERED


def test_negative_prefix_applies_to_three_models_in_a_list(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p627#15")
    c.applicable_models = ["MFC-L2805DW"]
    c.text = "유선 LAN 적용 모델: MFC-L2805DW, 10Base-T/100Base-TX"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = (
        "적용되지 않는 모델: DCP-L2605DW, DCP-L2640DW, "
        f"HL-L2464DW [{c.chunk_id}]\n"
        f"MFC-L2805DW는 유선 LAN을 지원합니다. [{c.chunk_id}]"
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer(
        "DCP-L2605DW, DCP-L2640DW, HL-L2464DW 및 MFC-L2805DW 중 유선 LAN 지원 모델은?"
    )

    assert result.status == Status.ANSWERED


@pytest.mark.parametrize(
    "negative_line",
    [
        "유선 LAN을 지원하지 않는 모델은 HL-L2464DW입니다.",
        "미지원 모델: HL-L2464DW",
    ],
)
def test_dev06_negative_word_before_model_is_accepted(monkeypatch, negative_line):
    c = chunk("MAN-LASER-CVL2508#p627#15")
    c.applicable_models = ["MFC-L2805DW"]
    c.text = "LAN (MFC-L2805DW): 10Base-T/100Base-TX"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = (
        f"{negative_line} [{c.chunk_id}]\n"
        f"MFC-L2805DW는 유선 LAN을 지원합니다. [{c.chunk_id}]"
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer("HL-L2464DW와 MFC-L2805DW 중 유선 LAN을 지원하는 모델은?")

    assert result.status == Status.ANSWERED


def test_swapped_supported_model_is_rejected(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p627#15")
    c.applicable_models = ["MFC-L2805DW"]
    c.text = "LAN (MFC-L2805DW): 10Base-T/100Base-TX"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = (
        "유선 LAN을 지원하는 모델은 HL-L2464DW이고, "
        f"MFC-L2805DW는 지원하지 않습니다. [{c.chunk_id}]"
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer("HL-L2464DW와 MFC-L2805DW 중 유선 LAN을 지원하는 모델은?")

    assert result.status == Status.GENERATION_ERROR


def test_quoted_lcd_message_is_not_missing_value_declaration():
    question = "무선 LAN 속도가 느리고 연결이 끊길 때 해결 방법은?"
    answer_text = "LCD에 '액세스 포인트를 찾을 수 없습니다'가 표시되면 공유기를 다시 시작합니다."

    cleaned, models = module._without_missing_value_lines(
        question, answer_text, ["MFC-T930DW"]
    )

    assert cleaned == answer_text
    assert models == ["MFC-T930DW"]


def test_explicit_width_question_with_missing_value_abstains():
    cleaned, models = module._without_missing_value_lines(
        "MFC-L2885DW의 팩스 인쇄 너비는?",
        "팩스 인쇄 너비는 제공된 근거에서 확인할 수 없습니다.",
        ["MFC-L2885DW"],
    )

    assert cleaned is None
    assert models == []


def test_conditional_network_menu_is_not_positive_support_evidence(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p581#01")
    c.applicable_models = ["HL-L2464DW"]
    c.text = "[유선 LAN] (유선 네트워크 모델의 경우): 네트워크 설정 메뉴를 표시합니다."
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(
            f"HL-L2464DW는 유선 LAN을 지원합니다. [{c.chunk_id}]", 20, 7
        ),
    )

    result = module.answer("HL-L2464DW는 유선 LAN을 지원합니까?")

    assert result.status == Status.GENERATION_ERROR


def test_explicit_network_spec_overrides_conditional_menu_evidence(monkeypatch):
    conditional = chunk("MAN-LASER-CVL2508#p581#01")
    conditional.applicable_models = ["MFC-L2805DW"]
    conditional.text = "[유선 LAN] (유선 네트워크 모델의 경우): 네트워크 설정 메뉴를 표시합니다."
    specification = chunk("MAN-LASER-CVL2508#p627#15")
    specification.applicable_models = ["MFC-L2805DW"]
    specification.text = "LAN 적용 모델: MFC-L2805DW, 10Base-T/100Base-TX"
    patch_retrieval(
        monkeypatch,
        [conditional.chunk_id, specification.chunk_id],
        [conditional, specification],
    )
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(
            "MFC-L2805DW는 유선 LAN을 지원합니다. "
            f"[{conditional.chunk_id}] [{specification.chunk_id}]",
            20,
            7,
        ),
    )

    result = module.answer("MFC-L2805DW는 유선 LAN을 지원합니까?")

    assert result.status == Status.ANSWERED


def test_unrelated_second_citation_does_not_bypass_conditional_network_check(monkeypatch):
    conditional = chunk("MAN-LASER-CVL2508#p581#01")
    conditional.applicable_models = ["HL-L2464DW"]
    conditional.text = "[유선 LAN] (유선 네트워크 모델의 경우): 네트워크 설정 메뉴입니다."
    unrelated = chunk("MAN-LASER-CVL2508#p628#01")
    unrelated.applicable_models = ["HL-L2464DW"]
    unrelated.text = "HL-L2464DW에서 사용할 수 있는 일반 네트워크 프로토콜 설명입니다."
    patch_retrieval(
        monkeypatch,
        [conditional.chunk_id, unrelated.chunk_id],
        [conditional, unrelated],
    )
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(
            "HL-L2464DW는 유선 LAN을 지원합니다. "
            f"[{conditional.chunk_id}] [{unrelated.chunk_id}]",
            20,
            7,
        ),
    )

    result = module.answer("HL-L2464DW는 유선 LAN을 지원합니까?")

    assert result.status == Status.GENERATION_ERROR


def test_positive_and_negative_models_on_one_line_are_checked_separately(monkeypatch):
    conditional = chunk("MAN-LASER-CVL2508#p581#01")
    conditional.applicable_models = ["HL-L2464DW", "MFC-L2805DW"]
    conditional.text = "[유선 LAN] (유선 네트워크 모델의 경우): 네트워크 설정 메뉴입니다."
    patch_retrieval(monkeypatch, [conditional.chunk_id], [conditional])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(
            "HL-L2464DW는 유선 LAN을 지원하지만 MFC-L2805DW는 지원하지 않습니다. "
            f"[{conditional.chunk_id}]",
            20,
            7,
        ),
    )

    result = module.answer("HL-L2464DW와 MFC-L2805DW 중 유선 LAN 지원 모델은?")

    assert result.status == Status.GENERATION_ERROR


def test_shared_positive_predicate_is_checked_for_each_model(monkeypatch):
    conditional = chunk("MAN-LASER-CVL2508#p581#01")
    conditional.applicable_models = ["HL-L2464DW"]
    conditional.text = "[유선 LAN] (유선 네트워크 모델의 경우): 네트워크 설정 메뉴입니다."
    specification = chunk("MAN-LASER-CVL2508#p627#15")
    specification.applicable_models = ["MFC-L2805DW"]
    specification.text = "LAN 적용 모델: MFC-L2805DW, 10Base-T/100Base-TX"
    patch_retrieval(
        monkeypatch,
        [conditional.chunk_id, specification.chunk_id],
        [conditional, specification],
    )
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(
            "HL-L2464DW와 MFC-L2805DW 모두 유선 LAN을 지원합니다. "
            f"[{conditional.chunk_id}] [{specification.chunk_id}]",
            20,
            7,
        ),
    )

    result = module.answer("HL-L2464DW와 MFC-L2805DW 중 유선 LAN 지원 모델은?")

    assert result.status == Status.GENERATION_ERROR


def test_wireless_positive_and_wired_negative_is_not_wired_support(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p627#15")
    c.applicable_models = ["HL-L2464DW"]
    c.text = "HL-L2464DW는 무선 LAN을 지원합니다. 유선 LAN은 지원하지 않습니다."
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(
            f"HL-L2464DW는 유선 LAN을 지원합니다. [{c.chunk_id}]", 20, 7
        ),
    )

    result = module.answer("HL-L2464DW는 유선 LAN을 지원합니까?")

    assert result.status == Status.GENERATION_ERROR


def test_other_model_wired_row_does_not_support_hl_wired_claim(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p627#15")
    c.applicable_models = ["HL-L2464DW", "MFC-L2805DW"]
    c.text = "HL-L2464DW: 무선 LAN 지원\nMFC-L2805DW: 유선 LAN 지원"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(
            f"HL-L2464DW는 유선 LAN을 지원합니다. [{c.chunk_id}]", 20, 7
        ),
    )

    result = module.answer("HL-L2464DW는 유선 LAN을 지원합니까?")

    assert result.status == Status.GENERATION_ERROR


def test_other_model_negative_row_does_not_block_mfc_wired_claim(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p627#15")
    c.applicable_models = ["HL-L2464DW", "MFC-L2805DW"]
    c.text = "HL-L2464DW: 유선 LAN 미지원\nMFC-L2805DW: 유선 LAN 지원"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(
            f"MFC-L2805DW는 유선 LAN을 지원합니다. [{c.chunk_id}]", 20, 7
        ),
    )

    result = module.answer("MFC-L2805DW는 유선 LAN을 지원합니까?")

    assert result.status == Status.ANSWERED


def test_network_spec_without_model_name_uses_applicable_models_metadata(monkeypatch):
    c = chunk("MAN-INKJET-CVT830#p462#05")
    c.applicable_models = ["DCP-T530DW", "DCP-T730DW", "DCP-T830DW", "DCP-T835DW", "MFC-T930DW"]
    c.text = "무선 LAN: IEEE 802.11a/b/g/n(인프라) IEEE 802.11a/g/n(Wi-Fi Direct)"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(
            f"DCP-T830DW는 무선 LAN을 지원합니다. [{c.chunk_id}]", 20, 7
        ),
    )

    result = module.answer("DCP-T830DW는 무선 LAN을 지원합니까?")

    assert result.status == Status.ANSWERED


def test_korean_ethernet_spec_supports_only_applicable_wired_model(monkeypatch):
    c = chunk("MAN-INKJET-CVT830#p462#04")
    c.applicable_models = ["DCP-T830DW", "DCP-T835DW", "MFC-T930DW"]
    c.text = "LAN: 이더넷 UTP 케이블 범주 5 이상을 사용하십시오."
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(
            "DCP-T530DW는 유선 LAN 지원 모델에 포함되지 않습니다. "
            f"[{c.chunk_id}]\n"
            f"DCP-T830DW는 유선 LAN을 지원합니다. [{c.chunk_id}]",
            20,
            7,
        ),
    )

    result = module.answer("DCP-T530DW와 DCP-T830DW 중 유선 LAN 지원 모델은 무엇입니까?")

    assert result.status == Status.ANSWERED


def test_korean_ethernet_spec_does_not_support_non_applicable_model(monkeypatch):
    c = chunk("MAN-INKJET-CVT830#p462#04")
    c.applicable_models = ["DCP-T830DW", "DCP-T835DW", "MFC-T930DW"]
    c.text = "LAN: 이더넷 UTP 케이블 범주 5 이상을 사용하십시오."
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(
            f"DCP-T530DW는 유선 LAN을 지원합니다. [{c.chunk_id}]", 20, 7
        ),
    )

    result = module.answer("DCP-T530DW는 유선 LAN을 지원합니까?")

    assert result.status == Status.GENERATION_ERROR


def test_other_model_network_row_is_not_borrowed_without_matching_model(monkeypatch):
    c = chunk("MAN-INKJET-CVT830#p462#05")
    c.applicable_models = ["DCP-T830DW", "MFC-T930DW"]
    c.text = "MFC-T930DW: 무선 LAN IEEE 802.11a/b/g/n"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(
            f"DCP-T830DW는 무선 LAN을 지원합니다. [{c.chunk_id}]", 20, 7
        ),
    )

    result = module.answer("DCP-T830DW는 무선 LAN을 지원합니까?")

    assert result.status == Status.GENERATION_ERROR


def test_numeric_claim_must_appear_in_its_cited_chunk(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p625#01")
    c.text = "팩스 스캔 너비 최대 208 mm, 인쇄 너비 최대 207.4 mm"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(f"스캔 너비는 209 mm입니다. [{c.chunk_id}]", 20, 7),
    )

    result = module.answer("MFC-L2885DW의 팩스 스캔 너비는 얼마입니까?")

    assert result.status == Status.GENERATION_ERROR


def test_model_list_slashes_do_not_split_numeric_spec_label(monkeypatch):
    c = chunk("MAN-INKJET-CVT830#p460#01")
    c.applicable_models = ["DCP-T730DW", "DCP-T830DW"]
    c.text = "복사 해상도 (DCP-T730DW/DCP-T735DW/DCP-T830DW): 최대 1200 x 2400 dpi"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(
            f"DCP-T830DW의 복사 해상도는 최대 1200 x 2400 dpi입니다. [{c.chunk_id}]", 20, 7
        ),
    )

    result = module.answer("DCP-T830DW의 복사 해상도는 얼마입니까?")

    assert result.status == Status.ANSWERED


def test_model_list_slash_fix_still_rejects_wrong_numeric_spec(monkeypatch):
    c = chunk("MAN-INKJET-CVT830#p460#01")
    c.applicable_models = ["DCP-T730DW", "DCP-T830DW"]
    c.text = "복사 해상도 (DCP-T730DW/DCP-T735DW/DCP-T830DW): 최대 1200 x 2400 dpi"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(
            f"DCP-T830DW의 복사 해상도는 최대 1200 x 9999 dpi입니다. [{c.chunk_id}]", 20, 7
        ),
    )

    result = module.answer("DCP-T830DW의 복사 해상도는 얼마입니까?")

    assert result.status == Status.GENERATION_ERROR


def test_partial_numeric_match_is_rejected(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p625#07")
    c.text = "팩스 인쇄 너비 최대 207.4 mm"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(f"팩스 인쇄 너비는 20 mm입니다. [{c.chunk_id}]", 20, 7),
    )

    result = module.answer("MFC-L2885DW의 팩스 인쇄 너비는 얼마입니까?")

    assert result.status == Status.GENERATION_ERROR


@pytest.mark.parametrize(
    ("answer_value", "chunk_value"),
    [
        ("10.1kg", "10.1 kg"),
        ("207.4mm", "207.4 mm"),
        ("920W", "920 W"),
        ("280W", "280 W"),
        ("20mm", "20 mm"),
        ("2.7인치", "2.7 인치"),
        ("220V", "220 V"),
        ("15A", "15 A"),
        ("20kW", "20 kW"),
        ("35dB", "35 dB"),
        ("400페이지", "400 페이지"),
        ("400페이지", "400쪽"),
    ],
)
def test_number_with_attached_unit_matches_spaced_source(monkeypatch, answer_value, chunk_value):
    c = chunk("MAN-LASER-CVL2508#p623#01")
    c.text = f"본체 사양 값: {chunk_value}"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(f"본체 사양 값은 {answer_value}입니다. [{c.chunk_id}]", 20, 7),
    )

    result = module.answer("MFC-L2885DW의 본체 사양 값은 얼마입니까?")

    assert result.status == Status.ANSWERED


@pytest.mark.parametrize(
    ("answer_value", "source_value"),
    [("12.0 mm", "12 mm"), ("0.10 W", "0.1 W"), ("1,200.0 dpi", "1200 dpi")],
)
def test_equivalent_decimal_value_passes_without_correction(monkeypatch, answer_value, source_value):
    c = chunk("MAN-LASER-CVL2508#p622#01")
    c.text = f"인쇄 사양 값: {source_value}"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    calls = []

    def reply(prompt):
        calls.append(prompt)
        return module.LlmReply(f"인쇄 사양 값은 {answer_value}입니다. [{c.chunk_id}]", 20, 7)

    monkeypatch.setattr(module, "_call_llm", reply)
    result = module.answer("MFC-L2885DW의 인쇄 사양 값은 얼마입니까?")

    assert result.status == Status.ANSWERED
    assert result.metrics.retry_count == 0
    assert len(calls) == 1


def test_decimal_equivalence_does_not_accept_different_value():
    c = chunk("MAN-LASER-CVL2508#p622#01")
    c.text = "인쇄 사양 값: 12 mm"

    assert not module._numeric_pairs_are_supported("인쇄 사양 값은 12.1 mm", [c])
    assert module._same_number("1.2.3", "1.2.3")
    assert not module._same_number("1.2.3", "1.2.4")


def test_derived_difference_uses_values_for_the_requested_item():
    c = chunk("MAN-LASER-CVL2508#p627#01")
    c.text = (
        "인쇄 속도: DCP-L2605DW 30 ppm / DCP-L2640DW 34 ppm\n"
        "복사 속도: DCP-L2605DW 20 ppm / DCP-L2640DW 25 ppm"
    )

    assert module._numeric_pairs_are_supported("두 모델의 인쇄 속도 차이는 4 ppm", [c])
    assert not module._numeric_pairs_are_supported("두 모델의 인쇄 속도 차이는 5 ppm", [c])
    c.text = "인쇄 속도: DCP-L2605DW 30 ppm\nDCP-L2640DW 34 ppm"
    assert module._numeric_pairs_are_supported("두 모델의 인쇄 속도 차이는 4 ppm", [c])


def test_derived_difference_does_not_mix_print_and_copy_values():
    c = chunk("MAN-LASER-CVL2508#p627#01")
    c.text = "인쇄 속도: DCP-L2605DW 30 ppm / 복사 속도: DCP-L2640DW 34 ppm"

    assert not module._numeric_pairs_are_supported("두 모델의 인쇄 속도 차이는 4 ppm", [c])


def test_decrease_wording_accepts_correct_model_values_and_rejects_swaps():
    normal_hl = chunk("MAN-LASER-CVL2508#p622#07")
    normal_hl.applicable_models = ["HL-L2464DW"]
    normal_hl.text = "소비 전력 › 인쇄 (HL-L2464DW): 25 °C에서 약 440 W"
    normal_mfc = chunk("MAN-LASER-CVL2508#p622#08")
    normal_mfc.applicable_models = ["MFC-L2885DW"]
    normal_mfc.text = "소비 전력 › 인쇄 (MFC-L2885DW): 25 °C에서 약 470 W"
    quiet = chunk("MAN-LASER-CVL2508#p622#09")
    quiet.applicable_models = ["HL-L2464DW", "MFC-L2885DW"]
    quiet.text = "소비 전력 › 인쇄 (저소음 모드): 25 °C에서 약 270 W"
    chunks = [normal_hl, normal_mfc, quiet]
    models = ["HL-L2464DW", "MFC-L2885DW"]
    correct = (
        f"HL-L2464DW: 440 W에서 270 W로 170 W 감소. [{normal_hl.chunk_id}] [{quiet.chunk_id}]\n"
        f"MFC-L2885DW: 470 W에서 270 W로 200 W 감소. [{normal_mfc.chunk_id}] [{quiet.chunk_id}]"
    )
    swapped = (
        f"HL-L2464DW: 470 W에서 270 W로 200 W 감소. [{normal_hl.chunk_id}] [{quiet.chunk_id}]\n"
        f"MFC-L2885DW: 440 W에서 270 W로 170 W 감소. [{normal_mfc.chunk_id}] [{quiet.chunk_id}]"
    )
    wrong_difference = (
        f"HL-L2464DW: 440 W에서 270 W로 169 W 감소. [{normal_hl.chunk_id}] [{quiet.chunk_id}]\n"
        f"MFC-L2885DW: 470 W에서 270 W로 200 W 감소. [{normal_mfc.chunk_id}] [{quiet.chunk_id}]"
    )

    assert module._claims_are_grounded(correct, models, chunks)
    assert not module._claims_are_grounded(swapped, models, chunks)
    assert not module._claims_are_grounded(wrong_difference, models, chunks)


def test_derived_difference_passes_answer_pipeline(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p627#01")
    c.applicable_models = ["DCP-L2605DW", "DCP-L2640DW"]
    c.text = "인쇄 속도: DCP-L2605DW 30 ppm / DCP-L2640DW 34 ppm"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(
            f"DCP-L2605DW는 30 ppm, DCP-L2640DW는 34 ppm이며 두 모델의 차이는 4 ppm입니다. [{c.chunk_id}]",
            20, 7,
        ),
    )

    result = module.answer("DCP-L2605DW와 DCP-L2640DW의 인쇄 속도 차이는 얼마입니까?")

    assert result.status == Status.ANSWERED
    assert result.metrics.retry_count == 0


@pytest.mark.parametrize(
    ("wrong_value", "chunk_value"),
    [("920W", "470 W"), ("280W", "270 W"), ("20mm", "207.4 mm"), ("401페이지", "400페이지")],
)
def test_wrong_integer_with_attached_unit_is_rejected(monkeypatch, wrong_value, chunk_value):
    c = chunk("MAN-LASER-CVL2508#p622#01")
    c.text = f"본체 사양 값: {chunk_value}"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(f"본체 사양 값은 {wrong_value}입니다. [{c.chunk_id}]", 20, 7),
    )

    result = module.answer("MFC-L2885DW의 본체 사양 값은 얼마입니까?")

    assert result.status == Status.GENERATION_ERROR


@pytest.mark.parametrize(
    ("answer_value", "chunk_value"),
    [("920kg", "920 W"), ("20kW", "20 W"), ("15A", "15 V"), ("35dB", "35 W"),
     ("400개", "400페이지")],
)
def test_same_number_with_different_unit_is_rejected(monkeypatch, answer_value, chunk_value):
    c = chunk("MAN-LASER-CVL2508#p622#01")
    c.text = f"본체 사양 값: {chunk_value}"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(f"본체 사양 값은 {answer_value}입니다. [{c.chunk_id}]", 20, 7),
    )

    result = module.answer("MFC-L2885DW의 본체 사양 값은 얼마입니까?")

    assert result.status == Status.GENERATION_ERROR


def test_real_fax_memory_chunk_checks_attached_korean_page_unit():
    c = chunk("MAN-LASER-CVL2508#p626#06")
    c.applicable_models = ["MFC-L2805DW"]
    c.text = "메모리 전송 (MFC-L2800DW, MFC-L2805DW, MFC-L2820DW): 최대 400페이지 1"

    assert module._claims_are_grounded(
        f"MFC-L2805DW의 메모리 전송은 최대 400페이지입니다. [{c.chunk_id}]",
        ["MFC-L2805DW"], [c],
    )
    assert not module._claims_are_grounded(
        f"MFC-L2805DW의 메모리 전송은 최대 401페이지입니다. [{c.chunk_id}]",
        ["MFC-L2805DW"], [c],
    )


def test_korean_attributive_form_matches_source_label(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p624#01")
    c.text = "환경 사양: 보관 0°C~40°C / ADF 사용 20°C~30°C"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(f"0~40°C에서 보관할 수 있습니다. [{c.chunk_id}]", 20, 7),
    )

    result = module.answer("MFC-L2885DW의 보관 온도 범위는 얼마입니까?")

    assert result.status == Status.ANSWERED


def test_model_not_in_list_natural_wording_is_allowed(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p627#15")
    c.applicable_models = ["MFC-L2805DW"]
    c.text = "LAN 적용 모델: MFC-L2805DW, 10Base-T/100Base-TX"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = (
        f"MFC-L2805DW는 유선 LAN을 지원합니다. [{c.chunk_id}]\n"
        f"HL-L2464DW는 적용 모델 목록에 포함되어 있지 않아 지원하지 않습니다. [{c.chunk_id}]"
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer("HL-L2464DW와 MFC-L2805DW 중 유선 LAN을 지원하는 모델은?")

    assert result.status == Status.ANSWERED


def test_numeric_item_and_value_must_match_within_the_cited_chunk(monkeypatch):
    c = chunk("MAN-LASER-CVL2508#p625#07")
    c.text = "팩스 스캔 너비 최대 208 mm / 팩스 인쇄 너비 최대 207.4 mm"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = (
        f"팩스 스캔 너비는 최대 207.4 mm입니다. [{c.chunk_id}]\n"
        f"팩스 인쇄 너비는 최대 208 mm입니다. [{c.chunk_id}]"
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer("MFC-L2885DW의 팩스 스캔 너비와 인쇄 너비는 각각 얼마입니까?")

    assert result.status == Status.GENERATION_ERROR


def test_uncited_additional_claim_is_rejected(monkeypatch):
    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    text = f"LCD는 2.7인치입니다. [{c.chunk_id}]\n추가로 팩스도 지원합니다."
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer("MFC-L2885DW LCD 크기는?")

    # 인용 없는 추가 주장은 답에 남지 않는다: 그 줄만 버리고 근거 있는 줄로 답한다 (부분 답변)
    assert result.status == Status.ANSWERED
    assert "팩스" not in result.answer and "2.7인치" in result.answer


@pytest.mark.parametrize(
    ("question", "answer_text", "chunk_text"),
    [
        (
            "MFC-L2885DW의 보관 시 허용 온도 범위는 얼마입니까?",
            "보관 온도 범위는 0°C~40°C입니다.",
            "온도: 작동 10°C~32.5°C / 보관 0°C~40°C / ADF 20°C~30°C",
        ),
        (
            "MFC-L2805DW에서 저소음 모드로 인쇄할 때 소비 전력은 얼마입니까?",
            "저소음 모드 인쇄 소비 전력은 약 270 W입니다.",
            "소비 전력: 인쇄 약 470 W / 저소음 모드 인쇄 약 270 W / 복사 저소음 약 280 W",
        ),
        (
            "MFC-L2885DW의 팩스 스캔 너비와 인쇄 너비는 각각 얼마입니까?",
            "팩스 스캔 너비는 최대 208 mm입니다.",
            "팩스 스캔 너비 최대 208 mm / 일반 스캔 너비 최대 210 mm / 팩스 인쇄 너비 최대 207.4 mm",
        ),
    ],
)
def test_valid_dev_numeric_answers_are_not_blocked(monkeypatch, question, answer_text, chunk_text):
    c = chunk("MAN-LASER-CVL2508#p624#01")
    c.applicable_models = ["MFC-L2805DW", "MFC-L2885DW"]
    c.text = chunk_text
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(f"{answer_text} [{c.chunk_id}]", 20, 7),
    )

    result = module.answer(question)

    assert result.status == Status.ANSWERED


@pytest.mark.parametrize(
    ("question", "wrong_answer", "chunk_text"),
    [
        (
            "MFC-L2885DW의 보관 시 허용 온도 범위는 얼마입니까?",
            "보관 온도 범위는 20°C~30°C입니다.",
            "온도: 작동 10°C~32.5°C / 보관 0°C~40°C / ADF 20°C~30°C",
        ),
        (
            "MFC-L2805DW에서 저소음 모드로 인쇄할 때 소비 전력은 얼마입니까?",
            "저소음 모드 인쇄 소비 전력은 약 280 W입니다.",
            "소비 전력: 인쇄 약 470 W / 저소음 모드 인쇄 약 270 W / 복사 저소음 약 280 W",
        ),
        (
            "MFC-L2885DW의 팩스 스캔 너비는 얼마입니까?",
            "팩스 스캔 너비는 최대 210 mm입니다.",
            "팩스 스캔 너비 최대 208 mm / 일반 스캔 너비 최대 210 mm / 팩스 인쇄 너비 최대 207.4 mm",
        ),
    ],
)
def test_dev_distractor_values_are_rejected(monkeypatch, question, wrong_answer, chunk_text):
    c = chunk("MAN-LASER-CVL2508#p624#01")
    c.applicable_models = ["MFC-L2805DW", "MFC-L2885DW"]
    c.text = chunk_text
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(f"{wrong_answer} [{c.chunk_id}]", 20, 7),
    )

    result = module.answer(question)

    assert result.status == Status.GENERATION_ERROR


def test_valid_dev_07_two_model_weights_are_not_blocked(monkeypatch):
    first = chunk("MAN-LASER-CVL2508#p623#01")
    first.applicable_models = ["HL-L2464DW"]
    first.text = "본체 중량 (HL-L2464DW): 10.1 kg"
    second = chunk("MAN-LASER-CVL2508#p623#02")
    second.applicable_models = ["DCP-L2640DW"]
    second.text = "본체 중량 (DCP-L2640DW): 11.4 kg"
    patch_retrieval(monkeypatch, [first.chunk_id, second.chunk_id], [first, second])
    text = (
        f"HL-L2464DW 본체 중량은 10.1 kg입니다. [{first.chunk_id}]\n"
        f"DCP-L2640DW 본체 중량은 11.4 kg입니다. [{second.chunk_id}]"
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(text, 20, 7))

    result = module.answer("HL-L2464DW와 DCP-L2640DW의 본체 중량은 각각 얼마입니까?")

    assert result.status == Status.ANSWERED


@pytest.mark.parametrize("separator", ["\n", " / ", ", ", " "])
def test_shared_chunk_keeps_model_and_numeric_row_together(separator):
    a, b = "HL-L2464DW", "DCP-L2640DW"
    c = chunk("MAN-LASER-CVL2508#p627#01")
    c.applicable_models = [a, b]
    c.chunk_type = "table_row"
    c.text = f"인쇄 속도 ({a}): 30 ppm{separator}인쇄 속도 ({b}): 34 ppm"
    correct = f"{a}: 30 ppm [{c.chunk_id}]\n{b}: 34 ppm [{c.chunk_id}]"
    swapped = f"{a}: 34 ppm [{c.chunk_id}]\n{b}: 30 ppm [{c.chunk_id}]"

    assert module._claims_are_grounded(correct, [a, b], [c])
    assert not module._claims_are_grounded(swapped, [a, b], [c])
    assert module._claims_are_grounded(f"{b}: 34 ppm [{c.chunk_id}]", [b], [c])
    assert not module._claims_are_grounded(f"34 ppm [{c.chunk_id}]", [a], [c])


def test_shared_value_row_still_supports_both_models():
    a, b = "HL-L2464DW", "DCP-L2640DW"
    c = chunk("MAN-LASER-CVL2508#p627#01")
    c.applicable_models = [a, b]
    c.chunk_type = "table_row"
    c.text = f"인쇄 속도 ({a}, {b}): 34 ppm"
    answer = f"{a}와 {b} 모두 인쇄 속도는 34 ppm입니다. [{c.chunk_id}]"

    assert module._claims_are_grounded(answer, [a, b], [c])


def test_shared_value_with_trailing_model_list_supports_both_models():
    a, b = "HL-L2464DW", "DCP-L2640DW"
    c = chunk("MAN-LASER-CVL2508#p627#01")
    c.applicable_models = [a, b]
    c.text = f"인쇄 속도: 34 ppm ({a}/{b})"

    for model in (a, b):
        assert module._claims_are_grounded(f"{model}: 34 ppm [{c.chunk_id}]", [model], [c])


@pytest.mark.parametrize("separator", ["\n", ", "])
def test_model_code_after_value_still_owns_its_numeric_row(separator):
    a, b = "HL-L2464DW", "DCP-L2640DW"
    c = chunk("MAN-LASER-CVL2508#p627#01")
    c.applicable_models = [a, b]
    c.text = f"인쇄 속도: 30 ppm ({a}){separator}인쇄 속도: 34 ppm ({b})"
    correct = f"{a}: 30 ppm [{c.chunk_id}]\n{b}: 34 ppm [{c.chunk_id}]"
    swapped = f"{a}: 34 ppm [{c.chunk_id}]\n{b}: 30 ppm [{c.chunk_id}]"

    assert module._claims_are_grounded(correct, [a, b], [c])
    assert not module._claims_are_grounded(swapped, [a, b], [c])


def test_answer_value_before_model_name_is_checked_against_its_row():
    a, b = "HL-L2464DW", "DCP-L2640DW"
    c = chunk("MAN-LASER-CVL2508#p627#01")
    c.applicable_models = [a, b]
    c.text = f"인쇄 속도 ({a}): 30 ppm\n인쇄 속도 ({b}): 34 ppm"

    assert module._claims_are_grounded(f"30 ppm ({a}) [{c.chunk_id}]", [a], [c])
    assert not module._claims_are_grounded(f"34 ppm ({a}) [{c.chunk_id}]", [a], [c])
    correct = f"30 ppm ({a}), 34 ppm ({b}) [{c.chunk_id}]"
    swapped = f"34 ppm ({a}), 30 ppm ({b}) [{c.chunk_id}]"
    assert module._claims_are_grounded(correct, [a, b], [c])
    assert not module._claims_are_grounded(swapped, [a, b], [c])


def test_parenthesized_comma_model_list_and_footnote_keep_correct_noise_value():
    a, b = "HL-L2464DW", "DCP-L2605DW"
    c = chunk("MAN-LASER-CVL2508#p624#01")
    c.applicable_models = [a, b]
    c.text = f"소음 레벨 › 음압 5 › 인쇄 ({a}, {b}): LpAm = 48 dB (A)"

    for model in (a, b):
        assert module._claims_are_grounded(
            f"{model}의 인쇄 음압은 48 dB(A)입니다. [{c.chunk_id}]", [model], [c]
        )
        assert not module._claims_are_grounded(
            f"{model}의 인쇄 음압은 49 dB(A)입니다. [{c.chunk_id}]", [model], [c]
        )


def test_spaced_slash_model_lists_keep_trailing_resolution_values():
    a, b = "DCP-T530DW", "MFC-T930DW"
    c = chunk("MAN-INKJET-CVT830#p460#07")
    c.applicable_models = [a, b]
    c.text = (
        "해상도: 최대 1200 × 1800dpi 인쇄 "
        "(DCP-T530DW/DCP-T535DW/ DCP-T536DW) "
        "최대 1200 × 2400dpi 인쇄 "
        "(DCP-T730DW/DCP-T735DW/DCP-T830DW/DCP-T835DW/ MFC-T930DW/MFC-T935DW)"
    )
    correct = (
        f"{a} 복사 해상도는 1200 × 1800dpi입니다. [{c.chunk_id}]\n"
        f"{b} 복사 해상도는 1200 × 2400dpi입니다. [{c.chunk_id}]"
    )
    swapped = (
        f"{a} 복사 해상도는 1200 × 2400dpi입니다. [{c.chunk_id}]\n"
        f"{b} 복사 해상도는 1200 × 1800dpi입니다. [{c.chunk_id}]"
    )
    assert module._claims_are_grounded(correct, [a, b], [c])
    assert not module._claims_are_grounded(swapped, [a, b], [c])


def test_spaced_slash_model_lists_keep_trailing_nozzle_values():
    a, b = "DCP-T530DW", "MFC-T930DW"
    c = chunk("MAN-INKJET-CVT830#p456#01")
    c.applicable_models = [a, b]
    c.text = (
        "프린트 헤드 › 컬러: 피에조, 70 노즐 x 3 포함 "
        "(DCP-T530DW/DCP-T535DW/ DCP-T536DW) "
        "피에조, 210 노즐 x 3 포함 "
        "(DCP-T730DW/DCP-T735DW/DCP-T830DW/DCP-T835DW/MFC-T930DW/ MFC-T935DW)"
    )
    assert module._claims_are_grounded(
        f"{a}의 컬러 프린트 헤드는 70 노즐 x 3입니다. [{c.chunk_id}]", [a], [c],
    )
    assert module._claims_are_grounded(
        f"{b}의 컬러 프린트 헤드는 210 노즐 x 3입니다. [{c.chunk_id}]", [b], [c],
    )
    assert not module._claims_are_grounded(
        f"{a}의 컬러 프린트 헤드는 210 노즐 x 3입니다. [{c.chunk_id}]", [a], [c],
    )


def test_count_product_difference_uses_requested_models_and_blocks_swaps():
    a, b, same_group = "DCP-T530DW", "DCP-T830DW", "MFC-T930DW"
    c = chunk("MAN-INKJET-CVT830#p456#01")
    c.applicable_models = [a, b, same_group]
    c.text = (
        "프린트 헤드 › 흑백: 피에조, 210 노즐 x 1 포함\n"
        "프린트 헤드 › 컬러: 피에조, 70 노즐 x 3 포함 "
        "(DCP-T530DW/DCP-T535DW/ DCP-T536DW) "
        "피에조, 210 노즐 x 3 포함 "
        "(DCP-T730DW/DCP-T735DW/DCP-T830DW/MFC-T930DW)"
    )
    correct = (
        f"{a} 컬러 노즐 70 x 3 = 210개. [{c.chunk_id}]\n"
        f"{b} 컬러 노즐 210 x 3 = 630개. [{c.chunk_id}]\n"
        f"두 모델의 컬러 노즐 수 차이는 420개. [{c.chunk_id}]"
    )
    swapped = correct.replace(f"{a} 컬러 노즐 70 x 3 = 210개", "SWAP")
    swapped = swapped.replace(f"{b} 컬러 노즐 210 x 3 = 630개", f"{b} 컬러 노즐 70 x 3 = 210개")
    swapped = swapped.replace("SWAP", f"{a} 컬러 노즐 210 x 3 = 630개")
    wrong_difference = correct.replace("차이는 420개", "차이는 419개")
    source_value_as_difference = correct.replace("차이는 420개", "차이는 210개")
    one_line = correct.replace(f". [{c.chunk_id}]\n", ", ")
    wrong_item = correct.replace(f"{b} 컬러 노즐 210 x 3 = 630개", f"{b} 흑백 노즐 210 x 3 = 630개")
    same_group_difference = (
        f"{b} 컬러 노즐 210 x 3 = 630개. [{c.chunk_id}]\n"
        f"{same_group} 컬러 노즐 210 x 3 = 630개. [{c.chunk_id}]\n"
        f"두 모델의 컬러 노즐 수 차이는 420개. [{c.chunk_id}]"
    )

    assert module._claims_are_grounded(correct, [a, b], [c])
    assert module._claims_are_grounded(one_line, [a, b], [c])
    assert not module._claims_are_grounded(swapped, [a, b], [c])
    assert not module._claims_are_grounded(wrong_difference, [a, b], [c])
    assert not module._claims_are_grounded(source_value_as_difference, [a, b], [c])
    assert not module._claims_are_grounded(wrong_item, [a, b], [c])
    assert not module._claims_are_grounded(same_group_difference, [b, same_group], [c])


def test_count_product_difference_passes_answer_pipeline(monkeypatch):
    a, b = "DCP-T530DW", "DCP-T830DW"
    c = chunk("MAN-INKJET-CVT830#p456#01")
    c.applicable_models = [a, b]
    c.text = (
        "프린트 헤드 › 컬러: 피에조, 70 노즐 x 3 포함 (DCP-T530DW) "
        "피에조, 210 노즐 x 3 포함 (DCP-T830DW)"
    )
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    calls = []

    def generation(prompt):
        calls.append(prompt)
        return module.LlmReply(
            f"{a} 컬러 노즐 70 x 3 = 210개. [{c.chunk_id}]\n"
            f"{b} 컬러 노즐 210 x 3 = 630개. [{c.chunk_id}]\n"
            f"두 모델의 컬러 노즐 수 차이는 420개. [{c.chunk_id}]",
            20, 12,
        )

    monkeypatch.setattr(module, "_call_llm", generation)
    result = module.answer(f"{a}와 {b}의 컬러 노즐 수 차이는 얼마입니까?")

    assert result.status == Status.ANSWERED
    assert result.metrics.retry_count == 0
    assert len(calls) == 1


def test_equal_values_with_spaced_slash_model_lists_are_not_overblocked():
    a, b = "DCP-T530DW", "MFC-T930DW"
    c = chunk("MAN-INKJET-CVT830#p461#06")
    c.applicable_models = [a, b]
    c.text = (
        "Resolution(해상도): 최대 1200 × 6000dpi (Windows만 해당) "
        "(DCP-T530DW/DCP-T535DW/ DCP-T536DW) "
        "최대 1200 × 6000dpi "
        "(DCP-T730DW/DCP-T735DW/DCP-T830DW/DCP-T835DW/ MFC-T930DW/MFC-T935DW)"
    )
    for model in (a, b):
        assert module._claims_are_grounded(
            f"{model}의 최대 해상도는 1200 × 6000dpi입니다. [{c.chunk_id}]",
            [model], [c],
        )


def test_footnote_model_lists_without_spec_values_do_not_trigger_row_filter():
    c = chunk("MAN-INKJET-CVT830#p60#02")
    c.applicable_models = ["DCP-T830DW", "MFC-T930DW"]
    c.text = (
        "1 MFC-T930DW/MFC-T935DW만 해당 "
        "2 DCP-T730DW/DCP-T830DW/MFC-T930DW만 해당 "
        "3 MFC-T930DW/MFC-T935DW만 해당"
    )
    assert module._numeric_text_for_model(c, "DCP-T830DW") == module._normalize_model_list_separators(c.text)


def test_common_measurement_condition_with_narrow_chunk_metadata_is_not_blocked():
    # Actual p459#03 text: the chunk metadata names T530 alone even though the
    # measurement-condition sentence has no model label in the answer.
    c = chunk("MAN-INKJET-CVT830#p459#03")
    c.applicable_models = ["DCP-T530DW"]
    c.text = (
        "(DCP-T530DW/DCP-T535DW/DCP-T536DW) 단면 인쇄, 해상도: 표준 / "
        "문서: ISO/IEC 24712 인쇄 패턴을 사용하는 경우입니다."
    )
    condition = f"문서는 ISO/IEC 24712 인쇄 패턴을 사용하는 경우입니다. [{c.chunk_id}]"

    common_text = module._numeric_text_for_model(c, "DCP-T830DW")
    assert "24712" in common_text
    assert "DCP-T530DW" not in common_text
    assert module._claims_are_grounded(condition, ["DCP-T830DW"], [c])
    # A model-specific conclusion is still rejected when this is the only cited
    # chunk and its applicability does not include the claimed model.
    assert not module._claims_are_grounded(
        f"DCP-T830DW는 ISO/IEC 24712 인쇄 패턴을 사용합니다. [{c.chunk_id}]",
        ["DCP-T830DW"], [c],
    )


def test_other_models_single_value_row_cannot_ground_unlabeled_numeric_answer():
    wrong = chunk("MAN-INKJET-CVT830#p456#04")
    wrong.applicable_models = ["DCP-T530DW"]
    wrong.chunk_type = "table_row"
    wrong.text = (
        "소비 전력 2 (DCP-T530DW, DCP-T535DW, DCP-T536DW): "
        "복사 3: 약 16W 대기 4: 약 2.5W 절전 4: 약 0.6W 전원 Off 4 5: 약 0.15W"
    )
    right = chunk("MAN-INKJET-CVT830#p456#06")
    right.applicable_models = ["DCP-T830DW", "DCP-T835DW"]
    right.chunk_type = "table_row"
    right.text = (
        "소비 전력 2 (DCP-T830DW, DCP-T835DW): "
        "복사 3: 약 16W 대기 4: 약 3.0W 절전 4: 약 0.8W 전원 Off 4 5: 약 0.10W"
    )
    model = "DCP-T830DW"
    assert module._numeric_text_for_model(wrong, model) == ""
    assert not module._claims_are_grounded(
        f"전원 Off: 약 0.15W입니다. [{wrong.chunk_id}]", [model], [wrong],
    )
    assert module._claims_are_grounded(
        f"전원 Off: 약 0.10W입니다. [{right.chunk_id}]", [model], [right],
    )


def test_common_measurement_condition_keeps_answer_without_retry(monkeypatch):
    scoped = chunk("MAN-INKJET-CVT830#p459#04")
    scoped.applicable_models = ["DCP-T830DW"]
    scoped.text = "(DCP-T830DW) ADF, 단면 인쇄, 해상도: 표준"
    condition = chunk("MAN-INKJET-CVT830#p459#03")
    condition.applicable_models = ["DCP-T530DW"]
    condition.text = (
        "(DCP-T530DW/DCP-T535DW/DCP-T536DW) 단면 인쇄, 해상도: 표준 / "
        "문서: ISO/IEC 24712 인쇄 패턴을 사용하는 경우입니다."
    )
    patch_retrieval(monkeypatch, [scoped.chunk_id, condition.chunk_id], [scoped, condition])
    answer_text = (
        f"DCP-T830DW의 ADF 단면 인쇄 해상도는 표준입니다. [{scoped.chunk_id}]\n"
        f"문서는 ISO/IEC 24712 인쇄 패턴을 사용하는 경우입니다. [{condition.chunk_id}]"
    )
    calls = []

    def llm(prompt):
        calls.append(prompt)
        return module.LlmReply(answer_text, 20, 7)

    monkeypatch.setattr(module, "_call_llm", llm)
    result = module.answer("DCP-T830DW의 ADF 단면 인쇄는 어떤 조건에서 측정합니까?")

    assert result.status == Status.ANSWERED
    assert len(calls) == 1


def test_missing_model_in_competing_value_rows_does_not_borrow_other_values():
    c = chunk("MAN-INKJET-CVT830#p460#07")
    c.applicable_models = ["DCP-T530DW", "DCP-T730DW"]
    c.text = "해상도 (DCP-T530DW): 1200 × 1800 dpi\n해상도 (DCP-T730DW): 1200 × 2400 dpi"

    assert module._numeric_text_for_model(c, "DCP-T830DW") == ""


def test_country_specific_model_lists_fall_back_to_whole_chunk_check():
    c = chunk("MAN-LASER-CVL2508#p630#04")
    c.applicable_models = ["DCP-L2640DW", "MFC-L2805DW"]
    c.text = (
        "인박스 토너 › 약 1,200페이지: (한국 제외) DCP-L2640DW/MFC-L2805DW\n"
        "인박스 토너 › 약 3,000페이지: (인도의 경우) DCP-L2640DW "
        "(한국의 경우) MFC-L2805DW"
    )
    assert module._claims_are_grounded(
        f"MFC-L2805DW 한국 인박스 토너 수명은 약 3,000페이지입니다. [{c.chunk_id}]",
        ["MFC-L2805DW"], [c],
    )


def test_country_specific_competing_rows_do_not_extend_chunk_to_unlisted_model():
    c = chunk("MAN-LASER-CVL2508#p630#04")
    c.applicable_models = ["DCP-L2640DW", "MFC-L2805DW"]
    c.text = (
        "인박스 토너 (DCP-L2640DW): 약 1,200 매\n"
        "인박스 토너 (MFC-L2805DW): (한국의 경우) 약 3,000 매"
    )

    assert module._numeric_text_for_model(c, "HL-L2464DW") == ""


def test_trailing_model_rows_without_separator_keep_values_separate():
    a, b = "HL-L2464DW", "DCP-L2640DW"
    c = chunk("MAN-LASER-CVL2508#p627#01")
    c.applicable_models = [a, b]
    c.text = f"인쇄 속도: 30 ppm ({a}) 인쇄 속도: 34 ppm ({b})"
    correct = f"{a}: 30 ppm [{c.chunk_id}]\n{b}: 34 ppm [{c.chunk_id}]"
    swapped = f"{a}: 34 ppm [{c.chunk_id}]\n{b}: 30 ppm [{c.chunk_id}]"

    assert module._claims_are_grounded(correct, [a, b], [c])
    assert not module._claims_are_grounded(swapped, [a, b], [c])


def test_thousands_separator_does_not_split_model_value():
    a, b = "HL-L2464DW", "DCP-L2640DW"
    c = chunk("MAN-LASER-CVL2508#p627#01")
    c.applicable_models = [a, b]
    c.text = f"월간 인쇄량: 1,000매 ({a}), 월간 인쇄량: 2,000매 ({b})"
    correct = f"{a}: 1,000매 [{c.chunk_id}]\n{b}: 2,000매 [{c.chunk_id}]"
    swapped = f"{a}: 2,000매 [{c.chunk_id}]\n{b}: 1,000매 [{c.chunk_id}]"

    assert module._claims_are_grounded(correct, [a, b], [c])
    assert not module._claims_are_grounded(swapped, [a, b], [c])


def test_common_numeric_row_after_model_rows_is_not_lost():
    a, b = "HL-L2464DW", "DCP-L2640DW"
    c = chunk("MAN-LASER-CVL2508#p627#01")
    c.applicable_models = [a, b]
    c.chunk_type = "table_row"
    c.text = f"인쇄 속도 ({a}): 30 ppm\n인쇄 속도 ({b}): 34 ppm\n메모리 용량: 256 MB"

    assert module._claims_are_grounded(f"{a}의 메모리 용량은 256 MB입니다. [{c.chunk_id}]", [a], [c])
    assert module._claims_are_grounded(f"{b}의 메모리 용량은 256 MB입니다. [{c.chunk_id}]", [b], [c])


def test_swapped_model_values_cannot_be_returned_as_answered(monkeypatch):
    a, b = "HL-L2464DW", "DCP-L2640DW"
    c = chunk("MAN-LASER-CVL2508#p627#01")
    c.applicable_models = [a, b]
    c.text = f"인쇄 속도 ({a}): 30 ppm\n인쇄 속도 ({b}): 34 ppm"
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    swapped = f"{a}: 34 ppm [{c.chunk_id}]\n{b}: 30 ppm [{c.chunk_id}]"
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(swapped, 20, 7))

    result = module.answer(f"{a}와 {b}의 인쇄 속도는 각각 얼마인가요?")

    assert result.status != Status.ANSWERED
    assert not result.citations


def test_standalone_abstention_label_uses_the_existing_refusal_path():
    assert module._canonical_refusal("  [보류]\n") == module.INSUFFICIENT_REPLY
    assert module._canonical_refusal(module.INSUFFICIENT_REPLY) == module.INSUFFICIENT_REPLY
    for text in ("메뉴에 [보류]가 표시됩니다.", "[보류]\n다른 요청에는 근거가 있습니다. [MAN-EXAMPLE#p1#01]"):
        assert module._canonical_refusal(text) == text


def test_natural_language_insufficient_message_is_not_the_output_contract(monkeypatch):
    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(module.INSUFFICIENT_MARKER, 20, 7),
    )

    result = module.answer("MFC-L2805DW의 누적 국내 판매량은 몇 대입니까?")

    assert result.status == Status.INSUFFICIENT_EVIDENCE
    assert result.citations == []


def test_applied_models_excludes_models_not_requested(monkeypatch):
    c = chunk()
    c.applicable_models = ["MFC-L2885DW", "DCP-L2640DW"]
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(f"MFC-L2885DW는 2.7인치입니다. [{c.chunk_id}]", 20, 7),
    )

    result = module.answer("MFC-L2885DW LCD 크기는?")

    assert result.status == Status.ANSWERED
    assert result.applied_models == ["MFC-L2885DW"]


def test_get_chunks_error_does_not_call_llm(monkeypatch):
    from src.retrieval import base

    c = chunk()
    monkeypatch.setattr(base, "retrieve", lambda *a, **k: retrieval([c.chunk_id]))
    monkeypatch.setattr(base, "get_chunks", lambda got: (_ for _ in ()).throw(RetrievalError("mismatch")))
    monkeypatch.setattr(module, "_call_llm", lambda prompt: pytest.fail("LLM must not run"))

    result = module.answer("MFC-L2885DW LCD 크기는?")

    assert result.status == Status.RETRIEVAL_ERROR
    assert result.failed_stage == "retrieval"


def test_c_rerank_usage_is_added_to_generation_usage(monkeypatch):
    from src.retrieval import base
    from src.retrieval.rerank import LlmUsage

    c = chunk()
    outcome = base.SearchOutcome(
        result=retrieval([c.chunk_id]),
        llm_usage=LlmUsage(input_tokens=30, output_tokens=4, calls=1),
    )
    monkeypatch.setattr(base, "retrieve_detailed", lambda *a, **k: outcome)
    patch_chunk_index(monkeypatch, [c])
    monkeypatch.setattr(
        module,
        "_call_llm",
        lambda prompt: module.LlmReply(f"2.7인치입니다. [{c.chunk_id}]", 20, 7),
    )

    result = module.answer("MFC-L2885DW LCD 크기는?", config="C_rerank")

    assert result.status == Status.ANSWERED
    assert result.metrics.input_tokens == 50
    assert result.metrics.output_tokens == 11


@pytest.mark.parametrize(
    ("failure", "expected_status"),
    [
        (GenerationError("generation failed"), Status.GENERATION_ERROR),
        (TimeoutError("generation timed out"), Status.TIMEOUT),
    ],
)
def test_c_rerank_usage_is_preserved_when_initial_generation_fails(
    monkeypatch, failure, expected_status
):
    from src.retrieval import base
    from src.retrieval.rerank import LlmUsage

    c = chunk()
    outcome = base.SearchOutcome(
        result=retrieval([c.chunk_id]),
        llm_usage=LlmUsage(input_tokens=500, output_tokens=40, calls=1),
    )
    monkeypatch.setattr(base, "retrieve_detailed", lambda *a, **k: outcome)
    patch_chunk_index(monkeypatch, [c])
    monkeypatch.setattr(module, "_call_llm", lambda prompt: (_ for _ in ()).throw(failure))

    result = module.answer("MFC-L2885DW LCD 크기는?", config="C_rerank")

    assert result.status == expected_status
    assert result.metrics.input_tokens == 500
    assert result.metrics.output_tokens == 40


def test_c_rerank_usage_is_preserved_when_context_loading_fails(monkeypatch):
    from src.retrieval import base
    from src.retrieval.rerank import LlmUsage

    c = chunk()
    outcome = base.SearchOutcome(
        result=retrieval([c.chunk_id]),
        llm_usage=LlmUsage(input_tokens=500, output_tokens=40, calls=1),
    )
    monkeypatch.setattr(base, "retrieve_detailed", lambda *a, **k: outcome)
    monkeypatch.setattr(
        base,
        "get_chunks",
        lambda got: (_ for _ in ()).throw(RetrievalError("context failed")),
    )
    monkeypatch.setattr(module, "_call_llm", lambda prompt: pytest.fail("LLM must not run"))

    result = module.answer("MFC-L2885DW LCD 크기는?", config="C_rerank")

    assert result.status == Status.RETRIEVAL_ERROR
    assert result.metrics.input_tokens == 500
    assert result.metrics.output_tokens == 40


def test_c_rerank_and_empty_answer_usage_survive_retry_failure(monkeypatch):
    from src.retrieval import base
    from src.retrieval.rerank import LlmUsage

    c = chunk()
    outcome = base.SearchOutcome(
        result=retrieval([c.chunk_id]),
        llm_usage=LlmUsage(input_tokens=500, output_tokens=40, calls=1),
    )
    monkeypatch.setattr(base, "retrieve_detailed", lambda *a, **k: outcome)
    patch_chunk_index(monkeypatch, [c])
    calls = 0

    def call(prompt):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise module.IncompleteGenerationError(
                "empty", finish_reason="length", input_tokens=30, output_tokens=2000
            )
        raise GenerationError("retry failed")

    monkeypatch.setattr(module, "_call_llm", call)

    result = module.answer("MFC-L2885DW LCD 크기는?", config="C_rerank")

    assert result.status == Status.GENERATION_ERROR
    assert result.metrics.retry_count == 1
    assert result.metrics.input_tokens == 530
    assert result.metrics.output_tokens == 2040


def test_out_of_scope_skips_retrieval(monkeypatch):
    from src.retrieval import base

    monkeypatch.setattr(base, "retrieve", lambda *a, **k: pytest.fail("retrieve must not run"))
    result = module.answer("MFC-T935DW 팩스 설정 방법은?")
    assert result.status == Status.OUT_OF_SCOPE
    assert "MFC-T935DW" in result.answer


def test_temperature_is_not_sent():
    captured = {}

    class Completions:
        def create(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="답변"))],
                usage=SimpleNamespace(prompt_tokens=3, completion_tokens=2),
            )

    client = SimpleNamespace(chat=SimpleNamespace(completions=Completions()))
    reply = module._call_llm("prompt", client)
    assert "temperature" not in captured
    assert reply.input_tokens == 3
    assert reply.output_tokens == 2


def test_both_models_common_conclusion_grounding():
    """'두 모델 모두 ~' 공통 결론: 근거가 두 모델 모두에 적용되면 인정, 네트워크 지원은 모델별 직접 근거 없으면 거부 (예외 없이)."""
    from src.common.schemas import Chunk
    from src.generation.answer import _claims_are_grounded

    def chunk(cid, text, models):
        return Chunk(chunk_id=cid, document_id="MAN-LASER-CVL2508", title="t", source_url="u", section="부록 > 사양",
                     pdf_page=627, printed_page=None, text=text, applicable_models=models, chunk_type="table_row",
                     version="test", collected_at="2026-11-23")

    speed = chunk("MAN-LASER-CVL2508#p627#09", "인쇄 속도 (DCP-L2640DW, MFC-L2805DW): 분당 최대 34페이지(A4 크기)",
                  ["DCP-L2640DW", "MFC-L2805DW"])
    ok = "네, 두 모델 모두 인쇄 속도는 A4 기준 분당 최대 34페이지입니다. [MAN-LASER-CVL2508#p627#09]"
    assert _claims_are_grounded(ok, ["DCP-L2640DW", "MFC-L2805DW"], [speed])
    proto = chunk("MAN-LASER-CVL2508#p628#03", "지원되는 프로토콜은 모델에 따라 다릅니다. Ethernet (이더넷) 10Base-T/100Base-TX",
                  ["HL-L2464DW", "MFC-L2805DW"])
    bad = "두 모델 모두 유선 LAN을 지원합니다. [MAN-LASER-CVL2508#p628#03]"
    assert not _claims_are_grounded(bad, ["HL-L2464DW", "MFC-L2805DW"], [proto])
    one = chunk("MAN-LASER-CVL2508#p622#02", "메모리 용량 › 표준 (HL-L2464DW): 128 MB", ["HL-L2464DW"])
    assert not _claims_are_grounded("두 모델 모두 128 MB입니다. [MAN-LASER-CVL2508#p622#02]", ["HL-L2464DW", "MFC-L2805DW"], [one])


def test_heading_lines_do_not_need_citation_but_facts_do():
    from src.generation.answer import _is_heading_line

    ms = ["DCP-T830DW"]
    assert _is_heading_line("**SSID를 선택해 연결**", ms)
    assert _is_heading_line("### 방법 1", ms) is False  # 숫자가 있으면 제목으로 보지 않는다
    assert _is_heading_line("다음 중 하나를 수행하세요:", ms)
    assert not _is_heading_line("**DCP-T830DW는 잉크젯입니다**", ms)  # 모델 코드 = 사실 주장
    assert not _is_heading_line("**최대 920 W**", ms)  # 숫자 = 사실 주장
    assert not _is_heading_line("용지를 넣고 시작 버튼을 누릅니다.", ms)  # 일반 문장


def test_grounded_subset_drops_only_unsupported_lines():
    from src.common.schemas import Chunk
    from src.generation.answer import _grounded_subset

    c = Chunk(chunk_id="MAN-LASER-CVL2508#p622#06", document_id="MAN-LASER-CVL2508", title="t", source_url="u",
              section="부록 > 사양", pdf_page=622, text="전원: 220 V~240 V AC 50/60 Hz\n소비 전력 (평균) › 피크: 약 920 W",
              applicable_models=["MFC-L2805DW"], chunk_type="table_row", version="test", collected_at="2026-11-23")
    good = "MFC-L2805DW의 피크 소비 전력은 약 920 W입니다. [MAN-LASER-CVL2508#p622#06]"
    bad = "MFC-L2805DW의 대기 전력은 약 7 W입니다. [MAN-LASER-CVL2508#p622#06]"
    ms = ["MFC-L2805DW"]
    # 절반만 근거 통과: 0.5 기준이면 근거 있는 줄만 남기고, 0.8 기준이면 부분 답변을 만들지 않는다
    assert _grounded_subset(f"{good}\n{bad}", ms, [c], 0.5) == good
    assert _grounded_subset(f"{good}\n{bad}", ms, [c], 0.8) is None
    assert _grounded_subset(good, ms, [c], 0.5) is None  # 이미 전부 통과하면 부분 답변이 아니다
    assert _grounded_subset(bad, ms, [c], 0.5) is None  # 남는 줄이 없으면 만들지 않는다


# --- 빈 답변·빈 질문: 500 대신 재생성 1회 → 보류 (fix/empty-answer-abstain) ---


def _empty(input_tokens=30, output_tokens=2000, finish_reason="length"):
    return module.IncompleteGenerationError(
        f"LLM이 빈 답변을 반환했습니다 (finish_reason={finish_reason})",
        finish_reason=finish_reason, input_tokens=input_tokens, output_tokens=output_tokens,
    )


def _fake_client(content, finish_reason="length", prompt_tokens=30, completion_tokens=2000):
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content), finish_reason=finish_reason)],
        usage=SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens),
    )
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: response)))


@pytest.mark.parametrize("content", [None, "", "  \n "])
def test_call_llm_empty_content_keeps_finish_reason_and_real_usage(content):
    with pytest.raises(module.IncompleteGenerationError) as exc:
        module._call_llm("프롬프트", client=_fake_client(content))
    assert isinstance(exc.value, GenerationError)  # 기존 GenerationError 처리 경로와 호환
    assert exc.value.finish_reason == "length"
    assert exc.value.input_tokens == 30
    assert exc.value.output_tokens == 2000


def test_empty_answer_is_regenerated_once_with_concise_instruction(monkeypatch):
    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    prompts = []

    def call(prompt):
        prompts.append(prompt)
        if len(prompts) == 1:
            raise _empty()
        return module.LlmReply(f"2.7인치입니다. [{c.chunk_id}]", 25, 9)

    monkeypatch.setattr(module, "_call_llm", call)

    result = module.answer("MFC-L2885DW LCD 크기는?")

    assert result.status == Status.ANSWERED
    assert len(prompts) == 2
    assert module.EMPTY_RETRY_INSTRUCTION in prompts[1]
    assert module.EMPTY_RETRY_INSTRUCTION not in prompts[0]
    assert result.metrics.retry_count == 1
    assert result.metrics.input_tokens == 55  # 빈 답 호출 토큰도 실측대로 합산
    assert result.metrics.output_tokens == 2009


def test_empty_answer_twice_becomes_abstainable_incomplete(monkeypatch):
    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    calls = []

    def call(prompt):
        calls.append(prompt)
        raise _empty()

    monkeypatch.setattr(module, "_call_llm", call)

    result = module.answer("MFC-L2885DW LCD 크기는?")

    assert len(calls) == 2  # 재생성은 1회만
    assert result.status == Status.GENERATION_ERROR
    assert result.error.startswith(module.GENERATION_INCOMPLETE_PREFIX)
    assert "finish_reason=length" in result.error
    assert module.is_abstainable_failure(result)
    assert not module.is_grounding_failure(result)
    assert result.citations == []
    assert result.metrics.retry_count == 1
    assert result.metrics.input_tokens == 60
    assert result.metrics.output_tokens == 4000


def test_empty_answer_retry_is_skipped_when_time_budget_is_low(monkeypatch):
    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    calls = []

    def call(prompt):
        calls.append(prompt)
        raise _empty()

    clock = iter([0.0, module.GROUNDING_RETRY_START_DEADLINE_S, 25.1, 25.2])
    monkeypatch.setattr(module, "_call_llm", call)
    monkeypatch.setattr(module.time, "perf_counter", lambda: next(clock))

    result = module.answer("MFC-L2885DW LCD 크기는?")

    assert len(calls) == 1
    assert result.metrics.retry_count == 0
    assert module.is_abstainable_failure(result)
    assert result.metrics.output_tokens == 2000


def test_empty_answer_retry_can_still_abstain_with_marker(monkeypatch):
    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    replies = iter([_empty(), module.LlmReply(module.INSUFFICIENT_MARKER, 25, 3)])

    def call(prompt):
        item = next(replies)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(module, "_call_llm", call)

    result = module.answer("MFC-L2885DW 가격은?")

    assert result.status == Status.INSUFFICIENT_EVIDENCE
    assert result.metrics.input_tokens == 55


def _power_chunk():
    from src.common.schemas import Chunk

    return Chunk(chunk_id="MAN-LASER-CVL2508#p622#06", document_id="MAN-LASER-CVL2508", title="t", source_url="u",
                 section="부록 > 사양", pdf_page=622,
                 text="전원: 220 V~240 V AC 50/60 Hz\n소비 전력 (평균) › 피크: 약 920 W",
                 applicable_models=["MFC-L2805DW"], chunk_type="table_row", version="test",
                 collected_at="2026-11-23")


def test_empty_correction_falls_back_to_grounded_lines_of_first_answer(monkeypatch):
    c = _power_chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    good = f"MFC-L2805DW의 피크 소비 전력은 약 920 W입니다. [{c.chunk_id}]"
    bad = f"MFC-L2805DW의 대기 전력은 약 7 W입니다. [{c.chunk_id}]"
    replies = iter([module.LlmReply(f"{good}\n{bad}", 20, 7), _empty(input_tokens=40, output_tokens=2000)])

    def call(prompt):
        item = next(replies)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(module, "_call_llm", call)

    result = module.answer("MFC-L2805DW의 피크 소비 전력은?")

    assert result.status == Status.ANSWERED
    assert result.answer == good
    assert result.metrics.retry_count == 1
    assert result.metrics.input_tokens == 60
    assert result.metrics.output_tokens == 2007


@pytest.mark.parametrize(("question", "kept"), [
    ("MFC-L2805DW의 피크 소비 전력과 대기 전력을 알려 주세요.", True),
    ("MFC-L2805DW의 대기 전력과 월 전기 요금을 알려 주세요.", False),
    ("MFC-L2805DW의 절전 소비 전력과 대기 전력을 알려 주세요.", False),
    ("MFC-L2805DW의 저온 조건에서 피크 소비 전력과 대기 전력을 알려 주세요.", False),
    ("MFC-L2885DW의 피크 소비 전력과 대기 전력을 알려 주세요.", False),
])
def test_prose_refusal_only_restores_requested_scalar(monkeypatch, question, kept):
    c = _power_chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setitem(module.GENERATION, "day4_integration", True)
    good = f"MFC-L2805DW의 피크 소비 전력은 약 920 W입니다. [{c.chunk_id}]"
    bad = f"MFC-L2805DW의 대기 전력은 약 7 W입니다. [{c.chunk_id}]"
    replies = iter([module.LlmReply(f"{good}\n{bad}", 20, 7),
                    module.LlmReply("제공된 자료에서는 확인할 수 없습니다.", 10, 5)])
    monkeypatch.setattr(module, "_call_llm", lambda prompt: next(replies))
    result = module.answer(question)
    assert result.status == (Status.ANSWERED if kept else Status.INSUFFICIENT_EVIDENCE)
    assert [citation.chunk_id for citation in result.citations] == ([c.chunk_id] if kept else [])
    if kept:
        assert result.answer == good
    assert result.metrics.retry_count == 1


@pytest.mark.parametrize("rows", [
    "대기 소비 전력: 약 920 W\n피크 소비 전력: 약 700 W",  # right number, different row
    "피크 소비 전력: 약 920 kW",  # different unit
    "피크 소비 전력: 약 920 W\n피크 소비 전력: 약 900 W",  # conflicting conditions
    "피크 소비 전력(MFC-L2885DW): 약 920 W",  # wrong explicit model
])
def test_refusal_recovery_requires_one_matching_model_measurement_and_mode(rows):
    c = _power_chunk()
    c.text = rows
    claim = f"MFC-L2805DW의 피크 소비 전력은 약 920 W입니다. [{c.chunk_id}]"
    question = "MFC-L2805DW의 피크 소비 전력과 대기 전력을 알려 주세요."
    assert not module._requested_scalar_subset(question, claim, ["MFC-L2805DW"], [c])


def test_empty_correction_without_grounded_lines_is_grounding_failure(monkeypatch):
    c = _power_chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    bad = f"MFC-L2805DW의 대기 전력은 약 7 W입니다. [{c.chunk_id}]"
    replies = iter([module.LlmReply(bad, 20, 7), _empty()])

    def call(prompt):
        item = next(replies)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(module, "_call_llm", call)

    result = module.answer("MFC-L2805DW의 대기 전력은?")

    assert module.is_grounding_failure(result)
    assert module.is_abstainable_failure(result)
    assert result.metrics.input_tokens == 50
    assert result.metrics.output_tokens == 2007


@pytest.mark.parametrize("question", ["", "   ", "\n\t "])
def test_blank_question_abstains_without_search_or_llm(monkeypatch, question):
    from src.retrieval import base

    def boom(*args, **kwargs):
        raise AssertionError("빈 질문에서 검색·LLM을 부르면 안 된다")

    monkeypatch.setattr(base, "retrieve", boom)
    monkeypatch.setattr(module, "_call_llm", boom)

    result = module.answer(question)

    assert result.status == Status.INSUFFICIENT_EVIDENCE
    assert result.retrieved_chunk_ids == []
    assert result.metrics.input_tokens == 0


def test_other_llm_failures_are_not_abstainable(monkeypatch):
    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    monkeypatch.setattr(module, "_call_llm",
                        lambda prompt: (_ for _ in ()).throw(GenerationError("LLM 호출 실패: RateLimitError")))

    result = module.answer("MFC-L2885DW LCD 크기는?")

    assert result.status == Status.GENERATION_ERROR
    assert not module.is_abstainable_failure(result)  # Runner 재시도 대상인 500으로 남는다


def test_provider_429_status_and_request_id_reach_safe_server_record(monkeypatch):
    from src.ops import request_log

    class RateLimitError(Exception):
        status_code = 429
        request_id = "req-rate-limit-123"

    class Completions:
        def create(self, **kwargs):
            raise RateLimitError("private response body and API key")

    c = chunk()
    patch_retrieval(monkeypatch, [c.chunk_id], [c])
    client = SimpleNamespace(chat=SimpleNamespace(completions=Completions()))
    monkeypatch.setattr(module, "_client", lambda: client)

    result = module.answer("MFC-L2885DW LCD 크기는?")
    record = request_log.build_record(
        question="MFC-L2885DW LCD 크기는?", request_id="runner-1", commit="test",
        http_status=500, result=result, grounding_failure=False, latency_ms=1,
    )

    assert result.status == Status.GENERATION_ERROR
    assert not module.is_abstainable_failure(result)
    assert "RateLimitError" in record["error"]
    assert "status_code=429" in record["error"]
    assert "provider_request_id=req-rate-limit-123" in record["error"]
    assert "private response body" not in record["error"]
    assert "API key" not in record["error"]


def test_provider_request_id_with_control_character_is_not_logged():
    class RateLimitError(Exception):
        status_code = 429
        request_id = "req-safe\nsecret-value"

    context = module._provider_error_context(RateLimitError("private response body"))

    assert context == " (status_code=429)"
