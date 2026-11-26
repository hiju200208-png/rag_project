"""Synthetic checks only; no submitted questions, answer keys or manual excerpts."""
from types import SimpleNamespace as NS

import pytest

from src.retrieval import scoped_evidence as se

MODEL = "MFC-L2885DW"
OTHER = "MFC-L2805DW"


@pytest.mark.parametrize(("question", "expected"), [
    ("급지 장치를 교체했는데 오류가 계속 표시됩니다.", "completed"),
    ("급지 장치를 교체할 예정입니다. 교체 후에는 어떻게 하나요?", "planned"),
    ("아직 급지 장치를 교체하지 않았습니다.", "not_done"),
    ("급지 장치를 교체했는지 모릅니다.", "unknown"),
    ("급지 장치를 교체한 뒤 초기화할 예정입니다.", "unknown"),
    ("교체했다고 들었지만 실제 여부를 모릅니다.", "unknown"),
    ("급지 장치 교체 및 초기화 중 무엇이 필요합니까?", "unknown"),
])
def test_replacement_state_is_only_a_stated_premise(question, expected):
    assert se.replacement_state(question) == expected
    assert (se._completed_operation(question) == "교체") == (expected == "completed")


def chunk(cid, text, section="일반", kind="text", models=None, page=1, doc="synthetic"):
    return NS(chunk_id=cid, text=text, section=section, chunk_type=kind,
              applicable_models=[MODEL] if models is None else models,
              document_type="pdf", document_id=doc, pdf_page=page, pdf_page_end=None)


def ids(cs):
    return [c.chunk_id for c in cs]


def render(cs):
    return "\n".join(c.chunk_id + ":" + c.text for c in cs)


def test_linked_continuation_requires_model_source_link_and_budget():
    question = f"{MODEL} 배율과 스캔 해상도는 어떻게 설정하나요?"
    anchor = chunk("a", "배율은 조작 화면에서 설정합니다.", section="스캔 설정", page=5)
    unrelated = chunk("x", "스캔 해상도는 스캔 메뉴에서 설정합니다.", section="인쇄 설정", page=6)
    other = chunk("b", unrelated.text, section="스캔 설정", page=6, models=[OTHER])
    exact = chunk("c", unrelated.text, section="스캔 설정", page=6)
    baseline = [anchor]
    ranked = [anchor, unrelated, other, exact]
    assert se.add_linked_continuation(question, [MODEL], ranked, baseline,
                                      render=render, budget=1) is baseline
    assert se.add_linked_continuation(question, [MODEL], ranked, baseline,
                                      render=render, budget=500) == [anchor, exact]


@pytest.mark.parametrize(("query", "kind"), [
    ("용지함에 종이를 넣을 때 인쇄면 방향은?", "tray_orientation"),
    ("수동 급지 슬롯의 인쇄면 방향은?", None),
    ("용지함과 다용도 용지함의 인쇄면 차이는?", None),
    ("용지함에 봉투 인쇄면 방향은?", None),
    ("용지함에 인화지 인쇄면 방향은?", None),
    ("2번 용지함의 인쇄면 방향은?", None),
    ("원격 비활성화 코드 변경 방법은?", "code_change"),
    ("원격 액세스 코드 변경 방법은?", None),
    ("송수화기 대신 누르는 버튼은?", "table_reference"),
    ("송수화기를 들 때 어떤 버튼을 누르나요?", "table_reference"),
    ("송수화기와 팩스 톤에서 각각 어떤 버튼을 누르나요?", None),
    ("급지 장치 오류 원인과 조작 절차는?", "cause_procedure"),
])
def test_explicit_scope(query, kind):
    assert se.classify(query) == kind


def test_tray_requires_correct_section_and_model():
    q = "일반 용지함의 인쇄면 방향은?"
    correct = chunk("a", "인쇄면이 한 방향을 향하도록 적재.", "용지 적재 > 용지함에 낱장 용지 또는 Photo 2L 용지 넣기")
    wrong = chunk("b", "인쇄면 방향 안내.", "용지 적재 > 수동 공급 슬롯에 용지 적재")
    other = chunk("c", correct.text, correct.section, models=[OTHER])
    photo = chunk("photo", correct.text, "용지함에 인화지 넣기")
    tray2 = chunk("tray2", correct.text, "용지함 2에 낱장 용지 넣기")
    assert ids(se.required(q, MODEL, [wrong], [wrong, correct, other, photo, tray2])) == ["a"]
    duplicate = chunk("d", correct.text, correct.section)
    assert not se.required(q, MODEL, [wrong], [wrong, correct, duplicate])


def test_code_change_keeps_format_and_complete_steps():
    q = "원격 비활성화 코드의 형식과 변경 방법은?"
    section = "설정 > 원격 코드 변경"
    info = chunk("a", "원격 코드의 문자 구성 안내.", section)
    step = chunk("b", "1. 가상 메뉴를 선택. 2. 새 비활성화 코드를 입력.", section + " › 모델별 절차", "procedure")
    wrong = chunk("c", "1. 가상 작업.", "설정 > 원격 액세스 코드 변경", "procedure")
    assert ids(se.required(q, MODEL, [wrong], [wrong, info, step])) == ["a", "b"]
    assert not se.required(q, MODEL, [wrong], [wrong, step])
    step.text = "2. 가상 값을 입력."
    assert not se.required(q, MODEL, [wrong], [wrong, info, step])


