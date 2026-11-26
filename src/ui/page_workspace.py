"""S7 팀 검증 워크스페이스 (팀 내부 전용, /s7). 공통 상단 · 6개 메뉴 진입점 · 메뉴들이 함께 쓰는 도우미.

메뉴 화면은 src/ui/s7_pages.py, 운영 데이터 로직은 src/ui/s7ops.py에 있다.
"""
from __future__ import annotations

import json
import os
import subprocess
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


def _select(where, *args, **kwargs):
    """드롭다운은 고르기만 (글자 입력칸처럼 커서가 깜빡이지 않게 filter_mode=None)."""
    kwargs.setdefault("filter_mode", None)
    return where.selectbox(*args, **kwargs)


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
    """공통 상단 (한 줄 바 + 한 줄 설정). 평가 날짜는 공지·채점 규칙·허용 자료만 정한다 — 출제 프로필과는 별개."""
    with st.container(key="topbar", horizontal=True, vertical_alignment="center"):
        st.html('<div class="ts-top"><span class="ts-logo"></span><span class="ts-brand">Brother 기술지원 도우미</span>'
                '<span class="ts-pill" style="margin-left:6px">S7 팀 검증<small>YG920 내부 전용 · 점수는 자체 추정</small></span></div>',
                width="content")
        st.space("stretch")
        with st.container(key="s7link", width="content"):
            if CONSULT_PAGE is not None:
                st.page_link(CONSULT_PAGE, label="← 상담 화면")
            else:
                st.markdown("[← 상담 화면](/consult)")
    today = datetime.now(KST).strftime("%Y-%m-%d")
    profs = W.profiles()  # data/notices/*.json — 공지 파일을 추가하면 새로고침만으로 반영
    by_date = {p.date: p for p in profs}
    dates = list(by_date)
    default = S.get("ws_date_pick") if S.get("ws_date_pick") in dates else (today if today in dates else dates[-1])
    with st.container(key="s7head"):
        c1, c2, c3 = st.columns([1.15, 1.55, 1.3], vertical_alignment="bottom")
        date = _select(c1, "평가 날짜", dates, index=dates.index(default), key="ws_date",
                       format_func=lambda d: f"{by_date[d].label} · {d[5:].replace('-', '/')}"
                       + (" (오늘)" if d == today else "") + ("" if by_date[d].confirmed else " · 미확정"))
        S["ws_date_pick"] = date
        person = c2.segmented_control("담당자", list(W.PEOPLE), default=S.get("ws_person_pick", "나경"), key="ws_person",
                                      format_func=lambda k: W.PEOPLE[k], width="stretch") or "나경"
        S["ws_person_pick"] = person
        endpoint = c3.text_input("기본 API 서버", value=S.get("api_endpoint", "http://127.0.0.1:8000"), key="ws_endpoint",
                                 help="상담 화면과 평가 실행이 기본으로 부르는 서버")
        S["api_endpoint"] = endpoint
    p = by_date[date]
    stage = W.stage_for(p.date)
    docs = len(p.required_docs) + len(p.unknown_docs)
    warn = "" if p.confirmed else ' · <span class="warn">공지 미확정 — PASS 없음</span>'
    st.html(f'<div class="ts-cond" title="규칙: data/notices/{Y.e(p.notice_file)}"><b>{Y.e(p.label)}'
            f'{" " + Y.e(stage) if stage else ""}</b> · {Y.e(p.dataset)} · 자료 {docs}종 · '
            f'usage {"필수" if p.usage_required else "경고"}{warn}</div>')
    return p, person, endpoint


def _only_day() -> bool:
    return bool(S.get("ws_only_day", True))


def only_day_toggle() -> None:
    """실행 기록이 있는 화면(결과 분석·공식 성적·리허설)에서만 보이는 기록 범위 스위치."""
    st.toggle("선택한 날짜 기록만", value=S.get("ws_only_day", True), key="ws_only_day_t",
              help="끄면 모든 날짜의 실행·리허설 기록을 함께 보여 줘요.", on_change=lambda: S.update(ws_only_day=S["ws_only_day_t"]))


