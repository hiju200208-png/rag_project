"""공개 DEV 문항을 /agent/invoke로 HTTP 호출해 지표를 계산한다 (Runner와 같은 조건).

사용:
  python -m src.evaluation.run --endpoint http://127.0.0.1:8000 --config B_hybrid
  python -m src.evaluation.run --endpoint https://<고정주소>.ngrok-free.app --config C_rerank --llm gpt-6-luna
  python -m src.evaluation.run --endpoint ... --only Q001,Q003     # 일부 문항만
  python -m src.evaluation.run --rescore results/eval_runs/<run_id>.jsonl   # questions.json 고친 뒤 다시 채점

남기는 것 (실패·타임아웃도 지우지 않음):
  results/eval_runs/<run_id>.jsonl          한 줄 = 한 문항 (응답 원본 + 계약 검사 + 점수)
  results/eval_runs/<run_id>.summary.json   지표 요약
  results/quality_scores.csv                실행마다 줄 추가
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.common.config import QUESTIONS_PATH, RESULTS_DIR
from src.evaluation import contract, metrics
from src.evaluation.runner_client import get_health, invoke

RUNS_DIR = RESULTS_DIR / "eval_runs"
SCORES_CSV = RESULTS_DIR / "quality_scores.csv"
KST = timezone(timedelta(hours=9))
CSV_COLUMNS = ["run_id", "query_id", "config", "answer", "evidence", "hit5", "abstain_ok", "latency_ms", "cost"]
REQUIRED_KEYS = {"query_id", "question"}
HEALTH_TIMEOUT_S = 10.0  # Runner의 /health 제한과 같게


# ------------------------------------------------------------------ 입력
def load_questions(path: Path, only: set[str] | None = None) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        qs = json.load(f)
    if not isinstance(qs, list) or not qs:
        sys.exit(f"[실패] {path}에 문항이 없습니다. 공개 DEV 문항을 먼저 넣어 주세요 (data/questions.example.json 참고).")
    seen = set()
    for q in qs:
        missing = REQUIRED_KEYS - q.keys() if isinstance(q, dict) else REQUIRED_KEYS
        if missing:
            sys.exit(f"[실패] 필수 문항 키 없음 {sorted(missing)}")
        if any(not isinstance(q[key], str) or not q[key].strip() for key in REQUIRED_KEYS):
            sys.exit("[실패] 문항 ID 또는 질문이 비어 있습니다")
        if q["query_id"] in seen:
            sys.exit(f"[실패] 중복 문항 ID: {q['query_id']}")
        seen.add(q["query_id"])
        if q.get("answerable", True) and not q.get("gold_evidence"):
            print(f"[경고] {q['query_id']}: 정답형인데 gold_evidence가 없어 근거·Hit@5를 채점할 수 없습니다")
    if only:
        if only - seen:
            sys.exit(f"[실패] 없는 문항 ID: {sorted(only - seen)}")
        qs = [q for q in qs if q["query_id"] in only]
    return qs


def git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                              timeout=5, check=True).stdout.strip()
    except Exception:  # noqa: BLE001 - git 없는 환경에서도 평가는 돈다
        return None


def file_sha256(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def server_commit(endpoint: str) -> str | None:
    """서버 /health의 commit. 응답이 없거나 commit이 없으면 None (평가는 계속한다)."""
    status, body, _ = get_health(endpoint, HEALTH_TIMEOUT_S)
    if status != 200 or not isinstance(body, dict):
        return None
    commit = body.get("commit")
    return str(commit) if commit else None


def verify_server_runtime(endpoint: str, config: str, llm: str | None) -> dict | None:
    status, body, _ = get_health(endpoint, HEALTH_TIMEOUT_S, manifest=True)
    manifest = body.get("runtime_manifest") if status == 200 and isinstance(body, dict) else None
    if (not isinstance(manifest, dict) or manifest.get("version") != 1
            or manifest.get("issues") != [] or manifest.get("tracked_dirty") is not False
            or manifest.get("retrieval_config") != config
            or not _same_commit(manifest.get("git_sha"), body.get("commit"))):
        return None
    settings = manifest.get("settings")
    if not isinstance(settings, dict) or llm and llm != settings.get("model"):
        return None
    if not all(manifest.get(key) for key in ("corpus_fingerprint", "corpus_count", "evidence_fingerprint",
                                              "index_fingerprint", "pdf_sha256")):
        return None
    return manifest


def _same_commit(a: str | None, b: str | None) -> bool:
    """짧은 SHA(7자리)와 긴 SHA를 앞자리로 비교한다."""
    if not a or not b:
        return False
    n = min(len(a), len(b))
    return a[:n].lower() == b[:n].lower()


def commit_condition_notes(local: str | None, start: str | None, end: str | None) -> list[str]:
    """평가 조건 경고: 서버 commit을 못 읽음 / 평가 도중 바뀜 / 작업 폴더 commit과 다름."""
    notes = []
    if start is None or end is None:
        missing = [name for name, v in (("시작", start), ("끝", end)) if v is None]
        notes.append(f"서버 /health commit 확인 실패({'·'.join(missing)}) - 어떤 코드로 평가했는지 보장 못 함")
    if start and end and not _same_commit(start, end):
        notes.append(f"평가 도중 서버 commit이 바뀜 ({start} → {end}) - 결과를 한 코드 기준으로 볼 수 없음")
    server = start or end
    if server and local and not _same_commit(server, local):
        notes.append(f"작업 폴더 commit({local})과 서버 commit({server})이 다름 - 서버에 배포된 코드 기준 결과")
    return notes


def make_run_id(config: str, llm: str | None, note: str | None) -> str:
    parts = [datetime.now(KST).strftime("%Y%m%d-%H%M%S"), config, llm or "llm-unknown"]
    if note:
        parts.append(note)
    return "_".join(p.replace(" ", "-").replace("/", "-") for p in parts)


# ------------------------------------------------------------------ 실행
def run_one(endpoint: str, q: dict, run_id: str, config: str, *, document_profile: str = "v2") -> dict:
    out = invoke(endpoint, q["question"], request_id=f"{run_id}:{q['query_id']}")
    body = out.body or {}
    issues = contract.validate(body, out.headers, document_profile=document_profile) if out.ok else []
    return {
        "run_id": run_id, "config": config, "query_id": q["query_id"], "type": q.get("type"),
        "question": q["question"], "answerable": q.get("answerable", True),
        "kind": out.kind, "http_status": out.http_status, "attempts": out.attempts,
        "latency_ms": out.latency_ms, "size_bytes": out.size_bytes, "error": out.error,
        "contract_issues": issues, "contract_fail": contract.has_fail(issues), "document_profile": document_profile,
        "answer": body.get("answer"), "abstained": body.get("abstained", False),
        "evidence": body.get("evidence"), "retrieved_chunk_ids": body.get("retrieved_chunk_ids"),
        "usage": body.get("usage"),
    }


def attach_scores(rows: list[dict], questions: dict[str, dict], *, document_profile: str | None = None) -> None:
    ids = [r.get("query_id") for r in rows]
    if any(not isinstance(qid, str) or qid not in questions for qid in ids):
        raise ValueError("log contains a missing or unknown query_id")
    if len(set(ids)) != len(ids):
        raise ValueError("log contains duplicate query_id values")
    for r in rows:
        question = questions[r["query_id"]]
        if document_profile and document_profile != r.get("document_profile", "v2"):
            # 원본 헤더는 로그에 없다. 인용 항목만 다시 검사하고 다른 계약 실패는 보존한다.
            if r.get("kind") == "ok" and isinstance(r.get("evidence"), list):
                old = r.get("contract_issues", [])
                if r.get("contract_fail") and not contract.has_fail(old):
                    raise ValueError(f"{r['query_id']}: cannot revalidate a contract failure without its reason")
                issues = [(level, msg) for level, msg in old if not msg.startswith("evidence[")]
                issues.extend(contract.citation_issues(r["evidence"], document_profile))
                r.update(contract_issues=issues, contract_fail=contract.has_fail(issues))
            r["document_profile"] = document_profile
        r["answerable"] = question.get("answerable", True)
        r["scores"] = metrics.score_item(question, r)


def _line(r: dict) -> str:
    s = r["scores"]
    if r["kind"] != "ok":
        status = f"[실패:{r['kind']}] {r['error']}"
    elif r["contract_fail"]:
        status = "[계약위반] " + "; ".join(m for lv, m in r["contract_issues"] if lv == "fail")
    elif s["abstained"]:
        status = "거부 OK" if s["abstain_ok"] else "부당 거부(오답)"
    elif not r.get("answerable", True):  # 정보 부족형인데 답함 — evidence·hit5는 채점 대상 아님(None)
        status = "[근거 없는 단정] 정보 부족형인데 답변(오답)"
    else:
        ans = "미채점" if s["answer"] is None else f"{s['answer']:.2f}"
        status = f"answer {ans} · evidence {s['evidence']:.2f} · hit5 {s['hit5']}"
    retry = f" · 재시도 {r['attempts'] - 1}" if r["attempts"] > 1 else ""
    return f"  {r['query_id']:<6} {r['latency_ms'] / 1000:5.1f}s{retry}  {status}"


def _fmt(v: float | None, pct: bool = True) -> str:
    if v is None:
        return "-"
    return f"{v * 100:.1f}%" if pct else f"{v:.1f}"


def print_summary(sm: dict) -> None:
    lat = sm["latency_ms"]
    print("\n[요약]")
    print(f"  로컬 기본 점수(Composite) : {_fmt(sm['composite_estimate'], pct=False)}  (= 100×(0.7×Answer+0.3×Evidence))")
    print(f"  Answer Accuracy           : {_fmt(sm['answer_accuracy'])}"
          + (f"  ※ 자동 채점 못 한 문항 {sm['answer_unscored']}개 제외" if sm["answer_unscored"] else ""))
    print(f"  Evidence Accuracy         : {_fmt(sm['evidence_accuracy'])}  (n={sm['evidence_n']})")
    print(f"  Hit@5 (참고)              : {_fmt(sm['hit_at_5'])}  (n={sm['hit_n']})")
    print(f"  Abstention Accuracy       : {_fmt(sm['abstention_accuracy'])}  · 부당 거부 {sm['unjust_refusals']}건")
    print(f"  Correct Abstention        : {_fmt(sm['correct_abstention_rate'])}  (n={sm['correct_abstention_n']})")
    print(f"  내부 Evidence Accuracy    : {_fmt(sm['internal_evidence_accuracy'])}")
    print(f"  Success / Timeout         : {_fmt(sm['success_rate'])} / {_fmt(sm['timeout_rate'])}")
    print(f"  오류 {sm['errors']} · 계약위반 {sm['contract_fails']} · 타임아웃 {sm['timeouts']} · 재시도 {sm['retries']}")
    print(f"  Latency ms                : mean {lat['mean']} · p50 {_fmt(lat['p50'], False)} · "
          f"p95 {_fmt(lat['p95'], False)} · max {lat['max']}")
    print(f"  Tokens / 문항             : {_fmt(sm['tokens_per_item'], pct=False)}")
    print(f"  API Usage                 : {sm['usage_counts']}")


def save(rows: list[dict], summary: dict, meta: dict) -> Path:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    run_id = meta["run_id"]
    log_path = RUNS_DIR / f"{run_id}.jsonl"
    with open(log_path, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    with open(RUNS_DIR / f"{run_id}.summary.json", "w", encoding="utf-8") as f:
        json.dump({**meta, "summary": summary}, f, ensure_ascii=False, indent=2)

    new_file = not SCORES_CSV.exists()
    with open(SCORES_CSV, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        if new_file:
            w.writeheader()
        for r in rows:
            s = r["scores"]
            w.writerow({"run_id": run_id, "query_id": r["query_id"], "config": r["config"],
                        "answer": s["answer"], "evidence": s["evidence"], "hit5": s["hit5"],
                        "abstain_ok": s["abstain_ok"], "latency_ms": r["latency_ms"], "cost": None})
    return log_path


def run(
    endpoint: str, questions: list[dict], config: str, llm: str | None, note: str | None,
    questions_path: Path | None = None, *, verify_runtime: bool = False, document_profile: str = "v2",
) -> tuple[list, dict, Path]:
    run_id = make_run_id(config, llm, note)
    print(f"[실행] {run_id}  →  {endpoint}  ({len(questions)}문항, 문항당 60초·조건부 재시도 1회)")
    runtime_start = verify_server_runtime(endpoint, config, llm) if verify_runtime else None
    if verify_runtime and runtime_start is None:
        sys.exit("[HOLD] Server manifest unavailable, inconsistent or configuration mismatch")
    commit_start = runtime_start["git_sha"] if runtime_start else server_commit(endpoint)
    print(f"[서버] /health commit (시작): {commit_start or '확인 실패'}")
    qmap = {q["query_id"]: q for q in questions}
    rows = []
    for q in questions:  # Runner처럼 한 문항씩 순서대로
        r = run_one(endpoint, q, run_id, config, document_profile=document_profile)
        r["scores"] = metrics.score_item(q, r)
        rows.append(r)
        print(_line(r), flush=True)
    runtime_end = verify_server_runtime(endpoint, config, llm) if verify_runtime else None
    commit_end = runtime_end["git_sha"] if runtime_end else server_commit(endpoint)
    local_commit = git_commit()
    notes = commit_condition_notes(local_commit, commit_start, commit_end)
    summary = metrics.summarize(rows)
    meta = {"run_id": run_id, "endpoint": endpoint, "config": config, "llm": llm, "note": note,
            # commit = 평가를 돌린 작업 폴더, server_commit = 실제로 답한 서버 (시작·끝이 같을 때만 값)
            "commit": local_commit, "document_profile": document_profile,
            "server_commit_start": commit_start, "server_commit_end": commit_end,
            "server_commit": commit_start if commit_start and _same_commit(commit_start, commit_end) else None,
            "questions_file": str(questions_path) if questions_path else None,
            "questions_sha256": file_sha256(questions_path),
            "condition_notes": notes,
            "started_at": datetime.now(KST).isoformat(timespec="seconds"),
            "questions": sorted(qmap)}
    if verify_runtime:
        stable = runtime_start == runtime_end
        meta.update(runtime_verification="verified" if stable else "inconsistent",
                    runtime_start=runtime_start, runtime_end=runtime_end)
        if stable:
            meta.update({key: runtime_start[key] for key in (
                "corpus_count", "corpus_fingerprint", "evidence_fingerprint", "index_fingerprint", "settings",
            )})
        else:
            notes.append("server runtime changed or could not be rechecked")
    path = save(rows, summary, meta)
    print_summary(summary)
    print(f"  서버 commit               : 시작 {commit_start or '?'} · 끝 {commit_end or '?'} · 작업 폴더 {local_commit or '?'}")
    for n in notes:
        print(f"  [경고] {n}")
    print(f"\n[저장] {path}")
    return rows, summary, path


def read_log(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def rescore(log_path: Path, questions_path: Path, *, document_profile: str | None = None) -> None:
    qmap = {q["query_id"]: q for q in load_questions(questions_path)}
    rows = read_log(log_path)
    attach_scores(rows, qmap, document_profile=document_profile)
    for r in rows:
        print(_line(r))
    print_summary(metrics.summarize(rows))


def main() -> None:
    sys.stdout.reconfigure(errors="replace")  # Windows 콘솔(cp949)
    p = argparse.ArgumentParser(description="공개 DEV 문항을 Runner 조건으로 평가")
    p.add_argument("--endpoint", help="경로 없는 기본 주소 (예: http://127.0.0.1:8000)")
    p.add_argument("--config", default="unknown", help="검색 구성 이름 (A_vector / B_hybrid / C_rerank)")
    p.add_argument("--llm", default=None, help="생성 모델 이름 (run_id에 기록)")
    p.add_argument("--note", default=None, help="옵션 표시 (예: cache, rewrite)")
    p.add_argument("--verify-runtime", action="store_true", help="Require stable server runtime manifest")
    p.add_argument("--questions", type=Path, default=QUESTIONS_PATH)
    p.add_argument("--only", default=None, help="쉼표로 구분한 query_id")
    p.add_argument("--rescore", type=Path, default=None, help="저장된 로그를 questions.json 기준으로 다시 채점")
    p.add_argument("--document-profile", choices=contract.DOCUMENT_PROFILES,
                   help="인용 문서 범위 (새 실행 기본 v2, 재채점은 원래 범위 유지)")
    a = p.parse_args()

    if a.rescore:
        rescore(a.rescore, a.questions, document_profile=a.document_profile)
        return
    if not a.endpoint:
        p.error("--endpoint가 필요합니다")
    only = set(a.only.split(",")) if a.only else None
    run(a.endpoint, load_questions(a.questions, only), a.config, a.llm, a.note,
        questions_path=a.questions, verify_runtime=a.verify_runtime, document_profile=a.document_profile or "v2")


if __name__ == "__main__":
    main()
