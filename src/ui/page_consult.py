"""S1~S6 상담 화면. 서비스 기획안 v1.4 6장 화면 시안(7~10쪽)의 구성·순서를 따른다.

답변은 로컬 /agent/invoke로 받는다 (공식 평가와 같은 경로, 서버 로그에 request_id로 남음).
S6의 절·인쇄 쪽·원문 발췌는 이 PC의 청크 파일(data/processed/chunks.jsonl)에서 채운다.
"""
from __future__ import annotations

import base64
import mimetypes
import re
import time
from concurrent.futures import ThreadPoolExecutor

import streamlit as st

from src import app_text as T
from src.common.config import TIMEOUT_SECONDS, UI_SLOW_NOTICE_SECONDS
from src.ui import consult as C
from src.ui import style as Y

_POOL = ThreadPoolExecutor(max_workers=2)
S = st.session_state
_WIRELESS_ALTERNATIVES = (
    (re.compile(r"^(?:라우터가 WPS(?:\([^)]*\))?를 지원하면(?:[\s:]|$)|WPS로 설정\s*:)"), "WPS로 연결"),
    (re.compile(r"^컴퓨터에서 설정(?:하려면(?:[\s:]|$)|\s*:)"), "컴퓨터에서 설정"),
)
_SAFETY_COPY = re.compile(r"주의|경고|중요|마십시오|하지 마세요")


# ------------------------------------------------------------------ 상태
def _init() -> None:
    S.setdefault("draft", "")
    S.setdefault("selected_model", None)
    S.setdefault("stage", "start")  # start | conflict | confirm | run | result
    S.setdefault("transcript", [])  # S3 대화 기록 [(확인 질문, 답한 값, 선택지)]


def _reset_consult(keep_draft: bool = False) -> None:
    # 입력란 위젯은 화면에서 빠지면 Streamlit이 값을 지운다 → 보낸 질문을 다시 넣어 '입력 보존'
    restore = S.get("question", "") if keep_draft else ""
    for k in ("question", "decision", "cond", "rules", "rule_idx", "result", "feedback", "s5p", "transcript",
              "panel", "panel_line", "empty_warning", "model_question_models", "model_compare",
              "model_pending", "model_compare_ready", "example_pending", "request_future", "request_question",
              "guide_step", "guide_paths", "procedure_mode"):
        S.pop(k, None)
    S.stage = "start"
    S.transcript = []
    S.draft = restore




# ------------------------------------------------------------------ 상단 바
def _topbar() -> None:
    # 가로 컨테이너: 좁은 화면에서도 로고와 메뉴가 한 줄 (st.columns는 640px 아래에서 세로로 쌓인다)
    with st.container(key="topbar", horizontal=True, vertical_alignment="center"):
        st.html(f'<div class="ts-top">{Y.LOGO}<span class="ts-brand">{Y.e(T.APP_TITLE)}</span></div>', width="content")
        st.space("stretch")
        with st.container(key="topnav", horizontal=True, width="content", gap="small"):
            if st.button(T.NEW_CONSULT, key="nav_new"):
                _reset_consult()
                S.selected_model = None
                st.rerun()
            if st.button("지원 모델 보기", key="nav_models"):
                _supported_models()


def _line_of(model: str) -> str:
    for title, codes in C.model_groups():
        if model in codes:
            return "잉크젯" if "잉크젯" in title else "흑백 레이저"
    return ""


# ------------------------------------------------------------------ S2 모델 선택 (모달, 닫아도 입력 보존)
def _open_model_dialog(question: str | None = None, *, compare: bool = False, edit_models: bool = False) -> None:
    decision = S.get("decision")
    applied = decision.applied if decision and S.stage == "result" else []
    question_models = applied or C.resolve_model(question if question is not None else S.draft, None).question_models
    S.model_question_models = question_models
    S.model_compare = [*question_models] if len(question_models) == 2 else []
    S.model_compare_ready = len(S.model_compare) == 2 and not edit_models
    S.model_pending = S.selected_model
    S["model_mode"] = "두 모델 비교" if compare or len(question_models) == 2 else "단일 모델"
    _model_dialog()


@st.dialog("지원 모델")
def _supported_models() -> None:
    for title, codes in C.model_groups():
        st.markdown(f"**{title}**")
        st.write(" · ".join(codes))


@st.dialog(T.S2_TITLE, width=640)
def _model_dialog() -> None:
    with st.container(key="model_dialog_body", gap="small"):
        _render_model_options()