def _day_runs(date: str) -> list[dict]:
    """평가 실행 기록 (상단 요일 필터 적용). 깨진 기록은 제외."""
    runs = [r for r in W.list_runs() if not r.get("broken")]
    return [r for r in runs if W.run_on_date(r, date)] if _only_day() else runs


def _day_hint(date: str, shown: int, total: int) -> None:
    if _only_day() and shown < total:
        st.caption(f"{date[5:].replace('-', '/')} 기록 {shown}건만 보여요 (전체 {total}건). "
                   "다른 날짜는 맨 위 평가 날짜를 바꾸거나 '선택한 날짜 기록만'을 끄세요.")


# ------------------------------------------------------------------ 실행 대상: 무엇을 시험하나 (최신 main · 희주 님 서버 · 내 로컬)
_LOCAL_PORTS = (8000, 8010, 8011)  # 이 PC에서 API를 띄우는 포트 (최신 main 서버를 찾을 때 확인)
TARGET_MAIN, TARGET_OPS, TARGET_LOCAL = "최신 main", "희주 님 서버", "내 로컬"
TARGET_HELP = {TARGET_MAIN: "깃에 머지된 최신 커밋", TARGET_OPS: "운영·제출용 서버", TARGET_LOCAL: "내 작업 폴더 코드"}
SETTINGS_PATH = W.RESULTS_DIR / "scratch" / "s7_settings.json"  # gitignore: 운영 서버 주소는 이 PC에만


def _health(endpoint: str) -> dict | None:
    try:
        return requests.get(f"{endpoint.rstrip('/')}/health", timeout=1.5).json()
    except (requests.RequestException, ValueError):
        return None


def _git(*args: str, timeout: float = 5) -> str | None:
    try:
        return subprocess.run(["git", *args], capture_output=True, text=True, cwd=ROOT, timeout=timeout,
                              check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _main_head() -> tuple[str | None, str]:
    """깃 최신 main 커밋 (원격 조회, 1분 캐시). 원격에 못 닿으면 마지막 fetch 기준. → (커밋 7자리, 출처)"""
    now = datetime.now(KST).timestamp()
    cached = S.get("ws_main_head")
    if cached and now - cached[2] < 60:
        return cached[0], cached[1]
    out = _git("ls-remote", "origin", "refs/heads/main", timeout=4)
    if out:
        head, src = out.split()[0][:7], "깃 원격"
    else:
        head, src = _git("rev-parse", "--short=7", "origin/main") or None, "마지막 fetch 기준"
    S["ws_main_head"] = (head, src, now)
    return head, src


def _same(a: str | None, b: str | None) -> bool:
    return bool(a and b and (a.startswith(b) or b.startswith(a)))


def _settings() -> dict:
    try:
        return json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_settings(**kw) -> None:
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps({**_settings(), **kw}, ensure_ascii=False, indent=1), encoding="utf-8")


