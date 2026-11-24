"""S1~S6 상담 화면. 서비스 기획안 v1.4 6장 화면 시안(7~10쪽)의 구성·순서를 따른다.

답변은 로컬 /agent/invoke로 받는다 (공식 평가와 같은 경로, 서버 로그에 request_id로 남음).
S6의 절·인쇄 쪽·원문 발췌는 이 PC의 청크 파일(data/processed/chunks.jsonl)에서 채운다.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import streamlit as st

from src import app_text as T
from src.common.config import TIMEOUT_SECONDS, UI_SLOW_NOTICE_SECONDS
from src.ui import consult as C
from src.ui import style as Y

_POOL = ThreadPoolExecutor(max_workers=2)
S = st.session_state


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
              "panel", "empty_warning"):
        S.pop(k, None)
    S.stage = "start"
    S.transcript = []
    S.draft = restore




# ------------------------------------------------------------------ 상단 바
def _topbar() -> None:
    # 가로 컨테이너: 좁은 화면에서도 로고와 메뉴가 한 줄 (st.columns는 640px 아래에서 세로로 쌓인다)
    with st.container(key="topbar", horizontal=True, vertical_alignment="center"):
        st.html('<div class="ts-top"><span class="ts-logo"></span>'
                f'<span class="ts-brand">{Y.e(T.APP_TITLE)}</span></div>', width="content")
        st.space("stretch")
        models = S.decision.applied if S.get("decision") and S.stage in ("confirm", "run") else []
        if len(models) == 1:
            st.html(f'<span class="ts-pill">{Y.e(models[0])}<small>{Y.e(_line_of(models[0]))}</small></span>',
                    width="content")
        else:
            with st.container(key="topnav", horizontal=True, width="content", gap="small"):
                if st.button(T.NEW_CONSULT, key="nav_new"):
                    _reset_consult()
                    st.rerun()
                if st.button("지원 모델", key="nav_models"):
                    _model_dialog()


def _line_of(model: str) -> str:
    for title, codes in C.model_groups():
        if model in codes:
            return "잉크젯" if "잉크젯" in title else "흑백 레이저"
    return ""


# ------------------------------------------------------------------ S2 모델 선택 (모달, 닫아도 입력 보존)
@st.dialog(T.S2_TITLE)
def _model_dialog() -> None:
    S.setdefault("model_temp", S.selected_model)
    q = st.text_input(T.S2_SEARCH, key="model_search", placeholder="예: T830, L2805", label_visibility="collapsed")
    found = dict(C.search_models(q))
    if q and not found:
        st.html(f'<div class="ts-hint">{Y.e(T.S2_NO_MATCH.format(q=q))}</div>')
    for title, codes in C.model_groups():
        st.html(f'<div class="ts-label" style="font-weight:700;color:#444">{Y.e(title.replace(" 공통 온라인 사용자 설명서", " 설명서"))}</div>')
        shown = found.get(title, [] if q else codes)
        if not shown:
            st.html('<div class="ts-hint" style="padding-left:8px">검색어와 일치하는 모델 없음</div>')
        for code in shown:
            picked = S.model_temp == code
            # 시안: 선택된 행은 회색 바탕 + 오른쪽 '✓ 선택됨'. 키 접미사로 CSS가 구분한다
            if st.button(f"{code}  :green[✓ 선택됨]" if picked else code, key=f"mrow_{code}{'_sel' if picked else ''}",
                         width="stretch"):
                S.model_temp = code
                st.rerun(scope="fragment")
    st.html(f'<div class="ts-hint" style="margin-top:10px">{Y.e(T.S2_GUIDE)}</div>')
    with st.container(horizontal=True):
        if st.button(T.S2_UNKNOWN):
            S.selected_model = None
            S.pop("model_temp", None)
            st.rerun()
        st.space("stretch")
        if st.button(T.S2_DONE, type="primary", disabled=S.model_temp is None):
            S.selected_model = S.model_temp
            S.pop("model_temp", None)
            st.rerun()


# ------------------------------------------------------------------ S1 상담 시작
def _render_start() -> None:
    st.html(f'<div class="ts-h1">{Y.e(T.S1_HEADLINE)}</div><div class="ts-sub">{Y.e(T.S1_SUB)}</div>')
    with st.container(key="askcard"), st.form("ask", border=False):
        text = st.text_area("질문", key="draft", placeholder=T.S1_PLACEHOLDER, label_visibility="collapsed",
                            height=80)
        with st.container(horizontal=True, vertical_alignment="center"):
            model_label = f"＋ {S.selected_model}" if S.selected_model else f"{T.S2_SELECT_BUTTON}  ·  {T.S2_OPTIONAL}"
            model_clicked = st.form_submit_button(model_label)
            st.space("stretch")
            submitted = st.form_submit_button(T.S1_SUBMIT, type="primary")
    if S.get("empty_warning"):
        st.html(f'<div class="ts-error">{Y.e(T.S1_EMPTY)}</div>')
    with st.container(key="examples", horizontal=True):
        st.html('<span class="ts-label">예시</span>', width="content")
        for label, q in T.S1_EXAMPLES.items():
            st.button(label, on_click=_fill, args=(q,))
    st.html(f'<div class="ts-foot">{Y.e(C.scope_text()[0])}</div>')
    if model_clicked:
        _model_dialog()
    if submitted:
        if not text.strip():
            S.empty_warning = True
            st.rerun()
        S.empty_warning = False
        _start_question(text.strip())


def _fill(q: str) -> None:
    S.draft = q
    S.empty_warning = False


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
                f'<div class="ts-hint">{Y.e(T.CONFLICT_BODY.format(q_models=", ".join(d.question_models), selected=d.selected))}</div>')
        with st.container(horizontal=True):
            for m in [*d.question_models, d.selected]:
                if st.button(m, key=f"pick_{m}"):
                    if m == d.selected and m not in d.question_models:
                        S.decision = C.ModelDecision("ok", [], m, pass_model=m)
                    else:
                        S.selected_model = m
                        S.decision = C.ModelDecision("ok", d.question_models, m, pass_model=None)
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
        pick = st.radio(rule.question, labels, index=None, key=f"opt_{rule.key}", horizontal=True,
                        label_visibility="collapsed")
        option = next((o for o in rule.options if o.label == pick), None)
        free = ""
        if option and option.free_text:
            free = st.text_input(T.S3_OTHER_INPUT, key=f"free_{rule.key}", placeholder=T.S3_OTHER_INPUT,
                                 label_visibility="collapsed")
        with st.container(horizontal=True, horizontal_alignment="right"):
            confirm = st.button(T.S3_CONFIRM, type="primary", disabled=not C.option_ready(option, free))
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


def _pipeline(question: str, pass_model: str | None, models: list[str], progress: dict, request_id: str,
              endpoint: str):
    """로컬 /agent/invoke 한 번 호출 (공식 평가와 같은 경로, 서버 로그 logs/agent.jsonl에 request_id로 남음).

    예전에는 화면이 retrieve()를 먼저 부르고 answer()가 다시 검색해 질문 임베딩·검색이 두 번 돌았다.
    작업 스레드에서 돌므로 session_state를 읽지 않는다 (스크립트 문맥이 없어 기본값만 보임) → endpoint를 인자로 받는다.
    """
    import requests

    progress["step"] = 1
    q = C.api_question(question, pass_model)
    try:
        resp = requests.post(f"{endpoint}/agent/invoke", json={"question": q, "request_id": request_id},
                             timeout=TIMEOUT_SECONDS)
        try:
            body = resp.json()
        except ValueError:
            body = {"detail": resp.text[:200]}
        result = C.from_invoke(q, resp.status_code, body, models, _lookup_chunk)
    except requests.RequestException as e:
        result = C.from_invoke(q, None, None, models, _lookup_chunk, error=type(e).__name__)
    progress["step"] = 3
    return result


def _endpoint() -> str:
    # S7 입력칸(위젯 키)은 페이지를 옮기면 지워지므로 위젯이 아닌 키에 보관한 값을 읽는다
    return S.get("api_endpoint") or "http://127.0.0.1:8000"


def _run_answer() -> None:
    from src.common.schemas import AgentResult, Status

    d: C.ModelDecision = S.decision
    q = C.build_question(S.question, S.cond)
    _transcript()
    model_label = ", ".join(d.applied) or "질문 속 모델"
    labels = [T.S4_STEPS[0], T.S4_STEPS[1].format(model=model_label), T.S4_STEPS[2]]
    with st.container(key="card_3"):
        chip_html = Y.chips([c[1] for c in _base_chips()])
        if chip_html:  # 모델을 모르면 칩이 없다 (st.html은 빈 문자열을 받지 않음)
            st.html(chip_html)
        box = st.empty()
        slow = st.empty()
        st.html(f'<div class="ts-wait">{Y.e(T.S4_TITLE)}<b>보내기</b></div>')
    progress = {"step": 0}
    import uuid

    S.request_id = f"ui-{uuid.uuid4().hex[:12]}"
    fut = _POOL.submit(_pipeline, q, d.pass_model, d.applied, progress, S.request_id, _endpoint())
    started = time.perf_counter()
    shown = -1
    while not fut.done():
        elapsed = time.perf_counter() - started
        if progress["step"] != shown:
            shown = progress["step"]
            box.html(Y.steps(labels, shown))
        if elapsed >= UI_SLOW_NOTICE_SECONDS:
            slow.html(f'<div class="ts-hint">{Y.e(T.S4_SLOW)}</div>')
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
    S.stage = "result"
    S.feedback = None
    st.rerun()


# ------------------------------------------------------------------ S5 답변 결과
def _render_result() -> None:
    r = S.result
    d: C.ModelDecision = S.decision
    status = r.status.value
    kind, title, nxt = T.STATUS.get(status, ("info", status, ""))
    models = r.applied_models or d.applied or r.requested_models
    st.html(Y.user_bubble(S.question))

    if kind == "error":
        with st.container(key="card_4"):
            msg = T.API_DOWN if (r.error or "").startswith(C.API_UNREACHABLE) else title
            st.html(f'<div class="ts-notice err">{Y.e(msg)}<small>{Y.e(nxt)} · 질문·모델·조건은 그대로예요</small></div>')
            if st.button(T.RETRY, type="primary"):
                S.stage = "run"
                st.rerun()
            with st.expander("오류 기록 (팀 확인용)"):
                # request_id로 서버 기록(logs/agent.jsonl)을 찾을 수 있다 — S7 '서버 요청 로그'와 같은 기록
                st.write({"request_id": S.get("request_id"), "status": status, "failed_stage": r.failed_stage,
                          "error": r.error, "endpoint": _endpoint()})
        _followup_bar(models)
        return
    if status in ("out_of_scope", "insufficient_evidence"):
        with st.container(key="card_5"):
            msg = r.answer if status == "out_of_scope" and r.answer else title
            extra = C.scope_text()[1] if status == "insufficient_evidence" else ""
            st.html(f'<div class="ts-notice warn">{Y.e(msg)}'
                    + (f"<small>{Y.e(extra)}</small>" if extra else "") + "</div>")
            with st.expander("지원 모델 10종 보기"):
                for t, codes in C.model_groups():
                    st.markdown(f"**{t}** · " + ", ".join(codes))
            if st.button("질문 수정", key="edit_q"):
                _reset_consult(keep_draft=True)
                st.rerun()
        # 범위 밖 모델에 대해 '더 물어보세요'라고 하지 않는다
        _followup_bar([] if status == "out_of_scope" else models)
        return

    atype = C.answer_type(S.question, models)
    lines = C.parse_answer(r.answer or "", [c.chunk_id for c in r.citations])
    cond_line, lead, rest = C.split_lead(lines)
    roles = C.citation_roles(lines, len(r.citations), atype)
    with st.container(key="card_6"):
        # ① 모델·조건 한 줄, 한 곳
        line = " · ".join(S.cond.summary_line(models, C.symptom_of(S.question, models)))
        with st.container(key="s5head", horizontal=True, vertical_alignment="center"):
            st.html(f'<span class="ts-ok">{Y.e(T.S5_APPLIED)}</span><span class="ts-line">{Y.e(line)}</span>'
                    + (Y.refs(cond_line.refs, lite_first=True) if cond_line else ""), width="content")
            st.space("stretch")
            if S.get("rules") and st.button(T.S5_CHANGE_CONDITION, key="chg"):
                S.feedback, S.s5p = "not", T.S5P_OPTIONS[2]
        if cond_line:
            st.html(f'<div class="ts-hint" style="margin-top:8px">{Y.md(cond_line.text)}</div>')
        part = C.partial_models(r.requested_models, r.applied_models)
        if part:
            st.html(f'<div class="ts-notice warn">{Y.e(T.S5_PARTIAL.format(found=", ".join(part[0]), missing=", ".join(part[1])))}</div>')
        # ② 첫 조치·결론은 가장 크게
        if lead:
            label = T.S5_LEAD.get(atype, T.S5_LEAD[None]) + (f" · {lead.no}단계" if lead.no else "")
            st.html(f'<div class="ts-first"><small>{Y.e(label)}</small><div>{Y.md(lead.text)}{Y.refs(lead.refs)}</div></div>')
        # ③ 나머지는 펼쳐서, 순서 그대로
        if rest:
            first_no = rest[0].no
            head = (f"{first_no}~{rest[-1].no}단계" if first_no and rest[-1].no else f"이어지는 내용 {len(rest)}개")
            with st.container(key="rest"), st.expander(f"{head} · 설명서 순서 그대로   전체 보기 ▾"):
                st.html("".join(f'<div class="ts-restline">{Y.md(ln.text)}{Y.refs(ln.refs)}</div>' for ln in rest))
        # ④ 근거는 역할 이름으로
        if r.citations:
            html = []
            for i, (c, role) in enumerate(zip(r.citations, roles, strict=True), 1):
                printed = f' <span class="p">(인쇄 {Y.e(c.printed_page)}쪽)</span>' if c.printed_page else ""
                doc = c.document_title or c.document_id
                html.append(f'<div class="ts-src">{Y.refs([i], lite_first=(i == 1 and len(r.citations) > 1))} '
                            f'<b>{Y.e(role)}</b> · {Y.e(doc)} · <b>PDF {Y.e(c.pdf_page)}쪽</b>{printed}</div>')
            st.html('<div style="border-top:1px solid #ececE8;margin:10px 0 4px"></div>' + "".join(html))
        # ⑤ 버튼 줄
        with st.container(horizontal=True, vertical_alignment="center"):
            if r.citations and st.button(T.S5_OPEN_PANEL, type="primary"):
                first = roles.index(next((x for x in roles if x.startswith(C.ROLE_FIRST.get(atype, "답변"))), roles[0]))
                S.panel = first  # 이전 답변의 근거 위치가 남지 않게
                _panel(first, atype)
            st.space("stretch")
            if st.button(T.S5_SOLVED):
                S.feedback = "solved"
            if st.button(T.S5_NOT_SOLVED):
                S.feedback = "not"
    if S.get("feedback") == "solved":
        st.html(f'<div class="ts-hint" style="margin-top:8px">{Y.e(T.S5_THANKS)}</div>')
    elif S.get("feedback") == "not":
        _not_solved(models, lines)
    _followup_bar(models)


# ------------------------------------------------------------------ S6 공식 설명서 패널 (왼쪽 맥락 · 오른쪽 원문 위치)
@st.dialog(T.S6_TITLE, width="large")
def _panel(start: int, atype: str | None) -> None:
    from src.retrieval.base import get_chunks

    r = S.result
    lines = C.parse_answer(r.answer or "", [c.chunk_id for c in r.citations])
    cond_line, lead, rest = C.split_lead(lines)
    roles = C.citation_roles(lines, len(r.citations), atype)
    S.setdefault("panel", start)
    idx = S.panel
    c = r.citations[idx]
    left, right = st.columns([1, 1.15], gap="medium")
    with left:
        chips = [*(S.decision.applied if S.get("decision") else []), *S.cond.chips()]
        body = Y.chips(chips)
        if cond_line:
            body += f'<div class="ts-hint">{Y.md(cond_line.text)}{Y.refs(cond_line.refs, lite_first=True)}</div>'
        if lead:
            sel = " sel" if idx + 1 in lead.refs else ""
            label = T.S5_LEAD.get(atype, T.S5_LEAD[None]) + (f" · {lead.no}단계" if lead.no else "")
            body += (f'<div class="ts-first{sel}" style="background:#fff"><small>{Y.e(label)}</small>'
                     f'<div style="font-size:15px">{Y.md(lead.text)}{Y.refs(lead.refs)}</div></div>')
        for ln in rest:
            sel = "border:1.5px solid #1a8fc9;" if idx + 1 in ln.refs else ""
            body += (f'<div class="ts-restline" style="{sel}border-radius:6px;padding:4px 6px">'
                     f'{Y.md(ln.text)}{Y.refs(ln.refs)}</div>')
        st.html(f'<div class="ts-left">{body}</div>')
    with right:
        role = roles[idx]
        mine = set(S.decision.applied) if S.get("decision") else set()
        pills = "".join(
            f'<span class="ts-mpill me">{Y.e(m)} ✓</span>' if m in mine else f'<span class="ts-mpill">{Y.e(m)}</span>'
            for m in c.applicable_models)
        head = f'<div class="ts-panel-h">{Y.e(role)}의 근거 · PDF {Y.e(c.pdf_page)}쪽</div>'
        if c.printed_page:
            head += f'<div class="ts-panel-sub">{Y.e(T.S6_PRINTED.format(p=c.printed_page))}</div>'
        head += f'<div style="font-weight:700">{Y.e(c.document_title or c.document_id)}</div>'
        if c.section:
            head += f'<div class="ts-hint">{Y.e(c.section)}</div>'
        st.html(head + f'<div class="ts-label">{Y.e(T.S6_MODELS)}</div><div>{pills}</div>')
        try:
            text = get_chunks([c.chunk_id])[0].text
            cited = " ".join(ln.text for ln in lines if idx + 1 in ln.refs)
            hit = C.matching_spans(text, cited)
            body = "".join(f'<mark style="background:#cfe8f6">{Y.e(seg)}</mark>' if on else Y.e(seg)
                           for seg, on in hit)
            st.html(f'<div class="ts-label">{Y.e(T.S6_EXCERPT)}</div><div class="ts-excerpt">{body}</div>')
        except Exception as e:  # noqa: BLE001 - 원문 발췌는 보조. 실패해도 출처 정보는 보인다
            st.caption(f"원문 발췌를 불러오지 못했어요 ({type(e).__name__})")
        with st.container(horizontal=True):
            link = C.pdf_link(c.source_url, c.pdf_page)
            if link:
                st.link_button(T.S6_OPEN_PDF, link, type="primary")
            for j, other in enumerate(roles):
                if j != idx and st.button(f"{other} 근거 보기", key=f"sw_{j}"):
                    S.panel = j
                    st.rerun(scope="fragment")
    st.caption("닫기: Esc 또는 오른쪽 위 ✕ — 닫으면 답변 화면으로 돌아가요.")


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
            st.button(f"“{q}” 로 다시 질문", on_click=_ask_again, args=(q,))
        elif pick == T.S5P_OPTIONS[1] and lines:
            step = st.selectbox(T.S5P_STEP_PICK, [ln.text for ln in lines])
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
                                    key=f"edit_{r.key}_{chip}", width=220)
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


def _followup_bar(models: list[str]) -> None:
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
    st.html(Y.CSS)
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
        _render_result()