def _render_model_options() -> None:
    question_models = S.model_question_models
    current_models = question_models or ([S.selected_model] if S.selected_model else [])
    question_caption = "이 답변에 적용된 모델" if S.stage == "result" else "질문에 적힌 모델"
    if current_models:
        context = question_caption if question_models else "현재 선택한 모델"
        st.html(f'<p class="ts-model-context">{context} <strong>{Y.e(", ".join(current_models))}</strong></p>')
    modes = ("단일 모델", "두 모델 비교")
    mode = st.segmented_control("모델 선택 방식", modes, required=True, key="model_mode", label_visibility="collapsed")
    comparing = mode == modes[1]
    if comparing:
        picked_models = " / ".join(S.model_compare)
        st.caption(f"{len(S.model_compare)}/2대 선택" + (f" · {picked_models}" if picked_models else " · 비교할 모델 두 대를 골라 주세요."))
        if len(S.model_compare) == 2 and not S.model_compare_ready:
            st.caption("모델을 바꾸려면 선택한 모델을 한 번 더 눌러 해제해 주세요.")
    if comparing and len(S.model_compare) == 2 and S.model_compare_ready:
        st.markdown("**비교할 항목 선택**")
        topic = st.selectbox(
            "어떤 점을 비교할까요?", ("화면·조작", "인쇄 기능", "토너·잉크", "직접 입력"),
            index=None, key="compare_topic", placeholder="비교 항목을 선택해 주세요", filter_mode=None,
        )
        custom = st.text_input("비교할 항목", placeholder="예: 자동 양면 인쇄와 인쇄 속도") if topic == "직접 입력" else ""
        comparison = custom.strip() if topic == "직접 입력" else topic
        action = "비교 질문으로 바꾸기" if S.stage == "start" and S.draft.strip() else "질문에 넣기"
        with st.container(key="compare_actions", horizontal=True, vertical_alignment="center", gap="small"):
            edit = st.button("모델 바꾸기")
            st.space("stretch")
            cancel = st.button("취소", key="cancel_compare_topic")
            submit = st.button(action, type="primary", disabled=not comparison)
        if submit:
            first, second = S.model_compare
            question = f"{first}와 {second}를 비교해 주세요. 비교 항목: {comparison}"
            _reset_consult()
            S.selected_model = None
            S.draft = question
            st.rerun()
        if edit:
            S.model_compare.pop()
            S.model_compare_ready = False
            st.rerun(scope="fragment")
        if cancel:
            st.rerun()
        return
    q = st.text_input(T.S2_SEARCH, key="model_search", placeholder="예: T830, L2805", label_visibility="collapsed")
    st.caption("모델명은 프린터 본체나 상자에서 확인할 수 있어요.")
    family = st.segmented_control("제품 유형", ("전체", "잉크젯", "레이저"), default="전체", required=True,
                                  label_visibility="collapsed")
    found = [(code, _line_of(code)) for _, codes in C.search_models(q) for code in codes
             if family == "전체" or family in _line_of(code)]
    if not found:
        st.html(f'<div class="ts-hint">{Y.e(T.S2_NO_MATCH.format(q=q))}</div>')
    if found:
        with st.container(key="model_grid", gap="small"):
            for start in range(0, len(found), 2):
                for slot, (code, product) in zip(st.columns(2, gap="small"), found[start:start + 2]):
                    with slot:
                        picked = code in S.model_compare if comparing else S.model_pending == code
                        image = C.approved_product_image(code)
                        if image:
                            st.image(str(image), width=72)
                        label = f"{code} · {product}" + (" · 선택됨" if picked else "")
                        if st.button(label, key=f"mrow_{code}{'_sel' if picked else ''}", width="stretch",
                                     icon=":material/check:" if picked else ":material/print:",
                                     disabled=comparing and len(S.model_compare) == 2 and not picked):
                            if comparing:
                                if picked:
                                    S.model_compare.remove(code)
                                else:
                                    S.model_compare.append(code)
                            else:
                                S.model_pending = code
                            st.rerun(scope="fragment")
    if not comparing:
        st.caption(f"선택한 모델 · {S.model_pending}" if S.model_pending else "선택한 모델이 없어요.")
    with st.container(key="model_actions", horizontal=True, vertical_alignment="center", gap="small"):
        if not comparing and st.button(T.S2_UNKNOWN):
            S.selected_model = None
            st.rerun()
        st.space("stretch")
        if st.button("취소", key="cancel_model"):
            st.rerun()
        if comparing and st.button("비교하기", type="primary", disabled=len(S.model_compare) != 2):
            S.model_compare_ready = True
            st.rerun(scope="fragment")
        if not comparing and st.button(T.S2_DONE, type="primary", disabled=not S.model_pending):
            S.selected_model = S.model_pending
            st.rerun()


# ------------------------------------------------------------------ S1 상담 시작
def _render_start() -> None:
    st.html(f'<h1 class="ts-h1">{Y.e(T.S1_HEADLINE)}</h1><p class="ts-sub">{Y.e(T.S1_SUB)}</p>')
    with st.container(key="askcard"):
        text = st.text_area("질문", key="draft", placeholder=T.S1_PLACEHOLDER, label_visibility="collapsed",
                            height=80)
        with st.container(horizontal=True, vertical_alignment="center"):
            question_models = C.resolve_model(text, None).question_models
            model_label = (f"✓ 선택한 모델 · {S.selected_model}" if S.selected_model else
                           f"질문 속 모델 · {', '.join(question_models)}" if question_models else
                           "모델 선택 · 선택 사항")
            model_clicked = st.button(model_label, icon=":material/print:")
            st.space("stretch")
            submitted = st.button(T.S1_SUBMIT, type="primary", icon=":material/arrow_forward:")
        if not S.selected_model and not question_models:
            st.caption("모델명을 몰라도 질문할 수 있어요.")
    if S.get("empty_warning"):
        st.html(f'<div class="ts-error">{Y.e(T.S1_EMPTY)}</div>')
    if question_models and S.selected_model and S.selected_model not in question_models:
        st.html(f'<p class="ts-hint">질문에 적힌 모델 · {Y.e(", ".join(question_models))}</p>')
    st.html('<h2 class="ts-task-heading">어떤 문제가 있나요?</h2>')
    icons = ("print", "description", "wifi", "document_scanner", "water_drop", "info")
    tasks = list(zip(T.S1_EXAMPLES.items(), icons, strict=True))
    with st.container(key="examples", gap="small"):
        for row in range(0, len(tasks), 3):
            for slot, ((label, q), icon) in zip(st.columns(3, gap="small"), tasks[row:row + 3]):
                with slot, st.container(key=f"task_{icon}", gap=None):
                    st.button(label, icon=f":material/{icon}:", on_click=_preview_example, args=(q,),
                              width="stretch", key=f"taskbtn{icon}")
                    st.html(f'<p class="ts-task-desc">{Y.e(T.S1_TASK_DESC[label])}</p>')
    with st.container(key="compare_entry", horizontal=True, vertical_alignment="center", gap="small"):
        st.html(f'<p class="ts-compare-desc"><strong>{Y.e(T.S1_COMPARE)}</strong> {Y.e(T.S1_COMPARE_DESC)}</p>',
                width="stretch")
        compare = st.button(T.S1_COMPARE, icon=":material/compare_arrows:", key="compare_open")
    if S.get("example_pending"):
        with st.container(key="replace_example", horizontal=True, vertical_alignment="center", gap="small"):
            st.html('<p class="ts-replace-q">작성 중인 질문이 있어요. 예시 질문으로 바꿀까요?</p>', width="content")
            st.space("stretch")
            if st.button("작성 중인 질문 유지"):
                S.pop("example_pending", None)
                st.rerun()
            st.button("예시로 바꾸기", on_click=_fill, args=(S.example_pending,), type="primary")
    st.html(f'<div class="ts-foot">{Y.e(C.scope_text()[0])}</div>')
    if model_clicked:
        _open_model_dialog(text)
    elif compare:
        _open_model_dialog(text, compare=True)
    if submitted:
        if not text.strip():
            S.empty_warning = True
            st.rerun()
        S.empty_warning = False
        _start_question(text.strip())


def _fill(q: str) -> None:
    S.pop("example_pending", None)
    S.draft = q
    S.empty_warning = False


def _preview_example(q: str) -> None:
    if S.draft.strip() and S.draft != q:
        S.example_pending = q
    else:
        _fill(q)


def _start_question(question: str) -> None:
    S.question = question
    S.decision = C.resolve_model(question, S.selected_model)
    S.cond = C.Conditions()
    S.transcript = []
    if S.decision.kind == "conflict":
        S.stage = "conflict"
    else:
        _plan_conditions()
    st.rerun()