def test_table_uses_immediate_model_row_not_following_table():
    q = "송수화기를 들 때 어떤 버튼을 누르나요?"
    scope = [MODEL, OTHER]
    def row(n, text, **kw):
        return chunk(f"synthetic#p1#{n:02d}", text, **kw)
    anchor = row(1, "수동 모드에서 송수화기 사용 시 테이블의 버튼을 선택.", models=scope)
    wrong_model = row(2, "송수화기를 드는 다른 방법: 가상 조작 X", kind="table_row", models=[OTHER])
    right = row(3, "송수화기를 드는 다른 방법: 가상 조작 A", kind="table_row")
    boundary = row(4, "팩스 톤일 때 테이블의 버튼을 선택.", models=scope)
    later = row(5, "팩스를 수신하려면: 가상 조작 B", kind="table_row")
    pool = [anchor, wrong_model, right, boundary, later]
    assert ids(se.required(q, MODEL, [anchor, boundary], pool)) == ids([anchor, right])
    assert not se.required(q, MODEL, [anchor], [anchor, wrong_model, boundary, later])
    assert not se.required(q, MODEL, [anchor], [anchor, right])
    assert not se.required("외부 TAD에서 " + q, MODEL, [anchor], pool)
    right.text = "팩스를 수신하려면: 가상 조작 B"
    assert not se.required(q, MODEL, [anchor], pool)
    right.text = "송수화기를 드는 다른 방법: 가상 조작 A"
    right.applicable_models = scope
    assert not se.required(q, MODEL, [anchor], pool)


def test_related_heading_requires_literal_source_link(monkeypatch):
    monkeypatch.setattr(se, "tokenize", lambda s: s.split())
    q = "급지 장치 오류 원인과 조작 절차는?"
    anchor = chunk("a", "오류 원인: 가상 문제. 관련 정보: 급지 장치 조작", kind="table_row")
    procedure = chunk("b", "1. 가상 조작. 2. 가상 확인.", "유지보수 > 급지 장치 조작", "procedure", page=3)
    unrelated = chunk("c", procedure.text, procedure.section, "procedure", page=3, doc="unrelated")
    assert ids(se.required(q, MODEL, [anchor], [anchor, procedure, unrelated])) == ["a", "b"]
    assert not se.required(q, MODEL, [anchor], [anchor, unrelated])
    anchor.text = "오류 원인: 가상 문제."
    assert not se.required(q, MODEL, [anchor], [anchor, procedure])


def test_direct_sources_and_byte_budget():
    ranked = [chunk(f"b{i:02}", "가상 설명 " * 50) for i in range(20)]
    ranked[4].section = "수동 공급 슬롯에 용지 넣기"
    target = chunk("target", "인쇄면이 한 방향을 향하도록 적재.", "용지함에 낱장 용지 넣기")
    original = tuple(ranked)
    question = "용지함에 종이를 넣을 때 인쇄면 방향은?"
    chosen = se.pack((target,), ranked, ranked[:5], limit=5, render=render, question=question)
    assert tuple(ranked) == original
    assert "target" not in ids(ranked)
    assert "target" in ids(chosen)
    assert len(chosen) <= 5
    assert len(render(chosen).encode()) <= len(render(ranked[:5]).encode())
    assert ids(chosen) == [c.chunk_id for c in ranked if c in chosen] + ["target"]
    assert not se.pack((target,), ranked, [chunk("b00", "")], limit=5, render=render, question=question)
    assert not se.pack(tuple(chunk(f"external{i}", "가상") for i in range(4)),
                       ranked, ranked[:5], limit=5, render=render, question=question)
    assert not se.pack((ranked[0],), ranked, ranked[:5], limit=5, render=render, question=question)


def test_integration_flag_and_invalid_pin(monkeypatch):
    from src.common import config
    from src.generation import integration

    q = MODEL + "의 용지함 인쇄면 방향은?"
    target = chunk("target", "인쇄면이 한 방향을 향하도록 적재.", "용지함에 낱장 용지 넣기")
    baseline = [chunk(f"b{i}", "가상 설명 " * 50) for i in range(5)]
    baseline[4].section = "수동 공급 슬롯에 용지 넣기"
    ranked = baseline[:]
    bundle = NS(lookup={c.chunk_id: c for c in (*ranked, target)}, fingerprint="synthetic")
    monkeypatch.setattr(integration, "analyze", lambda _: NS(
        requested_models=(MODEL,), unresolved_mentions={}, compared_families=(),
        fallback_required=True, fallback_reasons=("no_intent_matched",), relation_types=()))
    monkeypatch.setattr(integration, "context_requirements", lambda _: ())
    monkeypatch.setitem(config.GENERATION, "day4_integration", True)
    monkeypatch.setitem(config.GENERATION, "day4_compound_context", False)
    monkeypatch.setitem(config.GENERATION, "verified_context_records", "synthetic")
    monkeypatch.setattr(integration, "load_bundle", lambda: bundle)
    monkeypatch.setitem(config.GENERATION, "day4_scoped_context", False)
    assert integration.select(q, ranked, baseline, limit=5, render=render, models=[MODEL]).chunks == tuple(baseline)
    monkeypatch.setitem(config.GENERATION, "day4_scoped_context", True)
    result = integration.select(q, ranked, baseline, limit=5, render=render, models=[MODEL])
    assert result.policy == "scoped_original"
    assert result.protected_ids == ("target",)
    assert "target" not in ids(ranked) and "target" in ids(result.chunks)
    def invalid():
        raise ValueError("pin mismatch")
    monkeypatch.setattr(integration, "load_bundle", invalid)
    with pytest.raises(ValueError, match="pin mismatch"):
        integration.select(q, ranked, baseline, limit=5, render=render, models=[MODEL])


