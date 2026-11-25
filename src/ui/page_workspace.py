"""S7 팀 검증 워크스페이스 (팀 내부 전용). 날짜별 검증 · 업무 연결 · 평가 실행/이력 · 자동 오류 분석."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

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
    default = today if today in dates else dates[-1]
    # 요일 선택은 맨 위 한 곳에서만: 모든 탭(요약·리허설·결과·공식 결과·평가 실행)이 이 요일을 따른다
    date = st.segmented_control(
        "요일 선택 (모든 탭에 적용)", dates, default=S.get("ws_date_pick", default), key="ws_date",
        format_func=lambda d: f"{by_date[d].label} {d[5:].replace('-', '/')}" + (" · 오늘" if d == today else "")
        + ("" if by_date[d].confirmed else " (공지 전)"), width="stretch") or default
    S["ws_date_pick"] = date
    with st.container(key="card_s7head"):
        b, c, d = st.columns([3, 2, 2])
        person = b.segmented_control("기준 담당자", list(W.PEOPLE), default="나경", key="ws_person",
                                     width="stretch") or "나경"
        endpoint = c.text_input("기본 API 서버", value=S.get("api_endpoint", "http://127.0.0.1:8000"), key="ws_endpoint",
                                help="상담 화면과 리허설·평가 실행이 기본으로 부르는 서버. 리허설·평가 실행 탭에서 다른 서버로 바꿀 수 있어요.")
        S["api_endpoint"] = endpoint  # 상담 화면(/)도 같은 주소를 쓰게 (위젯 키는 페이지 이동 시 지워짐)
        d.toggle("선택한 요일 기록만 보기", value=True, key="ws_only_day",
                 help="끄면 모든 날짜의 리허설·실행·공식 결과를 함께 보여 줘요.")
        p = by_date[date]
        docs = len(p.required_docs) + len(p.unknown_docs)
        warn = "" if p.confirmed else ' · <span class="warn">공지 미확인</span>'
        stage = W.stage_for(p.date)
        st.html(f'<div class="ts-cond"><b>{Y.e(p.label)}{" " + Y.e(stage) if stage else ""} 공식 조건</b> · {Y.e(p.dataset)} · 문서 {docs}종 · usage '
                f'{"필수" if p.usage_required else "경고"} · cache_hit {"필수" if p.cache_hit_required else "해당 없음"}'
                f'{warn}<div class="ts-hint" style="margin:4px 0 0">{Y.e(p.note)}</div>'
                f'<div class="ts-hint" style="margin:2px 0 0">규칙 출처: data/notices/{Y.e(p.notice_file)}'
                f'{" · 제출: " + Y.e(p.submission) if p.submission else ""}</div></div>')
    return p, person, endpoint


def _only_day() -> bool:
    return bool(S.get("ws_only_day", True))


def _day_runs(date: str) -> list[dict]:
    """평가 실행 기록 (상단 요일 필터 적용). 깨진 기록은 제외."""
    runs = [r for r in W.list_runs() if not r.get("broken")]
    return [r for r in runs if W.run_on_date(r, date)] if _only_day() else runs


def _day_hint(date: str, shown: int, total: int) -> None:
    if _only_day() and shown < total:
        st.caption(f"{date[5:].replace('-', '/')} 기록 {shown}건만 보여요 (전체 {total}건). "
                   "다른 날짜는 맨 위 요일을 바꾸거나 '선택한 요일 기록만 보기'를 끄세요.")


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


def _run_plan(qname: str, qfile, server: str | None, server_commit: str | None, target: str,
              p: W.DateProfile) -> None:
    """지금 누르면 무엇이 실행되는지 (문항 · 시험 대상 · 서버 코드 · 규칙)."""
    try:
        n = len(json.loads(Path(qfile).read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        n = "?"
    where = f" · {Y.e(server)}" if server else " · <b>시험할 서버 없음</b>"
    st.html(f'<div class="ts-plan"><b>이렇게 실행해요</b>'
            f'<div>📝 문항: <b>{Y.e(qname)}</b> · {n}문항</div>'
            f'<div>🖥️ 시험 대상: <b>{Y.e(target)}</b> ({Y.e(TARGET_HELP[target])}) · 코드 '
            f'<b>{Y.e(server_commit or "-")}</b>{where}</div>'
            f'<div>📅 규칙: {Y.e(p.label)} {Y.e(p.date[5:].replace("-", "/"))} 공지 기준</div></div>')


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
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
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


def _question_picker(key: str, date: str):
    """(세트 이름, 문항 파일 경로). 팀원이 만든 문항 파일(JSON)을 올리면 이 PC에 저장해 바로 고를 수 있다."""
    W.SETS_DIR.mkdir(parents=True, exist_ok=True)
    builtin = {"공개 DEV10": QUESTIONS_PATH, "자체 사양29": SELF_SPEC}
    builtin = {k: v for k, v in builtin.items() if v.exists()}
    gens = W.generated_sets()
    generated = {f"생성 · {W.gen_label((p, m))}": p for p, m in gens}
    uploaded = {f"올린 파일 · {p.stem}": p for p in sorted(W.SETS_DIR.glob("upload_*.json"))}
    all_gen = "생성 문항 전부 (여태 만든 세트 합침)"
    merged = "전체 합치기 (기본 + 생성 + 올린 파일)"
    options = [*builtin, *([all_gen] if len(generated) > 1 else []), *generated, *uploaded, merged]
    c1, c2 = st.columns([3, 2])
    name = _select(c1, "문항 세트", options, index=options.index(next(iter(generated))) if generated else 0,
                        key=f"{key}_set")
    if name == merged:
        qs = W.merge_sets([*builtin.values(), *generated.values(), *uploaded.values()])
    elif name == all_gen:
        qs = W.merge_sets(list(generated.values()))
    else:
        qs = W.merge_sets([{**builtin, **generated, **uploaded}[name]])
    labels = W.load_mix().get("split_labels") or {}
    splits = [k for k in labels if any(q.get("split") == k for q in qs)]
    if splits:
        opts = ["전체", *splits]
        part = st.segmented_control("구분", opts, default="dev" if "dev" in splits else "전체",
                                    format_func=lambda k: k if k == "전체" else f"{labels[k]} {sum(q.get('split') == k for q in qs)}",
                                    key=f"{key}_split_{name}") or "전체"
        if part != "전체":
            qs = [q for q in qs if q.get("split") == part]
        if part == "holdout":
            st.warning("**최종 독립 평가 문항**이에요. 검색 규칙·프롬프트를 고칠 때 이 결과를 보고 맞추지 마세요. "
                       "제출 직전 마지막 확인에만 쓰세요 (외워서 맞추면 Hidden 평가에 도움이 안 돼요).")
    mix30 = W.load_mix().get("random30") or {}
    how = c2.radio("문항 수", [f"전체 {len(qs)}문항", "랜덤 30 (공식 유형 비율)"], horizontal=True,
                   index=0, disabled=len(qs) <= 30, key=f"{key}_how_{name}")
    like30 = how.startswith("랜덤") and len(qs) > 30
    reseed = st.session_state.get(f"{key}_reseed", 0)
    picked = (W.sample_by_mix(qs, mix30, 30, seed=f"{date}#{reseed}") if mix30 else
              W.sample_like_official(qs, 30, seed=date)) if like30 else qs
    if like30:
        b1, b2 = st.columns([4, 1])
        b1.caption("유형 비율: " + " · ".join(f"{t} {k}" for t, k in mix30.items())
                   + " (Day-1 공식 30문항 유형 + Day-2 빠른 설정 가이드). 같은 날짜·번호면 같은 30문항이라 고치기 전후를 같은 시험으로 비교할 수 있어요.")
        if b2.button(f"다른 30문항 뽑기 (#{reseed})", key=f"{key}_reseed_btn"):
            st.session_state[f"{key}_reseed"] = reseed + 1
            st.rerun()
    unans = sum(not q.get("answerable", True) for q in picked)
    from collections import Counter

    kinds = Counter(q.get("type") or "?" for q in picked)
    st.caption(f"{len(picked)}문항 (근거 없는 질문 {unans}) · " + " · ".join(f"{t} {k}" for t, k in kinds.most_common())
               + f" · 원본 {len(qs)}문항")
    with st.expander("팀원 문항 파일 올리기 (JSON)"):
        st.caption("AI로 만든 문항도 이 형식이면 바로 테스트돼요. 강 님 평가기가 채점하는 키: query_id · question · answerable · "
                   "key_facts(답변에 꼭 들어가야 할 값) · gold_evidence(문서 ID·PDF 쪽). 올린 파일은 이 PC에만 저장돼요.")
        st.code(json.dumps(W.QUESTION_EXAMPLE, ensure_ascii=False, indent=2), language="json")
        up = st.file_uploader("문항 파일", type=["json"], key=f"{key}_up")
        if up is not None:
            try:
                data = json.loads(up.getvalue().decode("utf-8-sig"))
            except (ValueError, UnicodeDecodeError) as e:
                st.error(f"JSON을 읽지 못했어요: {e}")
                data = None
            if data is not None:
                errors, warns = W.validate_questions(data)
                for m in errors[:20]:
                    st.error(m)
                for m in warns[:20]:
                    st.warning(m)
                if not errors and st.button("이 파일 저장하고 목록에 추가", key=f"{key}_save"):
                    stem = Path(up.name).stem.replace(" ", "_")[:40]
                    (W.SETS_DIR / f"upload_{stem}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1),
                                                                    encoding="utf-8")
                    st.rerun()
    if name in builtin and not like30:
        return name, builtin[name]
    if name in generated and not like30 and not any(q.get("excluded") for q in json.loads(
            generated[name].read_text(encoding="utf-8"))):
        return name, generated[name]
    out = W.SETS_DIR / f"run_{key}.json"  # 실제로 돌릴 문항 (합치기·30문항 추출 결과)
    out.write_text(json.dumps(picked, ensure_ascii=False, indent=1), encoding="utf-8")
    return name + (" · 30문항" if like30 else ""), out


# ------------------------------------------------------------------ 탭 3: 평가 실행
def _tab_run(endpoint: str, p: W.DateProfile) -> None:
    mode = st.radio("평가 모드", ["문항 세트 고르기", "같은 문항으로 재시험"], horizontal=True)
    only, qfile, qname = None, None, ""
    st.html('<div class="ts-step">① 어떤 문항으로 시험할까요?</div>')
    if mode == "문항 세트 고르기":
        qname, qfile = _question_picker("run", p.date)
    else:
        ok_runs = _day_runs(p.date)
        if not ok_runs:
            st.caption("이 요일에 돌린 실행이 없어요. 다른 날짜 실행은 '선택한 요일 기록만 보기'를 끄세요.")
            return
        base = _select(st, "기준 실행 (이 실행과 같은 문항으로 다시 시험)", ok_runs, format_func=W.run_label)
        qs = base.get("questions") or []
        only = ",".join(qs)
        side = W.sidecar(base["run_id"]).get("questions_file")
        qfile = ROOT / side if side and (ROOT / side).exists() else (
            QUESTIONS_PATH if qs and qs[0].startswith("DEV-") else SELF_SPEC)
        qname = f"재시험 · {W.run_label(base)}"
    st.html('<div class="ts-step">② 무엇을 시험할까요?</div>')
    endpoint, server_commit, target = _server_picker("run", endpoint)
    st.html('<div class="ts-step">③ 확인하고 실행</div>')
    _run_plan(qname, qfile, endpoint, server_commit, target, p)
    note = st.text_input("실행 메모 (run_id에 붙음)", value="s7")
    st.caption("`--config B_hybrid`는 결과에 붙이는 **구성 이름**입니다. 운영 API의 검색 구성을 바꾸지 않아요. "
               "A/B/C 실제 비교는 src.retrieval.run_search로 합니다. 실행하면 문항 수만큼 LLM 토큰이 듭니다.")
    if st.button("평가 실행", type="primary", disabled=endpoint is None):
        cmd = [sys.executable, "-m", "src.evaluation.run", "--endpoint", endpoint, "--config", "B_hybrid",
               "--llm", "gpt-6-luna", "--note", note or "s7", "--questions", str(qfile)]
        if only:
            cmd += ["--only", only]
        lines, code = _stream(cmd, "평가 실행 중…")
        run_id = W.run_id_from_output(lines)
        if run_id and code == 0:
            _save_sidecar(run_id, endpoint, qfile, only)
        st.rerun()


# ------------------------------------------------------------------ 탭 4: 결과·오류 분석
def _qmap() -> dict[str, dict]:
    # 올린·합친 문항 파일(이 PC)도 라벨로 쓴다. 저장소 문항 파일을 뒤에 둬서 같은 ID면 저장소 라벨이 이긴다
    # 실행용 사본(run_* · <run_id>.questions.json)보다 원본 세트(gen_* · upload_*)의 라벨이 이기게 뒤에 둔다 (검수·라벨 수정 반영)
    sets = sorted(W.SETS_DIR.glob("*.json"), key=lambda p: (p.name.startswith(("gen_", "upload_")), p.name)) \
        if W.SETS_DIR.exists() else []
    return W.load_question_map([*sets, QUESTIONS_PATH, SELF_SPEC, ROOT / "data" / "questions_qsg_draft_v1.json"])


def _scored(run_id: str, qmap: dict[str, dict]) -> tuple[list[dict], dict, int]:
    """저장된 응답을 지금 평가기·지금 라벨로 다시 채점 (강 님이 평가기를 올리면 pull만으로 반영)."""
    return W.rescore(W.load_rows(run_id), qmap)


def _tab_results(person: str, p: W.DateProfile) -> None:
    every = [r for r in W.list_runs() if not r.get("broken")]
    runs = _day_runs(p.date)
    _day_hint(p.date, len(runs), len(every))
    if not runs:
        st.caption(f"{p.label} {p.date[5:].replace('-', '/')}의 평가 실행 기록이 없어요 (results/eval_runs/)."
                   + (" 다른 날짜는 '선택한 요일 기록만 보기'를 끄세요." if every else ""))
        return
    qmap = _qmap()
    scored = {r["run_id"]: _scored(r["run_id"], qmap) for r in runs}
    st.caption(f"모든 실행을 **지금 평가기**(src/evaluation · {W.evaluator_version() or '버전 확인 불가'})와 지금 정답 라벨로 "
               "다시 채점해 보여 줘요. 실행 당시 점수와 다를 수 있어요.")
    boards = {rid: W.scoreboard_row(rows_, s_) for rid, (rows_, s_, _) in scored.items()}
    # 열 순서는 공식 순위표와 같게: Composite · Answer · Evidence · Hit@5 · Abstention · False Answer · P95 · 토큰
    table = pd.DataFrame([{
        "실행": W.run_label(r),
        "Composite": _num(boards[r["run_id"]]["composite"]), "Answer": _pct(boards[r["run_id"]]["answer"]),
        "Evidence": _pct(boards[r["run_id"]]["evidence"]), "Hit@5": _pct(boards[r["run_id"]]["hit5"]),
        "Abstention": _pct(boards[r["run_id"]]["abstention"]),
        "False Answer": _pct(boards[r["run_id"]]["false_answer"]),
        "P95 ms": round(boards[r["run_id"]]["p95_ms"]) if boards[r["run_id"]]["p95_ms"] else None,
        "토큰": boards[r["run_id"]]["tokens"], "오류": scored[r["run_id"]][1].get("errors"),
        "당시 Composite": _num(r["summary"].get("composite_estimate")),
    } for r in runs])
    st.dataframe(table, hide_index=True, use_container_width=True, height=220)
    run = _select(st, "자세히 볼 실행", runs, format_func=W.run_label)
    st.caption(f"run_id `{run['run_id']}`")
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
        _token_line(rows)
        _hidden_gap(comp)
        _quality_panel(rows, s, key="res")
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
    pick = _select(st, "문항 상세", [r["query_id"] for r in rows])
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


# ------------------------------------------------------------------ 탭: 제출 리허설
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1"}
_LEVEL_ICON = {"OK": "🟢", "WARN": "🟡", "FAIL": "🔴"}


def _tab_rehearsal(p: W.DateProfile, endpoint: str) -> None:
    from urllib.parse import urlsplit

    st.caption("제출 전에 포털 **사전 테스트**와 공식 **채점 방식**을 내 PC에서 그대로 흉내 내요. "
               "아래 ①②를 고르고 ③에서 무엇이 실행되는지 확인한 뒤 시작하세요.")
    with st.expander("어떻게 동작하나요?"):
        st.markdown("판정은 팀 도구를 고치지 않고 실행만 해요.\n"
                    "1. 노희주 `src.ops.check_endpoint` — 사전 테스트 규칙: 주소 · /health · 응답 계약 · usage\n"
                    "2. 윤강 `src.evaluation.go_no_go` — 제출 커밋 · 서버 커밋 · 전 문항을 Runner와 같은 조건으로 "
                    "(문항당 60초, 5xx·연결 실패만 1회 재시도, 64KB · Redirect 금지)\n"
                    "3. 점수는 공식 순위표 형식 + **100점 기준표**로 보여 줘요.\n\n"
                    "**서버 코드가 중요해요.** 리허설은 '서버가 지금 실행 중인 코드'를 시험해요. main을 받아도 서버를 다시 띄우지 "
                    "않으면 예전 코드가 채점돼요. ②에서 서버 코드가 내 작업 폴더와 같은지 확인하세요.")
    st.html('<div class="ts-step">① 어떤 문항으로 시험할까요?</div>')
    qname, qfile = _question_picker("reh", p.date)
    st.html('<div class="ts-step">② 무엇을 시험할까요?</div>')
    server, server_commit, target = _server_picker("reh", endpoint)
    local = (urlsplit(server or "").hostname or "") in _LOCAL_HOSTS
    st.html('<div class="ts-step">③ 확인하고 시작</div>')
    _run_plan(qname, qfile, server, server_commit, target, p)
    st.html(f'<div class="ts-hint" style="margin-top:6px">usage 판정 기준: <b>{Y.e(p.label)} {Y.e(p.date[5:])} 09:00 KST</b> · '
            + ("<b>로컬 리허설</b> (127.0.0.1 허용, 포털 등록 주소 검사는 경고로)" if local else "<b>제출 주소</b>로 검사")
            + "<br>문항 수만큼 LLM 토큰이 들어요. 결과는 평가 실행 기록에도 남아요 (run_id에 gate).</div>")
    endpoint = server
    if st.button("리허설 시작 (사전 테스트 → 전 문항 → GO/NO-GO)", type="primary", disabled=server is None):
        flag = ["--local"] if local else []
        ce_lines, ce_code = _stream([sys.executable, "-m", "src.ops.check_endpoint", endpoint,
                                     "--as-of", f"{p.date}T09:00", *flag], "① 사전 테스트 점검 중…")
        gate_lines, gate_code = _stream([sys.executable, "-m", "src.evaluation.go_no_go", "--endpoint", endpoint,
                                         "--config", "B_hybrid", "--llm", "gpt-6-luna", "--questions", str(qfile),
                                         *flag], "② 전 문항 실행 + GO/NO-GO 판단 중…")
        run_id = W.run_id_from_output(gate_lines)
        result = {"at": datetime.now(KST).strftime("%Y-%m-%d %H:%M"), "date": p.date, "label": p.label,
                  "endpoint": endpoint, "local": local, "questions": qname, "run_id": run_id,
                  "preflight": {"exit": ce_code, "lines": ce_lines}, "gate": {"exit": gate_code, "lines": gate_lines}}
        if run_id:
            _save_sidecar(run_id, endpoint, qfile, None, {"rehearsal": result})
        S.ws_rehearsal = result
        st.rerun()

    st.divider()
    st.html('<div class="ts-step">지난 리허설 결과 보기 <small>문항을 고르는 곳이 아니라, 이미 돌린 리허설의 점수를 다시 보는 곳이에요</small></div>')
    every = W.load_rehearsals()
    history = [h for h in every if W.rehearsal_on_date(h, p.date)] if _only_day() else every
    _day_hint(p.date, len(history), len(every))
    fresh = S.get("ws_rehearsal")
    result = fresh if fresh and fresh in history else (history[0] if history else None)
    if not result:
        st.info(f"{p.label} {p.date[5:].replace('-', '/')}에 돌린 리허설이 없어요."
                + (" 다른 날짜 기록은 '선택한 요일 기록만 보기'를 끄면 보여요." if every else ""))
        return
    if len(history) > 1:
        idx = next((i for i, h in enumerate(history) if h.get("run_id") == result.get("run_id")), 0)
        result = _select(st, "결과를 볼 리허설", history, index=idx,
                              format_func=lambda h: f"{h.get('at')} · {h.get('label')} · {h.get('questions')}"
                              + f" · 서버 {(W.sidecar(h['run_id']).get('server_commit') or '?') if h.get('run_id') else '?'}")
    _rehearsal_report(result)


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


# ------------------------------------------------------------------ 탭: 오늘 (처음 화면)
def _tab_home(p: W.DateProfile) -> None:
    now = datetime.now(KST)
    scoring = W.load_scoring()
    stand = W.standing(W.load_official_results(), scoring)
    history = W.load_rehearsals()
    today_reh = [h for h in history if (h.get("at") or "").startswith(p.date)]
    gens = W.generated_sets()
    close = now.replace(hour=22, minute=0, second=0, microsecond=0)
    left = close - now
    stage = W.stage_for(p.date, scoring)
    m = st.columns(4)
    m[0].metric("평가", f"{p.label} {stage}".strip(), help=p.dataset)
    m[1].metric("제출 마감까지", f"{max(0, left.seconds // 3600)}시간 {max(0, left.seconds % 3600 // 60)}분"
                if p.date == now.strftime("%Y-%m-%d") and left.days >= 0 else "-", help="KST 22:00 직전까지, 팀당 2회")
    m[2].metric("확보한 최종 성적", f"{stand['secured']:.3f}점", help=f"달성 가능 최고 {stand['max_possible']:.3f}점")
    last = today_reh[0] if today_reh else None
    verdict = W.gate_verdict(last["gate"]["lines"], last["gate"]["exit"]) if last else "-"
    m[3].metric(f"{p.label} 리허설", verdict, help=f"{last['at']} · {last['questions']}" if last else "이 요일 리허설 기록 없음")

    st.markdown(f"**{p.label} 순서**")
    steps = [
        ("날짜별 검증", "문서 4종 · SHA · 응답 계약 · cache_hit를 확인해요", None),
        ("문항 생성", "오늘 공지 PDF 기준으로 문항 세트를 만들거나 고르세요",
         any(g[1].get("created_at", "").startswith(p.date) for g in gens)),
        ("제출 리허설", "랜덤 30 (공식 유형 비율)로 사전 테스트 → 전 문항 → GO/NO-GO", bool(today_reh)),
        ("결과·오류 분석", "100점 기준표에서 ❌ 항목과 걸린 문항을 보고 담당자에게 넘겨요", None),
        ("공식 결과", "제출 후 순위표 캡처를 받으면 기록해요 (data/official/results.json)",
         any(r.get("date") == p.date for r in W.load_official_results())),
    ]
    badge = {True: ("done", "완료"), False: ("todo", "할 일"), None: ("check", "확인")}
    st.html('<div class="ts-todos">' + "".join(
        f'<div class="ts-todo"><span class="ts-badge {badge[done][0]}">{badge[done][1]}</span>'
        f'<b>{i}. {Y.e(tab)}</b><span class="ts-todo-what">{Y.e(what)}</span></div>'
        for i, (tab, what, done) in enumerate(steps, 1)) + "</div>")
    st.caption(f"완료 = {p.label} 기록 있음 · 할 일 = 아직 · 확인 = 그 탭에서 직접 확인. 위 탭 이름을 눌러 이동하세요.")

    if last and last.get("run_id"):
        rows, s, _ = _scored(last["run_id"], _qmap())
        if rows:
            st.markdown(f"**마지막 리허설 점수** · {last['at']} · {last['questions']}")
            sb = W.scoreboard_row(rows, s)
            c = st.columns(5)
            c[0].metric("Composite (추정)", _num(sb["composite"]))
            c[1].metric("Answer", _pct(sb["answer"]))
            c[2].metric("Evidence", _pct(sb["evidence"]))
            c[3].metric("Abstention", _pct(sb["abstention"]))
            c[4].metric("P95", f"{(sb['p95_ms'] or 0) / 1000:.1f}s")
            _token_line(rows)
            _hidden_gap(sb["composite"])
            _quality_panel(rows, s, key="home")
    else:
        _hidden_gap(None)
    ref = [r for r in W.load_reference() if r.get("date") == p.date]
    if ref:
        st.info(f"난이도 참고: 운영진 검증팀 {ref[0]['team']} 오늘 Composite {ref[0]['composite']} "
                f"(Answer {_pct(ref[0].get('answer'))}). 같은 팀의 전날 점수보다 낮으면 오늘 문항이 더 어렵다는 뜻이에요.")


# ------------------------------------------------------------------ 탭: 문항 생성
def _tab_generate(p: W.DateProfile) -> None:
    from src.ui.qgen import load_focus

    mix = W.load_mix()
    focus = load_focus(p.date)
    if focus:
        st.html(f'<div class="ts-plan"><b>{Y.e(p.label)} {Y.e(focus.get("stage", ""))} 공지 기준으로 출제해요</b>'
                + "".join(f"<div>• {Y.e(x)}</div>" for x in focus.get("instructions") or [])
                + f'<div class="ts-hint" style="margin:4px 0 0">출처: data/notices/{Y.e(focus.get("notice", ""))} · '
                f'맨 위 요일을 바꾸면 그날 공지 기준으로 바뀌어요.</div></div>')
    else:
        st.info(f"{p.label} 공지에 출제 포인트(question_focus)가 없어요. 공통 구성으로 만들어요.")
    st.caption("공식 PDF 4종(설명서 2 + 빠른 설정 가이드 2)의 **쪽 원문**으로 평가 문항을 만들어요. 유형은 공개 DEV10과 같은 이름, "
               "비율·문체는 Day-1·2 공식(Hidden) 30문항의 유형 개수와 묻는 방식만 반영해요 (원문·정답은 쓰지 않음, data/official/question_mix.json). "
               "정답 값은 그 쪽 원문에 글자 그대로 있는지 확인하고, 없으면 버려요. 생성 모델 gpt-6-luna.")
    if mix:
        types = mix.get("types", {})
        names = {"structure100": "STRUCTURE", "hidden100": "Hidden 패턴", "target100": "100점 목표", "simple100": "간단",
                 "day1like100": "Day-1 비율"}
        st.dataframe(pd.DataFrame([{
            "유형": t, "설명": types.get(t, ""), "Day-1 공식(추정)": mix.get("day1_observed", {}).get(t, 0),
            "Day-2 공식": mix.get("day2_observed", {}).get(t, 0),
            "랜덤 30": mix.get("random30", {}).get(t, 0),
            **{names.get(k, k): v["counts"].get(t, 0) for k, v in (mix.get("presets") or {}).items()},
        } for t in types]), hide_index=True, use_container_width=True)
    presets = mix.get("presets") or {}
    default = focus.get("preset") if focus.get("preset") in presets else mix.get("default_preset")
    pname = _select(st, "문항 구성", list(presets), index=list(presets).index(default) if default in presets else 0,
                         key=f"gen_preset_{p.date}",
                         format_func=lambda k: presets[k].get("label", k)
                         + (f" ← {p.label} 공지 기본" if k == focus.get("preset") else "")) if presets else None
    if pname:
        conf = presets[pname]
        st.caption("유형별 개수: " + " · ".join(f"{t} {k}" for t, k in conf["counts"].items())
                   + " · 구분: " + " / ".join(f"{(mix.get('split_labels') or {}).get(k, k)} {v}"
                                              for k, v in (conf.get("split") or {}).items()))
    c0, c1, c2 = st.columns([2, 1, 2])
    set_name = c0.text_input("세트 이름", placeholder=f"예: {p.label.lower()}-structure-30 (비우면 만든 시각)", max_chars=40,
                             help="목록에 보이는 이름이에요. 한글·영문·숫자·-·_ 를 쓸 수 있어요.")
    n = c1.number_input("만들 문항 수", min_value=10, max_value=200, value=100, step=10)
    c2.html('<div class="ts-hint" style="margin-top:28px">100문항에 약 2~3분 · 토큰 약 15~20만 (6개씩 병렬). '
            "만든 세트는 이 PC의 results/scratch/sets/에만 저장돼요 (PDF 파생 데이터라 git에 올리지 않음).</div>")
    if st.button(f"새로 {n}문항 만들기", type="primary"):
        _, code = _stream([sys.executable, "-m", "src.ui.qgen", "--n", str(int(n)), "--date", p.date,
                           *(["--preset", pname] if pname else []),
                           *(["--name", set_name.strip()] if set_name.strip() else [])], "문항 만드는 중…")
        if code == 0:
            st.rerun()
    gens = W.generated_sets()
    if not gens:
        st.info("아직 만든 세트가 없어요.")
        return
    path, meta = _select(st, "만든 세트", gens, format_func=W.gen_label)
    items = json.loads(path.read_text(encoding="utf-8"))
    review_n = sum(bool(q.get("review")) for q in items)
    m = st.columns(4)
    m[0].metric("문항", f"{sum(not q.get('excluded') for q in items)} / {len(items)}", help="사용 / 전체")
    m[1].metric("확인할 점 있음", review_n)
    m[2].metric("버린 후보", sum((meta.get("rejected") or {}).values()), help=json.dumps(meta.get("rejected", {}), ensure_ascii=False))
    m[3].metric("토큰", f"{meta.get('tokens', 0):,}")
    only_review = st.toggle("확인할 점 있는 문항만", value=review_n > 0, key="gen_only_review")
    df = pd.DataFrame([{
        "사용": not q.get("excluded"), "ID": q["query_id"], "유형": q.get("type"), "질문": q["question"],
        "정답 값": " / ".join(g[0] for g in q.get("key_facts") or []) if q.get("answerable", True) else "(답하지 않아야 정답)",
        "근거": ", ".join(f"{e['document_id']} p{e['pdf_page']}" for e in q.get("gold_evidence") or []),
        "확인할 점": " · ".join(q.get("review") or []),
    } for q in items if not only_review or q.get("review")])
    edited = st.data_editor(df, hide_index=True, use_container_width=True, key=f"gen_edit_{path.stem}",
                            disabled=["ID", "유형", "질문", "정답 값", "근거", "확인할 점"])
    if st.button("검수 저장 (체크 해제한 문항은 테스트에서 뺌)"):
        use = dict(zip(edited["ID"], edited["사용"], strict=True))
        for q in items:
            if q["query_id"] in use:
                q["excluded"] = not bool(use[q["query_id"]])
        path.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
        st.success("저장했어요. 제출 리허설·평가 실행의 문항 세트에 바로 반영돼요.")
    st.caption("정답 값은 PDF 원문에 있는 것만 남기지만, 값이 어느 모델 것인지(표에 여러 모델이 섞인 쪽)는 AI가 판단해요. "
               "'확인할 점'이 있는 문항은 근거 쪽을 열어 확인한 뒤 쓰세요.")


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
        st.info(f"{p.label} {p.date[5:].replace('-', '/')} 공식 결과는 아직 없어요. 지난 날짜는 '선택한 요일 기록만 보기'를 끄세요. "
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
    st.html(Y.S7_CSS)
    p, person, endpoint = _header()
    t0, t2, t8, t7, t4, t6, t3, t5, t1 = st.tabs([f"{p.label} 요약", "날짜별 검증", "문항 생성", "제출 리허설", "결과·오류 분석",
                                                  "공식 결과", "평가 실행 (고급)", "서버 요청 로그", "업무 연결"])
    with t0:
        _tab_home(p)
    with t1:
        _tab_tasks(person)
    with t2:
        _tab_verify(p, endpoint)
    with t7:
        _tab_rehearsal(p, endpoint)
    with t8:
        _tab_generate(p)
    with t6:
        _tab_official(p)
    with t3:
        _tab_run(endpoint, p)
    with t4:
        _tab_results(person, p)
    with t5:
        _tab_logs()