def _plan_conditions() -> None:
    rules = C.pending_rules(S.question, S.decision.applied) if S.decision.kind == "ok" else []
    S.rules = [r.key for r in rules]
    S.rule_idx = 0
    S.stage = "confirm" if rules else "run"


# ------------------------------------------------------------------ 모델 충돌 (화면 전용)
def _render_conflict() -> None:
    d: C.ModelDecision = S.decision
    st.html(Y.user_bubble(S.question))
    with st.container(key="card_1"):
        st.html(f'<div class="ts-q">{Y.e(T.CONFLICT_TITLE)}</div>'
                f'<div class="ts-hint">{Y.e(T.CONFLICT_BODY)}</div>')
        with st.container(horizontal=True):
            products = ", ".join(f"{m} ({_line_of(m)})" for m in d.question_models)
            if st.button(f"질문에 적힌 모델 · {products}", type="primary"):
                S.selected_model = d.question_models[0] if len(d.question_models) == 1 else None
                S.decision = C.resolve_model(S.question, S.selected_model)
                _plan_conditions()
                st.rerun()
            if st.button(f"선택한 모델 · {d.selected} ({_line_of(d.selected)})"):
                S.request_question = C.retarget_question(S.question, d.question_models, d.selected)
                S.decision = C.ModelDecision("ok", [], d.selected)
                _plan_conditions()
                st.rerun()
            if st.button(T.CONFLICT_EDIT):
                _reset_consult(keep_draft=True)
                st.rerun()


# ------------------------------------------------------------------ S3 추가 확인
def _base_chips() -> list[tuple[str, str]]:
    d: C.ModelDecision = S.decision
    out = [("모델 ", m) for m in d.applied]
    sym = C.symptom_of(S.question, d.applied)
    if sym:
        out.append(("증상 ", sym))
    for r in C.CONDITION_RULES:
        if r.key in S.cond.labels:
            out.append((f"{r.chip} ", S.cond.labels[r.key]))
    return out


def _transcript() -> None:
    st.html(Y.user_bubble(S.question))
    for i, (ask, answer, choices) in enumerate(S.transcript, 1):
        st.html(f'<div class="ts-ask">확인 {i} · {Y.e(ask)}</div>{Y.user_bubble(answer)}'
                f'<div class="ts-choices">선택지: {Y.e(" · ".join(choices))}</div>')


def _render_confirm() -> None:
    rule = C.rule_by_key(S.rules[S.rule_idx])
    _transcript()
    with st.container(key="card_2"):
        st.html(Y.chips(_base_chips()) + f'<div class="ts-q">{Y.e(rule.question)}</div>'
                + (f'<div class="ts-hint">{Y.e(rule.hint)}</div>' if rule.hint else ""))
        labels = [o.label for o in rule.options]
        if "일반 용지함" in labels and "다용도(MP) 용지함" in labels:
            st.caption("평소 용지를 넣어 두는 곳은 일반 용지함이에요. 기기에 MP라고 표시된 곳에 넣었다면 다용도 용지함을 골라 주세요.")
        elif not rule.hint:
            st.caption("프린터에 표시된 상황에 맞는 안내를 찾기 위해 확인해요.")
        pick = st.radio(rule.question, labels, index=None, key=f"opt_{rule.key}", horizontal=True,
                        label_visibility="collapsed")
        option = next((o for o in rule.options if o.label == pick), None)
        free = ""
        if option and option.free_text:
            free = st.text_input(T.S3_OTHER_INPUT, key=f"free_{rule.key}", placeholder=T.S3_OTHER_INPUT,
                                 label_visibility="collapsed")
        with st.container(horizontal=True, horizontal_alignment="right"):
            label = "이 용지함으로 안내 보기" if pick and "용지함" in pick else "이 조건으로 안내 보기"
            confirm = st.button(label, type="primary", disabled=not C.option_ready(option, free))
    if confirm:
        S.cond.set(rule, option, free)
        S.transcript.append((rule.question, free.strip() if option.free_text else option.label,
                             [o.label for o in rule.options if not o.free_text]))
        S.rule_idx += 1
        if S.rule_idx >= len(S.rules):
            S.stage = "run"
        st.rerun()


# ------------------------------------------------------------------ S4 답변 준비 중 (실제 단계)
def _lookup_chunk(chunk_id: str):
    """화면 보조 정보(절·인쇄 쪽·원문)용 로컬 청크. 청크 파일이 없거나 색인과 다르면 None (evidence 값만 씀)."""
    from src.retrieval.base import get_chunks

    try:
        return get_chunks([chunk_id])[0]
    except Exception:  # noqa: BLE001 - 보조 정보라 실패해도 답변은 보인다
        return None


def _pipeline(question: str, pass_model: str | None, models: list[str], request_id: str,
              endpoint: str):
    """로컬 /agent/invoke 한 번 호출 (공식 평가와 같은 경로, 서버 로그 logs/agent.jsonl에 request_id로 남음).

    예전에는 화면이 retrieve()를 먼저 부르고 answer()가 다시 검색해 질문 임베딩·검색이 두 번 돌았다.
    작업 스레드에서 돌므로 session_state를 읽지 않는다 (스크립트 문맥이 없어 기본값만 보임) → endpoint를 인자로 받는다.
    """
    import requests

    q = C.api_question(question, pass_model)
    try:
        resp = requests.post(f"{endpoint}/agent/invoke", json={"question": q, "request_id": request_id},
                             timeout=TIMEOUT_SECONDS)
        try:
            body = resp.json()
        except ValueError:
            body = {"detail": resp.text[:200]}
        result = C.from_invoke(q, resp.status_code, body, models, _lookup_chunk)
    except requests.Timeout:
        result = C.from_invoke(q, 504, {"detail": "timeout"}, models, _lookup_chunk)
    except requests.RequestException as e:
        result = C.from_invoke(q, None, None, models, _lookup_chunk, error=type(e).__name__)
    return result


def _endpoint() -> str:
    # S7 입력칸(위젯 키)은 페이지를 옮기면 지워지므로 위젯이 아닌 키에 보관한 값을 읽는다
    return S.get("api_endpoint") or "http://127.0.0.1:8000"


