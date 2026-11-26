"""S7 팀 검증 워크스페이스의 판단 로직 (Streamlit 비의존).

- 날짜별 검증 프로필: 날짜마다 '검사 규칙 자체'가 바뀐다. 규칙은 data/notices/*.json(공지)에서 읽고,
  공지 파일이 없는 날짜는 PASS로 표시하지 않는다.
- 담당자 연결: 선택한 사람의 업무를 강조하되, 선행·공동·후속으로 연결된 다른 사람의 업무를 숨기지 않는다.
- 평가 이력·자동 분석: 윤강의 src/evaluation 결과(results/eval_runs/*.jsonl)를 읽기만 한다. 채점기를 새로 만들지 않는다.
- 원인 판정은 세 단계(확인됨 / 원인 후보 / 판정 불가). 원인이 확정되기 전에는 수정 담당을 단정하지 않는다.
"""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from src.common.config import RESULTS_DIR, ROOT

RUNS_DIR = RESULTS_DIR / "eval_runs"
REQUEST_LOG = ROOT / "logs" / "agent.jsonl"
TEAM_STATUS_PATH = RESULTS_DIR / "scratch" / "team_status.json"  # gitignore (개인 PC 진행 메모)

PEOPLE = {"나경": "고나경", "희주": "노희주", "지나": "황지나", "강": "윤강"}


# ------------------------------------------------------------------ 날짜별 검증 프로필
# 규칙은 코드가 아니라 data/notices/YYYY-MM-DD.json(운영진 공지를 옮긴 파일)에서 읽는다 → 공지가 나오면 파일만 추가.
NOTICES_DIR = ROOT / "data" / "notices"
OFFICIAL_RESULTS_PATH = ROOT / "data" / "official" / "results.json"
COMPETITION_DATES = tuple(f"2026-11-{d}" for d in range(23, 31))
FINAL_DATE = "2026-11-30"


@dataclass(frozen=True)
class DateProfile:
    date: str
    label: str
    confirmed: bool  # 그 날짜의 공지 파일이 있는가 (없으면 최근 공지를 임시 적용하고 PASS를 주지 않음)
    dataset: str
    required_docs: tuple[str, ...]
    unknown_docs: tuple[str, ...] = ()
    usage_required: bool = False
    cache_hit_required: bool = False
    note: str = ""
    sources: dict = field(default_factory=dict, hash=False, compare=False)  # 문서 ID → pages·sha256·bytes·url
    notice_file: str = ""
    submission: str = ""


def load_notices(notices_dir: Path = NOTICES_DIR) -> dict[str, dict]:
    """날짜 → 공지 dict. 깨진 파일은 '_error'로 남긴다 (조용히 건너뛰면 규칙이 바뀐 줄 모름)."""
    out: dict[str, dict] = {}
    for p in sorted(notices_dir.glob("????-??-??.json")):
        try:
            n = json.loads(p.read_text(encoding="utf-8"))
            n["_file"] = p.name
        except (OSError, ValueError) as e:
            n = {"_file": p.name, "_error": str(e)}
        out[p.stem] = n
    return out


def _label(date: str) -> str:
    return "Final" if date == FINAL_DATE else f"Day-{int(date[-2:]) - 22}"


def _from_notice(date: str, n: dict, confirmed: bool, note: str) -> DateProfile:
    docs = n.get("documents") or {}
    fields = tuple(n.get("usage_fields") or ())
    usage = bool(n.get("usage_required"))
    return DateProfile(date, n.get("label") if n.get("date") == date and n.get("label") else _label(date), confirmed,
                       n.get("dataset", "?"), tuple(docs), (), usage, usage and "cache_hit" in fields, note,
                       sources=docs, notice_file=n.get("_file", ""), submission=n.get("submission", ""))


def build_profiles(notices: dict[str, dict]) -> tuple[DateProfile, ...]:
    """대회 기간 날짜마다 프로필. 공지 파일이 있으면 확인된 규칙, 없으면 직전 공지를 임시 적용(confirmed=False)."""
    out, latest = [], None
    for date in sorted(set(COMPETITION_DATES) | set(notices)):
        n = notices.get(date)
        if n and "_error" not in n and n.get("notice_status", "official") != "official":
            # 참고 정리·초안·테스트 공지: 값은 보여 주되 확정 규칙이 아니므로 PASS를 주지 않는다
            latest = (date, n)
            status = {"reference": "참고 정리(원문 확인 필요)", "draft": "초안", "test": "테스트용"}.get(
                n.get("notice_status"), n.get("notice_status"))
            out.append(_from_notice(date, n, False, f"[{status}] " + " · ".join(n.get("notes") or [])))
        elif n and "_error" not in n:
            latest = (date, n)
            out.append(_from_notice(date, n, True, " · ".join(n.get("notes") or [])))
        elif latest:
            why = f"공지 파일 {n['_file']}을 읽지 못함: {n['_error']}" if n else "공지 미확인"
            out.append(_from_notice(date, latest[1], False,
                                    f"{why} — {latest[0]} 공지 규칙을 임시 적용, 새 공지 파일 전 PASS 불가"))
    return tuple(out)


def profiles(notices_dir: Path = NOTICES_DIR) -> tuple[DateProfile, ...]:
    """화면을 그릴 때마다 다시 읽는다 (공지 파일을 추가하면 재시작 없이 반영)."""
    return build_profiles(load_notices(notices_dir))


PROFILES: tuple[DateProfile, ...] = profiles()


def profile_for(date: str, all_profiles: tuple[DateProfile, ...] | None = None) -> DateProfile:
    return next(p for p in (all_profiles or profiles()) if p.date == date)


def official_sources(all_profiles: tuple[DateProfile, ...] | None = None) -> dict[str, dict]:
    """공지에 나온 모든 문서의 공지 값 (나중 공지가 우선)."""
    out: dict[str, dict] = {}
    for p in all_profiles or profiles():
        if p.confirmed:
            out.update(p.sources)
    return out


OFFICIAL_SOURCES: dict[str, dict] = official_sources(PROFILES)


@dataclass
class Check:
    name: str
    state: str  # PASS | FAIL | WARN | 미확인
    detail: str


def check_documents(profile: DateProfile, meta: dict, manifest: dict | None) -> list[Check]:
    """메타데이터·색인 Manifest에 날짜별 필수 문서가 다 있는지. ID를 모르는 문서는 '미확인'이 아니라 FAIL로 남는다
    (필수인데 확인할 수 없으면 제출 준비가 안 된 것)."""
    have = {d["document_id"] for d in meta.get("documents", [])}
    indexed = set((manifest or {}).get("by_document", {}))
    out = []
    by_id = {d["document_id"]: d for d in meta.get("documents", [])}
    for doc in profile.required_docs:
        ok_meta, ok_idx = doc in have, doc in indexed
        official = profile.sources.get(doc)
        mismatch = []
        if ok_meta and official:  # metadata에 적힌 해시·쪽수가 공지 값과 같은지
            if by_id[doc].get("sha256") != official["sha256"]:
                mismatch.append("SHA 불일치")
            if by_id[doc].get("pages") != official["pages"]:
                mismatch.append("쪽수 불일치")
        state = "PASS" if ok_meta and ok_idx and not mismatch else "FAIL"
        out.append(Check(f"문서 {doc}", state,
                         f"metadata {'있음' if ok_meta else '없음'} · 색인 {'있음' if ok_idx else '없음'}"
                         + (f" · {', '.join(mismatch)}" if mismatch else "")))
    for doc in profile.unknown_docs:
        out.append(Check(f"문서 {doc}", "FAIL",
                         f"필수 자료지만 metadata·색인에 없음 (현재 문서 {len(have)}종: {', '.join(sorted(have))})"))
    return out


