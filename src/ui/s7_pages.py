"""S7 6개 메뉴 화면: 오늘의 작업 · 문항 관리 · 평가 실행 · 결과 분석 · 공식 성적 · 업무 연결.

판단 로직은 src.ui.s7ops · src.ui.workspace · src.ui.qgen(_reasoning)에 있고, 여기는 화면만 그린다.
평가 날짜(상단) · 출제 프로필(문항 관리) · 평가 대상 서버(평가 실행) · 문항 세트(문항 관리 → 평가 실행)는 서로 독립이다.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from src.common.config import INDEX_DIR, QUESTIONS_PATH, ROOT
from src.ui import page_workspace as P
from src.ui import s7ops as O
from src.ui import style as Y
from src.ui import workspace as W

S = st.session_state
KST = P.KST
MENUS = ("오늘의 작업", "문항 관리", "평가 실행", "결과 분석", "공식 성적", "업무 연결")
PURPOSES = ("개발 테스트", "제출 리허설", "실패 문항 재시험")
REVIEW = {"draft": "초안", "needs_review": "검수 필요", "approved": "승인", "rejected": "제외"}
CHANGE_ORDER = {k: i for i, k in enumerate(("신규", "강화", "변경", "완화", "미확인", "삭제", "유지"))}
GIT_ICON = {"기존 기능으로 충족": "🟢", "구현되었으나 검증 필요": "🟡", "부분 구현": "🟠", "미구현": "🔴", "개선 필요": "🟠",
            "기존 기능과 충돌": "🔴", "확인 불가": "⚪"}
BUILTIN = {"공개 DEV10": QUESTIONS_PATH, "자체 사양29": P.SELF_SPEC,
           "DEV10 근거 검수판 (readiness v2)": ROOT / "data" / "questions_readiness_dev_v2.json",
           "QSG 초안 15": ROOT / "data" / "questions_qsg_draft_v1.json"}


def goto(menu: str) -> None:
    S["s7_goto"] = menu
    st.rerun()


def _pct(x) -> str:
    return "미측정" if x is None else f"{x * 100:.1f}%"


def _num(x, nd: int = 2) -> str:
    return "미확인" if x is None else f"{x:.{nd}f}"


def _badge(text: str, kind: str = "check") -> str:
    return f'<span class="ts-badge {kind}">{Y.e(text)}</span>'


def _notice_badge(n: dict) -> str:
    st_ = O.notice_status(n)
    kind = {"official": "done", "reference": "warn", "draft": "todo", "test": "check"}.get(st_, "check")
    return _badge(O.NOTICE_STATUS.get(st_, st_), kind)


def _deadline(n: dict) -> tuple[str, str]:
    """(마감 표시, 남은 시간). 공지에 시각이 없거나 미확인이면 추정하지 않는다."""
    sub = n.get("submission") or ""
    if not sub or sub.startswith("미확인"):
        return "미확인 (원문 확인 필요)", "-"
    m = re.findall(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", sub)
    if len(m) < 2:
        return sub, "-"
    h, mi, se = (int(x or 0) for x in m[1])
    now = datetime.now(KST)
    if n.get("date") != now.strftime("%Y-%m-%d"):
        return f"{h:02d}:{mi:02d}", "-"
    end = now.replace(hour=h, minute=mi, second=se, microsecond=0)
    left = end - now
    return f"{h:02d}:{mi:02d}", ("마감" if left.total_seconds() < 0 else f"{left.seconds // 3600}시간 {left.seconds % 3600 // 60}분")


# ------------------------------------------------------------------ 공통 표시 요소 (좁은 폭에서도 줄바꿈되는 HTML)
CHANGE_KIND = {"신규": "new", "강화": "up", "변경": "up", "완화": "down", "삭제": "del", "미확인": "unk", "유지": "keep"}
GIT_KIND = {"기존 기능으로 충족": "ok", "구현되었으나 검증 필요": "warn", "부분 구현": "part", "미구현": "bad", "개선 필요": "part",
            "기존 기능과 충돌": "bad", "확인 불가": "unk"}


def _stats(items: list[tuple], cls: str = "") -> str:
    """[(라벨, 값[, 보조])] → 폭에 맞춰 접히는 지표 그리드 (st.metric 여러 칸이 좁으면 잘리는 문제 대신)."""
    cells = "".join(f'<div class="s7-stat"><span>{Y.e(it[0])}</span><b>{Y.e(it[1])}</b>'
                    + (f"<small>{Y.e(it[2])}</small>" if len(it) > 2 and it[2] else "") + "</div>" for it in items)
    n = len(items)
    k = n if n <= 4 else next(c for c in (3, 4, 5) if n % c == 0) if any(n % c == 0 for c in (3, 4, 5)) else 4
    return f'<div class="s7-stats {cls}" style="grid-template-columns:repeat({k}, minmax(0, 1fr))">{cells}</div>'


def _table(head: list[str], rows: list[list[str]], *, num: tuple[int, ...] = (), widths: tuple[str, ...] = ()) -> str:
    """텍스트가 많은 표: 칸 안에서 줄바꿈 (st.dataframe은 좁으면 옆으로 잘림). rows 값은 이미 이스케이프된 HTML."""
    cols = "".join(f'<col style="width:{w}">' if w else "<col>" for w in widths)
    th = "".join(f'<th class="{"num" if i in num else ""}">{Y.e(h)}</th>' for i, h in enumerate(head))
    body = "".join("<tr>" + "".join(f'<td class="{"num" if i in num else ""}">{c}</td>' for i, c in enumerate(r)) + "</tr>"
                   for r in rows)
    return (f'<div class="s7-tablewrap"><table class="s7-table"><colgroup>{cols}</colgroup>'
            f"<thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>")


def _tag(text: str, kind: str) -> str:
    return f'<span class="s7-tag {kind}">{Y.e(text)}</span>'


def _code_list(items: list[str]) -> str:
    return "".join(f'<div class="s7-ev">{Y.e(x)}</div>' for x in items) or '<span class="s7-muted">-</span>'


# ================================================================== 01 오늘의 작업
def page_today(p: W.DateProfile, person: str, endpoint: str) -> None:
    dates = O.notice_dates()
    n = O.notice(p.date)
    plan = O.plan(p.date)
    prev = O.previous_date(p.date, sorted(set(dates) | {p.date}))
    prev_plan = O.plan(prev) if prev else {}
    stage = plan.get("stage") or W.stage_for(p.date)
    deadline, left = _deadline(n)
    docs = O.allowed_documents(p.date)
    status = plan.get("status") or "계획 없음"
    st.html(f'<div class="s7-today"><div class="s7-today-h">{Y.e(p.label)} · {Y.e(stage or "단계 미정")} '
            f'<small>{Y.e(p.date)}</small> {_notice_badge(n) if n else _badge("공지 없음", "todo")}</div>'
            + _stats([("평가 자료", f"{len(docs)}종"),
                      ("제출 마감", *(("미확인", "공지 원문 확인 필요") if deadline.startswith("미확인") else (deadline, ""))),
                      ("남은 시간", left),
                      ("분석 상태", status.split(" (")[0], status.partition(" (")[2].rstrip(")"))], "flat")
            + (f'<div class="s7-note">{Y.e(n.get("notice_status_note"))}</div>' if n.get("notice_status_note") else "")
            + "</div>")
    if not plan:
        st.info(f"{p.date} 운영 계획(data/ops/plans/{p.date}.json)이 아직 없어요. 공지를 받으면 Claude에게 "
                "'오늘 공지야'라고 전달하면 분석해서 이 파일을 만들어요. 아래에서 빈 초안을 만들 수도 있어요.")

    c1, c2 = st.columns([3, 2], gap="large")
    with c1:
        st.html('<div class="ts-sec">오늘의 공지 · 평가 역량</div>')
        notes = n.get("notes") or []
        focus = (n.get("question_focus") or {}).get("instructions") or []
        st.html("<ul class='s7-list'>" + "".join(f"<li>{Y.e(x)}</li>" for x in notes) + "</ul>" if notes else
                '<div class="ts-hint">공지 요약 없음</div>')
        if focus:
            with st.expander("출제 포인트 (문항 생성 기본값)"):
                st.markdown("\n".join(f"- {P._md(x)}" for x in focus))
    with c2:
        st.html('<div class="ts-sec">평가 자료 범위</div>')
        prev_docs = O.allowed_documents(prev) if prev else []
        diff = O.compare_documents(prev_docs, docs)
        reg = {d["document_id"]: d for d in O.documents()}
        rows = "".join(f'<div class="s7-doc"><b>{Y.e(d)}</b><span>{Y.e(reg.get(d, {}).get("kind", "미등록"))} · '
                       f'{reg.get(d, {}).get("pages", "?")}쪽{" · " + _tag("추가", "new") if d in diff["추가"] else ""}</span></div>'
                       for d in docs)
        st.html(rows + "".join(f'<div class="s7-doc del"><b>{Y.e(d)}</b><span>{_tag("제외", "del")}</span></div>'
                               for d in diff["제외"])
                + f'<div class="s7-note">제출 규칙 · {Y.e(n.get("submission") or "미확인")}</div>')

    reqs = O.compare_requirements(prev_plan, plan) if plan else []
    if reqs:
        st.html(f'<div class="ts-sec">이전 일차({Y.e(prev or "-")})와 달라진 점 · 요구사항별 구현 상태</div>')
        kinds = [k for k in CHANGE_ORDER if any(r["change"] == k for r in reqs)]
        counts = Counter(r["change"] for r in reqs)
        pick = st.segmented_control("변화 구분", kinds, default=[k for k in kinds if k != "유지"] or kinds,
                                    selection_mode="multi", key=f"today_chg_{p.date}", label_visibility="collapsed",
                                    format_func=lambda k: f"{k} {counts[k]}")
        view = sorted([r for r in reqs if r["change"] in (pick or kinds)], key=lambda r: CHANGE_ORDER.get(r["change"], 9))
        st.html(_table(["변화", "요구사항", "Git 판정", "근거 (파일 · PR)"], [
            [_tag(r["change"], CHANGE_KIND.get(r["change"], "unk")),
             f'{Y.e(r["text"])}<div class="s7-muted">{Y.e(r.get("area", ""))}</div>',
             _tag(r.get("git_status") or "미판정", GIT_KIND.get(r.get("git_status"), "unk")),
             _code_list(r.get("evidence") or [])] for r in view], widths=("72px", "28%", "160px", "")))
        st.caption("신규·변경 요구 판정: " + " · ".join(
            f"{k} {v}" for k, v in Counter(r.get("git_status") for r in reqs if r["change"] != "유지").items()))
    why = plan.get("why_existing_is_not_enough") or []
    if why:
        with st.expander("기존 방식만으로 부족한 이유"):
            st.markdown("\n".join(f"- {P._md(x)}" for x in why))

    strat = plan.get("strategies") or []
    if strat:
        st.html('<div class="ts-sec">기술적 해결 방안 <small class="s7-muted">기존 코드 활용 우선</small></div>')
        rows = []
        for s in strat:
            chips = "".join(f"<span>{Y.e(k)} · {Y.e(s.get(f) or '-')}</span>" for k, f in (
                ("활용", "reuse"), ("근거 신뢰", "evidence_reliability"), ("일반화", "generalization"),
                ("속도", "latency"), ("토큰", "tokens")))
            today = str(s.get("today", ""))
            rows.append([(f'<b>{Y.e(s["id"])}</b> {Y.e(s["title"])}<div class="s7-muted">{Y.e(s.get("how", ""))}</div>'
                          f'<div class="s7-chips">{chips}</div>'),
                         Y.e(s.get("accuracy", "")), Y.e(s.get("regression_risk", "")), Y.e(s.get("cost", "")),
                         _tag(today.split(" (")[0] or "-", "ok" if today.startswith("가능") else "bad")])
        st.html(_table(["방안", "정확도", "회귀 위험", "비용", "오늘"], rows, widths=("", "88px", "120px", "130px", "64px")))

    tasks = O.day_tasks(p.date)
    if tasks:
        st.html('<div class="ts-sec">역할 배분 요약</div>')
        rows = []
        for short in [*W.PEOPLE, "팀"]:
            mine = [t for t in tasks if t.owner == short]
            items = "".join(f'<div class="s7-role-t"><span class="s7-pri">{Y.e(t.priority)}</span><div>{Y.e(t.title)}'
                            f'<small>{Y.e(t.id)} · {Y.e(t.state)}</small></div></div>' for t in mine)
            rows.append(f'<div class="s7-role{" me" if short == person else ""}"><b>{Y.e(W.PEOPLE.get(short, "팀 공동"))}</b>'
                        f'<div>{items or "<span class=s7-muted>배정 없음</span>"}</div></div>')
        st.html('<div class="s7-roles">' + "".join(rows) + "</div>")
        if st.button("업무 연결에서 자세히 보기", key="today_to_tasks"):
            goto("업무 연결")

    st.html('<div class="ts-sec">검증 준비 상태 · 현재 Git</div>')
    main, src = P._main_head()
    branch = P._git("rev-parse", "--abbrev-ref", "HEAD") or "?"
    dirty = P._git("status", "--porcelain", "--untracked-files=no")
    basis = plan.get("git_basis") or {}
    runs = [r for r in W.list_runs() if not r.get("broken") and W.run_on_date(r, p.date)]
    reh = [h for h in W.load_rehearsals() if W.rehearsal_on_date(h, p.date)]
    gens = [g for g in W.generated_sets() if (g[1].get("created_at") or "").startswith(p.date)]
    lock = O.lock_status()
    verdict = W.gate_verdict(reh[0]["gate"]["lines"], reh[0]["gate"]["exit"]) if reh and reh[0].get("gate") else ""
    st.html(_stats([
        ("최신 main", main or "?", src), ("작업 폴더", P._git_head() or "?", f"{branch}{' · 수정 있음' if dirty else ''}"),
        ("오늘 생성 세트", f"{len(gens)}개"), ("오늘 평가 실행", f"{len(runs)}건", W.run_label(runs[0]) if runs else ""),
        ("오늘 리허설", f"{len(reh)}건", verdict),
        ("진행 중 실행", lock["label"] if lock else "없음", lock["started"][11:16] + " 시작" if lock else "")]))
    merged = basis.get("merged_today") or []
    prs = basis.get("open_prs") or []
    kv = []
    if basis.get("main"):
        kv.append(("분석 기준 main", (f'{Y.e(basis["main"].split(" ")[0])} <span class="s7-muted">'
                                    f'{Y.e(basis.get("checked_at", ""))}</span>')))
    if merged:
        kv.append(("오늘 병합", " · ".join(f'#{x["pr"]} {Y.e(W.PEOPLE.get(x.get("owner"), ""))} '
                                        f'<span class="s7-muted">{Y.e(x.get("title", ""))}</span>' for x in merged)))
    if prs:
        kv.append(("열린 PR", " · ".join(f'#{x["pr"]} {Y.e(W.PEOPLE.get(x.get("owner"), ""))}' for x in prs)))
    if basis.get("index"):
        kv.append(("색인", Y.e(basis["index"])))
    if kv:
        st.html('<div class="s7-kv col">' + "".join(f"<span>{Y.e(k)}</span><div>{v}</div>" for k, v in kv) + "</div>")
    if basis.get("flags_note"):
        with st.expander("Day-4 기능 플래그 상태"):
            st.markdown(P._md(basis["flags_note"]))
    with st.expander("날짜별 검증 점검 (문서·SHA·색인·응답 계약)"):
        P._tab_verify(p, endpoint)

    nxt = plan.get("next_actions") or []
    if nxt:
        st.html('<div class="ts-sec">다음 수행 작업</div>')
        st.html('<ol class="s7-steps">' + "".join(f"<li>{Y.e(x)}</li>" for x in nxt) + "</ol>")

    with st.expander("새 평가 날짜 추가 (공지 초안)"):
        st.caption("직전 공지를 복사해 '초안'으로 만들어요. 초안·테스트 날짜는 PASS를 주지 않고 공식 공지처럼 표시하지 않아요. "
                   "실제 공지가 오면 값을 고치고 notice_status를 official로 바꾸세요.")
        a, b, c = st.columns([2, 2, 1], vertical_alignment="bottom")
        new = a.text_input("새 날짜 (YYYY-MM-DD)", key="newday_date")
        base = b.selectbox("복사할 공지", list(reversed(dates)), key="newday_from", filter_mode=None)
        test = c.checkbox("테스트용", key="newday_test", help="확장성 점검용. 화면에 '테스트용'으로 표시")
        if st.button("초안 만들기", disabled=not re.fullmatch(r"\d{4}-\d{2}-\d{2}", new or "")):
            try:
                n_path, p_path = O.new_day_draft(new, base, test=test)
                S["newday_msg"] = f"만들었어요: {n_path.relative_to(ROOT)} · {p_path.relative_to(ROOT)} — 상단 평가 날짜에서 고를 수 있어요"
                st.rerun()  # 상단 날짜 목록에 바로 나타나게
            except FileExistsError as e:
                st.error(str(e))
        if S.get("newday_msg"):
            st.success(S.pop("newday_msg"))


# ================================================================== 02 문항 관리
def page_questions(p: W.DateProfile) -> None:
    sub = st.segmented_control("문항 관리", ["문항 보관함", "새 문항 생성", "검수", "가져오기"], default="문항 보관함",
                               key="q_sub", label_visibility="collapsed") or "문항 보관함"
    if sub == "문항 보관함":
        _library(p)
    elif sub == "새 문항 생성":
        _generate(p)
    elif sub == "검수":
        _review()
    else:
        _import()


def _sources() -> dict[str, Path]:
    W.SETS_DIR.mkdir(parents=True, exist_ok=True)
    out = {k: v for k, v in BUILTIN.items() if v.exists()}
    for path, meta in W.generated_sets():
        out[f"생성 · {W.gen_label((path, meta))}"] = path
    for path in sorted(W.SETS_DIR.glob("upload_*.json")):
        tag = " (Integrated)" if "INTEGRATED" in path.name.upper() else ""
        out[f"올린 파일 · {path.stem.removeprefix('upload_')}{tag}"] = path
    return out


def _load_set(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return [q for q in data if isinstance(q, dict) and q.get("query_id")]
    except (OSError, ValueError):
        return []


def _profile_of(q: dict) -> str:
    if q.get("profile"):
        return q["profile"]
    qid = q.get("query_id", "")
    return "DEV" if qid.startswith("DEV-") else "기존"


def _filters(qs: list[dict], key: str) -> list[dict]:
    """프로필 · 주제 유형 · 추론 유형 · 구분 필터 (비우면 전체). 검수 제외(rejected·excluded)는 기본으로 뺀다.
    값이 한 가지뿐인 필터는 보여 주지 않는다."""
    labels = W.load_mix().get("split_labels") or {}
    specs = [("프로필", sorted({_profile_of(q) for q in qs}), lambda q: [_profile_of(q)], str),
             ("주제 유형", sorted({q.get("type") or "?" for q in qs}), lambda q: [q.get("type") or "?"], str),
             ("추론 유형", sorted({r for q in qs for r in q.get("reasoning_types") or []}),
              lambda q: q.get("reasoning_types") or [], str),
             ("구분", sorted({q.get("split") for q in qs if q.get("split")}), lambda q: [q.get("split")],
              lambda s: labels.get(s, s))]
    shown = [s for s in specs if len(s[1]) > 1]
    picks = {}
    if shown:
        cols = st.columns(4)  # 필터 수와 관계없이 같은 폭
        for col, (name, opts, _, fmt) in zip(cols, shown, strict=False):
            picks[name] = col.multiselect(name, opts, key=f"{key}_{name}", placeholder="전체", format_func=fmt)
    keep_excluded = st.toggle("검수에서 제외한 문항도 보기", value=False, key=f"{key}_ex")
    out = [q for q in qs if all(not picks.get(name) or set(picks[name]) & set(get(q)) for name, _, get, _ in specs)
           and (keep_excluded or not (q.get("excluded") or q.get("review_status") == "rejected"))]
    if any(q.get("split") == "holdout" for q in out) and "holdout" in (picks.get("구분") or []):
        st.warning("**최종 독립(holdout) 문항**이 들어 있어요. 검색·프롬프트를 고칠 때 이 결과에 맞추지 마세요.")
    return out


def _ev_short(e: dict) -> str:
    doc = str(e.get("document_id", ""))
    kind = {"MAN-INKJET": "잉크젯 설명서", "MAN-LASER": "레이저 설명서", "QSG-INKJET": "잉크젯 가이드",
            "QSG-LASER": "레이저 가이드"}.get("-".join(doc.split("-")[:2]), doc)
    return f"{kind} p{e.get('pdf_page')}"


def _qtable(qs: list[dict], limit: int = 200) -> None:
    """문항 목록: 질문이 잘리지 않게 줄바꿈 표. 많으면 앞 limit개만."""
    if not qs:
        st.html('<div class="s7-empty">보낼 문항이 없어요. 필터·추출 방식을 바꿔 보세요.</div>')
        return
    rows = []
    for q in qs[:limit]:
        cx = q.get("complexity") or {}
        meta = " · ".join(x for x in (_profile_of(q), q.get("type") or "", ", ".join(q.get("reasoning_types") or [])) if x)
        cplx = (f"사실 {cx['required_fact_count']} · 근거 {cx.get('required_evidence_group_count', '-')}"
                if cx.get("required_fact_count") is not None else "-")
        rev = q.get("review_status")
        rows.append([f'<span class="s7-ev">{Y.e(q["query_id"])}</span>',
                     f'{Y.e(q.get("question") or "")}<div class="s7-muted">{Y.e(meta)}</div>',
                     "<br>".join(Y.e(_ev_short(e)) for e in (q.get("gold_evidence") or [])[:3] if isinstance(e, dict))
                     or ('<span class="s7-muted">근거 없음이 정답</span>' if not q.get("answerable", True) else "-"),
                     Y.e(cplx),
                     _tag(REVIEW.get(rev, "-"), {"approved": "ok", "rejected": "bad", "needs_review": "warn"}.get(rev, "keep"))
                     if rev else '<span class="s7-muted">-</span>'])
    st.html(_table(["ID", "질문", "근거", "복잡도", "검수"], rows, widths=("118px", "", "130px", "110px", "76px")))
    if len(qs) > limit:
        st.caption(f"앞 {limit}개만 표시 (전체 {len(qs)}개)")


def _library(p: W.DateProfile) -> None:
    srcs = _sources()
    picked = st.multiselect("문항 세트 (여러 개 고르면 합쳐요 · ID가 겹치면 앞 세트 우선)", list(srcs),
                            default=[next(iter(srcs))] if srcs else [], key="lib_sets")
    st.caption(f"세트 {len(srcs)}개. 생성·올린 세트는 이 PC results/scratch/sets/에만 있어요 (PDF 파생 데이터라 git 제외).")
    qs = W.merge_sets([srcs[k] for k in picked]) if picked else []
    allq = {q["query_id"]: q for k in picked for q in _load_set(srcs[k])}
    qs = [allq.get(q["query_id"], q) for q in qs]
    if not qs:
        st.info("세트를 고르세요.")
        return
    view = _filters(qs, "lib")
    st.html('<div class="ts-sec">평가로 보낼 문항</div>')
    a, b, c = st.columns([2.2, 1, 1.4], vertical_alignment="bottom")
    how = a.segmented_control("추출 방식", ["필터 결과 전부", "프로필 비율", "랜덤"], default="필터 결과 전부",
                              key="lib_how", width="stretch") or "필터 결과 전부"
    final = view
    if how != "필터 결과 전부":
        nsel = b.selectbox("문항 수", [10, 30, 50, 100, 200], index=1, key="lib_n", filter_mode=None)
        seed = c.text_input("추출 seed", value=p.date, key="lib_seed", help="같은 seed면 같은 문항이 뽑혀요 (전후 비교용)")
    else:
        seed = p.date
    if how == "프로필 비율":
        weights = O.recommended_mix(p.date) or {"REASONING": 1}
        st.caption("비율: " + " · ".join(f"{k} {v}" for k, v in weights.items())
                   + f" ({p.date} 운영 계획 추천). 해당 프로필 문항이 모자라면 다른 문항으로 채우지 않고 부족으로 표시해요.")
        final, short = _sample_by_profile(view, weights, int(nsel), seed)
        untagged = sum(not q.get("profile") for q in view)
        if untagged:
            st.caption(f"프로필 정보가 없는 문항 {untagged}개(DEV·기존 세트)는 프로필 비율 추출에서 빠져요. '랜덤'이나 '필터 결과 전부'를 쓰세요.")
        if short:
            st.warning("프로필별 문항 부족: " + " · ".join(f"{k} {v}" for k, v in short.items()))
    elif how == "랜덤":
        import random

        final = sorted(random.Random(seed).sample(view, min(int(nsel), len(view))), key=lambda q: q["query_id"])
    mix = " · ".join(f"{k} {v}" for k, v in Counter(_profile_of(q) for q in final).most_common())
    st.html(f'<div class="ts-plan"><b>평가에 보낼 문항 {len(final)}개</b> <span class="s7-muted">필터 결과 {len(view)} · '
            f'원본 {len(qs)} · {Y.e(mix)}</span></div>')
    _qtable(final)
    if st.button(f"이 {len(final)}문항으로 평가 실행", type="primary", disabled=not final):
        S["s7_selection"] = {"name": " + ".join(k.split(" · ")[-1] if k.startswith("생성") else k for k in picked)
                             + f" · {len(final)}문항", "qs": final, "source": picked, "seed": seed, "how": how}
        goto("평가 실행")


def _sample_by_profile(qs: list[dict], weights: dict[str, float], n: int, seed: str) -> tuple[list[dict], dict]:
    import random

    rng = random.Random(seed)
    want = O.plan_counts(n, weights)
    out, short = [], {}
    for prof, k in want.items():
        pool = sorted([q for q in qs if _profile_of(q) == prof], key=lambda q: q["query_id"])
        out += rng.sample(pool, min(k, len(pool)))
        if len(pool) < k:
            short[prof] = k - len(pool)
    return sorted(out, key=lambda q: q["query_id"]), short


MODES = ("A 일차 집중", "B 일차 혼합", "C 공지 추천", "D 직접 구성", "E 취약 영역")
MODE_HELP = {"A": "한 일차(프로필)의 역량만 검증하는 문항을 만들어요. 예: REASONING 100%",
             "B": "두 개 이상 일차를 비율로 섞어요. 예: STRUCTURE 40% + REASONING 60%",
             "C": "오늘 운영 계획의 추천 비율(공지 · Git 상태 · 취약 영역 분석)로 시작해요. 값은 바꿀 수 있어요",
             "D": "한 프로필 안에서 넣을 유형과 비율을 직접 정해요",
             "E": "결과 분석의 실패 문항 유형 분포로 비율을 정해요 (공식 문항 복제 없음)"}


def _generate(p: W.DateProfile) -> None:
    from src.ui import qgen as G

    prof = O.load_profiles()
    names = [k for k in prof.get("profiles", {}) if k != "MIXED"]
    catalog = prof.get("reasoning_types") or {}
    st.html(f'<div class="ts-plan"><b>평가 날짜 {Y.e(p.date)}</b> ({Y.e(p.label)}) → 출제 자료 = 그날 허용 자료 '
            f'{len(O.allowed_documents(p.date))}종만 · <b>출제 프로필은 날짜와 따로</b> 고르세요 '
            '(예: Day-4 평가 준비 중 STRUCTURE만 생성).</div>')
    a, b = st.columns([3, 2], vertical_alignment="bottom")
    mode = a.segmented_control("생성 모드", MODES, default=MODES[0], key="gen_mode", width="stretch") or MODES[0]
    n = b.segmented_control("생성 수량", prof.get("sizes") or [10, 30, 50, 100, 200], default=30, key="gen_n",
                            width="stretch") or 30
    st.caption(MODE_HELP[mode[0]])
    profile, weights, custom, reasoning_only = None, None, None, False
    if mode.startswith("A"):
        c1, c2 = st.columns([3, 2], vertical_alignment="bottom")
        profile = c1.selectbox("출제 프로필", names, index=names.index("REASONING") if "REASONING" in names else 0,
                               key="gen_prof", filter_mode=None, format_func=lambda k: prof["profiles"][k]["label"])
        if profile == "REASONING":
            reasoning_only = c2.toggle("REASONING만", value=True, key="gen_ronly",
                                       help="기존 검색·구조 회귀 몫(10%)을 빼고 추론 유형에 재배분")
    elif mode.startswith(("B", "C", "E")):
        if mode.startswith("C"):
            base = O.recommended_mix(p.date)
            st.caption(f"추천 근거: {O.plan(p.date).get('mix_rationale') or '운영 계획에 근거 없음'}")
            if not base:
                st.warning(f"{p.date} 운영 계획에 추천 구성이 없어요. 혼합 비율을 직접 정하세요.")
        elif mode.startswith("E"):
            base = _weakness_weights(p)
        else:
            base = (prof["profiles"].get("MIXED") or {}).get("default_weights") or {}
        if mode.startswith("E") and base and not set(base) <= set(names):
            st.caption("취약 영역(결과 분석의 실패 문항 유형)을 REASONING 세부 유형 비율로 써요: "
                       + " · ".join(f"{k} {v:.1f}" for k, v in sorted(base.items(), key=lambda x: -x[1])))
            profile = "REASONING"
            custom = {k: v for k, v in base.items() if k in catalog}
            if not custom:
                st.info("실패 문항이 REASONING 유형이 아니에요. B 모드로 일차 비율을 정하세요.")
                custom = None
        else:
            st.caption("일차(프로필)별 비율 (%) — 0이면 그 일차 문항은 0개")
            cols = st.columns(len(names))
            weights = {k: cols[i].number_input(k, 0, 100, int(base.get(k, 0)), step=5, key=f"gen_w_{mode[0]}_{k}")
                       for i, k in enumerate(names)}
            weights = {k: v for k, v in weights.items() if v}
            if weights and "REASONING" in weights and len(weights) == 1:
                reasoning_only = st.toggle("REASONING만 (회귀 몫 재배분)", value=True, key="gen_ronly_b")
    else:  # D 직접 구성
        profile = st.selectbox("세부 유형을 고를 프로필", names, key="gen_prof_d", filter_mode=None,
                               format_func=lambda k: prof["profiles"][k]["label"])
        counts = dict(prof["profiles"][profile].get("counts") or {})
        st.caption("포함할 유형과 비율을 정하세요. 체크 해제·0 = 0문항.")
        df = pd.DataFrame([{"포함": True, "유형": k, "설명": (catalog.get(k) or {}).get("label") or
                            (W.load_mix().get("types") or {}).get(k, "기존 회귀" if k == "regression" else ""),
                            "비율": v} for k, v in counts.items()])
        ed = st.data_editor(df, hide_index=True, use_container_width=True, key=f"gen_custom_{profile}",
                            disabled=["유형", "설명"], column_config={"비율": st.column_config.NumberColumn(min_value=0)})
        custom = {r["유형"]: float(r["비율"]) for _, r in ed.iterrows() if r["포함"] and r["비율"] > 0}
    try:
        targets = G.resolve_targets(int(n), date=p.date, profile=profile, profile_weights=weights,
                                    reasoning_only=reasoning_only, custom=custom)
    except (KeyError, ValueError) as e:
        st.error(f"구성을 계산하지 못했어요: {e}")
        return
    total = sum(sum(t.values()) for t in targets.values())
    tdesc = W.load_mix().get("types") or {}
    ok = total == int(n)

    def tname(t):
        return (catalog.get(t) or {}).get("label") or ("기존 회귀" if t == "regression" else tdesc.get(t, t).split(":")[0])
    plan_rows = [[f"<b>{Y.e(pn.split(':')[-1])}</b>",
                  '<div class="s7-plan">' + "".join(f'<span><em>{k}</em>{Y.e(tname(t))} <small>{Y.e(t)}</small></span>'
                                                    for t, k in tm.items()) + "</div>",
                  f"<b>{sum(tm.values())}</b>"] for pn, tm in targets.items()]
    st.html(f'<div class="ts-verdict {"pass" if ok else "fail"}">생성 계획 {total}문항 / 요청 {int(n)}문항'
            f'{" · 일치" if ok else " · 불일치 — 실행 불가"}</div>'
            + _table(["프로필", "유형별 문항 수", "합계"], plan_rows, num=(2,), widths=("110px", "", "64px")))
    with st.expander("난이도 기준 · 검증 방식"):
        d = (prof.get("difficulty") or {})
        st.markdown(
            "- REASONING 문항은 **필수 사실 ≥ {f} · 추론 단계 ≥ {s}**, 유형별 필수 근거 그룹 하한 (문서 간 결합 = 서로 다른 문서 2개, "
            "복수 페이지 = 서로 다른 쪽 2개). 하한 미달은 **쉬운 문항으로 바꾸지 않고 버리고** 부족분으로 보고해요.\n"
            "- 검증: 사실이 해당 근거 쪽 원문에 있는지(그룹별) · 값이 그 모델 청크의 값인지 · 계산 재실행 · 전제 오류 확인 · "
            "설명서에 없다는 부분이 정말 없는지 · 근사 중복(3-gram 0.75).\n"
            "- 복수 근거 문항은 모두 `검수 필요`로 저장돼요. 검수에서 원문을 대조해 `승인`해야 평가에 쓰기 좋아요.\n"
            "- 공식 Hidden 문항을 복제하거나 정답을 하드코딩하지 않아요 (자체 분류 R01~R12)."
            .format(f=(d.get("REASONING") or {}).get("min_required_facts", 2), s=(d.get("REASONING") or {}).get("min_reasoning_depth", 2)))
        st.dataframe(pd.DataFrame([{"코드": v["code"], "유형": k, "이름": v["label"], "검증 역량": v["verifies"],
                                    "필수 근거 그룹": v.get("min_groups", 1)} for k, v in catalog.items()]),
                     hide_index=True, use_container_width=True)
    with st.expander("예전 구성 (question_mix.json 프리셋 · 일차별 유형 비교표)"):
        mix = W.load_mix()
        types = mix.get("types", {})
        st.dataframe(pd.DataFrame([{"유형": t, "설명": types.get(t, ""), "Day-1 공식(추정)": mix.get("day1_observed", {}).get(t, 0),
                                    "Day-2 공식": mix.get("day2_observed", {}).get(t, 0),
                                    **{k: v["counts"].get(t, 0) for k, v in (mix.get("presets") or {}).items()}}
                                   for t in types]), hide_index=True, use_container_width=True)
        st.caption("CLI로 예전 프리셋도 그대로 쓸 수 있어요: `python -m src.ui.qgen --preset structure100 --n 30`")

    st.html('<div class="ts-sec">생성</div>')
    name = st.text_input("세트 이름 (비우면 만든 시각)", placeholder=f"예: {p.label.lower()}-reasoning-30", max_chars=40,
                         key="gen_name")
    args = ["--n", str(int(n)), "--date", p.date]
    if weights:
        args += ["--mix", ",".join(f"{k}={v}" for k, v in weights.items())]
    elif profile:
        args += ["--profile", profile]
    if custom:
        args += ["--custom", ",".join(f"{k}={v}" for k, v in custom.items())]
    if reasoning_only:
        args += ["--reasoning-only"]
    if name.strip():
        args += ["--name", name.strip()]
    agree = st.checkbox("생성 API 비용 발생에 동의 (팀 승인 범위 안)", key="gen_agree",
                        help="실제 생성은 생성 모델(OpenAI) 호출로 토큰 비용이 들어요. 30문항 기준 수만~십수만 토큰 예상, 단가 미등록이면 금액은 미확인")
    lock = O.lock_status()
    b1, b2, _ = st.columns([1, 1, 2])
    if b1.button("미리보기 · 비용 0", disabled=not ok, width="stretch"):
        r = G.dry_run(int(n), "preview", date=p.date, profile=profile, profile_weights=weights,
                      reasoning_only=reasoning_only, custom=custom)
        S["gen_preview"] = r
    if b2.button(f"{int(n)}문항 생성", type="primary", disabled=not (ok and agree) or bool(lock), width="stretch",
                 help="진행 중인 실행이 있으면 잠겨요" if lock else None) and O.acquire_lock(f"문항 생성 {int(n)}"):
        try:
            _, code = P._stream([sys.executable, "-m", "src.ui.qgen", *args], "문항 만드는 중…")
        finally:
            O.release_lock()
        if code == 0:
            st.success("생성했어요. '검수'에서 원문 대조 후 승인하세요.")
    pv = S.get("gen_preview")
    if pv:
        st.markdown(f"**미리보기** · 허용 자료 {len(pv['allowed'] or [])}종 · 청크 {pv['chunks']} · 계획 {pv['total']}문항")
        st.dataframe(pd.DataFrame([{"후보 유형": k, "후보 수": v} for k, v in pv["candidates"].items()]),
                     hide_index=True, use_container_width=True, height=min(360, 38 + 35 * len(pv["candidates"])))
        if pv.get("sample_prompt"):
            with st.expander("추론 프롬프트 예시 (끝부분)"):
                st.code(pv["sample_prompt"], language=None)


def _weakness_weights(p: W.DateProfile) -> dict[str, float]:
    runs = [r for r in W.list_runs() if not r.get("broken")]
    if not runs:
        st.info("평가 실행 기록이 없어 취약 영역을 계산할 수 없어요.")
        return {}
    run = P._select(st, "취약 영역을 계산할 실행", runs[:30], format_func=W.run_label, key="gen_weak_run")
    qmap = P._qmap()
    rows, _, _ = P._scored(run["run_id"], qmap)
    findings = [{"type": r.get("type"), "reasoning_types": (qmap.get(r["query_id"]) or {}).get("reasoning_types"),
                 "ok": W.classify(r, qmap.get(r["query_id"])).outcome in ("정답", "거부 OK")} for r in rows]
    w = O.weakness_mix(findings)
    if not w:
        st.success("이 실행에는 실패 문항이 없어요.")
    return w


def _review() -> None:
    gens = W.generated_sets()
    ups = [(pth, {}) for pth in sorted(W.SETS_DIR.glob("upload_*.json"))] if W.SETS_DIR.exists() else []
    all_sets = gens + ups
    if not all_sets:
        st.info("검수할 생성·올린 세트가 없어요.")
        return
    path, meta = P._select(st, "검수할 세트", all_sets, format_func=lambda g: W.gen_label(g) if g[1] else g[0].stem,
                           key="rev_set")
    items = _load_set(path)
    if meta:
        m = st.columns(5)
        m[0].metric("문항", len(items))
        m[1].metric("승인", sum(q.get("review_status") == "approved" for q in items))
        m[2].metric("검수 필요", sum(q.get("review_status") in ("needs_review", "draft", None) for q in items))
        m[3].metric("버린 후보", sum((meta.get("rejected") or {}).values()),
                    help=json.dumps(meta.get("rejected", {}), ensure_ascii=False))
        m[4].metric("생성 토큰", f"{meta.get('tokens', 0):,}")
        if meta.get("shortfall"):
            st.warning(f"목표 대비 부족: {meta['shortfall']} (쉬운 문항으로 채우지 않음)")
    view = _filters(items, f"rev_{path.stem}")
    df = pd.DataFrame([{
        "검수": REVIEW.get(q.get("review_status") or "draft", "초안"), "ID": q["query_id"], "프로필": _profile_of(q),
        "추론": ", ".join(q.get("reasoning_types") or []), "질문": q["question"],
        "정답 값": " / ".join(g[0] for g in q.get("key_facts") or []) or
                 (", ".join(f"{c['model']}={'O' if c['supported'] else 'X'}" for c in q.get("model_claims") or [])
                  if q.get("model_claims") else ("(답하지 않아야 정답)" if not q.get("answerable", True) else "")),
        "기대 결론": q.get("expected_conclusion", ""), "확인할 점": " · ".join(q.get("review") or []),
    } for q in view])
    if df.empty:
        st.info("필터에 맞는 문항이 없어요.")
        return
    ed = st.data_editor(df, hide_index=True, use_container_width=True, key=f"rev_ed_{path.stem}",
                        disabled=[c for c in df.columns if c != "검수"],
                        column_config={"검수": st.column_config.SelectboxColumn(options=list(REVIEW.values()), required=True),
                                       "질문": st.column_config.TextColumn(width="large")})
    if st.button("검수 저장", type="primary"):
        inv = {v: k for k, v in REVIEW.items()}
        status = dict(zip(ed["ID"], ed["검수"], strict=True))
        for q in items:
            if q["query_id"] in status:
                q["review_status"] = inv[status[q["query_id"]]]
                q["excluded"] = q["review_status"] == "rejected"
        path.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
        st.success("저장했어요. '제외'는 평가 실행 문항에서 빠져요.")
    qid = P._select(st, "원문 대조할 문항", [q["query_id"] for q in view], key=f"rev_q_{path.stem}")
    q = next(x for x in view if x["query_id"] == qid)
    c1, c2 = st.columns([2, 3])
    with c1:
        st.markdown(f"**질문** {q['question']}")
        if q.get("expected_conclusion"):
            st.markdown(f"**기대 결론** {q['expected_conclusion']}")
        if q.get("reasoning_steps"):
            st.markdown("**추론 단계**\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(q["reasoning_steps"], 1)))
        st.json({k: q.get(k) for k in ("key_facts", "model_claims", "required_claims", "calculation", "complexity",
                                       "evidence_groups") if q.get(k)}, expanded=False)
    with c2:
        groups = q.get("evidence_groups") or [{"document_id": e["document_id"], "pdf_page": e["pdf_page"], "facts": []}
                                              for e in q.get("gold_evidence") or []]
        for g in groups[:4]:
            doc, page = g.get("document_id"), g.get("pdf_page")
            if not doc:
                continue
            try:
                from src.ui import qgen as G

                text = G.page_text(doc, int(page))
            except Exception as e:  # noqa: BLE001 - PDF 없는 PC
                text = f"(원문을 열 수 없어요: {type(e).__name__})"
            marked = Y.e(text[:2500])
            for f in g.get("facts") or []:
                marked = marked.replace(Y.e(f), f"<mark>{Y.e(f)}</mark>")
            st.html(f'<div class="ts-sec" style="font-size:14px">{Y.e(doc)} p{page} {Y.e(g.get("ref", ""))}</div>'
                    f'<div class="ts-excerpt">{marked}</div>')


def _import() -> None:
    st.caption("팀원이 만든 문항 파일(JSON)을 올려 바로 테스트해요. 강 님 평가기가 채점하는 키: query_id · question · answerable · "
               "key_facts · gold_evidence. REASONING 문항은 profile · reasoning_types · evidence_groups · expected_conclusion을 "
               "더 넣을 수 있어요. 이 PC에만 저장돼요.")
    st.code(json.dumps(W.QUESTION_EXAMPLE, ensure_ascii=False, indent=2), language="json")
    up = st.file_uploader("문항 파일", type=["json"], key="imp_up")
    if up is None:
        return
    try:
        data = json.loads(up.getvalue().decode("utf-8-sig"))  # BOM 붙은 Windows 메모장 파일도
    except (ValueError, UnicodeDecodeError) as e:
        st.error(f"JSON을 읽지 못했어요 (UTF-8 확인): {e}")
        return
    errors, warns = W.validate_questions(data)
    for m in errors[:20]:
        st.error(m)
    for m in warns[:20]:
        st.warning(m)
    if not errors and st.button("이 파일 저장하고 보관함에 추가", type="primary"):
        stem = O.slug(Path(up.name).stem)
        (W.SETS_DIR / f"upload_{stem}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        st.success("저장했어요. 문항 보관함에서 고를 수 있어요.")


# ================================================================== 03 평가 실행
def page_run(p: W.DateProfile, endpoint: str) -> None:
    lock = O.lock_status()
    if lock:
        st.warning(f"진행 중인 실행이 있어요: {lock['label']} ({lock['started'][11:19]} 시작). 끝날 때까지 새 실행 버튼이 잠겨요.")
    st.html('<div class="ts-step">① 평가 목적</div>')
    purpose = st.segmented_control("평가 목적", PURPOSES, default=S.get("s7_purpose") or "개발 테스트",
                                   key="run_purpose", label_visibility="collapsed") or "개발 테스트"
    st.html('<div class="ts-step">② 문항 <small>여기 보이는 문항만 정확히 호출해요 (실행 직전 불변 스냅샷 저장)</small></div>')
    sel = S.get("s7_selection")
    if sel:
        c1, c2 = st.columns([5, 1])
        c1.html(f'<div class="ts-plan"><b>{Y.e(sel["name"])}</b> · {len(sel["qs"])}문항 '
                f'<span class="ts-hint">({Y.e(sel.get("how", ""))} · seed {Y.e(sel.get("seed", "-"))})</span></div>')
        if c2.button("다른 문항 고르기"):
            S.pop("s7_selection", None)
            goto("문항 관리")
        qs = sel["qs"]
    else:
        snaps = O.list_snapshots()
        how = st.segmented_control("문항 고르기", ["문항 보관함에서 고르기", "지난 실행 스냅샷 그대로"],
                                   default="문항 보관함에서 고르기", key="run_src") or "문항 보관함에서 고르기"
        if how.startswith("문항 보관함"):
            st.info("문항 관리 > 문항 보관함에서 세트·필터·수량을 정하고 '이 N문항으로 평가 실행'을 누르세요.")
            if st.button("문항 보관함으로"):
                S["q_sub"] = "문항 보관함"
                goto("문항 관리")
            return
        if not snaps:
            st.info("저장된 스냅샷이 없어요.")
            return
        snap = P._select(st, "스냅샷", snaps, format_func=lambda m: f"{m['snapshot_id']} · {m.get('name', '')} · {m['n']}문항",
                         key="run_snap")
        qs = json.loads(Path(snap["_path"]).read_text(encoding="utf-8"))
        if not O.verify_snapshot(Path(snap["_path"]), snap):
            st.error("스냅샷 파일 해시가 기록과 달라요 (파일이 바뀜). 이 스냅샷으로는 실행하지 않아요.")
            return
        sel = {"name": f"스냅샷 {snap['snapshot_id']}", "qs": qs}
    allowed = O.allowed_documents(p.date)
    errors, warns = O.preflight_questions(qs, allowed)
    kinds = Counter(_profile_of(q) for q in qs)
    st.caption(f"{len(qs)}문항 · " + " · ".join(f"{k} {v}" for k, v in kinds.most_common())
               + f" · 근거 없는 질문 {sum(not q.get('answerable', True) for q in qs)}")
    with st.expander(f"호출할 문항 ID {len(qs)}개"):
        st.code(", ".join(q["query_id"] for q in qs), language=None)

    st.html('<div class="ts-step">③ 대상 서버</div>')
    server, server_commit, target = P._server_picker("run", endpoint)

    st.html('<div class="ts-step">④ Preflight <small>하나라도 실패하면 실행 버튼이 잠겨요</small></div>')
    checks = [("문항 검사 (중복·질문·검수 제외)", not [e for e in errors if "허용 자료" not in e],
               "; ".join(e for e in errors if "허용 자료" not in e) or f"{len(qs)}문항 정상"),
              (f"자료 범위 ({p.label} 허용 {len(allowed)}종)", not [e for e in errors if "허용 자료" in e],
               "; ".join(e for e in errors if "허용 자료" in e) or "모든 정답 근거가 허용 자료 안"),
              ("대상 서버 /health", server is not None, f"{server} · 코드 {server_commit}" if server else "응답 없음"),
              ("중복 실행 방지", lock is None, "진행 중 실행 없음" if lock is None else f"{lock['label']} 진행 중")]
    if purpose == "제출 리허설":
        checks.append(("공식 사전 테스트 규칙 (check_endpoint)", None, "실행 시 먼저 돌리고, 실패하면 전 문항 호출 없이 중단"))
    st.html(_table(["결과", "검사", "내용"], [
        [_tag("통과" if ok else ("실행 시" if ok is None else "실패"), "ok" if ok else ("unk" if ok is None else "bad")),
         Y.e(n_), Y.e(d)] for n_, ok, d in checks], widths=("72px", "34%", "")))
    for w in warns:
        st.warning(w)
    blocked = any(ok is False for _, ok, _ in checks)

    st.html('<div class="ts-step">⑤ 실행</div>')
    ids = [q["query_id"] for q in qs]
    st.html(f'<div class="ts-plan"><b>이렇게 실행해요</b><div>목적 <b>{Y.e(purpose)}</b> · 문항 <b>{len(qs)}</b>개 · '
            f'평가 날짜 {Y.e(p.date)} ({Y.e(p.label)}) · 대상 {Y.e(target)} {Y.e(server or "-")}</div>'
            f'<div>LLM 호출 약 {len(qs)}회 (문항당 1회 + 재시도). 공용 API 크레딧을 써요.</div></div>')
    note = st.text_input("실행 메모 (run_id에 붙음)", value={"개발 테스트": "s7dev", "제출 리허설": "gate",
                                                          "실패 문항 재시험": "s7retry"}[purpose], key="run_note")
    agree = st.checkbox(f"평가 API 호출 {len(qs)}회 비용 발생에 동의", key="run_agree")
    if blocked:
        st.caption("Preflight에서 '실패'인 항목을 해결하면 실행 버튼이 켜져요.")
    elif not agree:
        st.caption("비용 동의를 체크하면 실행 버튼이 켜져요.")
    if st.button("평가 실행", type="primary", disabled=blocked or not agree or not qs):
        _execute(purpose, qs, sel["name"], server, server_commit, target, p, note)
    if purpose == "제출 리허설":
        st.divider()
        hist = [h for h in W.load_rehearsals() if W.rehearsal_on_date(h, p.date)]
        if hist:
            h = P._select(st, "지난 리허설 결과", hist, key="run_reh_hist",
                          format_func=lambda h: f"{h.get('at')} · {h.get('questions')}")
            P._rehearsal_report(h)
        else:
            st.caption(f"{p.date} 리허설 기록이 없어요.")
    _ = ids


def _execute(purpose: str, qs: list[dict], name: str, server: str, server_commit: str | None, target: str,
             p: W.DateProfile, note: str) -> None:
    if not O.acquire_lock(f"{purpose} {len(qs)}문항"):
        st.error("다른 실행이 진행 중이에요.")
        return
    started = time.time()
    try:
        snap_path, snap = O.snapshot_questions(qs, {
            "name": name, "purpose": purpose, "eval_date": p.date, "profiles": dict(Counter(_profile_of(q) for q in qs)),
            "seed": (S.get("s7_selection") or {}).get("seed"), "server": server, "server_commit": server_commit,
            "target": target, "local_head": P._git_head()})
        st.caption(f"스냅샷 {snap['snapshot_id']} · {snap['n']}문항 · sha {snap['sha256'][:12]}")
        from urllib.parse import urlsplit

        local = (urlsplit(server).hostname or "") in P._LOCAL_HOSTS
        flag = ["--local"] if local else []
        pre = None
        if purpose == "제출 리허설":
            ce_lines, ce_code = P._stream([sys.executable, "-m", "src.ops.check_endpoint", server,
                                           "--as-of", f"{p.date}T09:00", *flag], "① 사전 테스트 점검 중…")
            pre = {"exit": ce_code, "lines": ce_lines}
            if ce_code != 0:
                st.error("사전 테스트가 실패해서 전 문항 호출을 하지 않았어요 (Preflight 차단). 위 출력의 [실패] 항목을 고친 뒤 다시 실행하세요.")
                return
            lines, code = P._stream([sys.executable, "-m", "src.evaluation.go_no_go", "--endpoint", server, "--config",
                                     "B_hybrid", "--llm", "gpt-6-luna", "--questions", str(snap_path), *flag],
                                    "② 전 문항 실행 + GO/NO-GO 판단 중…")
        else:
            lines, code = P._stream([sys.executable, "-m", "src.evaluation.run", "--endpoint", server, "--config",
                                     "B_hybrid", "--llm", "gpt-6-luna", "--note", note or "s7", "--questions",
                                     str(snap_path)], "평가 실행 중…")
        run_id = W.run_id_from_output(lines)
        if not run_id:
            st.error("run_id를 찾지 못했어요 (실행 실패). 출력을 확인하세요.")
            return
        summary = next((r for r in W.list_runs() if r.get("run_id") == run_id), {})
        match, msg = O.run_matches_snapshot(summary.get("questions") or [], snap["query_ids"])
        rows = W.load_rows(run_id)
        cost = O.run_cost(rows, summary.get("llm"))
        extra = {"purpose": purpose, "eval_date": p.date, "snapshot": {k: snap[k] for k in ("snapshot_id", "file", "sha256", "n")},
                 "selection_match": {"ok": match, "detail": msg}, "target": target,
                 "evaluator_version": W.evaluator_version(), "duration_s": round(time.time() - started, 1),
                 "tokens": {"input": cost["input_tokens"], "output": cost["output_tokens"]}, "cost": cost["cost"],
                 "errors": sum(r.get("kind") not in (None, "ok") for r in rows)}
        if purpose == "제출 리허설":
            extra["rehearsal"] = {"at": datetime.now(KST).strftime("%Y-%m-%d %H:%M"), "date": p.date, "label": p.label,
                                  "endpoint": server, "local": local, "questions": name, "run_id": run_id,
                                  "preflight": pre, "gate": {"exit": code, "lines": lines}}
        P._save_sidecar(run_id, server, snap_path, None, extra)
        (st.success if match else st.error)(f"실행 {run_id} · {msg}")
        S["res_run"] = run_id
    finally:
        O.release_lock()


# ================================================================== 04 결과 분석
def page_results(p: W.DateProfile, person: str) -> None:
    a, b = st.columns([3, 2], vertical_alignment="center")
    with b:
        P.only_day_toggle()
    every = [r for r in W.list_runs() if not r.get("broken")]
    runs = P._day_runs(p.date)
    P._day_hint(p.date, len(runs), len(every))
    sub = a.segmented_control("결과 분석", ["실행 결과", "실행 비교", "서버 로그"], default="실행 결과", key="res_sub",
                              label_visibility="collapsed") or "실행 결과"
    if sub == "서버 로그":
        P._tab_logs()
        return
    if not runs:
        st.info(f"{p.label} {p.date[5:].replace('-', '/')} 평가 실행 기록이 없어요 (results/eval_runs/)."
                + (" 상단 '선택한 날짜 기록만'을 끄면 다른 날짜도 보여요." if every else ""))
        return
    qmap = P._qmap()
    if sub == "실행 비교":
        _compare(runs, qmap)
        return
    idx = next((i for i, r in enumerate(runs) if r["run_id"] == S.get("res_run")), 0)
    run = P._select(st, "실행", runs, index=idx, format_func=W.run_label, key="res_pick")
    rows, s, missing = P._scored(run["run_id"], qmap)
    for r in rows:
        r["_groups_hit"], r["_groups_total"] = O.evidence_group_hits(r, qmap.get(r["query_id"]))
    side = W.sidecar(run["run_id"])
    met = O.run_metrics(rows, s)
    cost = O.run_cost(rows, run.get("llm"))
    off, inn = met["official"], met["internal"]
    def sec(ms):
        return "미측정" if ms is None else f"{ms / 1000:.1f}s"

    def tok(x):
        return "미측정" if x is None else f"{x:,}"
    st.html('<div class="ts-sec">공식 지표 <small class="s7-muted">자체 추정 · 지금 평가기로 재채점</small></div>'
            + _stats([("Composite", _num(off["composite"], 1), "100 × (0.7 Answer + 0.3 Evidence)"),
                      ("Answer Accuracy", _pct(off["answer"])), ("Evidence Accuracy", _pct(off["evidence"])),
                      ("당시 Composite", _num((run.get("summary") or {}).get("composite_estimate"), 1), "실행 당시 평가기")])
            + '<div class="ts-sec">내부 진단 지표</div>'
            + _stats([("Hit@5", _pct(inn["hit5"])), ("Abstention", _pct(inn["abstention"])),
                      ("False Answer", _pct(inn["false_answer"])),
                      ("필수 근거 그룹 충족", _pct(inn["evidence_groups_full"]), "evidence_groups 있는 문항"),
                      ("Success", _pct(inn["success_rate"])), ("Timeout", _pct(inn["timeout_rate"])),
                      ("P50 · P95", f"{sec(inn['p50_ms'])} · {sec(inn['p95_ms'])}", f"평균 {sec(inn['avg_ms'])}"),
                      ("Input 토큰", tok(inn["input_tokens"])), ("Output 토큰", tok(inn["output_tokens"])),
                      ("문항당 비용", "미확인" if cost["per_question"] is None else f"{cost['per_question']:.4f} {cost['currency']}",
                       "단가 미등록" if cost["per_question"] is None else "")]))
    st.caption(f"평가기 {W.evaluator_version() or '?'} · 라벨 없어 당시 점수 유지 {missing}문항 · "
               f"선택=호출 {(side.get('selection_match') or {}).get('detail', 'S7 스냅샷 기록 없음')} · "
               f"스냅샷 {(side.get('snapshot') or {}).get('snapshot_id', '-')}")
    with st.expander("실행 조건 (재현용)"):
        rs = run.get("runtime_start") or {}
        st.json({"run_id": run["run_id"], "목적": side.get("purpose"), "평가 날짜": side.get("eval_date"),
                 "서버": side.get("endpoint") or run.get("endpoint"), "서버 커밋": side.get("server_commit") or run.get("server_commit"),
                 "작업 폴더 커밋": run.get("commit"), "corpus_fingerprint": run.get("corpus_fingerprint") or rs.get("corpus_fingerprint"),
                 "index_fingerprint": run.get("index_fingerprint") or side.get("index_fingerprint"),
                 "검색 구성": run.get("config"), "생성 모델": run.get("llm"), "settings": run.get("settings"),
                 "문항 파일": side.get("questions_file") or run.get("questions_file"),
                 "문항 해시": side.get("questions_sha256") or run.get("questions_sha256"),
                 "평가기": side.get("evaluator_version"), "소요 초": side.get("duration_s"), "오류 수": side.get("errors")},
                expanded=False)

    findings = [W.classify(r, qmap.get(r.get("query_id"))) for r in rows]
    tags = {r["query_id"]: O.classify_failure(r, qmap.get(r["query_id"])) for r in rows}
    rt = Counter()
    rt_ok = Counter()
    for r, f in zip(rows, findings, strict=True):
        for t in (qmap.get(r["query_id"]) or {}).get("reasoning_types") or []:
            rt[t] += 1
            rt_ok[t] += f.outcome in ("정답", "거부 OK")
    if rt:
        st.html('<div class="ts-sec">추론 유형별 정답률</div>')
        st.dataframe(pd.DataFrame([{"추론 유형": t, "문항": k, "정답": rt_ok[t], "정답률": _pct(rt_ok[t] / k)}
                                   for t, k in rt.most_common()]), hide_index=True, use_container_width=True)
    failed = [r["query_id"] for r, f in zip(rows, findings, strict=True) if f.outcome not in ("정답", "거부 OK")]
    with st.container(horizontal=True, vertical_alignment="center"):
        st.html(f'<div class="ts-sec">문항별 결과 · 실패 원인 분석 <small class="s7-muted">전체 {len(rows)} · '
                f'실패 {len(failed)}</small></div>', width="content")
        st.space("stretch")
        # 실제 동작은 '평가 실행' 메뉴에 실패 문항을 담아 이동하는 것 — 유료 호출은 그 화면의 사전 검사·비용 동의 뒤에만
        retest = bool(failed) and st.button(f"실패 {len(failed)}문항 재시험 준비", type="primary",
                                            icon=":material/replay:", key="res_retest",
                                            help="평가 실행 메뉴로 실패 문항을 담아 이동해요. 실제 호출은 사전 검사·비용 동의 후 실행할 때만 일어나요.")
    out_kind = {"정답": "ok", "거부 OK": "ok", "부분": "warn", "정답 (근거 0)": "warn", "오답": "bad", "부당 거부": "bad",
                "근거 없는 단정": "bad", "기술 오류": "bad", "계약 위반": "bad"}
    all_tags = sorted({t for r in rows for t, _ in tags[r["query_id"]]})
    t1, t2, t3, t4 = st.columns([1, 1.3, 1.3, 1.3])
    only_fail = t1.toggle("실패·검토 문항만", value=True, key="res_only_fail")
    only_mine = t1.toggle(f"{W.PEOPLE[person]} 우선 확인 영역만", value=False, key="res_only_mine")
    pick_out = t2.multiselect("결과", list(out_kind), key="res_outcome", placeholder="모든 결과")
    pick_tag = t3.multiselect("오류 분류", all_tags, key="res_tag", placeholder="모든 오류 분류")
    needle = t4.text_input("문항 검색", key="res_search", placeholder="문항 ID·유형·질문").strip().lower()
    data, shown_ids = [], []
    for r, f in zip(rows, findings, strict=True):
        tg = tags[r["query_id"]]
        areas = {O.FAILURE_TAXONOMY[t][1] for t, _ in tg if t in O.FAILURE_TAXONOMY}
        if only_fail and f.outcome in ("정답", "거부 OK") and not tg:
            continue
        if only_mine and person not in areas and f.primary != person:
            continue
        if pick_out and f.outcome not in pick_out:
            continue
        if pick_tag and not {t for t, _ in tg} & set(pick_tag):
            continue
        if needle and needle not in " ".join(str(r.get(k) or "") for k in ("query_id", "type", "question")).lower():
            continue
        shown_ids.append(r["query_id"])
        cls = "".join(_tag(t, "part") + " " for t, sure in tg if sure) + "".join(
            f'<span class="s7-muted">{Y.e(t)}?</span> ' for t, sure in tg if not sure)
        grp = f' · 근거 그룹 {r["_groups_hit"]}/{r["_groups_total"]}' if r["_groups_total"] else ""
        data.append([(f'<b>{Y.e(r["query_id"])}</b><div class="s7-muted">{Y.e(r.get("type") or "")}'
                      f'{Y.e(grp)} · {(r.get("latency_ms") or 0) / 1000:.1f}s</div>'),
                     _tag(f.outcome, out_kind.get(f.outcome, "unk")), cls or '<span class="s7-muted">-</span>',
                     f'{Y.e(f.verdict)}<div class="s7-muted">{Y.e(f.cause)}</div>' if f.cause else Y.e(f.verdict),
                     Y.e(", ".join(sorted(W.PEOPLE.get(a, a) for a in areas | ({f.primary} if f.primary else set()))) or "-")])
    page_size = 20
    pages = max(1, -(-len(data) // page_size))
    if data:
        page = 1
        if pages > 1:
            page = st.number_input(f"쪽 (전체 {pages}쪽 · 조건에 맞는 {len(data)}문항)", 1, pages, 1, key="res_page")
        st.html(_table(["문항", "결과", "오류 분류 (? = 사람 검토 후보)", "원인 판정", "우선 확인"],
                       data[(page - 1) * page_size:page * page_size], widths=("130px", "96px", "26%", "", "96px")))
    else:
        st.html('<div class="s7-empty">조건에 맞는 문항이 없어요. 필터를 줄여 보세요.</div>')
    st.caption("자동 판별 = 응답·채점으로 확정되는 상태. 사람 검토 후보(?) = 원문 대조가 필요한 원인 (산술·조건·결론·모델 값 교환 등). "
               "우선 확인 영역은 담당 영역 연결일 뿐 개인 책임 판정이 아니에요. 필터는 화면 표시만 바꾸고 결과 기록은 그대로예요.")
    if retest:
        src_q = _run_questions(run, qmap)
        qs = [src_q[i] for i in failed if i in src_q]
        S["s7_selection"] = {"name": f"재시험 · {W.run_label(run)} 실패 {len(qs)}", "qs": qs, "how": "실패 문항",
                             "seed": run["run_id"]}
        S["s7_purpose"] = "실패 문항 재시험"
        goto("평가 실행")

    detail_ids = shown_ids or [r["query_id"] for r in rows]
    pick = P._select(st, "문항 상세 (위 필터 결과에서 선택)", detail_ids, key="res_q")
    row = next(r for r in rows if r["query_id"] == pick)
    q = qmap.get(pick) or {}
    a, b = st.columns(2)
    with a:
        st.markdown(f"**질문** {row.get('question')}")
        st.markdown("**기대 정답** " + (" / ".join(g[0] for g in q.get("key_facts") or []) or
                                     ("답하지 않아야 정답" if not q.get("answerable", True) else "-")))
        if q.get("expected_conclusion"):
            st.markdown(f"**기대 결론** {q['expected_conclusion']}")
        st.markdown("**기대 근거** " + ", ".join(f"{e['document_id']} p{e['pdf_page']}" for e in q.get("gold_evidence") or []))
    with b:
        st.markdown(f"**실제 답변** {row.get('answer')}")
        st.markdown("**실제 근거** " + ", ".join(f"{e.get('document_id')} p{e.get('pdf_page')}" for e in row.get("evidence") or []))
        st.json({"scores": row.get("scores"), "usage": row.get("usage"),
                 "retrieved_top5": (row.get("retrieved_chunk_ids") or [])[:5]}, expanded=False)
    logs = W.request_log_for(f"{run['run_id']}:{pick}")
    with st.expander("서버 요청 기록 (logs/agent.jsonl)"):
        if logs:
            st.json([{k: lg.get(k) for k in ("ts", "http_status", "status", "failed_stage", "error", "grounding_failure",
                                             "latency_ms", "retry_count")} for lg in logs])
        else:
            st.caption("이 문항의 서버 기록이 없어요 (다른 PC·서버 실행이거나 로그 미기록 — 오류 0건이라는 뜻 아님).")
    prev = W.previous_same_set(runs, run)
    md = W.report_markdown({**run, "summary": s}, findings, W.compare(P._scored(prev["run_id"], qmap)[0], rows) if prev else None, prev)
    st.download_button("자동 보고서 내려받기 (.md)", md, file_name=f"{run['run_id']}.report.md")


def _run_questions(run: dict, qmap: dict) -> dict[str, dict]:
    """실행에 쓴 문항 (S7 스냅샷 > 사이드카 문항 파일 > 라벨 지도)."""
    side = W.sidecar(run["run_id"])
    for rel in [(side.get("snapshot") or {}).get("file"), side.get("questions_file")]:
        if rel and (ROOT / rel).exists():
            return {q["query_id"]: q for q in _load_set(ROOT / rel)}
    return {i: qmap[i] for i in run.get("questions") or [] if i in qmap}


def _compare(runs: list[dict], qmap: dict) -> None:
    st.caption("같은 문항·같은 조건끼리 비교해야 효과 비교예요. 조건 차이는 아래에 표시해요.")
    c1, c2 = st.columns(2)
    a = P._select(c1, "기준 실행 (전)", runs, index=min(1, len(runs) - 1), format_func=W.run_label, key="cmp_a")
    b = P._select(c2, "비교 실행 (후)", runs, index=0, format_func=W.run_label, key="cmp_b")
    ra, sa, _ = P._scored(a["run_id"], qmap)
    rb, sb, _ = P._scored(b["run_id"], qmap)
    same = set(a.get("questions") or []) == set(b.get("questions") or [])
    (st.success if same else st.warning)("같은 문항 목록" if same else "문항 목록이 달라요 — 공통 문항만 비교해요")
    notes = W.comparison_notes(a, b)
    if notes:
        st.caption("조건 차이: " + " · ".join(notes))
    rows = []
    for label, key in (("Composite", "composite_estimate"), ("Answer", "answer_accuracy"), ("Evidence", "evidence_accuracy"),
                       ("Hit@5", "hit_at_5")):
        va, vb = sa.get(key), sb.get(key)
        fmt = (lambda x: _num(x, 1)) if key == "composite_estimate" else _pct
        rows.append({"지표": label, "전": fmt(va), "후": fmt(vb),
                     "차이": "-" if va is None or vb is None else (f"{vb - va:+.1f}" if key == "composite_estimate" else f"{(vb - va) * 100:+.1f}%p")})
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    diff = W.compare(ra, rb)
    st.markdown(f"**개선** {', '.join(diff['개선']) or '없음'}  \n**악화** {', '.join(diff['악화']) or '없음'}")


# ================================================================== 05 공식 성적
FIELD_KO = {"final_score": "최종 점수", "rank": "순위", "base_score": "기본 점수", "token_adjustment": "토큰 조정"}


def _fmt(v):
    return f"{v:.2f}" if isinstance(v, float) else v

def page_official(p: W.DateProfile) -> None:
    days = O.daily_scores()
    _ = P
    scoring = W.load_scoring()
    sm = O.score_summary(days, float((scoring.get("daily") or {}).get("weight", 0.08)))
    best = sm["best"]
    st.html(_stats([("최고 공식 성적", _num(best["final_score"]) if best else "미확인",
                     f"{best['date'][5:]} {best.get('stage', '')} · {best.get('rank')}위" if best else ""),
                    (f"{sm['n']}일 평균", _num(sm["avg"])),
                    ("누적 확보 배점", f"{sm['secured']:.4f}", "확정 최종 점수 × 0.08 합"),
                    ("미확인 일차", ", ".join(d[5:].replace("-", "/") for d in sm["pending"]) or "없음")]))
    st.html('<div class="ts-sec">일차별 공식 결과</div>')

    def adj(d):
        if d.get("token_adjustment") is not None:
            return f"{d['token_adjustment']:+.2f}"
        if d.get("final_score") is not None and not O.rule_for(d["date"], scoring).get("token_efficiency"):
            return '<span class="s7-muted">규칙 없음</span>'
        return '<span class="s7-muted">미확인</span>'

    def val(x):
        return _num(x) if x is not None else '<span class="s7-muted">미확인</span>'
    rows = [[f'<b>{Y.e(d["date"][5:].replace("-", "/"))}</b><div class="s7-muted">{Y.e(d.get("stage") or "")}</div>',
             val(d.get("base_score")), adj(d), f'<b>{val(d.get("final_score"))}</b>',
             f'{d["rank"]}위 <span class="s7-muted">/ {d.get("teams") or "?"}</span>' if d.get("rank") else val(None),
             Y.e(f'{d["representative_submission"]}차' if d.get("representative_submission") else "-"),
             _tag(d.get("status") or "-", "ok" if str(d.get("status", "")).startswith("공식 확정") else "unk")
             + (f' <span class="s7-muted">정정 {len(d["corrections"])}</span>' if d.get("corrections") else "")]
            for d in days]
    st.html(_table(["날짜", "기본", "토큰 조정", "최종", "순위", "대표", "상태"], rows, num=(1, 2, 3),
                   widths=("96px", "72px", "88px", "72px", "90px", "56px", "")))
    st.caption("프로젝트 종합 100점(발표·최종 평가 포함) 배점과 일일 경진대회 점수는 다른 값이에요. 누적 확보 배점은 일별 8% 규칙 기준이에요.")

    dlist = [d["date"] for d in days]
    stage_of = {d["date"]: d.get("stage", "") for d in days}
    dsel = st.segmented_control("자세히 볼 날짜", dlist, default=p.date if p.date in dlist else dlist[-1], key="off_day",
                                format_func=lambda d: f"{d[5:].replace('-', '/')} {stage_of[d]}") or (
        p.date if p.date in dlist else dlist[-1])
    day = next(d for d in days if d["date"] == dsel)
    rule = O.rule_for(dsel, scoring)
    c1, c2 = st.columns([3, 2])
    with c1:
        st.html(f'<div class="ts-sec">{Y.e(dsel)} 전체 팀 순위</div>')
        if day.get("leaderboard"):
            def me(x, v):
                return f"<b>{v}</b>" if x["team"] == "YG920" else v
            st.html(_table(["순위", "팀", "기본", "토큰 조정", "최종"], [
                [me(x, str(x["rank"]) if x.get("rank") else '<span class="s7-muted">비순위</span>'),
                 me(x, Y.e(x["team"])) + (f'<div class="s7-muted">{Y.e(x["note"])}</div>' if x.get("note") else ""),
                 me(x, _num(x.get("base")) if x.get("base") is not None else "-"),
                 me(x, "-" if x.get("token_adj") is None else f"{x['token_adj']:+.2f}"),
                 me(x, _num(x.get("final")))] for x in day["leaderboard"]],
                num=(0, 2, 3, 4), widths=("56px", "", "72px", "88px", "72px")))
        elif day.get("ops_snapshots"):
            snap = day["ops_snapshots"][-1]

            def mine(x, v):
                return f"<b>{v}</b>" if x["team"] == "YG920" else v
            st.html(f'<div class="s7-note" style="margin:0 0 6px">{Y.e(snap["label"])} · {Y.e(snap["at"])}</div>'
                    + _table(["순위", "팀", "Composite", "Answer · Evidence", "Abst. · FA", "P95 · 토큰"], [
                        [mine(x, str(x["rank"])), mine(x, Y.e(x["team"])) + (
                            f'<div class="s7-muted">{Y.e(x["note"])}</div>' if x.get("note") else ""),
                         mine(x, _num(x.get("composite"))),
                         f'{_pct(x.get("answer"))} · {_pct(x.get("evidence"))}',
                         f'{_pct(x.get("abstention"))} · {_pct(x.get("false_answer"))}',
                         f'{x.get("p95_ms", 0) / 1000:.1f}s · {x.get("tokens", 0):,}'] for x in snap["rows"]],
                        num=(0, 2), widths=("48px", "", "80px", "", "", "")))
        else:
            st.html('<div class="s7-empty">전체 팀 순위표 기록이 아직 없어요.<br>순위표 캡처를 받으면 추가돼요.</div>')
    with c2:
        st.html(f'<div class="ts-sec">{Y.e(dsel)} 우리 팀 제출 상세</div>')
        subs = [r for r in W.load_official_results() if r.get("date") == dsel]
        for r in subs:
            corr = r.get("corrected_from") or {}
            st.html(f'<div class="s7-sub"><b>{r.get("submission")}차 {Y.e(r.get("submission_id") or "")}</b><span>'
                    + (f'<small>정정 전 {_num(corr.get("composite"))}</small>' if corr.get("composite") is not None else "")
                    + f'{_num(r.get("base_score") if r.get("base_score") is not None else r.get("composite"))}</span></div>')
        if day.get("token_adjustment") is not None:
            st.html(f'<div class="s7-sub"><b>토큰 효율 조정</b><span>{day["token_adjustment"]:+.2f}</span></div>')
        st.html(f'<div class="s7-sub total"><b>최종 반영</b><span>{_num(day.get("final_score"))}</span></div>')
        st.caption(f"규칙 {rule.get('version', '미확인')} · {rule.get('note', '')}")
        for q in day.get("open_questions") or []:
            st.warning(q)
    if day.get("corrections"):
        st.html('<div class="ts-sec">정정 이력 (정정 전·후 모두 보존)</div>')
        st.html(_table(["항목", "정정 전", "정정 후", "사유 · 출처"], [
            [Y.e(FIELD_KO.get(c["field"], c["field"])), f'<span class="s7-muted">{Y.e(_fmt(c.get("before")))}</span>',
             f'<b>{Y.e(_fmt(c.get("after")))}</b>',
             f'{Y.e(c.get("reason", ""))}<div class="s7-muted">{Y.e(c.get("source", ""))} · {Y.e(c.get("recorded", ""))}</div>']
            for c in day["corrections"]], num=(1, 2), widths=("150px", "80px", "80px", "")))
    with st.expander("날짜별 평가 산식·버전"):
        st.html(_table(["적용 시작", "버전 · 토큰 효율", "설명"], [
            [Y.e(r["from"]), f'{Y.e(r.get("version"))}<div class="s7-muted">{Y.e(r.get("token_efficiency") or ("미확인" if r.get("version") == "미확인" else "토큰 조정 없음"))}</div>',
             Y.e(r.get("note", ""))] for r in scoring.get("rule_versions") or []], widths=("100px", "190px", "")))
        st.caption("새 산식이 나와도 과거 날짜는 다시 계산하지 않아요. 정정 공지가 있을 때만 그 날짜·항목을 고치고 전·후를 남겨요.")
    with st.expander("회차별 공식 기록 전체 (results.json) · 자체 실행과 비교"):
        P._tab_official(p)


# ================================================================== 06 업무 연결
STATUS_PATH = W.RESULTS_DIR / "scratch" / "team_status_days.json"  # gitignore: 이 PC의 진행 메모


def _status() -> dict:
    return O._load(STATUS_PATH, {})


def page_tasks(p: W.DateProfile, person: str) -> None:
    tasks = O.day_tasks(p.date)
    if not tasks:
        st.info(f"{p.date} 운영 계획에 업무 배분이 없어요. 아래는 예전(Day-2) 기본 업무표예요.")
        P._tab_tasks(person)
        return
    status = _status()
    plan = O.plan(p.date)
    groups = O.parallel_groups(tasks)
    st.html(f'<div class="ts-plan"><b>{Y.e(p.label)} 업무 {len(tasks)}개</b> · 바로 시작(병렬) '
            f'{len(groups["바로 시작 (병렬 가능)"])} · 선행 결과 대기 {len(groups["선행 결과 대기"])} '
            f'<span class="ts-hint">· 근거: data/ops/plans/{Y.e(p.date)}.json ({Y.e(plan.get("status", ""))})</span></div>')
    mine = [t for t in tasks if t.owner == person] + [t for t in tasks if t.owner == "팀"]
    st.html(f'<div class="ts-sec">{Y.e(W.PEOPLE[person])} 업무 (+ 팀 공동)</div>')
    for t in mine:
        _task_card(t, status, p.date)
    rel = O.task_links(tasks, person)
    st.html('<div class="ts-sec">연계 업무 <small class="s7-muted">선행 = 내 업무보다 먼저 · 공동 = 같이 검증 · 후속 = 내 결과를 받아 진행</small></div>')
    link_rows = [[_tag(name, {"선행": "up", "공동": "new", "후속": "keep"}[name]),
                  f'<b>{Y.e(o.id)}</b> {Y.e(o.title)}<div class="s7-muted">{Y.e(o.state)}</div>',
                  Y.e(W.PEOPLE.get(o.owner, "팀 공동")), Y.e(my.id)]
                 for name in ("선행", "공동", "후속") for my, o in rel[name]]
    st.html(_table(["관계", "상대 업무", "담당", "내 업무"], link_rows, widths=("64px", "", "84px", "72px"))
            if link_rows else '<div class="s7-empty">다른 사람 업무와 연결된 항목이 없어요.</div>')

    st.html('<div class="ts-sec">팀 전체 업무</div>')
    st.html(_table(["ID", "담당", "업무", "선행 → 후속"], [
        [f'<b>{Y.e(t.id)}</b><div class="s7-muted">{Y.e(t.priority)}</div>',
         Y.e(W.PEOPLE.get(t.owner, "팀 공동")) + (" ★" if t.owner == person else ""),
         f'{Y.e(t.title)}<div class="s7-muted">{Y.e(t.state)}'
         + (" · PR " + ", ".join(f"#{x}" for x in t.raw.get("prs") or []) if t.raw.get("prs") else "") + "</div>",
         Y.e(f'{", ".join(t.raw.get("depends_on") or []) or "-"} → {", ".join(t.raw.get("followups") or []) or "-"}')]
        for t in tasks], widths=("72px", "84px", "", "150px")))
    st.html('<div class="ts-sec">진행 상태 기록</div>')
    df = pd.DataFrame([{"ID": t.id, "업무": t.title, "진행": (status.get(p.date, {}).get(t.id) or "미기록")} for t in tasks])
    ed = st.data_editor(df, hide_index=True, use_container_width=True, key=f"task_all_{p.date}",
                        disabled=["ID", "업무"],
                        column_config={"ID": st.column_config.TextColumn(width="small"),
                                       "업무": st.column_config.TextColumn(width="large"),
                                       "진행": st.column_config.SelectboxColumn(
                                           width="small",
                                           options=["미기록", "진행 중", "작업 완료", "PR 병합", "테스트 통과", "서버 반영", "보류"])})
    new = dict(zip(ed["ID"], ed["진행"], strict=True))
    if new != {t.id: (status.get(p.date, {}).get(t.id) or "미기록") for t in tasks}:
        status.setdefault(p.date, {}).update(new)
        O._dump(STATUS_PATH, status)
    st.caption("진행 상태는 이 PC에만 저장돼요 (results/scratch/team_status_days.json). 작업 완료 ≠ PR 병합 ≠ 테스트 통과 ≠ 서버 반영.")


def _task_card(t: O.DayTask, status: dict, date: str) -> None:
    r = t.raw
    with st.container(border=True):
        st.html(f'<div class="s7-task-h"><span class="s7-pri">{Y.e(t.priority)}</span><b>{Y.e(t.id)} {Y.e(t.title)}</b>'
                f'<span class="ts-hint">{Y.e(t.state)} · 진행 {Y.e(status.get(date, {}).get(t.id) or "미기록")}</span></div>')
        rows = [("목적", r.get("purpose")), ("해결 대상", r.get("target")), ("공지 근거", r.get("notice_basis")),
                ("관련 코드", " · ".join(r.get("code") or [])), ("관련 PR", ", ".join(f"#{x}" for x in r.get("prs") or [])),
                ("해결 방법", r.get("how")), ("검증 방법", r.get("verify")), ("완료 조건", r.get("done_when")),
                ("선행 / 공동 / 후속", (f"{', '.join(r.get('depends_on') or []) or '-'} / {', '.join(r.get('co') or []) or '-'} / "
                                      f"{', '.join(r.get('followups') or []) or '-'}"))]
        st.html('<div class="s7-kv col">' + "".join(f"<span>{Y.e(k)}</span><b>{Y.e(v)}</b>" for k, v in rows if v) + "</div>")


PAGES = {"오늘의 작업": page_today, "문항 관리": page_questions, "평가 실행": page_run, "결과 분석": page_results,
         "공식 성적": page_official, "업무 연결": page_tasks}
_ = (os, INDEX_DIR)
