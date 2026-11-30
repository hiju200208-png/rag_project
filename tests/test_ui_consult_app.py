"""Streamlit 상담 흐름 회귀 검사. 서버 요청은 모의 응답으로 대체한다."""

import pytest
import requests
from streamlit.testing.v1 import AppTest


def _button(app, prefix):
    return next(button for button in app.button if button.label.startswith(prefix))


def test_comparison_parses_shared_model_line_from_live_answer():
    from src.ui import consult as C, page_consult as P

    models = ["DCP-T530DW", "DCP-T730DW"]
    shared = C.AnswerLine("화면 — DCP-T530DW와 DCP-T730DW: 두 모델 모두 1열 LCD를 사용합니다.", [1])
    ambiguous = C.AnswerLine("조작 — DCP-T530DW와 DCP-T730DW: 조작 방법은 모델에 따라 다릅니다.", [])
    groups, notes = P._comparison_groups([shared, ambiguous], models)
    assert groups["화면"] == {model: [("두 모델 모두 1열 LCD를 사용합니다.", shared)] for model in models}
    assert notes == [ambiguous]
    unlabeled = [C.AnswerLine(f"{model}: 1열 LCD로 조작합니다.", [1]) for model in models]
    groups, notes = P._comparison_groups(unlabeled, models)
    assert list(groups["모델별 안내"]) == models
    assert notes == []


def test_waiting_status_exposes_text_without_announcing_the_spinner():
    from src.ui.page_consult import _waiting_message

    html = _waiting_message("<안내>")
    assert 'role="status"' in html and 'aria-live="polite"' in html
    assert 'aria-hidden="true"' in html
    assert "답변을 준비하고 있어요" in html and "&lt;안내&gt;" in html


def test_comparison_splits_live_prose_and_keeps_model_scoped_citations():
    from types import SimpleNamespace

    from src.ui import consult as C, page_consult as P

    models = ["DCP-T530DW", "HL-L2464DW"]
    line = C.AnswerLine("화면: DCP-T530DW는 1열 LCD입니다. HL-L2464DW는 2줄 LCD입니다.", [1, 2, 3])
    citations = [SimpleNamespace(applicable_models=scope) for scope in ([models[0]], [models[1]], [])]
    groups, notes = P._comparison_groups([line], models, citations)
    assert notes == []
    assert groups["화면"][models[0]][0][1].refs == [1]
    assert groups["화면"][models[1]][0][1].refs == [2]


def test_conflict_sends_only_the_confirmed_model(monkeypatch):
    sent = []

    class Reply:
        status_code = 200

        def json(self):
            return {"answer": "공식 설명서에서 확인되지 않았어요.", "abstained": True}

    def fake_post(url, *, json, timeout):
        sent.append((url, json))
        return Reply()

    monkeypatch.setattr(requests, "post", fake_post)
    app = AppTest.from_string("from src.ui.page_consult import render\nrender()").run()
    question = "DCP-T830DW에 E50 오류가 나요. USB를 사용 중이에요."
    app.session_state["selected_model"] = "MFC-L2805DW"
    app.text_area(key="draft").set_value(question)
    _button(app, "질문하기").click().run()
    assert not sent
    assert app.session_state["question"] == question
    _button(app, "선택한 모델 · MFC-L2805DW").click().run()
    assert not app.exception
    assert app.session_state["question"] == question
    assert len(sent) == 1
    assert sent[0][0].endswith("/agent/invoke")
    assert sent[0][1]["question"] == "MFC-L2805DW에 E50 오류가 나요. USB를 사용 중이에요."
    assert sent[0][1]["request_id"].startswith("ui-")
    app.run()
    assert len(sent) == 1


def test_home_example_does_not_replace_a_nonempty_draft_without_confirmation():
    app = AppTest.from_string("from src.ui.page_consult import render\nrender()").run()
    _button(app, "질문하기").click().run()
    assert app.session_state["stage"] == "start"
    assert app.session_state["empty_warning"]
    draft = "USB 연결을 쓰고 있어요."
    app.text_area(key="draft").set_value(draft)
    _button(app, "용지 걸림").click().run()
    assert app.text_area(key="draft").value == draft
    _button(app, "예시로 바꾸기").click().run()
    assert app.text_area(key="draft").value.startswith("프린터에 용지가 걸렸어요")
    assert not app.exception