def _run_answer() -> None:
    from src.common.schemas import AgentResult, Status

    d: C.ModelDecision = S.decision
    q = C.build_question(S.get("request_question", S.question), S.cond)
    _transcript()
    with st.container(key="card_3"):
        chip_html = Y.chips([c[1] for c in _base_chips()])
        if chip_html:  # 모델을 모르면 칩이 없다 (st.html은 빈 문자열을 받지 않음)
            st.html(chip_html)
        wait = st.empty()
        wait.html(_waiting_message(T.S4_DETAIL))
    import uuid

    if "request_future" not in S:
        S.request_id = f"ui-{uuid.uuid4().hex[:12]}"
        S.request_future = (_POOL.submit(_pipeline, q, d.pass_model, d.applied, S.request_id, _endpoint()),
                            time.perf_counter())
    fut, started = S.request_future
    slow_shown = False
    while not fut.done():
        elapsed = time.perf_counter() - started
        if not slow_shown and elapsed >= UI_SLOW_NOTICE_SECONDS:
            wait.html(_waiting_message(T.S4_SLOW))
            slow_shown = True
        if elapsed >= TIMEOUT_SECONDS:
            break
        time.sleep(0.2)
    if fut.done():
        try:
            result = fut.result()
        except Exception as e:  # noqa: BLE001 - 예상 못 한 예외도 생성 오류로 보여주고 입력은 유지
            result = AgentResult(status=Status.GENERATION_ERROR, requested_models=d.applied,
                                 failed_stage="generation", error=f"{type(e).__name__}: {e}")
    else:
        result = AgentResult(status=Status.TIMEOUT, requested_models=d.applied, failed_stage="timeout",
                             error=f"화면 대기 {TIMEOUT_SECONDS}초 초과")
    S.result = result
    S.pop("request_future", None)
    for key in ("panel", "panel_line", "guide_step", "guide_paths", "procedure_mode"):
        S.pop(key, None)
    S.stage = "result"
    S.feedback = None
    st.rerun()


def _waiting_message(detail: str) -> str:
    return ('<div class="ts-wait-status" role="status" aria-live="polite" aria-atomic="true" lang="ko">'
            '<span class="ts-wait-spinner" aria-hidden="true"></span>'
            f'<div><strong>{Y.e(T.S4_TITLE)}</strong><p>{Y.e(detail)}</p></div></div>')


# ------------------------------------------------------------------ S5 답변 결과
def _line_sources(line: C.AnswerLine, key: str, roles: list[str]) -> None:
    if not line.refs:
        return
    with st.container(horizontal=True, gap="small", width="content"):
        for n in line.refs:
            citation = S.result.citations[n - 1]
            if st.button(f"PDF {citation.pdf_page}쪽", key=f"ref_{key}_{n}", icon=":material/description:",
                         help=f"{roles[n - 1]}의 공식 설명서 보기 (PDF {citation.pdf_page}쪽)"):
                S.panel = n - 1
                S.panel_line = line
                st.rerun()


def _answer_line(line: C.AnswerLine, key: str, roles: list[str], label: str = "", number: int | None = None) -> None:
    step = line.no or number
    prefix = f"{step}. " if step else ""
    with st.container(key=f"answer_{key}", horizontal=True, vertical_alignment="center", gap="small"):
        heading = f'<h3>{Y.e(label)}</h3>' if label else ""
        display = line.text.replace("제공된 근거에서 확인되지 않습니다", "참고한 설명서에서 확인되지 않았어요")
        marker = ""
        if C.answer_type(S.question, S.decision.applied) in ("troubleshooting", "how_to"):
            if re.search(r"^\*{0,2}\[?(?:주의|경고|중요)\]?(?:\*\*|\s|:)|만지지 마십시오", display):
                marker = '<span class="ts-answer-marker warning"><span aria-hidden="true">⚠︎</span> 주의사항</span>'
            elif re.search(r"(?:연결되면|연결에 성공하면).{0,50}\[연결됨\]", display):
                marker = '<span class="ts-answer-marker">완료 확인</span>'
        st.html(f'<div class="ts-answer-line">{heading}{marker}<strong>{prefix}</strong>{Y.md(display)}</div>', width="stretch")
        _line_sources(line, key, roles)


def _comparison_groups(
    lines: list[C.AnswerLine], models: list[str], citations=(),
) -> tuple[dict, list[C.AnswerLine]]:
    groups = {}
    remaining = []
    model_subject = re.compile(r"(?:^|(?<=\.)\s+)(%s)(?:은|는)\s+" % "|".join(map(re.escape, models)))
    for line in lines:
        text = line.text.replace("**", "")
        item = re.fullmatch(r"(.+?)(?:\s*[—–]\s*|\s+-\s+)([^:：]+)\s*[:：]\s*(.+)", text)
        model_only = re.fullmatch(r"([A-Z0-9]+-[A-Z0-9]+)\s*[:：]\s*(.+)", text)
        if item:
            title, owners, detail = item.groups()
            # "DCP-T530DW — 화면: …"처럼 모델이 앞에 오는 줄도 같은 표로 (항목·모델 순서만 바꾼다)
            if owners.strip() not in models and title.strip() in models:
                title, owners = owners, title
        elif model_only and model_only[1] in models:
            owners, detail = model_only.groups()
            title = "모델별 안내"
        else:
            title, separator, detail = text.replace("：", ":", 1).partition(":")
            detail = detail.strip()
            subjects = list(model_subject.finditer(detail))
            if separator and title.strip() and subjects and subjects[0].start() == 0:
                values = []
                for i, subject in enumerate(subjects):
                    end = subjects[i + 1].start() if i + 1 < len(subjects) else len(detail)
                    model = subject[1]
                    value = detail[subject.end():end].strip()
                    if not value or any(other != model for other in C.extract(value)):
                        break
                    refs = [n for n in line.refs if n <= len(citations) and model in citations[n - 1].applicable_models]
                    values.append((model, value, C.AnswerLine(value, refs)))
                if len(values) == len(subjects):
                    for model, value, cell in values:
                        groups.setdefault(title.strip(), {}).setdefault(model, []).append((value, cell))
                    continue
            remaining.append(line)
            continue
        owners = owners.strip()
        if owners in models:
            groups.setdefault(title.strip(), {}).setdefault(owners, []).append((detail, line))
        elif set(C.extract(owners)) == set(models) and re.match(r"^(?:두 모델\s*모두|두 제품\s*모두|공통으로)\s*", detail):
            for model in models:
                groups.setdefault(title.strip(), {}).setdefault(model, []).append((detail, line))
        else:
            remaining.append(line)
    return groups, remaining


def _comparison_value(detail: str) -> str:
    # 짧은 사양 값은 라벨처럼 읽힌다. 문장과 설명서 원문은 그대로 둔다.
    return re.sub(r"(?<=[A-Z0-9%])\.$", "", detail) if len(detail) <= 72 else detail