def test_historical_replacement_is_not_requested_action(monkeypatch):
    monkeypatch.setattr(se, "tokenize", lambda s: s.split())
    q = "급지 장치 교체했는데 오류 원인과 조작 절차는?"
    anchor = chunk("a", "오류 원인: 가상 문제. 관련 정보: 급지 장치 교체\n"
                   "급지 장치 교체한 후에도 오류가 표시되는 경우 초기화. 관련 정보: 급지 장치 초기화",
                   kind="table_row")
    replace = chunk("b", "1. 가상 교체.", "유지보수 > 급지 장치 교체", "procedure", page=2)
    reset = chunk("c", "1. 가상 조작.", "유지보수 > 급지 장치 초기화", "procedure", page=3)
    assert ids(se.required(q, MODEL, [anchor], [anchor, replace, reset])) == ["a", "c"]


def test_condition_cannot_leak_across_references(monkeypatch):
    monkeypatch.setattr(se, "tokenize", lambda s: s.split())
    q = "급지 장치 교체했는데 오류 원인과 조작 절차는?"
    anchor = chunk("a", "교체한 후에도 오류가 발생. 관련 정보: 다른 장치 확인\n"
                   "급지 장치 오류 원인: 초기화 필요. 관련 정보: 급지 장치 초기화",
                   kind="table_row")
    reset = chunk("c", "1. 가상 조작.", "유지보수 > 급지 장치 초기화", "procedure", page=3)
    assert not se.required(q, MODEL, [anchor], [anchor, reset])


def test_separate_safety_prerequisite_is_preserved(monkeypatch):
    monkeypatch.setattr(se, "tokenize", lambda s: s.split())
    q = "급지 장치 교체했는데 오류 원인과 조작 절차는?"
    anchor = chunk("a", "급지 장치 교체한 후에도 오류가 표시되는 경우 초기화. 관련 정보: 급지 장치 초기화",
                   kind="table_row")
    heading = "유지보수 > 급지 장치 초기화"
    guard = chunk("b", "교체하지 않을 경우 초기화하지 마십시오.", heading, page=3)
    reset = chunk("c", "1. 가상 조작.", heading, "procedure", page=3)
    assert ids(se.required(q, MODEL, [anchor], [anchor, guard, reset])) == ["a", "b", "c"]
    assert not se.required("급지 장치 오류 원인과 초기화 절차는?", MODEL, [anchor], [anchor, guard, reset])


def test_telemetry_separates_direct_sources_from_hybrid():
    import hashlib
    from src.common.schemas import Chunk
    from src.retrieval import telemetry

    target = Chunk(chunk_id="synthetic#p1#01", document_id="synthetic", applicable_models=[MODEL],
                   source_url="https://example.test/manual.pdf", title="가상 설명서", pdf_page=1,
                   version="test", collected_at="2026-01-01", text="가상 안내")
    provenance = {"chunk_id": target.chunk_id, "document_id": target.document_id,
                  "pdf_page": target.pdf_page,
                  "sha256": hashlib.sha256(target.model_dump_json().encode()).hexdigest()}
    ranked = ["baseline"]
    with telemetry.capture() as trace:
        telemetry.record_context(ranked, [target], target.text, method="B_hybrid", limit=1,
                                 policy="scoped_original", direct_sources=(provenance,),
                                 structure_evidence_fingerprint="synthetic")
        assert trace.context["top20"] == ranked
        assert trace.context["chunk_ids"] == [target.chunk_id]
        assert trace.context["direct_sources"] == [provenance]
        assert trace.context["structure_evidence_fingerprint"] == "synthetic"
        with pytest.raises(ValueError, match="invalid direct source provenance"):
            telemetry.record_context(ranked, [target], target.text, method="B_hybrid", limit=1,
                                     policy="scoped_original", direct_sources=(provenance,))


def test_tad_installation_and_device_delay_are_distinct_from_diagnostics():
    q = "외부 TAD를 연결할 때 권장 벨울림 횟수와 제품의 벨울림 지연 설정이 적용되나요?"
    setup = chunk("setup", "외부 TAD 벨울림 횟수 권장 및 응답 조건 가상 안내.",
                  "팩스 > 전화 서비스 및 외부 장치 > 외부 TAD(자동 응답기)")
    connection = chunk("connect", "1. 외부 TAD를 설정합니다. 제품의 벨울림 지연 설정은 적용되지 않습니다.",
                       setup.section + " > 외부 TAD 연결", "procedure")
    fault = chunk("fault", "외부 TAD 벨울림 횟수를 조정하고 테스트하십시오.",
                  "문제 해결 > 전화 및 팩스 문제", "table_row")
    wrong = chunk("wrong", setup.text, setup.section, models=[OTHER])
    pool = [fault, connection, setup, wrong]
    assert se.classify(q) == "tad_setup"
    assert ids(se.required(q, MODEL, pool, pool)) == ["setup", "connect"]
    assert not se.required(q, MODEL, pool, [fault, setup, wrong])
    assert not se.required("외부 TAD 팩스 수신 장애 시 벨울림 횟수는?", MODEL, pool, pool)
    assert ids(se.required("외부 TAD 설치 시 권장 벨울림 횟수는?", MODEL, pool, pool)) == ["setup"]


def test_tad_swaps_only_explicit_diagnostic_scope(monkeypatch):
    monkeypatch.setattr(se, "tokenize", lambda s: s.split())
    q = "외부 TAD 설치 권장 벨울림 횟수는?"
    setup = chunk("setup", "외부 TAD 벨울림 권장 응답 조건",
                  "팩스 > 외부 TAD(자동 응답기)")
    fault = chunk("fault", "외부 TAD 벨울림 장애 안내 " * 30,
                  "문제 해결 > 전화 및 팩스 문제", "table_row")
    protected = chunk("keep", "별도의 가상 절차 " * 30, "다른 절", "procedure")
    chosen = se.pack((setup,), [fault, protected, setup], [fault, protected], limit=2, render=render, question=q)
    assert set(ids(chosen)) == {"setup", "keep"}
    mixed = q + " 그리고 다른 기능의 가상 절차는?"
    assert not se.pack((setup,), [fault, protected, setup], [fault, protected], limit=2,
                       render=render, question=mixed)
    assert not se.pack((setup,), [fault, protected, setup], [fault, protected], limit=2,
                       render=render, question=q, requirements=(NS(item="소비 전력", clause=q),))