def _server_picker(key: str, endpoint: str) -> tuple[str | None, str | None, str]:
    """무엇을 시험할지 3가지 중 고르기 → (주소 또는 None, 그 서버가 실행 중인 커밋, 고른 대상 이름).
    주소가 None이면 지금은 시험할 수 없는 상태 (서버 없음) — 이유와 방법을 화면에 보여 준다."""
    options = [TARGET_MAIN, TARGET_OPS, TARGET_LOCAL]
    target = st.radio("무엇을 시험할까요?", options, horizontal=True, key=f"{key}_target",
                      captions=[TARGET_HELP[t] for t in options])
    main, main_src = _main_head()
    head = _git_head()
    if target == TARGET_MAIN:
        local = list(dict.fromkeys([endpoint.rstrip("/"), *(f"http://127.0.0.1:{p}" for p in _LOCAL_PORTS)]))
        for u in local:
            h = _health(u)
            if h and _same(h.get("commit"), main):
                st.success(f"최신 main **{main}** ({main_src}) 코드로 떠 있는 서버를 찾았어요: {u}")
                return u, h.get("commit"), target
        st.warning(f"최신 main **{main or '?'}** ({main_src}) 코드로 떠 있는 서버가 이 PC에 없어요.")
        st.markdown("main 폴더에서 최신 main을 받고 API를 다시 띄우면 돼요 (다른 창에서):")
        st.code("cd C:\\dev\\rag_project\ngit pull\nuv run uvicorn src.api:app --host 127.0.0.1 --port 8000",
                language="powershell")
        st.caption("8000을 다른 코드로 쓰는 중이면 끄고 다시 띄우거나 --port 8010으로 띄우세요. 그러면 여기서 자동으로 찾아요.")
        return None, None, target
    if target == TARGET_OPS:
        saved = _settings().get("ops_url", "")
        url = st.text_input("희주 님 서버 주소 (포털에 등록한 제출 주소)", value=saved, key=f"{key}_ops_url",
                            placeholder="https://xxxx.ngrok-free.app",
                            help="한 번 넣으면 이 PC에만 저장돼요 (results/scratch/s7_settings.json, git에 안 올라감)."
                            ).strip().rstrip("/")
        if url and url != saved:
            _save_settings(ops_url=url)
        if not url:
            st.info("주소를 넣으면 운영 서버가 지금 어떤 코드로 떠 있는지 확인해요.")
            return None, None, target
        h = _health(url)
        if not h:
            st.error("운영 서버가 응답하지 않아요. 희주 님께 서버·ngrok 상태를 확인해 주세요.")
            return None, None, target
        c = h.get("commit")
        if _same(c, main):
            st.success(f"운영 서버 코드 **{c}** · 최신 main **{main}** 와 같아요.")
        else:
            st.warning(f"운영 서버 코드 **{c}** · 최신 main **{main or '?'}** 와 달라요 — 제출 전 배포를 확인하세요.")
        st.caption("운영 서버를 시험하면 그 서버의 API 키로 토큰이 들어요. 제출 전 마지막 확인에만 쓰세요.")
        return url, c, target
    h = _health(endpoint)
    if not h:
        st.error(f"내 로컬 서버({endpoint})가 응답하지 않아요. 작업 폴더에서 API를 띄우세요: "
                 "`uv run uvicorn src.api:app --host 127.0.0.1 --port 8000`")
        return None, None, target
    c = h.get("commit")
    dirty = bool(_git("status", "--porcelain", "--untracked-files=no"))
    if _same(c, head):
        st.success(f"내 로컬 서버({endpoint})가 내 작업 폴더 코드 **{head}** 로 떠 있어요."
                   + (" 커밋 안 된 수정은 서버를 띄운 시점 기준으로만 반영돼요." if dirty else ""))
    else:
        st.warning(f"내 로컬 서버({endpoint})는 **{c}** 코드인데 내 작업 폴더는 **{head}** 예요. "
                   "결과는 서버 코드 기준이에요. 작업 폴더 코드를 시험하려면 API 서버를 다시 띄우세요.")
    return endpoint, c, target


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


def _stream(cmd: list[str], label: str) -> tuple[list[str], int]:
    """하위 프로세스를 돌리며 출력 마지막 40줄을 화면에 흘린다."""
    with st.status(label, expanded=True) as box:
        area = st.empty()
        lines: list[str] = []
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}  # Windows cp949 콘솔에서도 한글 그대로
        proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace", env=env)
        for line in proc.stdout:
            lines.append(line.rstrip("\n"))
            area.code("\n".join(lines[-40:]))
        code = proc.wait()
        box.update(label=f"{label.rstrip('…')} 완료 (종료 코드 {code})", state="complete" if code == 0 else "error")
    return lines, code


