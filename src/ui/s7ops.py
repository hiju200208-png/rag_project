"""S7 운영 데이터 로직 (Streamlit 비의존).

평가 날짜 · 출제 프로필 · 평가 대상 서버 · 문항 세트를 서로 독립된 개념으로 다룬다.

- 날짜별 공지:      data/notices/<날짜>.json   (규칙 값 · 허용 자료)
- 날짜별 운영 계획:  data/ops/plans/<날짜>.json  (요구사항 비교 · Git 판정 · 해결 방안 · 업무 · 추천 구성)
- 출제 프로필:       data/ops/question_profiles.json
- 문서 등록부:       data/ops/documents.json
- 일차별 공식 성적:  data/official/daily_scores.json (+ 회차별 results.json)

새 공지·성적·자료는 위 파일만 추가·수정하면 화면이 따라온다 (UI 코드 수정 불필요).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.common.config import RESULTS_DIR, ROOT

KST = timezone(timedelta(hours=9))
NOTICES_DIR = ROOT / "data" / "notices"
OPS_DIR = ROOT / "data" / "ops"
PLANS_DIR = OPS_DIR / "plans"
PROFILES_PATH = OPS_DIR / "question_profiles.json"
DOCUMENTS_PATH = OPS_DIR / "documents.json"
PRICING_PATH = OPS_DIR / "pricing.json"
DAILY_SCORES_PATH = ROOT / "data" / "official" / "daily_scores.json"
SNAPSHOT_DIR = RESULTS_DIR / "scratch" / "snapshots"  # gitignore: 문항은 PDF 파생 데이터
LOCK_PATH = RESULTS_DIR / "scratch" / "s7_run.lock"

CHANGE_KINDS = ("유지", "신규", "강화", "완화", "변경", "삭제", "미확인")
GIT_STATES = ("기존 기능으로 충족", "구현되었으나 검증 필요", "부분 구현", "미구현", "개선 필요", "기존 기능과 충돌", "확인 불가")
NOTICE_STATUS = {"official": "공식 공지", "reference": "참고 정리 · 원문 확인 필요", "draft": "초안 · 미확정",
                 "test": "테스트용 (공식 아님)"}


def _load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default


def _dump(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ------------------------------------------------------------------ 공지 · 허용 자료
def notice(date: str, notices_dir: Path = NOTICES_DIR) -> dict:
    return _load(notices_dir / f"{date}.json", {})


def notice_dates(notices_dir: Path = NOTICES_DIR) -> list[str]:
    return sorted(p.stem for p in notices_dir.glob("????-??-??.json"))


def allowed_documents(date: str, notices_dir: Path = NOTICES_DIR) -> list[str]:
    """그 날짜 평가에 허용된 문서 ID. 그 날짜 공지가 없으면 직전 공지 (이전 날짜 범위는 바꾸지 않음)."""
    for d in reversed([x for x in notice_dates(notices_dir) if x <= date]):
        docs = notice(d, notices_dir).get("documents")
        if docs:
            return list(docs)  # dict(문서 ID → 값) 또는 list 둘 다
    return []


def notice_status(n: dict) -> str:
    return n.get("notice_status") or ("official" if n else "draft")


def previous_date(date: str, dates: list[str]) -> str | None:
    older = [d for d in dates if d < date]
    return older[-1] if older else None


# ------------------------------------------------------------------ 날짜별 운영 계획
def plan(date: str, plans_dir: Path = PLANS_DIR) -> dict:
    return _load(plans_dir / f"{date}.json", {})


def compare_requirements(prev: dict, cur: dict) -> list[dict]:
    """이전 일차 계획과 오늘 계획의 요구사항 비교.
    오늘 계획에 change가 적혀 있으면 그 값을 우선 (사람이 분석한 판정), 없으면 key로 자동 판정."""
    before = {r["key"]: r for r in prev.get("requirements") or []}
    out = []
    for r in cur.get("requirements") or []:
        auto = "유지" if r["key"] in before else "신규"
        out.append({**r, "change": r.get("change") or auto, "before": (before.get(r["key"]) or {}).get("text")})
    cur_keys = {r["key"] for r in cur.get("requirements") or []}
    for k, r in before.items():
        if k not in cur_keys:
            out.append({**r, "change": "삭제", "before": r.get("text"), "git_status": "확인 불가"})
    return out


def compare_documents(prev_docs: list[str], cur_docs: list[str]) -> dict[str, list[str]]:
    return {"추가": [d for d in cur_docs if d not in prev_docs], "제외": [d for d in prev_docs if d not in cur_docs],
            "유지": [d for d in cur_docs if d in prev_docs]}


def new_day_draft(date: str, from_date: str, *, test: bool = False, notices_dir: Path = NOTICES_DIR,
                  plans_dir: Path = PLANS_DIR) -> tuple[Path, Path]:
    """새 날짜 공지·계획 초안 (직전 공지를 복사하고 미확정 표시). 이미 있으면 덮지 않는다."""
    n_path, p_path = notices_dir / f"{date}.json", plans_dir / f"{date}.json"
    if n_path.exists() or p_path.exists():
        raise FileExistsError(f"{date} 공지 또는 계획 파일이 이미 있어요")
    base = notice(from_date, notices_dir)
    status = "test" if test else "draft"
    _dump(n_path, {**base, "date": date, "label": "테스트" if test else "", "notice_status": status,
                   "notice_status_note": f"{from_date} 공지를 복사한 초안 — 새 공지 원문으로 값을 고쳐야 함",
                   "source": "초안", "notes": [], "question_focus": {}})
    prev_plan = plan(from_date, plans_dir)
    reqs = [{**r, "change": "미확인", "git_status": "확인 불가", "evidence": []} for r in prev_plan.get("requirements") or []]
    _dump(p_path, {"date": date, "stage": "", "status": "초안" + (" (테스트)" if test else ""), "requirements": reqs,
                   "strategies": [], "tasks": [], "recommended_mix": prev_plan.get("recommended_mix") or {},
                   "next_actions": ["공지 원문 분석 → requirements change·git_status 갱신"]})
    return n_path, p_path


# ------------------------------------------------------------------ 문서 등록부
def documents(path: Path = DOCUMENTS_PATH) -> list[dict]:
    return (_load(path, {}) or {}).get("documents") or []


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def register_document(entry: dict, path: Path = DOCUMENTS_PATH) -> None:
    """신규 자료 등록 (같은 ID가 있으면 거부 — 기존 등록 정보를 덮지 않는다)."""
    need = ("document_id", "file", "pages", "sha256", "added", "eval_from")
    missing = [k for k in need if not entry.get(k)]
    if missing:
        raise ValueError(f"필수 값 없음: {missing}")
    data = _load(path, {"documents": []})
    if any(d["document_id"] == entry["document_id"] for d in data["documents"]):
        raise ValueError(f"이미 등록된 문서: {entry['document_id']}")
    if any(d.get("sha256") == entry["sha256"] for d in data["documents"]):
        raise ValueError("같은 SHA-256 파일이 다른 ID로 이미 등록돼 있어요 (중복 자료)")
    data["documents"].append({"allowed": True, "parse_status": "미처리", "index_status": "미색인", **entry})
    _dump(path, data)


# ------------------------------------------------------------------ 출제 프로필 · 비율
def load_profiles(path: Path = PROFILES_PATH) -> dict:
    return _load(path, {})


def plan_counts(n: int, weights: dict[str, float]) -> dict[str, int]:
    """비율을 n문항으로 환산 (최대 나머지 방식). 합이 정확히 n, 비율 0(또는 미선택)인 키는 0."""
    w = {k: float(v) for k, v in weights.items() if v and float(v) > 0}
    total = sum(w.values())
    if n <= 0 or not total:
        return {k: 0 for k in weights}
    raw = {k: n * v / total for k, v in w.items()}
    out = {k: int(x) for k, x in raw.items()}
    rest = n - sum(out.values())
    for k in sorted(raw, key=lambda k: (-(raw[k] - out[k]), -w[k], k))[:rest]:
        out[k] += 1
    return {k: out.get(k, 0) for k in weights}


def profile_targets(name: str, n: int, profiles: dict | None = None, *, reasoning_only: bool = False,
                    include: list[str] | None = None, exclude: list[str] | None = None,
                    custom: dict[str, float] | None = None) -> dict[str, int]:
    """한 프로필의 세부 유형별 문항 수. REASONING의 'regression'은 회귀(기존 유형) 몫.
    reasoning_only면 regression을 0으로 두고 나머지로 재배분. include/exclude/custom으로 사용자 지정."""
    profiles = profiles or load_profiles()
    p = (profiles.get("profiles") or {})[name]
    weights = dict(custom if custom is not None else p.get("counts") or {})
    if reasoning_only:
        weights.pop("regression", None)
    if include is not None:
        weights = {k: v for k, v in weights.items() if k in include}
    for k in exclude or []:
        weights.pop(k, None)
    return {k: v for k, v in plan_counts(n, weights).items() if v}


def mix_targets(n: int, profile_weights: dict[str, float], profiles: dict | None = None,
                reasoning_only: bool = False) -> dict[str, dict[str, int]]:
    """복수 일차 혼합: 프로필 비율 → 프로필별 문항 수 → 프로필 안 세부 유형 수. 총합 정확히 n."""
    profiles = profiles or load_profiles()
    per = plan_counts(n, profile_weights)
    others = any(k for name, k in per.items() if name != "REASONING")
    # 다른 일차 프로필을 함께 고르면 그 프로필이 회귀 몫이므로 REASONING 안의 회귀(regression)는 뺀다
    return {name: profile_targets(name, k, profiles, reasoning_only=name == "REASONING" and (reasoning_only or others))
            for name, k in per.items() if k}


def recommended_mix(date: str, plans_dir: Path = PLANS_DIR) -> dict[str, float]:
    return dict(plan(date, plans_dir).get("recommended_mix") or {})


def weakness_mix(findings: list[dict], profiles: dict | None = None) -> dict[str, float]:
    """실패 원인(결과 분석)에서 취약 역량 비율. findings = [{type, reasoning_types, ok}] 실패만 센다.
    공식 문항을 복제하지 않고 '유형 분포'만 쓴다."""
    profiles = profiles or load_profiles()
    rtypes = set(profiles.get("reasoning_types") or {})
    count: dict[str, float] = {}
    for f in findings:
        if f.get("ok"):
            continue
        keys = [r for r in f.get("reasoning_types") or [] if r in rtypes] or [f.get("type") or "?"]
        for k in keys:
            count[k] = count.get(k, 0) + 1 / len(keys)
    return count


# ------------------------------------------------------------------ 문항 검사 · 스냅샷
def preflight_questions(qs: list[dict], allowed_docs: list[str]) -> tuple[list[str], list[str]]:
    """실행 전 문항 검사 (오류가 있으면 실행하지 않는다)."""
    errors, warns = [], []
    if not qs:
        return ["선택된 문항이 없어요"], []
    ids = [q.get("query_id") for q in qs]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        errors.append(f"query_id 중복: {dup[:5]}")
    allowed = set(allowed_docs)
    out_scope = sorted({(q.get("query_id"), e.get("document_id")) for q in qs for e in q.get("gold_evidence") or []
                        if allowed and e.get("document_id") not in allowed})
    if out_scope:
        errors.append(f"평가 날짜 허용 자료 밖 근거 {len(out_scope)}건: " + ", ".join(f"{a}→{b}" for a, b in out_scope[:5]))
    no_q = [q.get("query_id") for q in qs if not str(q.get("question") or "").strip()]
    if no_q:
        errors.append(f"질문 없음: {no_q[:5]}")
    unreviewed = [q["query_id"] for q in qs if q.get("review_status") in ("draft", "needs_review")]
    if unreviewed:
        warns.append(f"검수 안 된 문항 {len(unreviewed)}개 (draft·needs_review)")
    excluded = [q["query_id"] for q in qs if q.get("excluded") or q.get("review_status") == "rejected"]
    if excluded:
        errors.append(f"검수에서 제외한 문항 {len(excluded)}개가 들어 있음")
    return errors, warns


def questions_sha(qs: list[dict]) -> str:
    return hashlib.sha256(json.dumps(qs, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def snapshot_questions(qs: list[dict], meta: dict, out_dir: Path = SNAPSHOT_DIR) -> tuple[Path, dict]:
    """실행별 불변 문항 스냅샷. 선택한 문항 그대로(순서 포함) 저장하고 다시 쓰지 않는다."""
    out_dir.mkdir(parents=True, exist_ok=True)
    sha = questions_sha(qs)
    sid = f"{datetime.now(KST).strftime('%Y%m%d-%H%M%S')}_{sha[:8]}"
    path = out_dir / f"{sid}.json"
    path.write_text(json.dumps(qs, ensure_ascii=False, indent=1), encoding="utf-8")
    info = {"snapshot_id": sid, "file": path.relative_to(ROOT).as_posix() if ROOT in path.parents else str(path),
            "sha256": sha, "file_sha256": sha256_file(path), "n": len(qs), "query_ids": [q["query_id"] for q in qs],
            "created_at": datetime.now(KST).isoformat(timespec="seconds"), **meta}
    path.with_suffix(".manifest.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o444)  # 읽기 전용 (재시험 때 원본이 바뀌지 않게)
    except OSError:
        pass
    return path, info


def list_snapshots(out_dir: Path = SNAPSHOT_DIR) -> list[dict]:
    out = []
    for p in sorted(out_dir.glob("*.manifest.json"), reverse=True) if out_dir.exists() else []:
        m = _load(p, None)
        if m:
            m["_path"] = str(p.with_name(p.name.replace(".manifest.json", ".json")))
            out.append(m)
    return out


def verify_snapshot(path: Path, info: dict) -> bool:
    try:
        return sha256_file(path) == info.get("file_sha256")
    except OSError:
        return False


def run_matches_snapshot(run_question_ids: list[str], snapshot_ids: list[str]) -> tuple[bool, str]:
    """실제 호출 문항 = 선택 문항인지 (개수·ID 집합)."""
    a, b = list(run_question_ids or []), list(snapshot_ids or [])
    if sorted(a) == sorted(b):
        return True, f"선택 {len(b)}문항 = 호출 {len(a)}문항"
    extra, miss = sorted(set(a) - set(b)), sorted(set(b) - set(a))
    return False, f"불일치: 선택 {len(b)} · 호출 {len(a)} · 추가 {extra[:5]} · 누락 {miss[:5]}"


# ------------------------------------------------------------------ 실행 잠금 (중복 호출 방지)
def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        if os.name == "nt":
            import ctypes

            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            code = ctypes.c_ulong()
            ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(h)
            return code.value == 259  # STILL_ACTIVE
        os.kill(pid, 0)
        return True
    except (OSError, AttributeError):
        return False


def lock_status(path: Path = LOCK_PATH) -> dict | None:
    """진행 중인 실행 (없거나 실행한 프로세스가 끝났으면 None)."""
    info = _load(path, None)
    if not info:
        return None
    if not _alive(int(info.get("pid") or 0)):
        return None
    return info


def acquire_lock(label: str, path: Path = LOCK_PATH, pid: int | None = None) -> bool:
    if lock_status(path):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    _dump(path, {"pid": pid or os.getpid(), "label": label, "started": datetime.now(KST).isoformat(timespec="seconds")})
    return True


def release_lock(path: Path = LOCK_PATH) -> None:
    try:
        path.unlink()
    except OSError:
        pass


# ------------------------------------------------------------------ 결과 분석: 지표 · 비용 · 오류 분류
def latency_stats(rows: list[dict]) -> dict:
    xs = sorted(float(r["latency_ms"]) for r in rows if r.get("latency_ms") is not None)
    if not xs:
        return {"p50": None, "p95": None, "avg": None}

    def pct(p):
        i = max(0, min(len(xs) - 1, round(p * (len(xs) - 1))))
        return xs[i]
    return {"p50": pct(0.5), "p95": pct(0.95), "avg": sum(xs) / len(xs)}


def pricing(path: Path = PRICING_PATH) -> dict:
    return _load(path, {})


def run_cost(rows: list[dict], model: str | None, price: dict | None = None) -> dict:
    """토큰 × 단가. 단가가 등록되지 않았으면 None (0으로 표시하지 않는다)."""
    price = price if price is not None else pricing()
    unit = ((price.get("models") or {}).get(model or "") or {})
    tin = sum(((r.get("usage") or {}).get("input_tokens") or 0) for r in rows)
    tout = sum(((r.get("usage") or {}).get("output_tokens") or 0) for r in rows)
    pin, pout = unit.get("input_per_1m"), unit.get("output_per_1m")
    if pin is None or pout is None:
        return {"input_tokens": tin, "output_tokens": tout, "cost": None, "per_question": None, "currency": None}
    cost = tin / 1e6 * pin + tout / 1e6 * pout
    return {"input_tokens": tin, "output_tokens": tout, "cost": cost, "per_question": cost / len(rows) if rows else None,
            "currency": price.get("currency", "USD")}


def _official_style(rows: list[dict]) -> dict:
    from src.ui.workspace import official_style

    return official_style(rows)


def run_metrics(rows: list[dict], summary: dict) -> dict:
    """결과 분석 지표. 공식 지표와 내부 진단 지표를 나눠 돌려준다. 계산할 수 없으면 None."""
    n = len(rows)
    ok = [r for r in rows if r.get("kind") in (None, "ok") and (not r.get("http_status") or r["http_status"] == 200)]
    timeouts = [r for r in rows if r.get("kind") == "timeout"]
    ans = [r for r in rows if r.get("answerable", True)]
    group_full = [r for r in ans if r.get("_groups_total")]
    lat = latency_stats(rows)
    tot = [((r.get("usage") or {}).get("total_tokens")) for r in rows]
    return {
        "official": {"answer": summary.get("answer_accuracy"), "evidence": summary.get("evidence_accuracy"),
                     "composite": summary.get("composite_estimate")},
        "internal": {
            "hit5": summary.get("hit_at_5"), "abstention": _official_style(rows)["abstention"],
            "false_answer": _official_style(rows)["false_answer"],
            "p50_ms": lat["p50"], "p95_ms": lat["p95"], "avg_ms": lat["avg"],
            "success_rate": len(ok) / n if n else None, "timeout_rate": len(timeouts) / n if n else None,
            "input_tokens": sum(((r.get("usage") or {}).get("input_tokens") or 0) for r in rows) if n else None,
            "output_tokens": sum(((r.get("usage") or {}).get("output_tokens") or 0) for r in rows) if n else None,
            "total_tokens": sum(t or 0 for t in tot) if any(t is not None for t in tot) else None,
            "evidence_groups_full": (sum(r["_groups_hit"] == r["_groups_total"] for r in group_full) / len(group_full))
            if group_full else None,
        },
    }


def evidence_group_hits(row: dict, question: dict | None) -> tuple[int, int]:
    """필수 근거 그룹 충족 수 (그룹 안 근거 하나라도 인용되면 충족). 그룹이 없으면 (0, 0)."""
    groups = (question or {}).get("evidence_groups") or []
    cited = {(e.get("document_id"), e.get("pdf_page")) for e in row.get("evidence") or []}
    hit = 0
    for g in groups:
        pages = {(e.get("document_id"), e.get("pdf_page")) for e in g.get("evidence") or [g]}
        if pages & cited:
            hit += 1
    return hit, len(groups)


# 오류 분류: (이름, 자동 판별 가능?, 연관 담당 영역)
FAILURE_TAXONOMY = {
    "데이터 누락": (False, "희주"), "모델 메타데이터 오류": (False, "희주"), "표 행·열 손실": (False, "희주"),
    "각주 연결 오류": (False, "희주"), "검색 실패": (True, "나경"), "재정렬 실패": (False, "나경"),
    "필수 근거 누락": (True, "나경"), "Context Packing 탈락": (False, "나경"), "모델별 값 교환": (False, "지나"),
    "단위 오류": (False, "지나"), "산술 오류": (False, "지나"), "조건 판단 오류": (False, "지나"), "결론 오류": (False, "지나"),
    "부분 답변": (True, "지나"), "부당 거부": (True, "지나"), "근거 없는 단정": (True, "지나"), "잘못된 인용": (True, "지나"),
    "API 오류": (True, "희주"), "타임아웃": (True, "희주"),
}


def classify_failure(row: dict, question: dict | None) -> list[tuple[str, bool]]:
    """자동으로 판별 가능한 실패 상태 [(분류, 확정 여부)]. 사람 검토가 필요한 원인은 '후보'(False)로만 단다.
    개인 책임을 단정하지 않는다 — 담당 영역은 '우선 확인' 용도."""
    q = question or {}
    sc = row.get("scores") or {}
    out: list[tuple[str, bool]] = []
    if row.get("kind") == "timeout":
        return [("타임아웃", True)]
    if row.get("kind") not in (None, "ok") or (row.get("http_status") and row["http_status"] != 200):
        return [("API 오류", True)]
    answerable = row.get("answerable", q.get("answerable", True))
    if not answerable:
        return [] if row.get("abstained") else [("근거 없는 단정", True)]
    if row.get("abstained"):
        out.append(("부당 거부", True))
    hit, total = evidence_group_hits(row, q)
    if total and hit < total:
        out.append(("필수 근거 누락", True))
    if sc.get("hit5") is False or sc.get("hit5_chunk") is False:
        out.append(("검색 실패", True))
    ans = sc.get("answer")
    if ans is not None and 0 < ans < 1:
        out.append(("부분 답변", True))
    if not row.get("abstained") and sc.get("evidence") == 0.0:
        out.append(("잘못된 인용", True))
    if ans == 0 and not row.get("abstained"):
        rts = set(q.get("reasoning_types") or [])
        if "numerical" in rts:
            out.append(("산술 오류", False))
        if rts & {"conditional", "exception", "constraint", "false_premise"}:
            out.append(("조건 판단 오류", False))
        if q.get("expected_conclusion"):
            out.append(("결론 오류", False))
        if len({c.get("model") for c in q.get("required_claims") or [] if c.get("model")}) >= 2:
            out.append(("모델별 값 교환", False))
    return out


# ------------------------------------------------------------------ 공식 성적
def daily_scores(path: Path = DAILY_SCORES_PATH) -> list[dict]:
    return (_load(path, {}) or {}).get("days") or []


def score_summary(days: list[dict], weight: float = 0.08) -> dict:
    """확정 최종 점수만으로 평균·누적 확보 배점 (미확인 날짜는 계산에서 뺀다)."""
    done = [d for d in days if d.get("final_score") is not None]
    finals = [float(d["final_score"]) for d in done]
    best = max(done, key=lambda d: d["final_score"]) if done else None
    return {"n": len(done), "avg": sum(finals) / len(finals) if finals else None,
            "secured": round(sum(finals) * weight, 4) if finals else 0.0, "best": best,
            "pending": [d["date"] for d in days if d.get("final_score") is None]}


def add_submission(date: str, record: dict, path: Path | None = None) -> None:
    """회차별 공식 결과 추가 (results.json). 같은 날짜·회차가 있으면 거부 — 정정은 correct_score로."""
    from src.ui.workspace import OFFICIAL_RESULTS_PATH

    path = path or OFFICIAL_RESULTS_PATH
    rows = _load(path, [])
    if any(r.get("date") == date and r.get("submission") == record.get("submission") for r in rows):
        raise ValueError(f"{date} {record.get('submission')}차는 이미 기록돼 있어요 (정정은 correct_score)")
    rows.append({"date": date, "status": "FINALIZED", **record})
    _dump(path, rows)


def correct_score(date: str, field_name: str, after, reason: str, source: str, path: Path = DAILY_SCORES_PATH) -> dict:
    """정정 공지 반영: 그 날짜·그 항목만 바꾸고 정정 전·후를 corrections에 남긴다."""
    data = _load(path, {"days": []})
    day = next((d for d in data["days"] if d["date"] == date), None)
    if day is None:
        raise ValueError(f"{date} 성적 기록이 없어요")
    entry = {"field": field_name, "before": day.get(field_name), "after": after, "reason": reason, "source": source,
             "recorded": datetime.now(KST).strftime("%Y-%m-%d")}
    day[field_name] = after
    day.setdefault("corrections", []).append(entry)
    _dump(path, data)
    return entry


def rule_for(date: str, scoring: dict) -> dict:
    """그 날짜에 적용되는 채점 규칙 버전 (from 날짜 기준, 미래 규칙으로 과거를 재계산하지 않음)."""
    rules = sorted(scoring.get("rule_versions") or [], key=lambda r: r["from"])
    cur = {}
    for r in rules:
        if r["from"] <= date:
            cur = r
    return cur


# ------------------------------------------------------------------ 업무
@dataclass
class DayTask:
    id: str
    owner: str
    title: str
    priority: str = ""
    state: str = ""
    raw: dict = field(default_factory=dict)


def day_tasks(date: str, plans_dir: Path = PLANS_DIR) -> list[DayTask]:
    return [DayTask(t["id"], t.get("owner", ""), t.get("title", ""), t.get("priority", ""), t.get("state", ""), t)
            for t in plan(date, plans_dir).get("tasks") or []]


def task_links(tasks: list[DayTask], person: str) -> dict[str, list[tuple[DayTask, DayTask]]]:
    """선택한 사람 업무의 선행·공동·후속 (양방향)."""
    by_id = {t.id: t for t in tasks}
    out: dict[str, list[tuple[DayTask, DayTask]]] = {"선행": [], "공동": [], "후속": []}
    seen = set()

    def add(rel, mine, other):
        if (rel, mine.id, other.id) not in seen:
            seen.add((rel, mine.id, other.id))
            out[rel].append((mine, other))
    inv = {"depends_on": ("선행", "후속"), "co": ("공동", "공동"), "followups": ("후속", "선행")}
    for t in tasks:
        for key, (rel, back) in inv.items():
            for oid in t.raw.get(key) or []:
                o = by_id.get(oid)
                if not o:
                    continue
                if t.owner == person and o.owner != person:
                    add(rel, t, o)
                elif o.owner == person and t.owner != person:
                    add(back, o, t)
    return out


def parallel_groups(tasks: list[DayTask]) -> dict[str, list[str]]:
    """선행 작업이 없는 업무 = 지금 바로 병렬 가능, 나머지 = 선행 결과 대기."""
    ids = {t.id for t in tasks}
    now = [t.id for t in tasks if not [d for d in t.raw.get("depends_on") or [] if d in ids]]
    return {"바로 시작 (병렬 가능)": now, "선행 결과 대기": [t.id for t in tasks if t.id not in now]}


def slug(s: str) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣_-]+", "-", s or "").strip("-")[:40]


def day5_candidate_preflight(path: Path, *, expected_manifest_sha256: str, allowed_docs: list[str]) -> dict:
    """S7 read-only candidate diagnostic; never authorizes actual API evaluation."""
    from src.ops.day5_candidate_runtime import verify_isolated_index
    try:
        m=verify_isolated_index(path,expected_manifest_sha256=expected_manifest_sha256)
        if not allowed_docs or set(m["source_hashes"])!=set(allowed_docs):
            return {"state":"blocked","reason":"allowed_document_set_mismatch","may_invoke":False}
        return {"state":"candidate_verified","reason":"actual_runtime_and_team_approval_required",
                "git_sha":m["git_sha"],"corpus_fingerprint":m["corpus_fingerprint"],
                "may_invoke":False}
    except (OSError,ValueError,RuntimeError,KeyError,TypeError) as exc:
        return {"state":"blocked","reason":type(exc).__name__,"may_invoke":False}