def test_pack_preserves_existing_unique_text_and_other_requirement(monkeypatch):
    monkeypatch.setattr(se, "tokenize", lambda s: s.split())
    q = "용지함 인쇄면 방향은? 그리고 보증 기간은?"
    old = chunk("old", "용지함 인쇄면 관련 설명 " * 20)
    needed = chunk("needed", "보증 기간 안내 " * 20)
    noise = chunk("noise", "가상 무관 설명 " * 20)
    target = chunk("target", "인쇄면 방향", "용지함 낱장 용지 넣기")
    ranked = [old, needed, noise, target]
    # Lexically unrelated does not prove that a distinct source is disposable.
    assert not se.pack((target,), ranked, ranked[:3], limit=3, render=render, question=q)
    duplicate = chunk("duplicate", old.text, old.section)
    chosen = se.pack((target,), [old, needed, duplicate, target], [old, needed, duplicate],
                     limit=3, render=render, question=q)
    assert "needed" in ids(chosen) and "target" in ids(chosen)
    assert len(set(ids(chosen)) & {"old", "duplicate"}) == 1
    assert not se.pack((target,), ranked, ranked[:2], limit=2, render=render, question=q)


def test_multi_domain_and_conflicting_code_defaults_fallback():
    assert se.classify("용지함 인쇄면 방향과 원격 활성화 코드 변경 방법은?") is None
    wrong = chunk("wrong", "1. 새 원격 활성화 코드를 입력.", "원격 코드 변경", "procedure")
    q = "원격 비활성화 코드 변경 방법은?"
    assert not se.required(q, MODEL, [wrong], [wrong])
    assert not se.required("원격 활성화 코드 기본값과 변경 방법은?", MODEL, [wrong], [wrong])


def test_positive_prerequisite_is_preserved(monkeypatch):
    monkeypatch.setattr(se, "tokenize", lambda s: s.split())
    q = "급지 장치 교체했는데 오류 원인과 조작 절차는?"
    anchor = chunk("a", "급지 장치 교체한 후에도 오류가 표시되는 경우 초기화. 관련 정보: 급지 장치 초기화",
                   kind="table_row")
    heading = "유지보수 > 급지 장치 초기화"
    guard = chunk("b", "교체한 경우에만 초기화해야 합니다.", heading, page=3)
    reset = chunk("c", "1. 가상 조작.", heading, "procedure", page=3)
    assert ids(se.required(q, MODEL, [anchor], [anchor, guard, reset])) == ["a", "b", "c"]


@pytest.mark.parametrize("query", [
    "외부 자동 전화 응답기를 설치할 때 벨이 몇 번 울리면 응답하도록 설정하나요?",
    "TAD 초기 연결 시 벨 몇 번이 권장되나요?",
    "수신 오류를 예방하려고 외부 TAD를 설치할 때 벨울림 횟수는?",
])
def test_tad_setup_paraphrases(query):
    assert se.classify(query) == "tad_setup"


@pytest.mark.parametrize("query", [
    "외부 TAD 연결은 했는데 팩스 수신 장애가 생겼어요. 벨울림을 어떻게 설정하나요?",
    "외부 자동 응답기 팩스 수신 실패 해결을 위해 벨울림 횟수를 줄이나요?",
])
def test_tad_real_fault_never_promoted_to_setup(query):
    assert se.classify(query) != "tad_setup"


def test_shared_line_responder_distinguishes_setup_from_reception_failure():
    setup = "같은 전화선에 자동 응답기를 달고 벨 횟수를 설정하려고 합니다."
    assert se.classify(setup) == "tad_setup"
    assert se.classify(setup + " 그런데 팩스를 받지 못합니다.") != "tad_setup"


def test_error_block_eviction_requires_a_message_on_every_row():
    block = chunk("errors", "오류 메시지 › 원인: 조치\n[덮개 열림] › 원인: 닫기\n[용지 없음] › 원인: 보충",
                  kind="table_row")
    assert se._error_row_labels(block) == {"덮개열림", "용지없음"}
    block.text += "\n앞 행과 별개일 수 있는 주석"
    assert not se._error_row_labels(block)


def test_table_group_uses_parser_layout_and_replaces_only_wrong_operation(monkeypatch):
    monkeypatch.setattr(se, "tokenize", lambda s: s.split())
    q = "수동 모드에서 송수화기를 드는 대신 어떤 버튼을 누르나요?"
    section = "가상 수신 안내 › 수동 모드"
    def row(n, text, kind="text", models=None):
        return chunk(f"synthetic#p1#{n:02d}", text, section, kind, models)
    anchor = row(1, "수동 모드에서 송수화기 대신 테이블의 버튼을 선택.")
    anchor.applicable_models = [MODEL, OTHER]
    header = row(2, "적용 가능한 모델: 송수화기를 드는 다른 방법", "table_row", [MODEL, OTHER])
    other_model = row(3, "가상 수신 안내 › 적용 모델 B › 송수화기를 드는 다른 방법: 가상 B",
                      "table_row", [OTHER])
    right = row(4, "가상 수신 안내 › 적용 모델 A › 송수화기를 드는 다른 방법: 가상 A",
                "table_row")
    opposite = row(5, "가상 수신 안내 › 적용 모델 A › 팩스를 수신하려면: " + "가상 조작 " * 60,
                   "table_row")
    keep = chunk("keep", "다른 필수 절차", "별도 절", "procedure")
    opposite_ref = row(6, "팩스 톤을 듣고 테이블의 버튼을 선택.")
    ranked = [opposite, keep, opposite_ref,
              *[chunk(f"extra{i}", "가상 무관 안내 " * 30) for i in range(3)], anchor, right]
    group = se.required(q, MODEL, ranked, [*ranked, header, other_model])
    assert ids(group) == ids([anchor, right])
    chosen = se.pack(group, ranked, ranked[:3], limit=3, render=render, question=q)
    assert set(ids(chosen)) == set(ids([keep, anchor, right]))
    assert ranked.index(right) == 7
    assert not se.pack(group, ranked, ranked[:3], limit=3, render=render,
                       question=q + " 그리고 팩스 톤 이후의 수신 방법은?")
    opposite.text += "\n다른 조건: 별도 정보"
    assert not se.pack(group, ranked, ranked[:3], limit=3, render=render, question=q)