def test_opening_comparison_source_does_not_send_another_request(monkeypatch):
    sent = []
    ref = "MAN-INKJET-CVT830#p456#01"

    class Reply:
        status_code = 200

        def json(self):
            return {"answer": (f"화면 — DCP-T530DW: 1줄 LCD. [{ref}]\n화면 — HL-L2464DW: 2줄 LCD.\n"
                               "두 모델 모두 본체에서 화면을 확인할 수 있어요."),
                    "retrieved_chunk_ids": [ref], "evidence": [{"document_id": "MAN-INKJET-CVT830", "pdf_page": 456}]}

    def fake_post(url, *, json, timeout):
        sent.append(json)
        return Reply()

    monkeypatch.setattr(requests, "post", fake_post)
    app = AppTest.from_string("from src.ui.page_consult import render\nrender()").run()
    question = "DCP-T530DW와 HL-L2464DW를 비교해 주세요. 비교 항목: 화면"
    app.text_area(key="draft").set_value(question)
    _button(app, "질문하기").click().run()
    assert app.session_state["result"].citations[0].pdf_page == 456
    assert any("ts-product-comparison" in str(node.proto) and "공통점" in str(node.proto)
               and "차이점" in str(node.proto) for node in app.get("html"))
    assert len(sent) == 1 and sent[0]["question"] == question
    _button(app, "PDF 456쪽").click().run()
    assert not app.exception
    assert app.session_state["panel"] == 0
    _button(app, "근거 닫기").click().run()
    assert "panel" not in app.session_state
    app.run()
    assert app.session_state["stage"] == "result"
    assert len(sent) == 1


def test_guided_procedure_reuses_numbered_answer_and_is_opt_in(monkeypatch):
    class Reply:
        status_code = 200

        def json(self):
            return {"answer": "아래 순서대로 확인합니다.\n1. 주의: 전원을 먼저 끕니다.\n2. 용지함을 확인합니다."}

    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: Reply())
    app = AppTest.from_string("from src.ui.page_consult import render\nrender()").run()
    app.text_area(key="draft").set_value("인쇄를 눌러도 아무것도 출력되지 않아요. 무엇부터 확인해야 하나요?")
    _button(app, "질문하기").click().run()
    assert not app.exception
    control = app.get("button_group")[-1]
    assert control.value == "전체 절차"
    control.set_value("단계별 따라 하기").run()
    _button(app, "다음 단계").click().run()
    assert app.session_state["guide_step"] == 1
    assert any("전원을 먼저 끕니다" in str(node.proto) for node in app.get("html"))
    _button(app, "아직 안 돼요").click().run()
    assert app.session_state["feedback"] == "not"
    _button(app, "해결됐어요").click().run()
    assert app.session_state["feedback"] == "solved"
    assert not app.exception


@pytest.mark.parametrize("question", ["용지가 걸렸어요", "인쇄해도 아무것도 출력되지 않아요", "무선 연결은 어떻게 설정해요?"])
def test_multi_model_evidence_keeps_the_question_in_the_support_flow(question):
    app = AppTest.from_string(f"""
import streamlit as st
from src.common.schemas import AgentResult, Status
from src.ui import consult as C, page_consult as P

if "stage" not in st.session_state:
    question = {question!r}
    st.session_state.update(stage="result", question=question, decision=C.resolve_model(question, None),
                            cond=C.Conditions(), rules=[], result=AgentResult(
                                status=Status.ANSWERED, applied_models=["DCP-T530DW", "DCP-T830DW"],
                                answer="1. 상태를 확인합니다.\\n2. 설정을 확인합니다."))
P.render()
""").run()
    assert not app.exception
    assert _button(app, "해결됐어요")
    assert app.get("button_group")[-1].value == "전체 절차"