def check_raw_files(profile: DateProfile, raw_dir: Path, meta: dict) -> list[Check]:
    """이 PC의 원본 PDF가 공지 SHA-256과 같은지. 파일 위치는 metadata의 local_file, 없으면 공지 저장 이름."""
    import hashlib

    local = {d["document_id"]: ROOT / d["local_file"] for d in meta.get("documents", []) if d.get("local_file")}
    out = []
    for doc in profile.required_docs:
        official = profile.sources.get(doc)
        path = local.get(doc, raw_dir / f"{doc}.pdf")
        if official is None:
            out.append(Check(f"원본 {doc}", "미확인", "공지 해시 값 없음"))
        elif not path.exists():
            out.append(Check(f"원본 {doc}", "FAIL", f"파일 없음: {path.name} (공지 URL에서 받아 data/raw/에)"))
        else:
            h = hashlib.sha256()
            with open(path, "rb") as f:
                for block in iter(lambda: f.read(1 << 20), b""):
                    h.update(block)
            same = h.hexdigest() == official["sha256"]
            out.append(Check(f"원본 {doc}", "PASS" if same else "FAIL",
                             f"{path.name} · SHA {'일치' if same else '불일치'}"))
    return out


def check_models(meta: dict) -> Check:
    targets = [m for d in meta.get("documents", []) for m in d.get("target_models", [])]
    outside = [m for d in meta.get("documents", []) for m in d.get("out_of_scope_models", [])]
    overlap = set(targets) & set(outside)
    ok = len(set(targets)) == 10 and not overlap
    return Check("지원 모델 10종 · 범위 밖 제외", "PASS" if ok else "FAIL",
                 f"지원 {len(set(targets))}종 · 범위 밖 {len(set(outside))}종" + (f" · 겹침 {sorted(overlap)}" if overlap else ""))


def check_invoke_body(profile: DateProfile, body: dict | None, issues: list[tuple[str, str]]) -> list[Check]:
    """/agent/invoke 응답 한 건 (윤강의 contract.validate 결과 issues를 그대로 받는다) + 날짜별 추가 규칙."""
    if body is None:
        return [Check("응답 계약", "미확인", "아직 호출하지 않음")]
    fails = [m for lv, m in issues if lv == "fail"]
    warns = [m for lv, m in issues if lv == "warn"]
    out = [Check("응답 계약 (contract.validate)", "FAIL" if fails else ("WARN" if warns else "PASS"),
                 " / ".join(fails + warns) or "answer·evidence·abstained·usage 형식 정상")]
    usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    if profile.cache_hit_required:
        val = usage.get("cache_hit", None)
        out.append(Check("usage.cache_hit 불리언", "PASS" if isinstance(val, bool) else "FAIL",
                         f"값: {val!r}" + ("" if isinstance(val, bool) else " — PR #20 계약 반영 필요")))
    ev = body.get("evidence") or []
    pages_ok = all(isinstance(e.get("pdf_page"), int) and e["pdf_page"] >= 1 for e in ev if e.get("pdf_page") is not None)
    out.append(Check("evidence pdf_page 1부터", "PASS" if pages_ok else "FAIL", f"evidence {len(ev)}개"))
    return out


def check_health(health: dict | None, local_head: str | None) -> Check:
    if health is None:
        return Check("/health · 서버 커밋", "FAIL", "응답 없음 (로컬 API가 꺼져 있음)")
    commit = health.get("commit")
    if local_head and commit and not local_head.startswith(commit) and not commit.startswith(local_head):
        return Check("/health · 서버 커밋", "WARN", f"서버 {commit} ≠ 작업 폴더 {local_head} (재시작 필요할 수 있음)")
    return Check("/health · 서버 커밋", "PASS", f"commit {commit}")


def overall(profile: DateProfile, checks: list[Check]) -> str:
    """미확인 날짜, 미실행 검사가 있으면 PASS를 주지 않는다."""
    if any(c.state == "FAIL" for c in checks):
        return "FAIL"
    if not profile.confirmed:
        return "확인 필요 (공지 미확인 날짜)"
    if any(c.state == "미확인" for c in checks):
        return "확인 필요 (미실행 검사 있음)"
    return "PASS (경고 있음)" if any(c.state == "WARN" for c in checks) else "PASS"


# ------------------------------------------------------------------ 담당자·연결 업무
@dataclass(frozen=True)
class Task:
    id: str
    owner: str
    title: str
    priority: str
    links: tuple[tuple[str, str], ...] = ()  # (관계, 상대 task id). 관계: 선행 | 공동 | 후속


# 근거: Day-2 실행계획 v3.0 7·8장. '선행' = 이 작업보다 먼저 끝나야 하는 상대 작업.
TASKS: tuple[Task, ...] = (
    Task("N1", "나경", "로컬 RAG 실행·DEV10·자체29 기준선", "P0", (("공동", "K1"),)),
    Task("N2", "나경", "검색 Top5 오류 분류·사양표 검색 개선", "P0", (("선행", "H2"), ("후속", "J3"), ("공동", "K2"))),
    Task("N3", "나경", "QSG 원문 구조·모델 범위 QA", "P0", (("공동", "H1"),)),
    Task("N4", "나경", "S1~S6 상담 UI", "P1", (("공동", "J1"), ("후속", "J5"))),
    Task("N5", "나경", "S7 평가·로그·날짜별 검증기", "P1", (("선행", "K3"), ("공동", "K4"), ("선행", "H4"))),
    Task("N6", "나경", "4종 색인 통합 검색 회귀", "P1", (("선행", "H3"), ("공동", "K1"))),
    Task("H1", "희주", "QSG PDF 2종 원본·SHA 검증", "P0"),
    Task("H2", "희주", "QSG 파싱·청킹·모델 태깅 (표 행 누락 포함)", "P0", (("공동", "N3"),)),
    Task("H3", "희주", "4종 색인·Manifest 생성", "P0", (("선행", "H2"),)),
    Task("H4", "희주", "로그 직렬화·예외 기록 보강", "P1", (("공동", "J4"),)),
    Task("H5", "희주", "공식 서버 배포·/health SHA", "P0", (("선행", "H3"), ("선행", "J1"))),
    Task("J1", "지나", "PR #20 병합·Day-2 API 계약 (cache_hit·토큰)", "P0"),
    Task("J3", "지나", "근거 검증 과차단·모델별 수치 답변", "P0", (("선행", "N2"), ("공동", "K2"))),
    Task("J4", "지나", "생성 실패·예외 로깅", "P1", (("공동", "H4"),)),
    Task("J5", "지나", "S1~S7 정식 UI 고도화 (나경 1차 인수)", "이후", (("선행", "N4"),)),
    Task("K1", "강", "자체29·DEV10 회귀 기준 관리", "P0"),
    Task("K2", "강", "모델·수치·조건 채점 검증·정답 청크 라벨", "P0", (("공동", "N2"),)),
    Task("K3", "강", "Day-2 API 계약·공식 Preflight", "P0", (("선행", "J1"), ("선행", "H5"))),
    Task("K4", "강", "날짜별 검증 규칙 관리", "P1", (("공동", "N5"),)),
)
STATUS_COLUMNS = ("작업 완료", "PR 병합", "테스트 통과", "서버 반영")  # 서로 다른 상태 (하나로 합치지 않음)
_INVERSE = {"선행": "후속", "후속": "선행", "공동": "공동"}