def _comparison_actions() -> None:
    with st.container(key="comparison_result_actions", horizontal=True, vertical_alignment="center", gap="small"):
        if st.button("비교 모델 변경", icon=":material/print:"):
            _open_model_dialog(compare=True, edit_models=True)
        st.space("stretch")
        if st.button("다른 항목도 비교하기", icon=":material/compare_arrows:"):
            _open_model_dialog()


def _comparison_cell(detail: str, line: C.AnswerLine) -> str:
    sources = []
    for n in line.refs:
        citation = S.result.citations[n - 1]
        url = C.pdf_link(citation.source_url, citation.pdf_page)
        label = f"PDF {citation.pdf_page}쪽" if citation.pdf_page else "공식 설명서"
        if url and url.startswith(("https://", "http://")):
            sources.append(f'<a href="{Y.e(url)}" target="_blank" rel="noopener noreferrer">{Y.e(label)}</a>')
        else:
            sources.append(f'<span>{Y.e(label)}</span>')
    return (f'<p>{Y.md(_comparison_value(detail))}</p>'
            + (f'<div class="ts-comparison-citations">{"".join(sources)}</div>' if sources else ""))


def _render_comparison(groups: dict, models: list[str], notes: list[C.AnswerLine]) -> list[C.AnswerLine]:
    common = []
    differences = []
    incomplete = []
    for item, values in groups.items():
        left, right = (values.get(model, []) for model in models)
        if left and right and [d.strip().rstrip(".") for d, _ in left] == [d.strip().rstrip(".") for d, _ in right]:
            details = []
            for (detail, first), (_, second) in zip(left, right, strict=True):
                merged = C.AnswerLine(detail, list(dict.fromkeys([*first.refs, *second.refs])))
                details.append(_comparison_cell(detail, merged))
            common.append(f'<tr><th scope="row">{Y.e(item)}</th><td colspan="2">{"".join(details)}</td></tr>')
        else:
            cells = []
            for values_for_model in (left, right):
                copy = ("".join(_comparison_cell(detail, ln) for detail, ln in values_for_model)
                        or '<span class="ts-hint">이 답변에 모델별 값이 없어요.</span>')
                cells.append(f"<td>{copy}</td>")
            title = "버튼·메뉴 조작" if item == "조작" else item
            (differences if left and right else incomplete).append(f'<tr><th scope="row">{Y.e(title)}</th>{"".join(cells)}</tr>')
    remaining = []
    for note in notes:
        if re.match(r"^(?:공통(?:점| 설명)?\s*[:：]|두 모델\s*모두\b)", note.text):
            common.append(f'<tr><th scope="row">공통 안내</th><td colspan="2">{_comparison_cell(note.text, note)}</td></tr>')
        else:
            remaining.append(note)
    with st.container(key="compare_table", gap=None):
        topic = S.question.partition("비교 항목:")[2].strip()
        subtitle = f"모델 비교 · {topic}" if topic and len(topic) <= 36 else "모델 비교"
        headers = []
        for model in models:
            path = C.approved_product_image(model)
            photo = ""
            if path:
                mime = mimetypes.guess_type(path.name)[0]
                try:
                    data = base64.b64encode(path.read_bytes()).decode("ascii")
                    photo = f'<img src="data:{Y.e(mime)};base64,{data}" alt="">'
                except OSError:
                    pass
            headers.append(f'<th scope="col">{photo}<strong>{Y.e(model)}</strong>'
                           f'<span>{Y.e(_line_of(model))}</span></th>')
        sections = "".join(
            f'<tbody><tr class="ts-comparison-section"><th scope="rowgroup" colspan="3">{title}</th></tr>{"".join(rows)}</tbody>'
            for title, rows in (("공통점", common), ("차이점", differences), ("한 모델만 확인된 항목", incomplete)) if rows
        )
        st.html(f'<div class="ts-comparison-table-title"><p>{Y.e(subtitle)}</p>'
                '<h2 id="comparison-title">두 모델은 어떻게 다른가요?</h2></div>'
                '<table class="ts-product-comparison" aria-labelledby="comparison-title">'
                f'<thead><tr><th scope="col">비교 항목</th>{"".join(headers)}</tr></thead>{sections}</table>')
        _comparison_actions()
    return remaining


