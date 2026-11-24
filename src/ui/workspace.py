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
    return DateProfile(date, n.get("label") if confirmed and n.get("label") else _label(date), confirmed,
                       n.get("dataset", "?"), tuple(docs), (), usage, usage and "cache_hit" in fields, note,
                       sources=docs, notice_file=n.get("_file", ""), submission=n.get("submission", ""))


def build_profiles(notices: dict[str, dict]) -> tuple[DateProfile, ...]:
    """대회 기간 날짜마다 프로필. 공지 파일이 있으면 확인된 규칙, 없으면 직전 공지를 임시 적용(confirmed=False)."""
    out, latest = [], None
    for date in sorted(set(COMPETITION_DATES) | set(notices)):
        n = notices.get(date)
        if n and "_error" not in n:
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
    if qs and all(q.startswith("DEV-") for q in qs):
        return f"DEV{len(qs)}"
    if qs and all(q.startswith("SPEC-") for q in qs):
        return f"자체{len(qs)}"
    return f"기타{len(qs)}"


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