def test_inline_positive_prerequisite_blocks_unconfirmed_reset(monkeypatch):
    monkeypatch.setattr(se, "tokenize", lambda s: s.split())
    anchor = chunk("a", "오류 원인: 초기화 필요. 관련 정보: 급지 장치 초기화", kind="table_row")
    reset = chunk("b", "교체한 경우에만 수행해야 합니다. 1. 가상 초기화.",
                  "유지보수 > 급지 장치 초기화", "procedure", page=2)
    assert not se.required("급지 장치 오류 원인과 초기화 절차는?", MODEL, [anchor], [anchor, reset])


def test_scope_swap_never_discards_multifield_tad_or_tray_chunk(monkeypatch):
    monkeypatch.setattr(se, "tokenize", lambda s: s.split())
    q = "외부 TAD 설치 권장 벨울림 횟수는?"
    setup = chunk("setup", "외부 TAD 벨울림 권장 응답 조건", "팩스 > 외부 TAD(자동 응답기)")
    fault = chunk("fault", "외부 TAD 벨울림을 조정합니다.\n전화선 연결 조건: 가상 조건",
                  "문제 해결 > 전화 및 팩스 문제", "table_row")
    assert not se.pack((setup,), [fault, setup], [fault], limit=1, render=render, question=q)
    fault.text = "외부 TAD 벨울림을 조정하고 전화선 연결 조건을 확인합니다."
    assert not se.pack((setup,), [fault, setup], [fault], limit=1, render=render, question=q)
    q = "용지함 인쇄면 방향은?"
    target = chunk("target", "인쇄면 방향 가상 안내", "용지함 낱장 용지 넣기")
    wrong = chunk("wrong", "인쇄면 방향 안내.\n별도 조건: 가상 조건 " * 20,
                  "수동 공급 슬롯에 용지 넣기", "text")
    assert not se.pack((target,), [wrong, target], [wrong], limit=1, render=render, question=q)
    wrong.text = "1. 가상 조작 " * 20
    wrong.chunk_type = "procedure"
    assert not se.pack((target,), [wrong, target], [wrong], limit=1, render=render, question=q)


def test_mock_dispatch_distinguishes_no_call_abstention_and_error(monkeypatch):
    import importlib
    from src.common.schemas import Status
    from src.ops.replay_scoped_context import mock_dispatch
    am = importlib.import_module("src.generation.answer")
    store = NS(get_many=lambda _: [])
    monkeypatch.setattr(am, "answer", lambda *a, **kw: NS(status=Status.INSUFFICIENT_EVIDENCE))
    result = mock_dispatch("가상 질문", ["a"], store, [MODEL], 1, ["a"], ["가상"])
    assert result["status"] == "no_dispatch_abstention" and result["attempts"] == []
    monkeypatch.setattr(am, "answer", lambda *a, **kw: NS(status=Status.RETRIEVAL_ERROR))
    with pytest.raises(ValueError, match="mock production path failed"):
        mock_dispatch("가상 질문", ["a"], store, [MODEL], 1, ["a"], ["가상"])


def test_mock_dispatch_checks_exact_sdk_context(monkeypatch):
    import importlib
    from src.common import config
    from src.common.schemas import Chunk, Status
    from src.ops.replay_scoped_context import mock_dispatch
    am = importlib.import_module("src.generation.answer")
    source = Chunk(chunk_id="synthetic#p1#01", document_id="synthetic", applicable_models=[MODEL],
                   source_url="https://example.test/manual.pdf", title="가상 설명서", pdf_page=1,
                   version="test", collected_at="2026-01-01", text="가상 원문 근거")
    store = NS(get_many=lambda ids: [source for cid in ids if cid == source.chunk_id])
    monkeypatch.setitem(config.GENERATION, "day4_integration", True)

    def answer_with_context(context_text):
        def fake_answer(*args, **kwargs):
            am._invoke_llm("가상 질문\n" + context_text, phase="initial", context_text=context_text,
                           chunks=[source], policy="scoped_original")
            return NS(status=Status.INSUFFICIENT_EVIDENCE, retrieved_chunk_ids=[source.chunk_id])
        return fake_answer

    monkeypatch.setattr(am, "answer", answer_with_context(am._context([source])))
    result = mock_dispatch("가상 질문", [source.chunk_id], store, [MODEL], 1,
                           [source.chunk_id], ["가상 원문 근거"])
    assert result["status"] == "dispatched"
    assert result["attempts"][0]["exact_original_context_verified"]
    assert result["attempts"][0]["required_fragments_present"] == [True]

    monkeypatch.setattr(am, "answer", answer_with_context("다른 가상 문구"))
    with pytest.raises(ValueError, match="original Context hash"):
        mock_dispatch("가상 질문", [source.chunk_id], store, [MODEL], 1,
                      [source.chunk_id], ["가상 원문 근거"])