def _render_result() -> None:
    r = S.result
    d: C.ModelDecision = S.decision
    status = r.status.value
    kind, title, nxt = T.STATUS.get(status, ("info", status, ""))
    models = r.applied_models or d.applied or r.requested_models
    atype = C.answer_type(S.question, d.applied)
    if len(d.applied) == 2 and atype == "comparison":
        models = d.applied
    with st.container(key="result_question"):
        st.html(Y.user_bubble(S.question))
        if S.get("transcript"):
            with st.expander(T.S5_CONFIRMED_CONDITIONS):
                for ask, answer, _choices in S.transcript:
                    st.markdown(f"**{ask}**")
                    st.write(answer)

    if kind == "error":
        with st.container(key="card_4"):
            msg = T.API_DOWN if (r.error or "").startswith(C.API_UNREACHABLE) else title
            st.html(f'<div class="ts-notice err">{Y.e(msg)}<small>{Y.e(nxt)} · 질문·모델·조건은 그대로예요</small></div>')
            if st.button("같은 질문으로 다시 시도", type="primary"):
                S.stage = "run"
                st.rerun()
        _followup_bar(models)
        return
    if status in ("out_of_scope", "insufficient_evidence"):
        with st.container(key="card_5"):
            msg = title
            extra = C.scope_text()[1] if status == "insufficient_evidence" else ""
            st.html(f'<div class="ts-notice warn">{Y.e(msg)}'
                    + (f"<small>{Y.e(extra)}</small>" if extra else "") + "</div>")
            with st.expander("지원 모델 보기"):
                for t, codes in C.model_groups():
                    st.markdown(f"**{t}** · " + ", ".join(codes))
            edit_label = "모델명이나 화면 메시지 추가하기" if status == "insufficient_evidence" else "질문 수정"
            if st.button(edit_label, key="edit_q", type="primary"):
                _reset_consult(keep_draft=True)
                st.rerun()
        # 범위 밖 모델에 대해 '더 물어보세요'라고 하지 않는다
        _followup_bar([] if status == "out_of_scope" else models)
        return

    offers_resolution = atype in ("troubleshooting", "how_to")
    lines = C.parse_answer(r.answer or "", [c.chunk_id for c in r.citations])
    cond_line, lead, rest = C.split_lead(lines)
    roles = C.citation_roles(lines, len(r.citations), atype)
    groups, notes = (_comparison_groups([lead, *rest], models, r.citations)
                     if lead and atype == "comparison" and len(models) == 2 else ({}, []))
    with st.container(key="card_6"):
        if status in ("unsupported_confirmed", "partial"):
            st.html(f'<div class="ts-notice {"warn" if status == "partial" else "fact"}>'
                    f'{Y.e("일부 정보만 확인했어요." if status == "partial" else "공식 자료에서 지원하지 않는 기능으로 확인했어요.")}</div>')
        # ① 모델·조건 한 줄, 한 곳
        line = " · ".join(S.cond.summary_line(models, C.symptom_of(S.question, models)))
        if not groups:
            with st.container(key="s5head", horizontal=True, vertical_alignment="center"):
                if atype == "comparison" and models:
                    topic = S.question.partition("비교 항목:")[2].strip()
                    heading = f"{topic} 비교" if topic and len(topic) <= 36 else "모델 비교"
                    chips = "".join(f'<span>{Y.e(model)}</span>' for model in models)
                    st.html(f'<div class="ts-comparison-head"><h2>{Y.e(heading)}</h2>'
                            f'<div class="ts-comparison-chips" aria-label="비교한 모델">{chips}</div></div>')
                else:
                    st.html(f'<span class="ts-ok">답변에 적용한 모델과 조건</span><span class="ts-line">{Y.e(line)}</span>',
                            width="content")
                st.space("stretch")
                if S.get("rules") and st.button(T.S5_CHANGE_CONDITION, key="chg"):
                    S.feedback, S.s5p = "not", T.S5P_OPTIONS[2]
        if cond_line:
            _answer_line(cond_line, "condition", roles)
        part = C.partial_models(r.requested_models, r.applied_models)
        if part:
            st.html(f'<div class="ts-notice warn">{Y.e(T.S5_PARTIAL.format(found=", ".join(part[0]), missing=", ".join(part[1])))}</div>')
        # 명시적으로 표시된 무선 설정 대안만 접고, 그 외의 답변은 원래 순서로 표시한다.
        alternatives = []
        if atype == "how_to":
            for i, ln in enumerate(rest):
                text = ln.text.replace("**", "").strip()
                for pattern, title in _WIRELESS_ALTERNATIVES:
                    if pattern.match(text):
                        alternatives.append((i, title))
                        break
        main_end = alternatives[0][0] if alternatives else len(rest)
        plan = (C.guide_plan([lead, *rest[:main_end]])
                if lead and offers_resolution and not alternatives and not groups else None)
        if groups:
            notes = _render_comparison(groups, models, notes)
            if notes:
                st.markdown("### 추가 설명")
                for i, ln in enumerate(notes):
                    _answer_line(ln, f"compare_note_{i}", roles)
        elif plan:
            paths, outro = plan
            multi = len(paths) > 1
            mode = st.segmented_control(T.S5_PROCEDURE_MODE, (T.S5_ALL_STEPS, T.S5_GUIDED_STEPS),
                                        default=T.S5_ALL_STEPS, required=True, key="procedure_mode")
            guided = mode == T.S5_GUIDED_STEPS
            # 단계별 모드: 번호 없는 공식 주의 문구만 위에 모아 보이고, 번호 단계는 제 차례에 보인다
            safety = [ln for ln in outro if _SAFETY_COPY.search(ln.text)] if guided else []
            for i, path in enumerate(paths):
                for j, ln in enumerate(path.intro):
                    _answer_line(ln, f"path_intro_{i}_{j}", roles)
                if guided:
                    notes_safety = [n for group in path.notes.values() for n in group if _SAFETY_COPY.search(n.text)]
                    _guided_procedure(path.steps, roles, i if multi else None, path.notes, [*safety, *notes_safety])
                else:
                    for j, ln in enumerate(path.steps):
                        _answer_line(ln, f"path_step_{i}_{j}", roles,
                                     T.S5_LEAD[atype] if not multi and j == 0 else "")
                        for k, note in enumerate(path.notes.get(j, [])):
                            _answer_line(note, f"path_note_{i}_{j}_{k}", roles)
            for j, ln in enumerate(outro):
                if ln not in safety:
                    _answer_line(ln, f"path_outro_{j}", roles)
        elif lead:
            procedure = [lead, *rest[:main_end]]
            start = next((i for i, ln in enumerate(procedure) if ln.no is not None), len(procedure))
            steps = procedure[start:]
            if offers_resolution and not alternatives and C.can_guide_steps(steps):
                for i, ln in enumerate(procedure[:start]):
                    _answer_line(ln, f"procedure_intro_{i}", roles)
                mode = st.segmented_control(T.S5_PROCEDURE_MODE, (T.S5_ALL_STEPS, T.S5_GUIDED_STEPS),
                                            default=T.S5_ALL_STEPS, required=True, key="procedure_mode")
                if mode == T.S5_GUIDED_STEPS:
                    _guided_procedure(steps, roles)
                else:
                    for i, ln in enumerate(steps):
                        _answer_line(ln, f"procedure_{i}", roles, T.S5_LEAD[atype] if i == 0 else "")
            else:
                label = "제어판에서 연결" if alternatives else (
                    "조치 순서" if not lead.no and any(ln.no for ln in rest) else T.S5_LEAD.get(atype, T.S5_LEAD[None])
                )
                _answer_line(lead, "lead", roles, label)
                for i, ln in enumerate(rest[:main_end]):
                    _answer_line(ln, str(i), roles)
        for j, (start, title) in enumerate(alternatives):
            end = alternatives[j + 1][0] if j + 1 < len(alternatives) else len(rest)
            with st.expander(title, expanded=any(_SAFETY_COPY.search(ln.text) for ln in rest[start:end])):
                for i in range(start, end):
                    _answer_line(rest[i], str(i), roles)
        if r.citations:
            documents: dict[str, dict[int, int]] = {}
            for i, c in enumerate(r.citations):
                documents.setdefault(c.document_title or c.document_id, {}).setdefault(c.pdf_page, i)
            with st.expander("참고한 설명서"):
                for doc, pages in documents.items():
                    st.markdown(f"**{doc}**")
                    with st.container(horizontal=True, gap="small"):
                        for page, i in pages.items():
                            if st.button(f"PDF {page}쪽", key=f"source_page_{i}", icon=":material/description:"):
                                S.panel = i
                                S.panel_line = None
                                st.rerun()
        if offers_resolution:
            st.markdown(f"**{T.S5_RESOLUTION_QUESTION}**")
        with st.container(horizontal=True, vertical_alignment="center"):
            if atype == "comparison" and len(models) == 2 and not groups:
                _comparison_actions()
            elif atype == "spec":
                if st.button("다른 기능도 확인하기"):
                    _ask_again(f"{models[0]} " if len(models) == 1 else "")
                    st.rerun()
            elif offers_resolution:
                if st.button(T.S5_SOLVED, type="primary", icon=":material/check_circle:", key="fb_solved"):
                    S.feedback = "solved"
                if st.button(T.S5_NOT_SOLVED, icon=":material/help:", key="fb_not"):
                    S.feedback = "not"
    if offers_resolution and S.get("feedback") == "solved":
        st.html(f'<div class="ts-resolved" role="status">{Y.e(T.S5_THANKS)}</div>')
    elif (offers_resolution or S.get("rules")) and S.get("feedback") == "not":
        _not_solved(models, lines)
    _followup_bar(models, atype)