def related(person: str) -> dict[str, list[tuple[Task, Task]]]:
    """선택한 사람의 각 업무와 연결된 다른 사람 업무를 관계별로. 양방향 링크를 모두 모은다.

    반환: {"선행": [(내 업무, 상대 업무)…], "공동": […], "후속": […]}
    """
    by_id = {t.id: t for t in TASKS}
    out: dict[str, list[tuple[Task, Task]]] = {"선행": [], "공동": [], "후속": []}
    seen = set()
    for t in TASKS:
        for rel, other_id in t.links:
            other = by_id[other_id]
            if t.owner == person and other.owner != person:
                pair = (rel, t.id, other.id)
                if pair not in seen:
                    seen.add(pair)
                    out[rel].append((t, other))
            elif other.owner == person and t.owner != person:
                pair = (_INVERSE[rel], other.id, t.id)
                if pair not in seen:
                    seen.add(pair)
                    out[_INVERSE[rel]].append((other, t))
    return out


def load_team_status(path: Path = TEAM_STATUS_PATH) -> dict[str, dict[str, bool]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {t.id: {c: bool(data.get(t.id, {}).get(c, False)) for c in STATUS_COLUMNS} for t in TASKS}


def save_team_status(status: dict[str, dict[str, bool]], path: Path = TEAM_STATUS_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")


# ------------------------------------------------------------------ 평가 이력
def list_runs(runs_dir: Path = RUNS_DIR) -> list[dict]:
    """summary.json 목록 (최신 먼저). 깨진 파일은 건너뛰지 않고 broken으로 표시."""
    out = []
    for p in sorted(runs_dir.glob("*.summary.json"), reverse=True):
        try:
            s = json.loads(p.read_text(encoding="utf-8"))
            s["_path"] = str(p)
        except (OSError, ValueError) as e:
            s = {"run_id": p.name.removesuffix(".summary.json"), "broken": str(e), "_path": str(p)}
        out.append(s)
    return out


def load_rows(run_id: str, runs_dir: Path = RUNS_DIR) -> list[dict]:
    path = runs_dir / f"{run_id}.jsonl"
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def load_question_map(paths: list[Path]) -> dict[str, dict]:
    """query_id → 질문(정답 라벨 포함). 없는 파일은 건너뛴다."""
    out: dict[str, dict] = {}
    for p in paths:
        try:
            for q in json.loads(p.read_text(encoding="utf-8")):
                out[q["query_id"]] = q
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return out


def question_set(run: dict) -> str:
    qs = run.get("questions") or []
    prefixes = {q.split("-")[0] for q in qs}
    names = {"DEV": "DEV", "SPEC": "자체", "QSG": "QSG", "GEN": "생성"}
    if len(prefixes) == 1 and next(iter(prefixes)) in names:
        return f"{names[next(iter(prefixes))]}{len(qs)}"
    if prefixes and prefixes <= set(names):
        return f"혼합{len(qs)}"
    return f"기타{len(qs)}"


_PURPOSE = {"gate": "제출 리허설", "s7": "S7 실행"}


def run_label(run: dict, runs_dir: Path = RUNS_DIR) -> str:
    """사람이 읽는 실행 이름: '11/24 12:15 · 자체29 · 제출 리허설 · 코드 26fc7c0(+수정) · 서버 17eafa8'.
    run_id는 '20261124-121556_B_hybrid_gpt-6-luna_gate'처럼 길어 무엇을 돌렸는지 바로 안 보인다."""
    rid = run.get("run_id", "")
    stamp = rid[:15]
    when = f"{stamp[4:6]}/{stamp[6:8]} {stamp[9:11]}:{stamp[11:13]}" if len(stamp) == 15 and stamp[8] == "-" else rid
    note = run.get("note") or (rid.split("_", 4)[-1] if rid.count("_") >= 4 else "")
    purpose = _PURPOSE.get(note, note or "실행")
    cond = run_conditions(run, runs_dir)
    parts = [when, question_set(run), purpose]
    if run.get("commit"):
        parts.append(f"코드 {str(run['commit'])[:7]}")
    if cond.get("server_commit") and not str(run.get("commit") or "").startswith(str(cond["server_commit"])):
        parts.append(f"서버 {cond['server_commit']}")
    return " · ".join(parts)


def previous_same_set(runs: list[dict], run: dict) -> dict | None:
    """같은 문항 목록으로 이 실행보다 먼저 돈 실행 (고정 재시험 비교용)."""
    qs = run.get("questions")
    older = [r for r in runs if r.get("questions") == qs and r.get("run_id", "") < run.get("run_id", "")]
    return max(older, key=lambda r: r["run_id"]) if older else None


# ------------------------------------------------------------------ 문항별 자동 판정
@dataclass
class Finding:
    query_id: str
    outcome: str  # 정답 | 부분 | 오답 | 부당 거부 | 거부 OK | 근거 없는 단정 | 기술 오류 | 계약 위반 | 미채점
    verdict: str  # 확인됨 | 원인 후보 | 판정 불가 | -
    cause: str
    primary: str | None  # 우선 확인 담당 (원인 확정 전에는 '확인' 담당이지 수정 담당이 아님)
    related: list[str] = field(default_factory=list)


def _retrieval_hit(row: dict, question: dict | None) -> tuple[bool | None, str, str | None]:
    """(Top5 적중 여부, 단위 '청크'|'쪽', 청크 라벨 메모).

    정답 청크 라벨(gold_chunk_ids)이 있으면 청크 단위로 본다 — 같은 쪽의 다른 모델·항목 행을 찾은 경우를
    '적중'으로 잘못 보지 않기 위해. 라벨이 없으면 평가기의 쪽 단위 hit5를 쓴다.
    """
    sc = row.get("scores") or {}
    q = question or {}
    gold = q.get("gold_chunk_ids")
    if gold:
        top5 = (row.get("retrieved_chunk_ids") or [])[:5]
        return bool(set(gold) & set(top5)), "청크", None
    if sc.get("hit5_chunk") is not None:
        return sc["hit5_chunk"], "청크", None
    return sc.get("hit5"), "쪽", q.get("gold_chunk_note")


def classify(row: dict, question: dict | None = None) -> Finding:
    qid = row.get("query_id", "?")
    sc = row.get("scores") or {}
    if row.get("kind") not in (None, "ok") or (row.get("http_status") and row["http_status"] != 200):
        err = row.get("error") or row.get("kind")
        return Finding(qid, "기술 오류", "확인됨" if row.get("http_status") else "판정 불가",
                       f"HTTP {row.get('http_status')} · {err} — 실패 단계는 서버 요청 로그로 확인", "희주", ["지나"])
    if row.get("contract_fail"):
        return Finding(qid, "계약 위반", "확인됨", "; ".join(m for _, m in row.get("contract_issues", [])), "지나", ["강"])
    if not sc:
        return Finding(qid, "미채점", "판정 불가", "점수 없음 (정답 라벨 또는 채점 누락)", "강")
    answerable = row.get("answerable", True)
    abstained = bool(row.get("abstained"))
    hit5, unit, chunk_note = _retrieval_hit(row, question)
    subj, topic = ("정답 청크가", "정답 청크는") if unit == "청크" else ("정답 쪽이", "정답 쪽은")
    if not answerable:
        if abstained:
            return Finding(qid, "거부 OK", "-", "", None)
        return Finding(qid, "근거 없는 단정", "확인됨", "정보 부족형인데 답변함", "지나", ["강"])
    if abstained:
        if chunk_note:  # 라벨러가 '정답 행이 청크에 없음'을 확인한 문항
            return Finding(qid, "부당 거부", "확인됨", f"정답 행 청크 누락 — {chunk_note}", "희주", ["나경"])
        if hit5 is False:
            return Finding(qid, "부당 거부", "확인됨",
                           f"{subj} 검색 Top5에 없음 → 보류. 검색 순위인지 청크 누락인지는 미확정", "나경", ["희주"])
        if hit5 is True:
            return Finding(qid, "부당 거부", "원인 후보", f"{subj} Top5에 있는데 보류 → 근거 검증 과차단 가능",
                           "지나", ["나경", "강"])
        return Finding(qid, "부당 거부", "판정 불가", "Hit@5 정보 없음", "강", ["나경", "지나"])
    ans, ev = sc.get("answer"), sc.get("evidence")
    if ans is None:
        return Finding(qid, "미채점", "판정 불가", "answer 점수 없음", "강")
    if ans >= 1.0:
        if ev == 0.0:
            return Finding(qid, "정답 (근거 0)", "원인 후보", "답은 맞고 인용 쪽이 정답 라벨과 다름 → 라벨 보강 또는 인용 선택 확인",
                           "강", ["지나"])
        return Finding(qid, "정답", "-", "", None)
    label = "부분" if ans > 0 else "오답"
    if hit5 is False:
        return Finding(qid, label, "확인됨", f"{subj} Top5에 없음 (다른 행·쪽 근거로 답함)", "나경", ["희주", "지나"])
    if hit5 is True:
        return Finding(qid, label, "원인 후보", f"{topic} Top5에 있음 → 생성 누락·다른 행 인용 가능", "지나", ["나경"])
    return Finding(qid, label, "판정 불가", "Hit@5 정보 없음", "강", ["나경", "지나"])


# ------------------------------------------------------------------ 비교 조건 (같은 문항이어도 조건이 다르면 효과 비교가 아님)
def sidecar_path(run_id: str, runs_dir: Path = RUNS_DIR) -> Path:
    """S7에서 실행한 평가에 붙이는 실행 조건 기록. run.py(윤강) 출력은 건드리지 않고 옆에 둔다."""
    return runs_dir / f"{run_id}.s7.json"


def sidecar(run_id: str, runs_dir: Path = RUNS_DIR) -> dict:
    try:
        return json.loads(sidecar_path(run_id, runs_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_sidecar(run_id: str, info: dict, runs_dir: Path = RUNS_DIR) -> None:
    sidecar_path(run_id, runs_dir).write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")


def run_conditions(run: dict, runs_dir: Path = RUNS_DIR) -> dict:
    """비교에 쓰는 조건: 커밋 · 구성 이름 · 생성 모델 · 색인 fingerprint · 문제은행 파일 해시.
    색인·문제은행은 S7에서 실행한 경우에만 기록돼 있다 (없으면 None = 미기록)."""
    side = {}
    p = sidecar_path(run.get("run_id", ""), runs_dir)
    if p.exists():
        try:
            side = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            side = {}
    return {"commit": run.get("commit"), "server_commit": side.get("server_commit"), "config": run.get("config"),
            "llm": run.get("llm"),
            "index_fingerprint": side.get("index_fingerprint"), "questions_sha256": side.get("questions_sha256")}


CONDITION_LABELS = {"commit": "작업 폴더 커밋", "server_commit": "서버 커밋", "config": "구성 이름", "llm": "생성 모델",
                    "index_fingerprint": "색인 fingerprint", "questions_sha256": "문제은행 파일"}


def comparison_notes(prev: dict, run: dict, runs_dir: Path = RUNS_DIR) -> list[str]:
    """두 실행의 조건 차이. 커밋이 다른 건 의도된 비교일 수 있어 '다름'으로만 알린다.
    색인·문제은행이 미기록이면 같은 조건인지 확인할 수 없다고 표시한다 (같다고 가정하지 않음)."""
    a, b = run_conditions(prev, runs_dir), run_conditions(run, runs_dir)
    notes = []
    for k, label in CONDITION_LABELS.items():
        if a[k] is None or b[k] is None:
            if k in ("server_commit", "index_fingerprint", "questions_sha256"):
                notes.append(f"{label} 미기록 — 같은 조건인지 확인 불가")
        elif a[k] != b[k]:
            notes.append(f"{label} 다름: {str(a[k])[:12]} → {str(b[k])[:12]}")
    return notes


def request_log_for(request_id: str, path: Path = REQUEST_LOG) -> list[dict]:
    """평가 문항(request_id = '<run_id>:<query_id>')에 해당하는 서버 요청 기록. 로그가 없으면 []."""
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("request_id") == request_id:
            out.append(r)
    return out


def compare(prev_rows: list[dict], rows: list[dict]) -> dict[str, list[str]]:
    """같은 문항의 이전 실행 대비 개선·악화 (answer 점수 + 부당 거부 기준)."""
    def score(r):
        sc = r.get("scores") or {}
        if r.get("kind") not in (None, "ok"):
            return -1.0
        if not r.get("answerable", True):
            return 1.0 if r.get("abstained") else 0.0
        return float(sc.get("answer") or 0.0)

    before = {r["query_id"]: score(r) for r in prev_rows}
    out = {"개선": [], "악화": []}
    for r in rows:
        b = before.get(r["query_id"])
        if b is None:
            continue
        a = score(r)
        if a > b:
            out["개선"].append(r["query_id"])
        elif a < b:
            out["악화"].append(r["query_id"])
    return out


# ------------------------------------------------------------------ 서버 요청 로그
def request_log_summary(path: Path = REQUEST_LOG) -> dict:
    """logs/agent.jsonl 요약. 파일이 없으면 '미수집'이지 오류 0건이 아니다."""
    if not path.exists():
        return {"collected": False, "reason": f"{path.relative_to(ROOT)} 없음 — 로그 미수집 (0건으로 보지 않음)"}
    rows, broken = [], 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            broken += 1
    return {
        "collected": True, "n": len(rows), "broken_lines": broken,
        "http": dict(Counter(str(r.get("http_status")) for r in rows)),
        "status": dict(Counter(r.get("status") for r in rows)),
        "failed_stage": dict(Counter(r.get("failed_stage") for r in rows if r.get("failed_stage"))),
        "grounding_failure": sum(1 for r in rows if r.get("grounding_failure")),
        "last_ts": rows[-1].get("ts") if rows else None,
    }


# ------------------------------------------------------------------ 자동 보고서
def report_markdown(run: dict, findings: list[Finding], diff: dict | None, prev: dict | None) -> str:
    s = run.get("summary", {})
    lat = s.get("latency_ms", {}) or {}

    def pct(x):
        return "-" if x is None else f"{x * 100:.1f}%"

    comp = None
    if s.get("answer_accuracy") is not None and s.get("evidence_accuracy") is not None:
        comp = 100 * (0.7 * s["answer_accuracy"] + 0.3 * s["evidence_accuracy"])
    lines = [
        f"# 자체 평가 보고서 · {run.get('run_id')}",
        "",
        (f"- 실행: {run.get('started_at')} · 커밋 `{run.get('commit')}` · 구성 이름 `{run.get('config')}` "
        f"(실행 결과에 붙인 이름, API 구성 전환 아님) · 생성 `{run.get('llm')}` · 문항 {question_set(run)}"),
        "- **자체 추정치이며 공식 점수가 아님.**",
        "",
        "## 요약",
        f"- 추정 Composite {comp:.1f}" if comp is not None else "- 추정 Composite -",
        (f"- Answer {pct(s.get('answer_accuracy'))} · Evidence {pct(s.get('evidence_accuracy'))} · "
        f"Hit@5 {pct(s.get('hit_at_5'))} · Abstention {pct(s.get('abstention_accuracy'))}"),
        (f"- 부당 거부 {s.get('unjust_refusals')} · 오류 {s.get('errors')} · 계약 위반 {s.get('contract_fails')} · "
        f"타임아웃 {s.get('timeouts')} · 재시도 {s.get('retries')}"),
        f"- 지연 P95 {lat.get('p95')} ms · 평균 {lat.get('mean')} ms",
        "",
        "## 실패·확인 필요 문항",
    ]
    bad = [f for f in findings if f.verdict != "-"]
    if not bad:
        lines.append("- 없음")
    for f in bad:
        who = f"우선 확인 {PEOPLE.get(f.primary, f.primary)}" if f.primary else ""
        rel = f" · 연관 {', '.join(PEOPLE.get(p, p) for p in f.related)}" if f.related else ""
        lines.append(f"- **{f.query_id}** {f.outcome} · [{f.verdict}] {f.cause} ({who}{rel})")
    if diff is not None and prev is not None:
        lines += ["", f"## 같은 문항 이전 실행 대비 ({prev.get('run_id')})",
                  f"- 개선: {', '.join(diff['개선']) or '없음'}", f"- 악화: {', '.join(diff['악화']) or '없음'}"]
    lines += ["", "## 담당별 확인 요청"]
    by: dict[str, list[str]] = {}
    for f in bad:
        if f.primary:
            by.setdefault(f.primary, []).append(f.query_id)
    for p, ids in by.items():
        lines.append(f"- {PEOPLE.get(p, p)}: {', '.join(ids)} (원인 확정 전에는 '확인' 요청)")
    if not by:
        lines.append("- 없음")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ 현재 평가기로 다시 채점 · 공식 방식 지표
# 공식 규칙 (Day-1 순위표 8팀으로 확인): Composite = 100 × (0.7 × Answer + 0.3 × Evidence) (±0.04, 표시 반올림)
RANK_ORDER = "Answer → Evidence → P95(낮을수록) → Abstention → False Answer(낮을수록)"


def evaluator_version() -> str | None:
    """src/evaluation을 마지막으로 바꾼 커밋 (강 님이 평가기를 올리면 바뀐다)."""
    import subprocess

    try:
        return subprocess.run(["git", "log", "-1", "--format=%h %cs", "--", "src/evaluation"], capture_output=True,
                              text=True, cwd=ROOT, timeout=5, check=True).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def rescore(rows: list[dict], qmap: dict[str, dict]) -> tuple[list[dict], dict, int]:
    """저장된 응답을 *지금* 평가기(src.evaluation.metrics)와 지금 정답 라벨로 다시 채점.

    실행 당시의 summary는 그때 평가기 기준이라, 평가기가 바뀌면 실행끼리 비교가 안 된다.
    라벨을 못 찾은 문항은 저장된 점수를 그대로 쓴다 (세 번째 값 = 그런 문항 수).
    """
    from src.evaluation import metrics

    out, missing = [], 0
    for r in rows:
        q = qmap.get(r.get("query_id"))
        r2 = dict(r)
        if q is not None:
            r2["answerable"] = q.get("answerable", True)
            r2["type"] = q.get("type") or r2.get("type")
            r2["split"] = q.get("split")
            r2["scores"] = metrics.score_item(q, r2)
        else:
            missing += 1
        out.append(r2)
    usable = [r for r in out if isinstance(r.get("scores"), dict)]
    return out, (metrics.summarize(usable) if usable else {}), missing


def official_style(rows: list[dict]) -> dict:
    """공식 순위표 방식의 Abstention · False Answer (우리 평가기에 없거나 정의가 다른 두 지표).

    Day-1 공식 결과(30문항 · 정답형 26 · 정보 부족형 4 · 보류 7 · 오류 6 → Abstention 90.0%)로 역산한 규칙:
    - Abstention = (보류하지 않은 정답형 + 보류한 정보 부족형) / 전체. 오류(500)는 '보류 아님'으로 센다.
      (우리 평가기 abstention_accuracy는 오류를 틀린 것으로 세서 같은 Day-1이 70.0%가 된다.)
    - False Answer = 정보 부족형 중 보류하지 않고 답한 비율. [가정] 오류 응답은 답한 것으로 세지 않는다.
    """
    def held(r: dict) -> bool:
        s = r.get("scores") or {}
        return bool(s.get("completed") and s.get("abstained"))

    ans = [r for r in rows if r.get("answerable", True)]
    unans = [r for r in rows if not r.get("answerable", True)]
    answered_unans = [r for r in unans if (r.get("scores") or {}).get("completed") and not held(r)]
    ok = sum(not held(r) for r in ans) + sum(held(r) for r in unans)
    return {"abstention": ok / len(rows) if rows else None,
            "false_answer": len(answered_unans) / len(unans) if unans else None,
            "answerable_n": len(ans), "unanswerable_n": len(unans)}


def load_official_results(path: Path = OFFICIAL_RESULTS_PATH) -> list[dict]:
    """data/official/results.json (우리 팀 공식 순위표 행). 없거나 깨지면 빈 목록."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


# ------------------------------------------------------------------ 제출 리허설 (사전 테스트 + GO/NO-GO)
# 희주 src.ops.check_endpoint(포털 사전 테스트와 같은 규칙)와 윤강 src.evaluation.go_no_go(Runner와 같은 조건으로
# 전 문항)를 그대로 실행하고, 출력 줄만 읽어 화면에 정리한다. 두 도구의 판정 로직은 바꾸지 않는다.
_TAG = {"[OK]": "OK", "[경고]": "WARN", "[실패]": "FAIL"}


@dataclass
class CheckLine:
    section: str
    level: str  # OK | WARN | FAIL
    message: str


def parse_check_output(lines: list[str]) -> list[CheckLine]:
    """두 도구의 출력 규칙: 맨 앞에서 시작하는 '[…]' 줄 = 절 제목('[1] 제출 주소', '[GET /health]'),
    들여쓴 '[OK]/[경고]/[실패] …' 줄 = 항목. 맨 앞에서 시작하는 태그 줄('[OK] PASS …')은 최종 요약이라 뺀다.
    태그 없는 들여쓴 줄은 직전 경고·실패 항목의 이어지는 내용(예: 커밋 안 된 파일 목록)으로 붙인다."""
    out: list[CheckLine] = []
    section = ""
    cont = False  # 직전 줄이 경고·실패 항목(또는 그 이어지는 줄)인가
    for raw in lines:
        line = raw.rstrip("\r\n")
        s = line.strip()
        if not s or s.startswith("="):
            cont = False
            continue
        indented = line[:1] in (" ", "\t")
        tag = next((t for t in _TAG if s.startswith(t)), None)
        if tag and indented:
            out.append(CheckLine(section, _TAG[tag], s[len(tag):].strip()))
            cont = out[-1].level == "FAIL" and s.endswith(":")  # 목록이 뒤따르는 실패만 ('… 달라짐:')
        elif cont and not tag and not s.startswith("["):
            out[-1].message += "\n" + s  # 예: git status 목록 (첫 줄은 들여쓰기가 잘려 맨 앞에서 시작)
        else:
            if not indented and s.startswith("[") and tag is None:
                section = s
            cont = False
    return out


def gate_verdict(lines: list[str], exit_code: int | None) -> str:
    """go_no_go 판정. 종료 코드가 기준(0=GO). 출력에서 확인되면 그 줄을 따른다."""
    for raw in reversed(lines):
        s = raw.strip()
        if s.startswith("NO-GO"):
            return "NO-GO"
        if s.startswith("GO"):
            return "GO"
    return "GO" if exit_code == 0 else "NO-GO"


def is_commit_failure(c: CheckLine) -> bool:
    """제출 커밋('[2]' 절)·서버 실행 커밋 불일치. 작업 브랜치에서 리허설하면 나는 게 정상인 실패."""
    return c.level == "FAIL" and (c.section.startswith("[2]") or "서버 실행 커밋" in c.message)


def only_commit_check_failed(items: list[CheckLine]) -> bool:
    """실패가 커밋 관련 검사에만 있는가 (응답·문항 쪽 실패는 없음)."""
    fails = [c for c in items if c.level == "FAIL"]
    return bool(fails) and all(is_commit_failure(c) for c in fails)


def scoreboard_row(rows: list[dict], summary: dict) -> dict:
    """공식 순위표와 같은 열 순서 (Composite · Answer · Evidence · Hit@5 · Abstention · False Answer · P95 · 토큰)."""
    off = official_style(rows)
    tokens = sum(((r.get("usage") or {}).get("total_tokens") or 0) for r in rows)
    return {"composite": summary.get("composite_estimate"), "answer": summary.get("answer_accuracy"),
            "evidence": summary.get("evidence_accuracy"), "hit5": summary.get("hit_at_5"),
            "abstention": off["abstention"], "false_answer": off["false_answer"],
            "p95_ms": (summary.get("latency_ms") or {}).get("p95"), "tokens": tokens, "n": len(rows)}


def previous_best(candidates: list[tuple[dict, dict]], run: dict) -> tuple[dict, dict] | None:
    """같은 문항 목록으로 이 실행보다 먼저 돈 실행 중 Composite가 가장 높은 것 (공식 '이전 최고점 대비 Δ'와 같은 뜻).
    candidates = [(run 메타, scoreboard_row)]"""
    same = [(r, sb) for r, sb in candidates if r.get("questions") == run.get("questions")
            and r.get("run_id", "") < run.get("run_id", "") and sb.get("composite") is not None]
    return max(same, key=lambda x: x[1]["composite"]) if same else None


def run_id_from_output(lines: list[str]) -> str | None:
    """run.py가 찍는 '[실행] <run_id>  →  …' 줄에서 run_id."""
    return next((ln.split()[1] for ln in lines if ln.startswith("[실행]") and len(ln.split()) > 1), None)


def load_rehearsals(runs_dir: Path = RUNS_DIR) -> list[dict]:
    """S7 리허설 기록 (최신 먼저). 각 실행 옆 <run_id>.s7.json의 'rehearsal' 항목."""
    out = []
    for p in sorted(runs_dir.glob("*.s7.json"), reverse=True):
        try:
            r = json.loads(p.read_text(encoding="utf-8")).get("rehearsal")
        except (OSError, ValueError):
            continue
        if isinstance(r, dict):
            out.append(r)
    return out


def delta_text(cur: dict, base: dict, base_label: str) -> str:
    """공식 순위표 '이전 최고점 대비 Δ' 열과 같은 모양."""
    parts = []
    if cur.get("composite") is not None and base.get("composite") is not None:
        parts.append(f"Composite {cur['composite'] - base['composite']:+.2f}")
    for key, name in (("answer", "Answer"), ("evidence", "Evidence")):
        if cur.get(key) is not None and base.get(key) is not None:
            d = (cur[key] - base[key]) * 100
            parts.append(f"{name} {'±0.0' if abs(d) < 0.05 else f'{d:+.1f}'}%p")
    if cur.get("p95_ms") is not None and base.get("p95_ms") is not None:
        d = cur["p95_ms"] - base["p95_ms"]
        parts.append(f"P95 {d:+.0f} ms ({'빨라짐' if d < 0 else '느려짐' if d > 0 else '같음'})")
    return " · ".join(parts) + f" (기준: {base_label})"


# ------------------------------------------------------------------ 공식 채점 규칙 · 성적 현황
SCORING_PATH = ROOT / "data" / "official" / "scoring.json"
REFERENCE_PATH = ROOT / "data" / "official" / "reference.json"


def _load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def load_scoring(path: Path = SCORING_PATH) -> dict:
    return _load_json(path, {})


def load_reference(path: Path = REFERENCE_PATH) -> list[dict]:
    data = _load_json(path, [])
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


def stage_for(date: str, scoring: dict | None = None) -> str:
    return ((scoring if scoring is not None else load_scoring()).get("daily") or {}).get("stages", {}).get(date, "")


def daily_representatives(results: list[dict]) -> dict[str, dict]:
    """날짜별 대표 제출: FINALIZED 중 Composite 최고, 같으면 먼저 제출한 것 (공식 3-2절)."""
    out: dict[str, dict] = {}
    for r in sorted(results, key=lambda x: (x.get("date", ""), x.get("submission") or 0)):
        if r.get("status", "FINALIZED") != "FINALIZED" or r.get("composite") is None:
            continue
        cur = out.get(r["date"])
        if cur is None or r["composite"] > cur["composite"]:
            out[r["date"]] = r
    return out


def standing(results: list[dict], scoring: dict) -> dict:
    """지금까지 확보한 성적과 남은 배점 (일별 = 대표 Composite × 0.08, Final × 0.24, 발표 20점)."""
    daily = scoring.get("daily") or {}
    w = float(daily.get("weight", 0.08))
    days = int(daily.get("days", 7))
    reps = daily_representatives(results)
    # 최종 반영점수(토큰 조정 포함)가 기록된 날짜는 그 값을 쓴다 (Day-3부터). 없으면 대표 Composite
    got = {d: round(float(r.get("final_score") if r.get("final_score") is not None else r["composite"]) * w, 4)
           for d, r in reps.items()}
    secured = round(sum(got.values()), 4)
    remaining = round((days - len(got)) * 100 * w + 100 * float((scoring.get("final") or {}).get("weight", 0.24))
                      + float((scoring.get("presentation") or {}).get("max", 20)), 4)
    return {"representatives": reps, "points": got, "secured": secured, "max_possible": round(secured + remaining, 4),
            "remaining": remaining}


# ------------------------------------------------------------------ 문항 세트 (팀원 문항 파일 올려서 바로 테스트)
SETS_DIR = RESULTS_DIR / "scratch" / "sets"  # gitignore: 올린 파일·합친 세트는 이 PC에만
QUESTION_EXAMPLE = [
    {"query_id": "GEN-NK-001", "type": "spec", "question": "MFC-L2805DW의 피크 소비 전력은 얼마입니까?",
     "answerable": True, "key_facts": ["920"],
     "gold_evidence": [{"document_id": "MAN-LASER-CVL2508", "pdf_page": 622}]},
    {"query_id": "GEN-NK-002", "type": "out_of_scope", "question": "DCP-T535DW의 팩스 기능은 어떻게 설정합니까?",
     "answerable": False},
]


def validate_questions(qs: object, official_docs: set[str] | None = None) -> tuple[list[str], list[str]]:
    """올린 문항 파일 검사. (오류, 경고). 오류가 있으면 실행하지 않는다.
    강 님 평가기(run.load_questions · metrics.score_item)가 읽는 키 기준: query_id · question 필수,
    정답형은 gold_evidence(문서·쪽)와 key_facts가 있어야 근거·답변을 채점할 수 있다."""
    errors: list[str] = []
    warns: list[str] = []
    if not isinstance(qs, list) or not qs:
        return ["문항 목록(JSON 배열)이 아니거나 비어 있어요"], []
    seen: set[str] = set()
    docs = official_docs if official_docs is not None else set(official_sources())
    for i, q in enumerate(qs, 1):
        if not isinstance(q, dict):
            errors.append(f"{i}번째: 객체가 아님")
            continue
        qid = q.get("query_id")
        where = qid or f"{i}번째"
        if not qid or not q.get("question"):
            errors.append(f"{where}: query_id · question 필수")
            continue
        if qid in seen:
            errors.append(f"{qid}: query_id 중복")
        seen.add(qid)
        if not isinstance(q.get("answerable", True), bool):
            errors.append(f"{qid}: answerable은 true/false")
        if q.get("answerable", True):
            gold = q.get("gold_evidence") or []
            if not gold:
                warns.append(f"{qid}: gold_evidence 없음 → 근거·Hit@5 채점 불가")
            for g in gold:
                if not isinstance(g, dict) or not isinstance(g.get("pdf_page"), int):
                    errors.append(f"{qid}: gold_evidence는 [{{document_id, pdf_page(정수)}}]")
                elif docs and g.get("document_id") not in docs:
                    errors.append(f"{qid}: 공지에 없는 문서 {g.get('document_id')}")
            if not q.get("key_facts") and not q.get("model_claims"):
                warns.append(f"{qid}: key_facts 없음 → 답변 자동 채점 불가 (미채점)")
    return errors, warns


def merge_sets(paths: list[Path]) -> list[dict]:
    """여러 문항 파일을 하나로 (query_id가 겹치면 앞 파일 우선). 검수에서 뺀 문항(excluded)은 넣지 않는다."""
    out: dict[str, dict] = {}
    for p in paths:
        try:
            for q in json.loads(p.read_text(encoding="utf-8")):
                if not q.get("excluded"):
                    out.setdefault(q["query_id"], q)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return list(out.values())


MIX_PATH = ROOT / "data" / "official" / "question_mix.json"


def load_mix(path: Path = MIX_PATH) -> dict:
    return _load_json(path, {})


def generated_sets(sets_dir: Path = SETS_DIR) -> list[tuple[Path, dict]]:
    """S7 문항 생성기(src.ui.qgen)가 만든 세트 (최신 먼저) + 생성 기록."""
    out = []
    for p in sorted(sets_dir.glob("gen_*.json"), reverse=True):
        if p.name.endswith(".meta.json"):
            continue
        out.append((p, _load_json(p.with_suffix(".meta.json"), {})))
    return out


def gen_label(g: tuple[Path, dict]) -> str:
    """생성 세트 표시 이름: '{이름} · 100문항 · 11/24 13:11' (이름이 없으면 파일 이름)."""
    path, meta = g
    name = meta.get("name") or path.stem.removeprefix("gen_")
    at = (meta.get("created_at") or "")[5:16].replace("-", "/").replace("T", " ")
    n = sum(meta.get("made", {}).values()) if meta.get("made") else ""
    focus = meta.get("focus") or {}
    day = f"{focus.get('label', '')} {focus.get('stage', '')} 기준".strip() if focus else ""
    return " · ".join(str(x) for x in (name, f"{n}문항" if n else "", day if day != "기준" else "", at) if x)


def sample_by_mix(qs: list[dict], mix: dict[str, int], n: int = 30, seed: str = "") -> list[dict]:
    """공식 유형 비율대로 n문항 (question_mix.json의 random30). 유형이 모자라면 나머지에서 채운다.
    같은 seed(날짜)면 같은 문항 → 수정 전후를 같은 시험으로 비교."""
    import random

    if len(qs) <= n:
        return list(qs)
    rng = random.Random(seed)
    total = sum(mix.values()) or 1
    quota = {t: round(n * k / total) for t, k in mix.items()}
    while sum(quota.values()) > n:
        quota[max(quota, key=lambda t: quota[t])] -= 1
    pool = sorted(qs, key=lambda q: q["query_id"])
    picked: list[dict] = []
    for t, k in quota.items():
        cand = [q for q in pool if (q.get("type") or "") == t and q not in picked]
        picked += rng.sample(cand, min(k, len(cand)))
    rest = [q for q in pool if q not in picked]
    picked += rng.sample(rest, min(n - len(picked), len(rest)))
    return sorted(picked, key=lambda q: q["query_id"])


def sample_like_official(qs: list[dict], n: int = 30, seed: str = "") -> list[dict]:
    """공식 평가처럼 n문항 (Day-1 Hidden 30문항). 유형(type)·정보 부족형 비율을 유지하며 고정 seed로 뽑는다.
    같은 날짜 seed면 같은 문항 → 수정 전후를 같은 시험으로 비교할 수 있다."""
    import random

    if len(qs) <= n:
        return list(qs)
    rng = random.Random(seed)
    groups: dict[tuple, list[dict]] = {}
    for q in sorted(qs, key=lambda x: x["query_id"]):
        groups.setdefault((q.get("answerable", True), q.get("type") or ""), []).append(q)
    picked: list[dict] = []
    quota = {k: max(1, round(n * len(v) / len(qs))) for k, v in groups.items()}
    while sum(quota.values()) > n:  # 반올림으로 넘치면 큰 그룹부터 하나씩 줄인다
        k = max(quota, key=lambda x: quota[x])
        quota[k] -= 1
    for k, v in groups.items():
        picked += rng.sample(v, min(quota[k], len(v)))
    rest = [q for q in qs if q not in picked]
    picked += rng.sample(rest, min(n - len(picked), len(rest)))
    return sorted(picked, key=lambda x: x["query_id"])


# ------------------------------------------------------------------ 100점 목표 내부 품질 기준
DEFAULT_TARGETS = [
    {"key": "answer", "label": "Answer Accuracy", "target": 1.0, "dir": "max"},
    {"key": "evidence", "label": "Evidence Accuracy", "target": 1.0, "dir": "max"},
    {"key": "abstention", "label": "Abstention Accuracy", "target": 1.0, "dir": "max"},
    {"key": "false_answer", "label": "False Answer Rate", "target": 0.0, "dir": "min"},
]


def quality_values(rows: list[dict], summary: dict) -> dict:
    """100점 기준표의 값. 공식 순위표에 없는 항목은 우리 평가기 점수에서 계산한다."""
    n = len(rows) or 1
    off = official_style(rows)
    ans = [r for r in rows if r.get("answerable", True)]
    full = [r for r in ans if (r.get("scores") or {}).get("evidence") == 1.0]
    multi = [r for r in ans if r.get("type") in ("model_distinction", "compound")]
    return {
        "answer": summary.get("answer_accuracy"), "evidence": summary.get("evidence_accuracy"),
        "evidence_full": len(full) / len(ans) if ans else None,
        "hit5_chunk": summary.get("hit_at_5_chunk"),
        "model_complete": (sum((r.get("scores") or {}).get("answer") == 1.0 for r in multi) / len(multi)) if multi else None,
        "abstention": off["abstention"], "false_answer": off["false_answer"],
        "http_error": sum(r.get("kind") not in ("ok", "timeout") for r in rows) / n,
        "timeouts": sum(r.get("kind") == "timeout" for r in rows),
        "contract": 1 - sum(bool(r.get("contract_fail")) for r in rows if r.get("kind") == "ok") / n,
    }


def quality_check(rows: list[dict], summary: dict, targets: list[dict] | None = None) -> list[dict]:
    """[{label, target, value, ok, gap_items}] — 목표 미달 항목은 어떤 문항 때문인지 같이 준다."""
    vals = quality_values(rows, summary)
    out = []
    for t in targets or load_mix().get("quality_targets") or DEFAULT_TARGETS:
        v = vals.get(t["key"])
        ok = None if v is None else (v >= t["target"] if t["dir"] == "max" else v <= t["target"])
        out.append({**t, "value": v, "ok": ok, "items": _gap_items(t["key"], rows) if ok is False else []})
    return out


def _gap_items(key: str, rows: list[dict]) -> list[str]:
    def sc(r):
        return r.get("scores") or {}
    ans = [r for r in rows if r.get("answerable", True)]
    pick = {
        "answer": [r for r in rows if sc(r).get("answer") is not None and sc(r)["answer"] < 1],
        "evidence": [r for r in ans if sc(r).get("evidence") is not None and sc(r)["evidence"] < 1],
        "evidence_full": [r for r in ans if sc(r).get("evidence") != 1.0],
        "hit5_chunk": [r for r in ans if sc(r).get("hit5_chunk") is False],
        "model_complete": [r for r in ans if r.get("type") in ("model_distinction", "compound") and sc(r).get("answer") != 1.0],
        "abstention": [r for r in rows if (r.get("answerable", True) and sc(r).get("completed") and sc(r).get("abstained"))
                       or (not r.get("answerable", True) and not (sc(r).get("completed") and sc(r).get("abstained")))],
        "false_answer": [r for r in rows if not r.get("answerable", True) and sc(r).get("completed") and not sc(r).get("abstained")],
        "http_error": [r for r in rows if r.get("kind") not in ("ok", "timeout")],
        "timeouts": [r for r in rows if r.get("kind") == "timeout"],
        "contract": [r for r in rows if r.get("contract_fail")],
    }.get(key, [])
    return [r.get("query_id", "?") for r in pick]


def token_stats(rows: list[dict]) -> dict:
    """우리 API가 usage로 돌려준 토큰: 합계 · 문항당 · 입력/출력 문항당 · 공식처럼 30문항이면 몇 토큰인지."""
    n = len(rows) or 1
    total = sum(((r.get("usage") or {}).get("total_tokens") or 0) for r in rows)
    inp = sum(((r.get("usage") or {}).get("input_tokens") or 0) for r in rows)
    out = sum(((r.get("usage") or {}).get("output_tokens") or 0) for r in rows)
    return {"total": total, "per_q": total / n, "in_per_q": inp / n, "out_per_q": out / n, "per30": total / n * 30,
            "n": len(rows)}


# ------------------------------------------------------------------ 요일별 보기 (상단 요일 선택이 모든 탭에 적용)
def date_key(date: str) -> str:
    """'2026-11-24' → '20261124' (run_id 앞머리와 같은 형식)."""
    return date.replace("-", "")


def run_on_date(run: dict, date: str) -> bool:
    """평가 실행이 그 날짜(KST, run_id 시각)에 돌았는가."""
    return str(run.get("run_id", "")).startswith(date_key(date))


def rehearsal_on_date(rehearsal: dict, date: str) -> bool:
    return str(rehearsal.get("at", "")).startswith(date)


def _run_time(run: dict) -> str:
    """run_id '20261124-171251_…' → '2026-11-24 17:12' (공식 제출 시각과 비교용)."""
    rid = str(run.get("run_id", ""))
    if len(rid) < 13 or rid[8] != "-":
        return ""
    return f"{rid[:4]}-{rid[4:6]}-{rid[6:8]} {rid[9:11]}:{rid[11:13]}"


def hidden_gaps(results: list[dict], runs: list[dict], local_composite, runs_dir: Path = RUNS_DIR) -> list[dict]:
    """공식(Hidden) Composite − 제출 직전 같은 커밋 자체 실행 Composite.

    공식 결과에 'local_rehearsal'(팀이 기록한 자체 점수)이 있으면 그 값을 쓰고 (pull만으로 모두에게 보임),
    없으면 이 PC의 실행 기록 중 같은 날 · 제출 시각 이전 · 서버(또는 작업 폴더) 커밋이 같은 20문항 이상 실행에서 찾는다.
    local_composite(run) → 지금 평가기로 다시 채점한 Composite (0~100) 또는 None.
    """
    out = []
    for r in results:
        official = r.get("composite")
        if official is None:
            continue
        rec = r.get("local_rehearsal") or {}
        if rec.get("composite") is not None:
            out.append({"date": r.get("date"), "submission": r.get("submission"), "official": official,
                        "local": rec["composite"], "gap": round(official - rec["composite"], 2),
                        "source": rec.get("label") or "팀 기록"})
            continue
        commit = r.get("commit")
        if not commit:
            continue
        cutoff = r.get("submitted_at") or "9999"
        cands = [run for run in runs if not run.get("broken") and run_on_date(run, r.get("date", ""))
                 and _run_time(run) <= cutoff and len(run.get("questions") or []) >= 20
                 and any(str(x or "").startswith(commit) or (x and commit.startswith(str(x)))
                         for x in (run_conditions(run, runs_dir).get("server_commit"), run.get("commit")))]
        if not cands:
            continue
        best = max(cands, key=lambda x: x["run_id"])
        local = local_composite(best)
        if local is None:
            continue
        out.append({"date": r.get("date"), "submission": r.get("submission"), "official": official, "local": local,
                    "gap": round(official - local, 2), "source": run_label(best, runs_dir)})
    return out