def test_code_change_replaces_only_explicit_other_code_scope(monkeypatch):
    monkeypatch.setattr(se, "tokenize", lambda s: s.split())
    q = "원격 활성화 코드 변경 방법은?"
    wrong = chunk("wrong", "원격 액세스 코드 설정 안내 " * 40, "원격 액세스 코드 변경")
    target = chunk("target", "1. 원격 활성화 코드를 입력.", "원격 코드 변경", "procedure")
    other = chunk("keep", "다른 원문 정보")
    group = se.required(q, MODEL, [wrong, other], [wrong, other, target])
    assert ids(group) == ["target"]
    assert set(ids(se.pack(group, [wrong, other], [wrong, other], limit=2,
                           render=render, question=q))) == {"target", "keep"}
    wrong.text += "\n원격 활성화 코드 관련 조건"
    assert not se.pack(group, [wrong, other], [wrong, other], limit=2, render=render, question=q)


def test_completed_operation_not_next_action(monkeypatch):
    monkeypatch.setattr(se, "tokenize", lambda s: s.split())
    q = "급지 장치 교체했는데 오류 원인과 초기화 방법은?"
    anchor = chunk("anchor", "급지 장치 교체한 후에도 오류가 표시되는 경우 초기화. 관련 정보: 급지 장치 초기화",
                   kind="table_row")
    step = chunk("step", "1. 가상 초기화.", "급지 장치 초기화", "procedure", page=2)
    prior = chunk("prior", "급지 장치 교체 안내 " * 40, "급지 장치 교체 방법")
    group = se.required(q, MODEL, [anchor, prior], [anchor, prior, step])
    assert ids(group) == ["anchor", "step"]
    assert set(ids(se.pack(group, [anchor, prior], [anchor, prior], limit=2,
                           render=render, question=q))) == {"anchor", "step"}
    prior.text += "\n교체 후 주의사항"
    assert not se.pack(group, [anchor, prior], [anchor, prior], limit=2, render=render, question=q)


def test_verbatim_expansion_must_preserve_source_and_complete_text():
    old = chunk("old", "가상 원문 조건", "가상 절")
    expanded = chunk("new", "가상 추가 안내\n가상 원문 조건\n가상 마무리", "가상 절")
    assert se._covers_original(old, expanded)
    expanded.pdf_page = 2
    assert not se._covers_original(old, expanded)
    expanded.pdf_page = 1
    expanded.applicable_models = [OTHER]
    assert not se._covers_original(old, expanded)
    expanded.applicable_models = [MODEL]
    expanded.text = "가상 원문 조건이 아닌 내용"
    assert not se._covers_original(old, expanded)


def test_production_baseline_and_mock_sdk_replay(monkeypatch):
    from src.common import config
    from src.common.schemas import Chunk
    from src.generation import integration
    from src.generation.answer import _select_context
    from src.ops.replay_scoped_context import replay
    from src.retrieval.corpus import ChunkStore

    def source(cid, text, section, kind="text"):
        return Chunk(chunk_id=cid, document_id="synthetic", applicable_models=[MODEL],
                     source_url="https://example.test/manual.pdf", title="가상 설명서", pdf_page=1,
                     version="test", collected_at="2026-01-01", text=text, section=section,
                     chunk_type=kind)

    wrong = source("wrong", "원격 액세스 코드 설정 안내 " * 40, "원격 액세스 코드 변경")
    duplicate = source("duplicate", wrong.text, wrong.section)
    keep = source("keep", "가상 별도 원문", "별도 절")
    target = source("target", "1. 원격 활성화 코드를 입력.", "원격 코드 변경", "procedure")
    ranked = [wrong, duplicate, keep, target]
    store = ChunkStore(ranked)
    assert ids(_select_context(ranked, 2)) == ["wrong", "keep"]
    for key in tuple(config.GENERATION):
        if key.startswith(("day4_", "pr86_")) and isinstance(config.GENERATION[key], bool):
            monkeypatch.setitem(config.GENERATION, key, False)
    monkeypatch.setitem(config.GENERATION, "day4_integration", True)
    monkeypatch.setitem(config.GENERATION, "verified_context_records", "synthetic")
    monkeypatch.setitem(config.GENERATION, "prompt_version", "v2")
    monkeypatch.setattr(integration, "analyze", lambda _: NS(
        requested_models=(MODEL,), unresolved_mentions={}, compared_families=(),
        fallback_required=True, fallback_reasons=("no_intent_matched",), relation_types=(),
        requirements=()))
    monkeypatch.setattr(integration, "context_requirements", lambda _: ())
    monkeypatch.setattr(integration, "load_bundle", lambda: NS(
        lookup={c.chunk_id: c for c in ranked}, fingerprint="synthetic"))
    result = replay({"question": MODEL + "의 원격 활성화 코드 변경 방법은?",
                     "ranked_ids": ids(ranked), "context_limit": 2,
                     "required_chunk_ids": ["target"], "required_text_fragments": ["원격 활성화 코드를 입력"]},
                    store, check_dispatch=True)
    assert result["off"]["missing_required_ids"] == ["target"]
    assert result["on"]["missing_required_ids"] == []
    assert result["on"]["context_bytes"] <= result["off"]["context_bytes"]
    assert result["required_original_ranks"] == {"target": 4}
    initial = result["on"]["mock_sdk"]["attempts"][0]
    assert initial["phase"] == "initial"
    assert initial["exact_original_context_verified"]
    assert initial["required_ids_present"] == [True]
    assert initial["required_fragments_present"] == [True]


@pytest.mark.parametrize("q", [
    "송수화기를 드는 대신 어떤 버튼을 누르나요?",
    "송수화기를 드는 것 대신 어떤 키를 누르나요?",
    "수화기를 대신하여 어떤 버튼을 누르나요?",
])
def test_handset_alternative_variants(q):
    assert se.classify(q) == "table_reference"