def _guided_procedure(steps: list[C.AnswerLine], roles: list[str], path: int | None = None,
                      notes: dict[int, list[C.AnswerLine]] | None = None,
                      cautions: list[C.AnswerLine] | None = None) -> None:
    key = "guide_step" if path is None else f"guide_step_{path}"
    positions = S if path is None else S.setdefault("guide_paths", {})
    index = min(positions.get(key, 0), len(steps) - 1)
    step = steps[index]
    with st.container(key="guided_procedure" if path is None else f"guided_procedure_{path}"):
        # 다른 단계에 있는 주의 문구도 함께 보이되, 번호를 떼서 '지금 할 단계'와 헷갈리지 않게 한다
        cautions = [*(cautions or []), *(C.AnswerLine(ln.text, ln.refs) for ln in steps
                                         if ln is not step and _SAFETY_COPY.search(ln.text))]
        if cautions:
            st.markdown(f"**{T.S5_GUIDED_CAUTION}**")
            for k, ln in enumerate(cautions):
                _answer_line(ln, f"{key}_caution_{k}", roles)
        st.caption(f"전체 {len(steps)}단계 중 {index + 1}단계")
        st.progress((index + 1) / len(steps))
        _answer_line(step, f"{key}_line_{index}", roles, T.S5_LEAD["how_to"] if index == 0 else "")
        for k, note in enumerate((notes or {}).get(index, [])):
            _answer_line(note, f"{key}_note_{index}_{k}", roles)
        with st.container(horizontal=True, gap="small"):
            if st.button("이전 단계", key=f"{key}_prev", disabled=index == 0, icon=":material/arrow_back:"):
                positions[key] = index - 1
                st.rerun()
            if st.button("다음 단계", key=f"{key}_next", disabled=index == len(steps) - 1, icon=":material/arrow_forward:"):
                positions[key] = index + 1
                st.rerun()


# ------------------------------------------------------------------ S6 공식 설명서 패널
def _panel() -> None:
    from src.retrieval.base import get_chunks

    r = S.result
    lines = C.parse_answer(r.answer or "", [c.chunk_id for c in r.citations])
    idx = S.panel
    c = r.citations[idx]
    selected = S.get("panel_line") or next((ln for ln in lines if idx + 1 in ln.refs), None)
    with st.container(key="evidence"):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.html(f'<h2 id="evidence-title" class="ts-evidence-title">{Y.e(T.S6_TITLE)}</h2>', width="content")
            st.space("stretch")
            if st.button("근거 닫기", icon=":material/close:"):
                S.pop("panel", None)
                S.pop("panel_line", None)
                st.rerun()
        mine = set(S.decision.applied) if S.get("decision") else set()
        pills = "".join(
            f'<span class="ts-mpill me">{Y.e(m)} ✓</span>' if m in mine else f'<span class="ts-mpill">{Y.e(m)}</span>'
            for m in c.applicable_models)
        page = f'PDF {Y.e(c.pdf_page)}쪽'
        if c.printed_page:
            page += f' · 인쇄본 {Y.e(c.printed_page)}쪽'
        source_kind = C.source_kind(c.document_id)
        if source_kind:
            page = f"{Y.e(source_kind)} · {page}"
        # 정보 위계: 문서명 → 관련 절 → PDF·인쇄 쪽 → 적용 모델 → 원문 발췌 → PDF 열기
        section = f'<p class="ts-evidence-section">{Y.e(c.section)}</p>' if c.section else ""
        head = (f'<h3>{Y.e(c.document_title or c.document_id)}</h3>{section}'
                f'<p class="ts-evidence-page">{page}</p>')
        st.html(f'<div class="ts-evidence-context">{head}</div>')
        if pills:
            mine_hit = any(m in mine for m in c.applicable_models)
            verdict = ("선택한 모델에 해당하는 내용이에요." if mine_hit else
                       "선택한 모델이 이 적용 모델 목록에 없어요." if mine else "")
            st.html(f'<div class="ts-evidence-meta"><div><div class="ts-evidence-meta-label">{Y.e(T.S6_MODELS)}</div>'
                    f'<div class="ts-evidence-models">{pills}</div>'
                    + (f'<p class="ts-evidence-verdict{" ok" if mine_hit else ""}">{Y.e(verdict)}</p>' if verdict else "")
                    + '</div></div>')
        link = C.pdf_link(c.source_url, c.pdf_page)
        try:
            text = get_chunks([c.chunk_id])[0].text
            paragraphs = Y.excerpt_paragraphs(text)
            if paragraphs:
                words = set(re.findall(r"[가-힣A-Za-z0-9]{2,}", selected.text)) if selected else set()
                sentences = [Y.excerpt_sentences(part) for part in paragraphs]
                scores = [(len(words.intersection(re.findall(r"[가-힣A-Za-z0-9]{2,}", sentence))), i, j)
                          for i, paragraph in enumerate(sentences) for j, sentence in enumerate(paragraph)]
                best, row, column = max(scores, key=lambda match: match[0])
                focused = S.get("panel_line") is not None and best >= 2
                with st.expander("설명서 발췌 보기 · 텍스트 원문", expanded=True):
                    body = []
                    for i, paragraph in enumerate(sentences):
                        rendered = []
                        for j, sentence in enumerate(paragraph):
                            copy = Y.e(sentence)
                            if (i, j) == (row, column) and best >= 2:
                                copy = f'<mark class="ts-evidence-current">{copy}</mark>'
                            elif j == 0:
                                copy = re.sub(r"^\[(중요|주의|경고)\]", r'<strong class="ts-evidence-note">[\1]</strong>', copy)
                            rendered.append(copy)
                        body.append(f'<p>{" ".join(rendered)}</p>')
                    if focused:
                        before = (f'<details><summary>앞부분 읽기</summary>{"".join(body[:row])}</details>'
                                  if row else "")
                        after = (f'<details><summary>뒷부분 읽기</summary>{"".join(body[row + 1:])}</details>'
                                 if row + 1 < len(body) else "")
                        content = f'{before}{body[row]}{after}'
                    else:
                        content = "".join(body)
                    st.html(f'<div class="ts-evidence-copy">{content}</div>')
        except Exception as e:  # noqa: BLE001 - 원문 발췌는 보조. 실패해도 출처 정보는 보인다
            st.caption("이 화면에서 발췌를 열 수 없어요. 공식 PDF에서 해당 쪽을 확인해 주세요."
                       if link else "이 화면에서 설명서 발췌를 열 수 없어요.")
        if link:
            st.link_button("공식 PDF 열기", link, icon=":material/open_in_new:")
        if c.pdf_page and _local_preview_allowed() and st.checkbox("PDF 원본 페이지 미리보기 · 이미지", key=f"preview_{idx}"):
            image = C.preview_pdf_page(c.document_id, c.pdf_page)
            if image:
                st.image(image, caption=f"공식 PDF {c.pdf_page}쪽 · 로컬 원본 페이지 이미지 (위 발췌는 텍스트 원문)",
                         width="stretch")
            else:
                st.caption("로컬 PDF에서 이 쪽을 열 수 없어요. 공식 PDF 링크에서 확인해 주세요.")
        if len(r.citations) > 1:
            with st.expander("답변에 참고한 다른 부분"):
                with st.container(horizontal=True, gap="small"):
                    for j, other in enumerate(r.citations):
                        if j != idx and st.button(f"PDF {other.pdf_page}쪽 · 발췌 {j + 1}", key=f"sw_{j}"):
                            S.panel = j
                            S.panel_line = None
                            st.rerun()


