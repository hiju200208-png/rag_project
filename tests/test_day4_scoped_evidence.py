"""Synthetic checks only; no submitted questions, answer keys or manual excerpts."""
from types import SimpleNamespace as NS

import pytest

from src.retrieval import scoped_evidence as se

MODEL = "MFC-L2885DW"
OTHER = "MFC-L2805DW"


def chunk(cid, text, section="일반", kind="text", models=None, page=1, doc="synthetic"):
    return NS(chunk_id=cid, text=text, section=section, chunk_type=kind,
              applicable_models=[MODEL] if models is None else models,
              document_type="pdf", document_id=doc, pdf_page=page, pdf_page_end=None)


def ids(cs):
    return [c.chunk_id for c in cs]


def render(cs):
    return "\n".join(c.chunk_id + ":" + c.text for c in cs)


@pytest.mark.parametrize(("query", "kind"), [
    ("용지함에 종이를 넣을 때 인쇄면 방향은?", "tray_orientation"),
    ("수동 급지 슬롯의 인쇄면 방향은?", None),
    ("용지함과 다용도 용지함의 인쇄면 차이는?", None),
    ("용지함에 봉투 인쇄면 방향은?", None),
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
    correct = chunk("a", "인쇄면이 한 방향을 향하도록 적재.", "용지 적재 > 용지함에 낱장 용지 넣기")
    wrong = chunk("b", "인쇄면 방향 안내.", "용지 적재 > 수동 공급 슬롯에 용지 적재")
    other = chunk("c", correct.text, correct.section, models=[OTHER])
    assert ids(se.required(q, MODEL, [wrong], [wrong, correct, other])) == ["a"]
    duplicate = chunk("d", correct.text, correct.section)
    assert not se.required(q, MODEL, [wrong], [wrong, correct, duplicate])


def test_code_change_keeps_format_and_complete_steps():
    q = "원격 비활성화 코드의 형식과 변경 방법은?"
    section = "설정 > 원격 코드 변경"
    info = chunk("a", "원격 코드의 문자 구성 안내.", section)
    step = chunk("b", "1. 가상 메뉴를 선택. 2. 가상 값을 입력.", section + " › 모델별 절차", "procedure")
    wrong = chunk("c", "1. 가상 작업.", "설정 > 원격 액세스 코드 변경", "procedure")
    assert ids(se.required(q, MODEL, [wrong], [wrong, info, step])) == ["a", "b"]
    assert not se.required(q, MODEL, [wrong], [wrong, step])
    step.text = "2. 가상 값을 입력."
    assert not se.required(q, MODEL, [wrong], [wrong, info, step])


def test_table_uses_immediate_model_row_not_following_table():
    q = "송수화기를 들 때 어떤 버튼을 누르나요?"
    scope = [MODEL, OTHER]
    anchor = chunk("01", "송수화기 사용 시 테이블의 버튼을 선택.", models=scope)
    wrong_model = chunk("02", "다른 모델의 가상 조작", kind="table_row", models=[OTHER])
    right = chunk("03", "가상 조작 A", kind="table_row")
    boundary = chunk("04", "팩스 톤일 때 테이블의 버튼을 선택.", models=scope)
    later = chunk("05", "가상 조작 B", kind="table_row")
    assert ids(se.required(q, MODEL, [anchor, boundary], [anchor, wrong_model, right, boundary, later])) == ["01", "03"]
    assert not se.required(q, MODEL, [anchor], [anchor, wrong_model, boundary, later])
    right.applicable_models = scope
    assert not se.required(q, MODEL, [anchor], [anchor, wrong_model, right, boundary, later])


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


def test_tail_recovery_and_byte_budget(monkeypatch):
    baseline = [chunk(f"b{i:02}", "가상 설명 " * 50) for i in range(20)]
    target = chunk("target", "인쇄면이 한 방향을 향하도록 적재.", "용지함에 낱장 용지 넣기")
    corpus = baseline + [target]
    lookup = {c.chunk_id: c for c in corpus}
    store = NS(get=lookup.__getitem__, all=lambda: corpus)
    hits = [(c.chunk_id, 1 / (i + 1)) for i, c in enumerate(baseline)]
    q = "용지함에 종이를 넣을 때 인쇄면 방향은?"
    updated = se.recover(q, MODEL, hits, store, 20)
    assert updated[:19] == hits[:19]
    assert updated[-1] == ("target", 0.0)
    assert len(updated) == 20
    assert se.recover(q, MODEL, hits[:5], store, 5) == hits[:5]
    ranked = [lookup[cid] for cid, _ in updated]
    chosen = se.pack((target,), ranked, baseline[:5], limit=5, render=render)
    assert "target" in ids(chosen)
    assert len(chosen) <= 5
    assert len(render(chosen).encode()) <= len(render(baseline[:5]).encode())
    assert ids(chosen) == [c.chunk_id for c in ranked if c in chosen]
    assert not se.pack((target,), baseline, baseline[:5], limit=5, render=render)
    assert not se.pack((target,), ranked, [chunk("b00", "")], limit=5, render=render)


def test_integration_flag_and_invalid_pin(monkeypatch):
    from src.common import config
    from src.generation import integration

    q = MODEL + "의 용지함 인쇄면 방향은?"
    target = chunk("target", "인쇄면이 한 방향을 향하도록 적재.", "용지함에 낱장 용지 넣기")
    baseline = [chunk(f"b{i}", "가상 설명 " * 50) for i in range(5)]
    ranked = baseline + [target]
    bundle = NS(lookup={c.chunk_id: c for c in ranked}, fingerprint="synthetic")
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
    def invalid():
        raise ValueError("pin mismatch")
    monkeypatch.setattr(integration, "load_bundle", invalid)
    with pytest.raises(ValueError, match="pin mismatch"):
        integration.select(q, ranked, baseline, limit=5, render=render, models=[MODEL])


def test_historical_replacement_is_not_requested_action(monkeypatch):
    monkeypatch.setattr(se, "tokenize", lambda s: s.split())
    q = "급지 장치 교체했는데 오류 원인과 조작 절차는?"
    anchor = chunk("a", "오류 원인: 가상 문제. 관련 정보: 급지 장치 교체\n"
                   "급지 장치 교체한 후에도 오류가 표시되는 경우 가상 조치. 관련 정보: 급지 장치 초기화",
                   kind="table_row")
    replace = chunk("b", "1. 가상 교체.", "유지보수 > 급지 장치 교체", "procedure", page=2)
    reset = chunk("c", "1. 가상 조작.", "유지보수 > 급지 장치 초기화", "procedure", page=3)
    assert ids(se.required(q, MODEL, [anchor], [anchor, replace, reset])) == ["a", "c"]