def test_multiple_numbered_methods_have_independent_step_controls(monkeypatch):
    class Reply:
        status_code = 200

        def json(self):
            return {"answer": "WPS 누름 버튼 방식\n1. Wi-Fi를 누릅니다.\n2. 라우터 버튼을 누릅니다.\n"
                              "WPS PIN 방식\n1. PIN 설정을 엽니다.\n2. PIN을 입력합니다."}

    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: Reply())
    app = AppTest.from_string("from src.ui.page_consult import render\nrender()").run()
    app.text_area(key="draft").set_value("DCP-T830DW 무선 연결은 어떻게 설정해요?")
    _button(app, "질문하기").click().run()
    app.get("button_group")[-1].set_value("단계별 따라 하기").run()
    app.button(key="guide_step_0_next").click().run()
    assert not app.exception
    assert app.session_state["guide_paths"] == {"guide_step_0": 1}
    assert app.button(key="guide_step_1_prev").disabled


@pytest.mark.parametrize(("response", "status"), [
    (requests.ConnectionError("private endpoint"), "retrieval_error"),
    (requests.Timeout("private endpoint"), "timeout"),
    ((500, {"detail": "retrieval_error"}), "retrieval_error"),
    ((500, {"detail": "generation_error"}), "generation_error"),
    ((200, {"answer": "근거 없음", "abstained": True}), "insufficient_evidence"),
])
def test_api_failure_and_abstention_render_without_internal_details(monkeypatch, response, status):
    def fake_post(*args, **kwargs):
        if isinstance(response, Exception):
            raise response
        code, payload = response
        return type("Reply", (), {"status_code": code, "json": lambda self: payload})()

    monkeypatch.setattr(requests, "post", fake_post)
    app = AppTest.from_string("from src.ui.page_consult import render\nrender()").run()
    app.text_area(key="draft").set_value("MFC-L2805DW 무게를 알려 주세요.")
    _button(app, "질문하기").click().run()
    assert not app.exception
    assert app.session_state["result"].status.value == status
    assert all("private endpoint" not in str(node) for node in app.get("html"))
    assert _button(app, "모델명이나 화면 메시지 추가하기" if status == "insufficient_evidence" else "같은 질문으로 다시 시도")


# 실제 /agent/invoke 응답 형태 (2026-11-30 DCP-T830DW 용지 걸림): 도입문 + 1~10단계 + 번호 없는 마무리 줄.
# 이전에는 마무리 줄까지 단계로 보고 '1..N 연번'이 깨져 '단계별 따라 하기'가 숨겨졌다.
_LIVE_PAPER_JAM = (
    "용지함에서 인쇄 중 LCD에 [Paper Jam (용지 걸림)]이 표시된 경우 다음과 같이 조치합니다.\n"
    + "\n".join(f"{n}. 조치 {n}을 합니다." for n in range(1, 11))
    + "\n프린트 헤드를 이동할 때 잉크가 피부나 옷에 묻으면 비누나 세제를 푼 물로 즉시 씻어내십시오."
    "\n용지 지지대를 딸깍 소리가 날 때까지 당겨 빼고 용지 지지 플랩을 펼칩니다.\n전원 코드를 다시 연결합니다."
)


def test_guide_plan_keeps_intro_interstitial_notes_and_outro():
    from src.ui import consult as C

    lines = C.parse_answer(_LIVE_PAPER_JAM, [])
    paths, outro = C.guide_plan(lines)
    assert len(paths) == 1 and [ln.no for ln in paths[0].steps] == list(range(1, 11))
    assert paths[0].intro[0].text.startswith("용지함에서 인쇄 중")
    assert [ln.text for ln in outro][-1] == "전원 코드를 다시 연결합니다."
    # 단계 사이 주의 줄은 앞 단계에 붙는다 (첫 캡처: 1~7단계 뒤 ⚠︎ 주의사항)
    mid = C.parse_answer("1. 플러그를 뽑습니다.\n주의: 인코더 스트립을 만지지 마십시오.\n2. 용지를 꺼냅니다.", [])
    paths, outro = C.guide_plan(mid)
    assert [ln.no for ln in paths[0].steps] == [1, 2] and paths[0].notes[0][0].text.startswith("주의")
    # WPS 누름 버튼 / PIN 처럼 번호가 다시 시작하면 별도 절차
    two = C.parse_answer("WPS 누름 버튼\n1. a\n2. b\nWPS PIN\n1. c\n2. d\n3. e", [])
    paths, _ = C.guide_plan(two)
    assert [len(p.steps) for p in paths] == [2, 3] and paths[1].intro[0].text == "WPS PIN"
    # 번호가 건너뛰거나 겹치면 모호 → 전체 안내
    assert C.guide_plan(C.parse_answer("1. a\n3. b", [])) is None
    assert C.guide_plan(C.parse_answer("1. a\n2. b\n2. c", [])) is None
    assert C.guide_plan(C.parse_answer("1. a\n설명", [])) is None