def _local_preview_allowed() -> bool:
    headers = st.context.headers
    host = headers.get("Host", "").partition(":")[0].lower()
    proxied = headers.get("Forwarded") or headers.get("X-Forwarded-Host")
    return not proxied and st.get_option("server.address") == "127.0.0.1" and host in ("127.0.0.1", "localhost")


# ------------------------------------------------------------------ S5′ 아직 안 돼요
def _not_solved(models: list[str], lines: list[C.AnswerLine]) -> None:
    with st.container(key="card_7"):
        st.html(f'<div class="ts-q" style="font-size:16px">{Y.e(T.S5P_TITLE)}</div>')
        pick = st.radio(T.S5P_TITLE, T.S5P_OPTIONS, horizontal=True, label_visibility="collapsed", key="s5p_pick",
                        index=T.S5P_OPTIONS.index(S.s5p) if S.get("s5p") in T.S5P_OPTIONS else None)
        S.s5p = pick
        model = ", ".join(models) or "제 프린터"
        if pick == T.S5P_OPTIONS[0]:
            msg = S.cond.values.get("lcd_message", "같은")
            q = T.S5P_MESSAGE_Q.format(model=model, message=msg)
            st.html(f'<blockquote class="ts-requery">{Y.e(q)}</blockquote>')
            st.button("이 질문으로 다시 묻기", on_click=_ask_again, args=(q,), type="primary", icon=":material/replay:")
        elif pick == T.S5P_OPTIONS[1] and lines:
            step = st.selectbox(T.S5P_STEP_PICK, [ln.text for ln in lines], filter_mode=None)
            st.button("이 부분으로 다시 질문", on_click=_ask_again, args=(T.S5P_STEP_Q.format(model=model, step=step),))
        elif pick == T.S5P_OPTIONS[2]:
            _edit_conditions()
        st.html(f'<div class="ts-hint">{Y.e(T.S5P_NO_GUESS)}</div>')


def _edit_conditions() -> None:
    rules = [C.rule_by_key(k) for k in (S.get("rules") or [])]
    if not rules:
        st.html('<div class="ts-hint">이 질문에는 바꿀 조건이 없어요. 질문을 고쳐서 다시 물어보세요.</div>')
        return
    picks = {}
    with st.container(horizontal=True):
        for r in rules:
            labels = [o.label for o in r.options if not o.free_text]
            cur = C.current_option_label(r, S.cond)
            chip = cur or "none"
            picks[r] = st.selectbox(r.chip, labels, index=labels.index(cur) if cur in labels else len(labels) - 1,
                                    key=f"edit_{r.key}_{chip}", width=220, filter_mode=None)
    if any(p == "다용도(MP) 용지함" for p in picks.values()):
        st.html('<div class="ts-hint">다용도(MP) 용지함으로 바꾸면 → PDF 337쪽(인쇄 331쪽) 별도 절로 다시 답변</div>')
    if st.button(T.S5P_RERUN, type="primary"):
        for r, label in picks.items():
            S.cond.set(r, next(o for o in r.options if o.label == label))
        S.feedback = None
        S.stage = "run"
        st.rerun()


def _ask_again(q: str) -> None:
    keep_model = S.selected_model
    _reset_consult()
    S.selected_model = keep_model
    S.draft = q


def _followup_bar(models: list[str], atype: str | None = None) -> None:
    if atype == "comparison":
        label = "다른 비교 항목이나 궁금한 점을 입력해 주세요"
    else:
        label = T.S5_FOLLOWUP.format(model=", ".join(models)) if models else T.S1_HEADLINE
    with (st.container(key="followbar"), st.form("followup", border=False),
          st.container(horizontal=True, vertical_alignment="center")):
        q = st.text_input(label, key="followup_q", placeholder=label, label_visibility="collapsed", width="stretch")
        sent = st.form_submit_button("보내기", type="primary")
    if sent and q.strip():
        keep = S.selected_model or (models[0] if len(models) == 1 else None)
        _reset_consult()
        S.selected_model = keep
        _start_question(q.strip())


# ------------------------------------------------------------------ 진입점
def render() -> None:
    _init()
    st.html("<script>document.documentElement.lang = 'ko';</script>", unsafe_allow_javascript=True)
    st.html(Y.CSS + Y.CONSULT_REDESIGN_CSS + Y.DESIGN_V2_CSS)
    _topbar()
    stage = S.stage
    if stage == "start":
        _render_start()
    elif stage == "conflict":
        _render_conflict()
    elif stage == "confirm":
        _render_confirm()
    elif stage == "run":
        _run_answer()
    elif stage == "result":
        if "panel" in S and S.result.citations:
            with st.container(key="answer_and_evidence"):
                answer, source = st.columns((3, 2), gap="medium")
                with answer:
                    _render_result()
                with source:
                    _panel()
        else:
            _render_result()