def test_plain_tad_name_and_actual_fault():
    assert se.classify("자동 응답기 설치 시 벨울림 횟수는?") == "tad_setup"
    assert se.classify("자동 전화 응답기 연결 시 권장 벨소리 횟수는?") == "tad_setup"
    assert se.classify("자동 응답기 수신 장애가 발생했어요. 벨울림을 줄이나요?") != "tad_setup"


@pytest.mark.parametrize("q,completed", [
    ("급지 장치를 교체했는데 오류 원인과 초기화 방법은?", True),
    ("급지 장치를 교체한 후에도 오류 원인과 초기화 방법은?", True),
    ("급지 장치를 교체한 후 초기화 방법은?", False),
    ("급지 장치를 교체할 예정인데 초기화 방법은?", False),
    ("아직 교체하지 않았는데 초기화 방법은?", False),
])
def test_completed_action_requires_actual_state(q, completed):
    assert bool(se._completed_action(q)) == completed


def test_wrapped_single_tad_row_not_multifield(monkeypatch):
    monkeypatch.setattr(se, "tokenize", lambda s: s.split())
    q = "자동 응답기 설치 권장 벨울림 횟수는?"
    setup = chunk("setup", "자동 응답기 벨울림 권장 응답 조건", "팩스 > 외부 TAD(자동 응답기)")
    old = chunk("old", "자동 응답기 장애 안내: 벨울림을 조정합니다.\n벨울림 횟수를 줄이고 테스트합니다. " * 1,
                "문제 해결 > 전화 및 팩스 문제", "table_row")
    assert se._scope_conflict(q, "tad_setup", old, (setup,))
    old.text += "\n전화선 연결 상태를 확인합니다."
    assert not se._scope_conflict(q, "tad_setup", old, (setup,))


def test_ranked_fallback_preserves_other_scope_guards(monkeypatch):
    monkeypatch.setattr(se, "tokenize", lambda s: s.split())
    q = "원격 활성화 코드 변경 방법은?"
    first = chunk("first", "원격 활성화 코드 관련 설명", "가상 정보")
    lower = chunk("lower", "원격 활성화 코드 가상 설명 " * 20, "가상 별도 안내")
    target = chunk("target", "1. 원격 활성화 코드를 입력.", "원격 코드 변경", "procedure")
    assert set(ids(se.pack((target,), [first, lower, target], [first, lower],
                           limit=2, render=render, question=q))) == {"first", "target"}
    lower.text += "반드시 확인"
    assert not se.pack((target,), [first, lower, target], [first, lower],
                       limit=2, render=render, question=q)
    lower.text = "원격 활성화 코드 가상 설명 " * 20
    assert not se.pack((target,), [first, lower, target], [first, lower],
                       limit=2, render=render, question=q + " 그리고 보증 기간은?")


def test_model_table_header_followed_by_scoped_rows_and_next_operation():
    q = "수동 모드에서 송수화기를 드는 대신 어떤 버튼을 누르나요?"
    scope = [MODEL, OTHER]
    section = "가상 수동 모드"
    def row(n, text, kind="table_row", models=None):
        return chunk(f"synthetic#p1#{n:02d}", text, section, kind, models)
    anchor = row(1, "수동 모드에서 송수화기를 드는 대신 테이블의 버튼을 선택.",
                 "text", scope)
    header = row(2, "가상 안내 › 적용 가능한 모델: 송수화기를 드는 다른 방법", models=scope)
    other = row(3, "가상 안내 › 적용 가능한 모델 B › 송수화기를 드는 다른 방법: 가상 버튼 B", models=[OTHER])
    target = row(4, "가상 안내 › 적용 가능한 모델 A › 송수화기를 드는 다른 방법: 가상 버튼 A")
    boundary = row(5, "팩스 톤을 들으면 테이블의 버튼을 선택.", "text", scope)
    next_header = row(6, "가상 안내 › 적용 가능한 모델: 팩스를 수신하려면", models=scope)
    next_other = row(7, "가상 안내 › 적용 가능한 모델 B › 팩스를 수신하려면: 가상 수신 B", models=[OTHER])
    next_target = row(8, "가상 안내 › 적용 가능한 모델 A › 팩스를 수신하려면: 가상 수신 A")
    pool = [anchor, header, other, target, boundary, next_header, next_other, next_target]
    assert ids(se.required(q, MODEL, [anchor, boundary], pool)) == ids([anchor, target])
    assert ids(se.required(q, OTHER, [anchor, boundary], pool)) == ids([anchor, other])
    assert ids(se.required("수동 모드에서 팩스 톤을 들으면 어떤 버튼을 누르나요?",
                           MODEL, [anchor, boundary], pool)) == ids([boundary, next_target])
    header.text = next_header.text
    assert not se.required(q, MODEL, [anchor], pool)
    header.text = "적용 가능한 모델: 송수화기를 드는 다른 방법"
    header.applicable_models = [OTHER]
    assert not se.required(q, MODEL, [anchor], pool)
    header.applicable_models = scope
    header.text += "\n별도의 주의사항"
    assert not se.required(q, MODEL, [anchor], pool)


@pytest.mark.parametrize("q", [
    "송수화기를 드는 대신 누르는 버튼 말고 다른 설정은?",
    "송수화기를 드는 방법은 제외하고 어떤 버튼이 있나요?",
    "송수화기를 드는 대신 누르는 버튼이 아닌 다른 버튼은?",
])
def test_explicit_exclusion_stays_fallback(q):
    assert se.classify(q) is None


def test_same_phone_line_tad_setup_and_fault_pair():
    assert se.classify("같은 전화선에 자동 응답기를 달고 벨울림 횟수는?") == "tad_setup"
    assert se.classify("같은 전화선에 자동 응답기를 연결하고 벨소리 횟수는?") == "tad_setup"
    assert se.classify("같은 전화선에 자동 응답기를 달았는데 수신 장애가 발생했어요. 벨울림을 줄이나요?") != "tad_setup"


