"""S7 팀 검증 워크스페이스 (팀 내부 전용). 날짜별 검증 · 업무 연결 · 평가 실행/이력 · 자동 오류 분석."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pandas as pd
import requests
import streamlit as st

from src.common.config import INDEX_DIR, QUESTIONS_PATH, ROOT, metadata
from src.ui import style as Y
from src.ui import workspace as W

KST = timezone(timedelta(hours=9))
SELF_SPEC = ROOT / "data" / "questions_self_spec_v1.json"
S = st.session_state
STATE_ICON = {"PASS": "🟢", "WARN": "🟡", "FAIL": "🔴", "미확인": "⚪"}


def _git_head() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT,
                              timeout=5, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _key_configured() -> bool:
    """키 값은 읽어서 보여주지 않는다. 설정 여부만."""
    if os.environ.get("OPENAI_API_KEY"):
        return True
    env = ROOT / ".env"
    try:
        return any(line.split("=", 1)[0].strip() == "OPENAI_API_KEY" and line.split("=", 1)[1].strip()
                   for line in env.read_text(encoding="utf-8").splitlines() if "=" in line)
    except OSError:
        return False


# ------------------------------------------------------------------ 상단: 날짜·담당자
CONSULT_PAGE = None  # app_local이 넣는다 (st.Page)


def _header() -> tuple[W.DateProfile, str, str]:
    # 상담 화면과 같은 상단 바 (오른쪽은 '팀 내부' 표시 + 상담 화면으로)
    with st.container(key="topbar", horizontal=True, vertical_alignment="center"):
        st.html('<div class="ts-top"><span class="ts-logo"></span><span class="ts-brand">Brother 기술지원 도우미</span>'
                '<span class="ts-pill" style="margin-left:6px">S7 팀 검증<small>내부 전용</small></span></div>',
                width="content")
        st.space("stretch")
        with st.container(key="s7link", width="content"):
            if CONSULT_PAGE is not None:
                st.page_link(CONSULT_PAGE, label="← 상담 화면")
            else:
                st.markdown("[← 상담 화면](/consult)")
    st.html('<div class="ts-eyebrow">YG920 · TEAM QUALITY WORKSPACE</div>'
            '<div class="ts-h2">RAG 테스트 및 업무 연결</div>'
            '<div class="ts-hint">메뉴에 없고 /s7 주소로만 열려요. 여기 점수는 <b>자체 추정치이며 공식 점수가 아님</b>.</div>')
    today = datetime.now(KST).strftime("%Y-%m-%d")
    profs = W.profiles()  # data/notices/*.json — 공지 파일을 추가하면 새로고침만으로 반영
    by_date = {p.date: p for p in profs}
    dates = list(by_date)
    with st.container(key="card_s7head"):
        a, b, c = st.columns([2, 3, 2])
        date = a.selectbox("검증 날짜", dates, index=dates.index(today) if today in dates else 1,
                           format_func=lambda d: f"{by_date[d].label} · {d[5:].replace('-', '/')}"
                           + ("" if by_date[d].confirmed else " (공지 전)"))
        person = b.radio("기준 담당자", list(W.PEOPLE), horizontal=True, key="ws_person")
        endpoint = c.text_input("로컬 API", value=S.get("api_endpoint", "http://127.0.0.1:8000"), key="ws_endpoint")
        S["api_endpoint"] = endpoint  # 상담 화면(/)도 같은 주소를 쓰게 (위젯 키는 페이지 이동 시 지워짐)
        p = by_date[date]
        docs = len(p.required_docs) + len(p.unknown_docs)
        warn = "" if p.confirmed else ' · <span class="warn">공지 미확인</span>'
        st.html(f'<div class="ts-cond"><b>{Y.e(p.label)} 공식 조건</b> · {Y.e(p.dataset)} · 문서 {docs}종 · usage '
                f'{"필수" if p.usage_required else "경고"} · cache_hit {"필수" if p.cache_hit_required else "해당 없음"}'
                f'{warn}<div class="ts-hint" style="margin:4px 0 0">{Y.e(p.note)}</div>'
                f'<div class="ts-hint" style="margin:2px 0 0">규칙 출처: data/notices/{Y.e(p.notice_file)}'
                f'{" · 제출: " + Y.e(p.submission) if p.submission else ""}</div></div>')
    return p, person, endpoint


# ------------------------------------------------------------------ 탭 1: 업무 연결
def _tab_tasks(person: str) -> None:
    status = W.load_team_status()
    mine = [t for t in W.TASKS if t.owner == person]
    st.html(f'<div class="ts-sec">{Y.e(W.PEOPLE[person])} · 내 우선 작업</div>')
    _task_table(mine, status, key=f"mine_{person}")
    rel = W.related(person)
    cols = st.columns(3)
    for i, (col, (name, desc)) in enumerate(zip(cols, (("선행", "내 작업보다 먼저 끝나야 함"), ("공동", "같이 검증"),
                                                     ("후속", "내 결과를 받아서 진행")), strict=True)):
        with col.container(key=f"card_rel{i}"):
            rows = "".join(
                f'<div class="ts-task"><span class="ts-who">{Y.e(W.PEOPLE[other.owner])}</span>{Y.e(other.title)}'
                f'<small>↔ 내 작업: {Y.e(my.title)} · '
                f'{Y.e("·".join(k for k, v in status[other.id].items() if v) or "진행 상태 미기록")}</small></div>'
                for my, other in rel[name]) or '<div class="ts-hint">없음</div>'
            st.html(f'<div class="ts-sec">{name} 연계</div><div class="ts-hint">{desc}</div>{rows}')
    with st.expander("전체 팀 작업 (다른 사람 업무도 숨기지 않음)"):
        _task_table(list(W.TASKS), status, key="all", highlight=person)
    st.caption("상태 네 칸은 서로 다르다: 작업 완료 ≠ PR 병합 ≠ 테스트 통과 ≠ 서버 반영. "
               f"이 PC에만 저장됨 ({W.TEAM_STATUS_PATH.relative_to(ROOT)}, 커밋 안 됨).")


def _md(s: str) -> str:
    """'S1~S7'이 취소선으로 바뀌지 않게."""
    return s.replace("~", "\\~")


def _task_table(tasks, status, key: str, highlight: str | None = None) -> None:
    df = pd.DataFrame([{"ID": t.id, "담당": W.PEOPLE[t.owner] + (" ★" if t.owner == highlight else ""),
                        "우선": t.priority, "작업": t.title, **status[t.id]} for t in tasks])
    edited = st.data_editor(df, key=key, hide_index=True, use_container_width=True,
                            disabled=["ID", "담당", "우선", "작업"])
    changed = False
    for _, row in edited.iterrows():
        for col in W.STATUS_COLUMNS:
            if bool(row[col]) != status[row["ID"]][col]:
                status[row["ID"]][col] = bool(row[col])
                changed = True
    if changed:
        W.save_team_status(status)


# ------------------------------------------------------------------ 탭 2: 날짜별 검증
def _tab_verify(p: W.DateProfile, endpoint: str) -> None:
    meta = metadata()
    try:
        manifest = json.loads((INDEX_DIR / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        manifest = None
    try:
        health = requests.get(f"{endpoint}/health", timeout=5).json()
    except (requests.RequestException, ValueError):
        health = None
    checks = [
        W.Check("API 키 설정 (값은 표시 안 함)", "PASS" if _key_configured() else "FAIL",
                "설정됨" if _key_configured() else ".env에 OPENAI_API_KEY 없음"),
        *W.check_documents(p, meta, manifest),
        W.check_models(meta),
        W.Check("색인 Manifest", "PASS" if manifest else "FAIL",
                f"청크 {manifest.get('chunks')} · fingerprint {str(manifest.get('fingerprint'))[:12]} · "
                f"만든 커밋 {str(manifest.get('git_commit'))[:7]}" if manifest else "index/manifest.json 없음"),
        W.check_health(health, _git_head()),
    ]
    # 원본 해시는 metadata가 아니라 '공지 값'과 대조 (metadata에 아직 없는 QSG도 검사되도록)
    if st.button("PDF 원본 해시 검사 (공지 SHA-256 대조)"):
        S.ws_sha = (p.date, W.check_raw_files(p, ROOT / "data" / "raw", meta))
    if S.get("ws_sha") and S.ws_sha[0] == p.date:
        checks += S.ws_sha[1]
    else:
        checks.append(W.Check("PDF 원본 SHA", "미확인", "버튼을 눌러 검사"))
    st.caption("응답 계약 검사는 실제 /agent/invoke를 1회 호출합니다 (LLM 토큰 사용).")
    if st.button("응답 계약 검사 (질문 1개 호출)"):
        from src.evaluation import contract

        try:
            resp = requests.post(f"{endpoint}/agent/invoke", timeout=60,
                                 json={"question": "MFC-L2805DW의 피크 소비 전력은 얼마입니까?",
                                       "request_id": "s7-contract-check"})
            body = resp.json()
            S.ws_invoke = (body, contract.validate(body, dict(resp.headers), strict_usage=p.usage_required))
        except (requests.RequestException, ValueError) as e:
            S.ws_invoke = (None, [("fail", f"호출 실패: {type(e).__name__}")])
    body, issues = S.get("ws_invoke", (None, []))
    if body is None and issues:
        checks.append(W.Check("응답 계약", "FAIL", issues[0][1]))
    else:
        checks += W.check_invoke_body(p, body, issues)
    verdict = W.overall(p, checks)
    cls = "pass" if verdict.startswith("PASS") else "fail" if verdict == "FAIL" else "warn"
    st.html(f'<div class="ts-verdict {cls}">{Y.e(p.label)} 판정: {Y.e(verdict)}</div>')
    st.dataframe(pd.DataFrame([{"": STATE_ICON.get(c.state, "⚪"), "검사": c.name, "결과": c.state, "내용": c.detail}
                               for c in checks]), hide_index=True, use_container_width=True)
    st.caption("응답 형식 판정·정답 채점은 윤강의 src/evaluation(contract·metrics)을 그대로 씁니다. "
               "날짜별 필수 문서·usage 규칙은 data/notices/의 공지 파일에서 읽습니다.")


# ------------------------------------------------------------------ 탭 3: 평가 실행
def _tab_run(endpoint: str) -> None:
    runs = W.list_runs()
    mode = st.radio("평가 모드", ["공개 DEV10", "자체 사양29", "같은 문항으로 재시험", "랜덤30"], horizontal=True)
    only, qfile = None, None
    if mode == "공개 DEV10":
        qfile = QUESTIONS_PATH
    elif mode == "자체 사양29":
        qfile = SELF_SPEC
    elif mode == "같은 문항으로 재시험":
        ok_runs = [r for r in runs if not r.get("broken")]
        if not ok_runs:
            st.caption("이전 실행이 없어요.")
            return
        base = st.selectbox("기준 실행", ok_runs, format_func=lambda r: f"{r['run_id']} ({W.question_set(r)})")
        qs = base.get("questions") or []
        only = ",".join(qs)
        qfile = QUESTIONS_PATH if qs and qs[0].startswith("DEV-") else SELF_SPEC
    else:
        st.warning("랜덤30은 유형별 100문항 문제은행(윤강)이 완성된 뒤 켭니다. 지금 질문은 DEV10+자체29=39문항뿐이라 "
                   "층화 추출이 의미가 없어요. 비활성.")
        return
    note = st.text_input("실행 메모 (run_id에 붙음)", value="s7")
    st.caption("`--config B_hybrid`는 결과에 붙이는 **구성 이름**입니다. 운영 API의 검색 구성을 바꾸지 않아요. "
               "A/B/C 실제 비교는 src.retrieval.run_search로 합니다. 실행하면 문항 수만큼 LLM 토큰이 듭니다.")
    if st.button("평가 실행", type="primary"):
        cmd = [sys.executable, "-m", "src.evaluation.run", "--endpoint", endpoint, "--config", "B_hybrid",
               "--llm", "gpt-6-luna", "--note", note or "s7", "--questions", str(qfile)]
        if only:
            cmd += ["--only", only]
        with st.status("평가 실행 중…", expanded=True) as box:
            area = st.empty()
            lines: list[str] = []
            env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
            proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                    encoding="utf-8", errors="replace", env=env)
            for line in proc.stdout:
                lines.append(line.rstrip())
                area.code("\n".join(lines[-40:]))
            code = proc.wait()
            box.update(label=f"완료 (종료 코드 {code})", state="complete" if code == 0 else "error")
        # 실행 조건(색인 fingerprint · 문제은행 파일 해시)을 결과 옆에 남겨, 나중 비교 때 같은 조건인지 확인
        run_id = next((ln.split()[1] for ln in lines if ln.startswith("[실행]") and len(ln.split()) > 1), None)
        if run_id and code == 0:
            import hashlib
            try:
                manifest = json.loads((INDEX_DIR / "manifest.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                manifest = {}
            try:  # run.py의 commit은 '작업 폴더' 커밋이라, 실제로 답한 서버 커밋을 따로 남긴다
                server_commit = requests.get(f"{endpoint}/health", timeout=5).json().get("commit")
            except (requests.RequestException, ValueError):
                server_commit = None
            W.write_sidecar(run_id, {
                "server_commit": server_commit,
                "index_fingerprint": manifest.get("fingerprint"), "chunks": manifest.get("chunks"),
                "questions_file": str(qfile.relative_to(ROOT)),
                "questions_sha256": hashlib.sha256(qfile.read_bytes()).hexdigest(), "only": only,
                "endpoint": endpoint, "local_head": _git_head()})
        st.rerun()


# ------------------------------------------------------------------ 탭 4: 결과·오류 분석
def _qmap() -> dict[str, dict]:
    return W.load_question_map([QUESTIONS_PATH, SELF_SPEC, ROOT / "data" / "questions_qsg_draft_v1.json"])


def _scored(run_id: str, qmap: dict[str, dict]) -> tuple[list[dict], dict, int]:
    """저장된 응답을 지금 평가기·지금 라벨로 다시 채점 (강 님이 평가기를 올리면 pull만으로 반영)."""
    return W.rescore(W.load_rows(run_id), qmap)


def _tab_results(person: str) -> None:
    runs = [r for r in W.list_runs() if not r.get("broken")]
    if not runs:
        st.caption("평가 실행 기록이 없어요 (results/eval_runs/).")
        return
    qmap = _qmap()
    scored = {r["run_id"]: _scored(r["run_id"], qmap) for r in runs}
    st.caption(f"모든 실행을 **지금 평가기**(src/evaluation · {W.evaluator_version() or '버전 확인 불가'})와 지금 정답 라벨로 "
               "다시 채점해 보여 줘요. 실행 당시 점수와 다를 수 있어요.")
    table = pd.DataFrame([{
        "run_id": r["run_id"], "문항": W.question_set(r), "커밋": r.get("commit"),
        "Composite": _num(scored[r["run_id"]][1].get("composite_estimate")),
        "Answer": _pct(scored[r["run_id"]][1].get("answer_accuracy")),
        "Evidence": _pct(scored[r["run_id"]][1].get("evidence_accuracy")),
        "Hit@5": _pct(scored[r["run_id"]][1].get("hit_at_5")),
        "Abstention(공식 방식)": _pct(W.official_style(scored[r["run_id"]][0])["abstention"]),
        "오류": scored[r["run_id"]][1].get("errors"),
        "P95 ms": (scored[r["run_id"]][1].get("latency_ms") or {}).get("p95"),
        "당시 Composite": _num(r["summary"].get("composite_estimate")),
    } for r in runs])
    st.dataframe(table, hide_index=True, use_container_width=True, height=220)
    run = st.selectbox("자세히 볼 실행", runs, format_func=lambda r: f"{r['run_id']} ({W.question_set(r)})")
    rows, s, missing = scored[run["run_id"]]
    off = W.official_style(rows)
    comp = s.get("composite_estimate")
    with st.container(key="card_metrics"):
        m = st.columns(7)
        m[0].metric("자체 Composite (추정)", f"{comp:.1f}" if comp is not None else "-")
        m[1].metric("Answer", _pct(s.get("answer_accuracy")))
        m[2].metric("Evidence", _pct(s.get("evidence_accuracy")))
        m[3].metric("Hit@5", _pct(s.get("hit_at_5")))
        m[4].metric("Abstention", _pct(off["abstention"]), help="공식 방식: 오류(500)는 '보류 아님'으로 셈. "
                    f"평가기 방식 {_pct(s.get('abstention_accuracy'))}")
        m[5].metric("False Answer", _pct(off["false_answer"]),
                    help=f"정보 부족형 {off['unanswerable_n']}문항 중 보류하지 않고 답한 비율")
        m[6].metric("P95", f"{((s.get('latency_ms') or {}).get('p95') or 0) / 1000:.1f}s")
        st.caption(f"응답 상태 · 정상 {s.get('n', 0) - (s.get('errors') or 0)} · 부당 거부 {s.get('unjust_refusals')} · "
                   f"오류 {s.get('errors')} · 타임아웃 {s.get('timeouts')} · 계약 위반 {s.get('contract_fails')}"
                   + (f" · 라벨 없어 당시 점수 유지 {missing}문항" if missing else ""))

    # 정답 청크 라벨(gold_chunk_ids)이 있는 문항은 청크 단위로 원인 판정
    findings = [W.classify(r, qmap.get(r.get("query_id"))) for r in rows]
    prev = W.previous_same_set(runs, run)
    diff = W.compare(scored[prev["run_id"]][0], rows) if prev else None
    if diff:
        st.markdown(f"**이전 동일 문항 실행 대비** ({prev['run_id']}) · 개선 {', '.join(diff['개선']) or '없음'} · "
                    f"악화 {', '.join(diff['악화']) or '없음'}")
        notes = W.comparison_notes(prev, run)
        if notes:
            st.caption("비교 조건: " + " · ".join(notes)
                       + ". 생성이 temperature 1이라 1회 비교는 1~2점 흔들릴 수 있어요.")
    only_mine = st.toggle(f"{W.PEOPLE[person]} 관련 문항만 (주담당·연관 포함)", value=False)
    fdf = pd.DataFrame([{
        "문항": f.query_id, "유형": r.get("type"), "결과": f.outcome, "판정": f.verdict, "원인": f.cause,
        "우선 확인": W.PEOPLE.get(f.primary, "") if f.primary else "",
        "연관": ", ".join(W.PEOPLE.get(p, p) for p in f.related), "지연 s": round((r.get("latency_ms") or 0) / 1000, 1),
    } for f, r in zip(findings, rows, strict=True)
        if not only_mine or f.primary == person or person in f.related])
    st.dataframe(fdf, hide_index=True, use_container_width=True)
    pick = st.selectbox("문항 상세", [r["query_id"] for r in rows])
    row = next(r for r in rows if r["query_id"] == pick)
    with st.expander(f"{pick} 응답 원본", expanded=False):
        st.markdown(f"**질문** {row.get('question')}")
        st.markdown(f"**답변** {row.get('answer')}")
        st.json({"evidence": row.get("evidence"), "scores": row.get("scores"),
                 "retrieved_chunk_ids(top5)": (row.get("retrieved_chunk_ids") or [])[:5], "usage": row.get("usage")})
        # 같은 request_id의 서버 기록 (실패 단계·근거 검증 실패 여부). 이 PC의 로컬 서버 로그만
        logs = W.request_log_for(f"{run['run_id']}:{pick}")
        st.markdown("**서버 요청 기록** (`logs/agent.jsonl`, request_id로 연결)")
        if logs:
            st.json([{k: lg.get(k) for k in ("ts", "http_status", "status", "failed_stage", "error",
                                             "grounding_failure", "latency_ms", "retry_count")} for lg in logs])
        else:
            st.caption("이 문항의 서버 기록이 없어요 — 다른 PC·서버에서 실행했거나 로그가 남지 않은 경우예요 (오류 0건이라는 뜻 아님).")
    md = W.report_markdown({**run, "summary": s}, findings, diff, prev)  # 다시 채점한 점수로 보고
    st.download_button("자동 보고서 내려받기 (.md)", md, file_name=f"{run['run_id']}.report.md")
    with st.expander("보고서 미리보기"):
        st.markdown(md)


def _num(x) -> str:
    return "-" if x is None else f"{x:.1f}"


def _pct(x) -> str:
    return "-" if x is None else f"{x * 100:.1f}%"


# ------------------------------------------------------------------ 탭: 공식 결과
_OFFICIAL_COLS = (("Composite", "composite", None), ("Answer", "answer", "answer_accuracy"),
                  ("Evidence", "evidence", "evidence_accuracy"), ("Hit@5", "hit5", "hit_at_5"),
                  ("Abstention", "abstention", None), ("False Answer", "false_answer", None))


def _tab_official() -> None:
    st.caption(f"공식 Composite = 100 × (0.7 × Answer + 0.3 × Evidence) · 순위 = {W.RANK_ORDER}. "
               "Day-1 공식 순위표 8팀으로 확인한 규칙이에요.")
    results = W.load_official_results()
    if not results:
        st.info("아직 공식 결과가 없어요. 순위표를 받으면 data/official/results.json에 우리 팀 행을 추가하세요 "
                "(형식은 data/official/README.md).")
        return
    st.dataframe(pd.DataFrame([{
        "날짜": r.get("date"), "세트": r.get("set"), "제출": r.get("submission"), "제출 시각": r.get("submitted_at"),
        "커밋": r.get("commit"), "Composite": r.get("composite"), "Answer": _pct(r.get("answer")),
        "Evidence": _pct(r.get("evidence")), "Hit@5": _pct(r.get("hit5")), "Abstention": _pct(r.get("abstention")),
        "False Answer": _pct(r.get("false_answer")), "P95 ms": r.get("p95_ms"), "토큰": r.get("tokens"),
        "순위": f"{r.get('rank')}/{r.get('teams')}" if r.get("rank") else "-", "메모": r.get("note", ""),
    } for r in results]), hide_index=True, use_container_width=True)

    runs = [r for r in W.list_runs() if not r.get("broken")]
    if not runs:
        return
    st.markdown("**공식 결과 ↔ 자체 실행 나란히 보기**")
    c1, c2 = st.columns(2)
    off = c1.selectbox("공식 결과", results, index=len(results) - 1,
                       format_func=lambda r: f"{r.get('date')} {r.get('submission')}차 · {r.get('commit')}")
    same = [i for i, r in enumerate(runs) if r.get("commit") and off.get("commit")
            and (r["commit"].startswith(off["commit"]) or off["commit"].startswith(r["commit"]))]
    run = c2.selectbox("자체 실행 (지금 평가기로 다시 채점)", runs, index=same[0] if same else 0,
                       format_func=lambda r: f"{r['run_id']} ({W.question_set(r)}) · {r.get('commit')}")
    rows, s, _ = _scored(run["run_id"], _qmap())
    style = W.official_style(rows)
    mine = {"composite": (s.get("composite_estimate") or 0) / 100 if s.get("composite_estimate") is not None else None,
            "answer": s.get("answer_accuracy"), "evidence": s.get("evidence_accuracy"), "hit5": s.get("hit_at_5"),
            "abstention": style["abstention"], "false_answer": style["false_answer"]}
    table = []
    for label, key, _ in _OFFICIAL_COLS:
        o = off.get(key)
        o = o / 100 if key == "composite" and o is not None else o
        m = mine[key]
        table.append({"지표": label, "공식": _pct(o) if key != "composite" else f"{(o or 0) * 100:.2f}",
                      "자체 추정": _pct(m) if key != "composite" else (f"{m * 100:.2f}" if m is not None else "-"),
                      "차이(자체-공식)": "-" if o is None or m is None else f"{(m - o) * 100:+.1f}"})
    p95 = (s.get("latency_ms") or {}).get("p95")
    table.append({"지표": "P95 ms", "공식": off.get("p95_ms"), "자체 추정": round(p95) if p95 else "-",
                  "차이(자체-공식)": "-" if not p95 or off.get("p95_ms") is None else f"{p95 - off['p95_ms']:+.0f}"})
    st.dataframe(pd.DataFrame(table), hide_index=True, use_container_width=True)
    st.caption("공식은 Hidden 문항, 자체는 우리 문항이라 같은 시험이 아니에요. 차이는 '자체 문항이 공식보다 쉬운/어려운 정도'로 "
               "보세요. 커밋이 같은 실행이 있으면 자동으로 골라요."
               + ("" if same else " 이 공식 결과와 같은 커밋의 자체 실행이 없어요."))


# ------------------------------------------------------------------ 탭 5: 서버 요청 로그
def _tab_logs() -> None:
    s = W.request_log_summary()
    if not s["collected"]:
        st.warning(s["reason"])
        return
    c = st.columns(4)
    c[0].metric("요청 기록", s["n"])
    c[1].metric("근거 검증 실패→보류", s["grounding_failure"])
    c[2].metric("깨진 줄", s["broken_lines"])
    c[3].metric("마지막 기록", (s["last_ts"] or "-")[5:19])
    st.markdown("**HTTP**  " + " · ".join(f"{k}: {v}" for k, v in s["http"].items()))
    st.markdown("**상태**  " + " · ".join(f"{k}: {v}" for k, v in s["status"].items()))
    st.markdown("**실패 단계**  " + (" · ".join(f"{k}: {v}" for k, v in s["failed_stage"].items()) or "없음"))
    st.caption("이 PC의 로컬 서버 기록(logs/agent.jsonl)만 봅니다. 질문 원문은 기록되지 않습니다. "
               "운영 서버 로그는 희주 님 PC에 있어 자동으로 볼 수 없어요.")


def render() -> None:
    st.html(Y.S7_CSS)
    p, person, endpoint = _header()
    t1, t2, t6, t3, t4, t5 = st.tabs(["업무 연결", "날짜별 검증", "공식 결과", "평가 실행", "결과·오류 분석",
                                      "서버 요청 로그"])
    with t1:
        _tab_tasks(person)
    with t2:
        _tab_verify(p, endpoint)
    with t6:
        _tab_official()
    with t3:
        _tab_run(endpoint)
    with t4:
        _tab_results(person)
    with t5:
        _tab_logs()