def test_live_paper_jam_answer_offers_guided_mode(monkeypatch):
    class Reply:
        status_code = 200

        def json(self):
            return {"answer": _LIVE_PAPER_JAM}

    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: Reply())
    app = AppTest.from_string("from src.ui.page_consult import render\nrender()").run()
    app.text_area(key="draft").set_value("DCP-T830DW 일반 용지함에서 용지가 걸렸어요. LCD에 용지 걸림이 표시돼요.")
    _button(app, "질문하기").click().run()
    assert not app.exception
    control = app.get("button_group")[-1]
    assert control.value == "전체 절차"
    html = " ".join(str(node.proto) for node in app.get("html"))
    assert "조치 10을 합니다" in html and "전원 코드를 다시 연결합니다" in html
    control.set_value("단계별 따라 하기").run()
    assert any("전체 10단계 중 1단계" in str(c.proto) for c in app.caption)
    _button(app, "다음 단계").click().run()
    assert app.session_state["guide_step"] == 1
    assert any("전체 10단계 중 2단계" in str(c.proto) for c in app.caption)
    _button(app, "이전 단계").click().run()
    assert app.session_state["guide_step"] == 0
    _button(app, "아직 안 돼요").click().run()
    assert app.session_state["feedback"] == "not"
    assert not app.exception


def test_inline_numbered_steps_are_split_and_guided():
    from src.ui import consult as C

    lines = C.parse_answer("1. 플러그를 뽑고, 2. 용지함을 꺼냅니다.\n3. 그림 (3)에 표시된 레버를 당깁니다.", [])
    assert [ln.no for ln in lines] == [1, 2, 3]
    assert lines[0].text == "플러그를 뽑고" and lines[2].text.startswith("그림 (3)")
    assert C.guide_plan(lines) is not None


def test_markdown_markers_never_leak_into_answer_html():
    from src.ui import style as Y

    assert Y.md("**DCP-T530DW — 조작:** 버튼") == "<b>DCP-T530DW — 조작:</b> 버튼"
    assert "**" not in Y.md("DCP-T530DW — 조작:** 오류 표시")
    assert not Y.md("### 모델별 결과").startswith("#")


def test_comparison_accepts_model_first_rows():
    from src.ui import consult as C, page_consult as P

    models = ["DCP-T530DW", "HL-L2464DW"]
    lines = [C.AnswerLine("**DCP-T530DW — 화면:** 1열 LCD입니다.", [1]),
             C.AnswerLine("HL-L2464DW — 화면: 2줄 LCD입니다.", [2])]
    groups, notes = P._comparison_groups(lines, models)
    assert notes == [] and set(groups["화면"]) == set(models)


def test_home_shows_six_task_cards_and_separate_compare_entry():
    app = AppTest.from_string("from src.ui.page_consult import render\nrender()").run()
    labels = [b.label for b in app.button]
    for label in ("인쇄 문제", "용지 걸림", "연결 및 설정", "스캔 및 복사", "잉크 및 토너", "기능 및 사양", "두 모델 비교"):
        assert label in labels
    assert any("ts-task-desc" in str(node.proto) for node in app.get("html"))
    assert not any("ts-logo\"" in str(node.proto) for node in app.get("html"))