def _save_sidecar(run_id: str, endpoint: str, qfile, only: str | None, extra: dict | None = None) -> None:
    """실행 조건(색인 fingerprint · 문제은행 파일 해시 · 실제로 답한 서버 커밋)을 결과 옆에 남겨 나중 비교 때 확인."""
    import hashlib

    try:
        manifest = json.loads((INDEX_DIR / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        manifest = {}
    try:  # run.py의 commit은 '작업 폴더' 커밋이라, 실제로 답한 서버 커밋을 따로 남긴다
        server_commit = requests.get(f"{endpoint}/health", timeout=5).json().get("commit")
    except (requests.RequestException, ValueError):
        server_commit = None
    if W.SETS_DIR in qfile.parents:  # 합친 세트·30문항 추출 파일은 다음 실행에 덮이므로 이 실행용 사본을 남긴다
        frozen = W.SETS_DIR / f"{run_id}.questions.json"
        frozen.write_bytes(qfile.read_bytes())
        qfile = frozen
    W.write_sidecar(run_id, {
        "server_commit": server_commit,
        "index_fingerprint": manifest.get("fingerprint"), "chunks": manifest.get("chunks"),
        "questions_file": qfile.relative_to(ROOT).as_posix(),
        "questions_sha256": hashlib.sha256(qfile.read_bytes()).hexdigest(), "only": only,
        "endpoint": endpoint, "local_head": _git_head(), **(extra or {})})


# ------------------------------------------------------------------ 탭 4: 결과·오류 분석
def _qmap() -> dict[str, dict]:
    # 올린·합친 문항 파일(이 PC)도 라벨로 쓴다. 저장소 문항 파일을 뒤에 둬서 같은 ID면 저장소 라벨이 이긴다
    # 실행용 사본(run_* · <run_id>.questions.json)보다 원본 세트(gen_* · upload_*)의 라벨이 이기게 뒤에 둔다 (검수·라벨 수정 반영)
    from src.ui.s7ops import SNAPSHOT_DIR

    snaps = [x for x in SNAPSHOT_DIR.glob("*.json") if not x.name.endswith(".manifest.json")] if SNAPSHOT_DIR.exists() else []
    sets = snaps + (sorted(W.SETS_DIR.glob("*.json"), key=lambda p: (p.name.startswith(("gen_", "upload_")), p.name))
                    if W.SETS_DIR.exists() else [])
    return W.load_question_map([*sets, QUESTIONS_PATH, SELF_SPEC, ROOT / "data" / "questions_qsg_draft_v1.json"])


def _scored(run_id: str, qmap: dict[str, dict]) -> tuple[list[dict], dict, int]:
    """저장된 응답을 지금 평가기·지금 라벨로 다시 채점 (강 님이 평가기를 올리면 pull만으로 반영)."""
    return W.rescore(W.load_rows(run_id), qmap)


def _num(x) -> str:
    return "-" if x is None else f"{x:.1f}"


def _pct(x) -> str:
    return "-" if x is None else f"{x * 100:.1f}%"


# ------------------------------------------------------------------ 탭: 제출 리허설
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1"}
_LEVEL_ICON = {"OK": "🟢", "WARN": "🟡", "FAIL": "🔴"}


def _rehearsal_report(result: dict) -> None:
    pre = W.parse_check_output(result["preflight"]["lines"])
    gate = W.parse_check_output(result["gate"]["lines"])
    pre_ok = result["preflight"]["exit"] == 0
    verdict = W.gate_verdict(result["gate"]["lines"], result["gate"]["exit"])
    a, b = st.columns(2)
    nw = sum(c.level == "WARN" for c in pre)
    a.html(f'<div class="ts-verdict {"pass" if pre_ok else "fail"}">① 사전 테스트: {"PASS" if pre_ok else "FAIL"}'
           f'{f" (경고 {nw})" if nw else ""}</div>')
    gw = sum(c.level == "WARN" for c in gate)
    b.html(f'<div class="ts-verdict {"pass" if verdict == "GO" else "fail"}">② 제출 판단: {verdict}'
           f'{f" (경고 {gw})" if gw else ""}</div>')
    if verdict == "NO-GO" and W.only_commit_check_failed(gate):
        st.warning("실패가 **커밋 검사**(제출 커밋 · 서버 실행 커밋)에만 있어요. 응답·문항 쪽 실패는 없어요. "
                   "작업 브랜치나 커밋 안 된 변경이 있는 상태에서 리허설하면 정상이에요. "
                   "실제 제출 전에는 main을 받아 API 서버를 재시작한 뒤 다시 돌리세요.")
    st.caption(f"{result.get('at')} · {result.get('label')} 기준 · {result.get('endpoint')} · {result.get('questions')}"
               + (" · 로컬 리허설" if result.get("local") else ""))

    run_id = result.get("run_id")
    runs = [r for r in W.list_runs() if not r.get("broken")]
    run = next((r for r in runs if r["run_id"] == run_id), None)
    if run:
        qmap = _qmap()
        rows, s, _ = _scored(run_id, qmap)
        sb = W.scoreboard_row(rows, s)
        cands = [(r, W.scoreboard_row(*_scored(r["run_id"], qmap)[:2])) for r in runs
                 if r.get("questions") == run.get("questions") and r["run_id"] < run_id]
        best = W.previous_best(cands, run)
        st.markdown("**점수 (공식 순위표 형식 · 자체 추정, 지금 평가기로 채점)**")
        st.dataframe(pd.DataFrame([{
            "실행": W.run_label(run), "Composite": _num(sb["composite"]), "Answer": _pct(sb["answer"]),
            "Evidence": _pct(sb["evidence"]), "Hit@5": _pct(sb["hit5"]), "Abstention": _pct(sb["abstention"]),
            "False Answer": _pct(sb["false_answer"]), "P95": f"{sb['p95_ms']:.0f} ms" if sb["p95_ms"] else "-",
            "토큰": f"{sb['tokens']:,}",
            "이전 최고점 대비 Δ": W.delta_text(sb, best[1], W.run_label(best[0])) if best else "첫 실행 (비교 기준 없음)",
        }]), hide_index=True, use_container_width=True)
        _token_line(rows)
        _hidden_gap(sb["composite"])
        _quality_panel(rows, s, key="reh")
    elif run_id:
        st.caption(f"실행 기록 {run_id}을 찾지 못해 점수를 표시할 수 없어요.")

    only_issues = st.toggle("경고·실패만 보기", value=True, key="reh_only")
    items = [("①", c) for c in pre] + [("②", c) for c in gate]
    df = pd.DataFrame([{"": _LEVEL_ICON[c.level], "단계": f"{step} {c.section}", "결과": c.level, "내용": c.message}
                       for step, c in items if not only_issues or c.level != "OK"])
    if df.empty:
        st.success("경고·실패 없음")
    else:
        st.dataframe(df, hide_index=True, use_container_width=True)
    with st.expander("도구 원본 출력"):
        st.code("\n".join(result["preflight"]["lines"]), language=None)
        st.code("\n".join(result["gate"]["lines"][-80:]), language=None)
    st.caption("포털 결과가 최종이에요. 여기서 PASS·GO여도 포털 [사전 테스트]를 한 번 더 확인하고, "
               "결과 확정까지 서버·ngrok·PC를 켜 두세요.")


def _local_composite(run: dict) -> float | None:
    return _scored(run["run_id"], _qmap())[1].get("composite_estimate")


def _hidden_gap(local: float | None) -> None:
    """공식 Hidden 점수는 자체 리허설보다 낮게 나오는 경향 → 지난 제출의 차이와 환산값을 같이 보여 준다."""
    runs = [r for r in W.list_runs() if not r.get("broken")]
    gaps = W.hidden_gaps(W.load_official_results(), runs, _local_composite)
    if not gaps:
        return
    avg = sum(g["gap"] for g in gaps) / len(gaps)
    est = f" → 이 자체 점수를 공식(Hidden) 기준으로 보면 약 <b>{local + avg:.1f}점</b>" if local is not None else ""
    detail = " · ".join(f"{g['date'][5:].replace('-', '/')} {g['submission']}차 공식 {g['official']:.2f} / 자체 "
                        f"{g['local']:.2f} ({g['gap']:+.2f}, {Y.e(g['source'])})" for g in gaps)
    st.html(f'<div class="ts-hidden"><b>Hidden 보정</b> 지난 공식 제출(Hidden 문항)은 제출 직전 자체 리허설보다 평균 '
            f'<b>{avg:+.1f}점</b>이었어요{est}. 자체 점수만 보고 안심하지 마세요.<br><span>{detail}</span></div>')


def _token_line(rows: list[dict]) -> None:
    """우리 토큰 사용량 (API usage 합계). 공식 순위표의 '토큰'은 Hidden 30문항 합계라 30문항 환산을 같이 보여 준다."""
    t = W.token_stats(rows)
    st.html(f'<div class="ts-tokens"><b>토큰</b> 합계 {t["total"]:,} · 문항당 {t["per_q"]:,.0f} '
            f'(입력 {t["in_per_q"]:,.0f} / 출력 {t["out_per_q"]:,.0f}) · '
            f'<b>30문항 환산 {t["per30"]:,.0f}</b> <span>({t["n"]}문항 기준)</span></div>')


def _quality_panel(rows: list[dict], s: dict, key: str) -> None:
    """100점 목표 내부 품질 기준 (목표값 · 현재 · 미달 문항)."""
    checks = W.quality_check(rows, s)
    passed = sum(c["ok"] is True for c in checks)
    known = sum(c["ok"] is not None for c in checks)
    with st.expander(f"100점 기준 점검 · {passed}/{known} 통과", expanded=passed < known):
        st.dataframe(pd.DataFrame([{
            "": "✅" if c["ok"] else ("❌" if c["ok"] is False else "—"), "기준": c["label"],
            "목표": (str(c["target"]) + "건") if c.get("count") else _pct(c["target"]),
            "현재": "-" if c["value"] is None else ((str(c["value"]) + "건") if c.get("count") else _pct(c["value"])),
            "걸린 문항": ", ".join(i.split("-")[-1] if i.startswith("GEN-") else i for i in c["items"][:12])
                       + (f" 외 {len(c['items']) - 12}" if len(c["items"]) > 12 else ""),
        } for c in checks]), hide_index=True, use_container_width=True)
        st.caption("실제 Composite 100점 = Answer·Evidence 모두 100%. 나머지는 실패 원인을 없애기 위한 내부 기준이에요. "
                   "'—'는 그 값을 계산할 라벨이 없는 경우 (예: 청크 라벨 없는 문항 세트).")


# ------------------------------------------------------------------ 탭: 공식 결과
_OFFICIAL_COLS = (("Composite", "composite", None), ("Answer", "answer", "answer_accuracy"),
                  ("Evidence", "evidence", "evidence_accuracy"), ("Hit@5", "hit5", "hit_at_5"),
                  ("Abstention", "abstention", None), ("False Answer", "false_answer", None))


def _tab_official(p: W.DateProfile) -> None:
    scoring = W.load_scoring()
    st.caption(f"공식 Composite = 100 × (0.7 × Answer + 0.3 × Evidence) · 순위 = {scoring.get('rank_order') or W.RANK_ORDER}. "
               f"규칙 출처: data/official/scoring.json ({scoring.get('source', '-')})")
    all_results = W.load_official_results()
    results = [r for r in all_results if r.get("date") == p.date] if _only_day() else all_results
    if _only_day() and all_results and not results:
        st.info(f"{p.label} {p.date[5:].replace('-', '/')} 공식 결과는 아직 없어요. 지난 날짜는 '선택한 날짜 기록만'를 끄세요. "
                "아래 누적 성적은 모든 날짜 기준이에요.")
        results = []
    if not all_results:
        st.info("아직 공식 결과가 없어요. 순위표를 받으면 data/official/results.json에 우리 팀 행을 추가하세요 "
                "(형식은 data/official/README.md).")
        return
    stand = W.standing(all_results, scoring)  # 누적 성적은 언제나 모든 날짜 기준
    reps = stand["representatives"]
    with st.container(key="card_standing"):
        m = st.columns(4)
        m[0].metric("확보한 최종 성적", f"{stand['secured']:.3f}점", help="일별 대표 Composite × 0.08의 합 (100점 만점 중)")
        m[1].metric("달성 가능한 최고", f"{stand['max_possible']:.3f}점", help="남은 날짜·Final·발표를 모두 만점으로 가정")
        m[2].metric("일별 평균 대표 Composite", _num(sum(r["composite"] for r in reps.values()) / len(reps)) if reps else "-")
        m[3].metric("남은 배점", f"{stand['remaining']:.0f}점")
        st.caption("일별 대표 = 그날 FINALIZED 제출 중 Composite 최고 (같으면 먼저 제출). 일별 × 0.08 · Final × 0.24 · 발표 20점.")
    st.dataframe(pd.DataFrame([{
        "날짜": f"{r.get('date')} {W.stage_for(r.get('date', ''), scoring)}".strip(), "제출": f"{r.get('submission')}차",
        "대표": "★ 반영" if reps.get(r.get("date")) is r else "", "상태": r.get("status", ""),
        "Composite": r.get("composite"), "Answer": _pct(r.get("answer")),
        "Evidence": _pct(r.get("evidence")), "Hit@5": _pct(r.get("hit5")), "Abstention": _pct(r.get("abstention")),
        "False Answer": _pct(r.get("false_answer")), "P95 ms": r.get("p95_ms"), "토큰": r.get("tokens"),
        "순위": f"{r.get('rank')}/{r.get('teams')}" if r.get("rank") else "-", "커밋": r.get("commit") or "-",
        "메모": r.get("note", ""),
    } for r in results]), hide_index=True, use_container_width=True) if results else None
    st.caption("항목별 상세가 '-'인 제출은 운영 리더보드에 Composite만 공개된 경우예요.")
    _hidden_gap(None)

    ref = W.load_reference()
    if ref:
        st.markdown("**난이도 참고: 운영진 검증팀 (공식 순위 제외)**")
        st.dataframe(pd.DataFrame([{
            "팀": r.get("team"), "날짜": r.get("date"), "세트": r.get("set"), "Composite": r.get("composite"),
            "Answer": _pct(r.get("answer")), "Evidence": _pct(r.get("evidence")), "Hit@5": _pct(r.get("hit5")),
            "Abstention": _pct(r.get("abstention")), "False Answer": _pct(r.get("false_answer")),
            "P95 ms": r.get("p95_ms"), "토큰": r.get("tokens"),
        } for r in ref]), hide_index=True, use_container_width=True)
        st.caption(ref[0].get("why", "") + ". 같은 팀 점수가 날짜별로 크게 떨어지면 그날 문항이 더 어렵다는 뜻이에요.")

    caps = [(r, ROOT / "data" / "official" / r["capture"]) for r in [*results, *ref] if r.get("capture")]
    caps = list({str(p): (r, p) for r, p in caps if p.exists()}.values())
    if caps:
        with st.expander(f"공식 화면 캡처 {len(caps)}장"):
            for r, path in caps:
                st.image(str(path), caption=f"{r.get('date')} · {r.get('team') or str(r.get('submission')) + '차'} · {path.name}")

    runs = _day_runs(p.date)
    if not runs or not results:
        return
    st.markdown("**공식 결과 ↔ 자체 실행 나란히 보기**")
    c1, c2 = st.columns(2)
    off = _select(c1, "공식 결과", results, index=len(results) - 1,
                       format_func=lambda r: f"{r.get('date')} {r.get('submission')}차 · Composite {r.get('composite')}"
                       + (f" · {r['commit']}" if r.get("commit") else ""))
    same = [i for i, r in enumerate(runs) if r.get("commit") and off.get("commit")
            and (r["commit"].startswith(off["commit"]) or off["commit"].startswith(r["commit"]))]
    run = _select(c2, "자체 실행 (지금 평가기로 다시 채점)", runs, index=same[0] if same else 0,
                       format_func=W.run_label)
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
    from src.ui import s7_pages as PG

    st.html(Y.S7_CSS)
    p, person, endpoint = _header()
    if "s7_goto" in S:  # 다른 메뉴에서 넘어올 때 (예: 실패 문항 재시험 → 평가 실행)
        S["s7_menu"] = S.pop("s7_goto")
    with st.container(key="s7menu"):
        menu = st.segmented_control("메뉴", PG.MENUS, default=PG.MENUS[0], key="s7_menu",
                                    label_visibility="collapsed", width="stretch") or PG.MENUS[0]
    fn = PG.PAGES[menu]
    if menu in ("오늘의 작업", "평가 실행"):
        fn(p, *([person, endpoint] if menu == "오늘의 작업" else [endpoint]))
    elif menu in ("결과 분석", "업무 연결"):
        fn(p, person)
    else:
        fn(p)