@pytest.mark.parametrize("scenario", ["model_table", "tad_installation"])
def test_scoped_evidence_reaches_actual_mock_sdk_input(monkeypatch, scenario):
    """Synthetic production-path regression, not an operating-corpus replay."""
    from src.common import config
    from src.common.schemas import Chunk
    from src.generation import integration
    from src.ops.replay_scoped_context import replay
    from src.retrieval.corpus import ChunkStore

    def source(n, text, section, kind="text", models=None, page=1):
        return Chunk(chunk_id=f"synthetic#p{page}#{n:02d}", document_id="synthetic",
                     applicable_models=[MODEL] if models is None else models,
                     source_url="https://example.test/manual.pdf", title="가상 설명서",
                     pdf_page=page, version="test", collected_at="2026-01-01",
                     text=text, section=section, chunk_type=kind)

    scope = [MODEL, OTHER]
    if scenario == "model_table":
        section = "가상 수동 모드"
        anchor = source(1, "수동 모드에서 송수화기를 드는 대신 테이블의 버튼을 선택.",
                        section, models=scope)
        header = source(2, "적용 가능한 모델: 송수화기를 드는 다른 방법",
                        section, "table_row", scope)
        other = source(3, "적용 가능한 모델 B › 송수화기를 드는 다른 방법: 가상 버튼 B",
                       section, "table_row", [OTHER])
        right = source(4, "적용 가능한 모델 A › 송수화기를 드는 다른 방법: 가상 버튼 A",
                       section, "table_row")
        next_anchor = source(5, "팩스 톤을 듣고 테이블의 버튼을 선택.",
                             section, models=scope)
        wrong = source(6, "팩스를 수신하려면: " + "가상 수신 동작 " * 80,
                       section, "table_row")
        ranked = [anchor, wrong, right]
        corpus = [anchor, header, other, right, next_anchor, wrong]
        targets = [right]
        fragments = ["가상 버튼 A"]
        q = MODEL + " 수동 모드에서 송수화기를 드는 대신 어떤 버튼을 누르나요?"
    else:
        section = "팩스 > 외부 TAD(자동 응답기)"
        setup = source(1, "외부 TAD 벨울림 권장 응답 조건 가상 안내.", section)
        connect = source(2, "외부 TAD 연결 시 제품 벨울림 지연은 적용되지 않습니다.",
                         section + " > 외부 TAD 연결")
        fault_section = "문제 해결 > 전화 및 팩스 문제"
        wrong = source(3, "외부 TAD 벨울림 장애 안내 " * 80, fault_section, "table_row")
        wrong2 = source(4, "외부 TAD 벨울림 조정 안내 " * 80, fault_section, "table_row")
        ranked = [wrong, wrong2, setup, connect]
        corpus = ranked
        targets = [setup, connect]
        fragments = ["권장 응답 조건", "벨울림 지연은 적용되지 않습니다"]
        q = MODEL + " 같은 전화선에 자동 응답기를 달고 권장 벨울림 횟수와 제품 벨울림 지연 적용 여부는?"
    for key in tuple(config.GENERATION):
        if key.startswith(("day4_", "pr86_")) and isinstance(config.GENERATION[key], bool):
            monkeypatch.setitem(config.GENERATION, key, False)
    monkeypatch.setitem(config.GENERATION, "day4_integration", True)
    monkeypatch.setitem(config.GENERATION, "day4_compact_verified", True)
    monkeypatch.setitem(config.GENERATION, "verified_context_records", "synthetic")
    monkeypatch.setitem(config.GENERATION, "prompt_version", "v2")
    # Real analyzer: the handset phrase produces mutually_exclusive, so
    # this test also exercises the scoped integration gate.
    analysis = integration.analyze(q)
    assert set(analysis.requested_models) == {MODEL}
    if scenario == "model_table":
        assert "mutually_exclusive" in analysis.relation_types
    monkeypatch.setitem(config.GENERATION, "day4_compound_context", True)
    monkeypatch.setattr(integration, "context_requirements", lambda _: ())
    monkeypatch.setattr(integration, "load_bundle", lambda: NS(
        lookup={c.chunk_id: c for c in corpus}, fingerprint="synthetic"))
    result = replay({"question": q, "ranked_ids": ids(ranked), "context_limit": 2,
                     "required_chunk_ids": ids(targets), "required_text_fragments": fragments},
                    ChunkStore(corpus), check_dispatch=True)
    assert result["off"]["initial_sdk_evidence_verified"] is False
    assert result["on"]["initial_sdk_evidence_verified"] is True
    assert result["on"]["missing_required_ids"] == []
    assert result["on"]["context_bytes"] <= result["off"]["context_bytes"]
    initial = next(a for a in result["on"]["mock_sdk"]["attempts"] if a["phase"] == "initial")
    assert initial["policy"] == "scoped_original"
    assert wrong.chunk_id not in initial["chunk_ids"]
    for check in initial["required_source_checks"]:
        assert check["full_original_block_in_sdk"] is True
        assert check["original_hybrid_rank"] > 2
        assert 1 <= check["sdk_context_position"] <= 2
        assert MODEL in check["applicable_models"]


    if scenario == "model_table":
        from src.generation.answer import _context
        monkeypatch.setitem(config.GENERATION, "day4_scoped_context", True)
        mixed = q + " 그리고 양면 인쇄와 무선 기능을 동시에 사용할 수 없나요?"
        blocked = integration.select(mixed, ranked, ranked[:2], limit=2,
                                     render=_context, models=[MODEL])
        assert blocked.policy == "baseline"
        assert ids(blocked.chunks) == ids(ranked[:2])
