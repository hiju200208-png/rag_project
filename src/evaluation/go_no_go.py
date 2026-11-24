"""공식 제출 직전 판단: GO / NO-GO.

11/23은 첫 제출만 점수에 들어가고, 우리 원인 실패는 0점·재평가 없음이다.
그래서 "점수가 좋은가"보다 "모든 문항이 실패 없이 응답하는가"를 먼저 본다.

사용 (서버 PC 또는 아무 PC, 저장소 루트에서):
  python -m src.evaluation.go_no_go --endpoint https://<고정주소>.ngrok-free.app --config B_hybrid
  python -m src.evaluation.go_no_go --endpoint ... --run results/eval_runs/<run_id>.jsonl  # 방금 돌린 결과 재사용
  python -m src.evaluation.go_no_go --endpoint http://127.0.0.1:8000 --local               # 내 PC 리허설

종료 코드: 0 = GO, 1 = NO-GO
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import urllib.parse
from pathlib import Path

from src.common.config import HEALTH_TIMEOUT_SECONDS, QUESTIONS_PATH
from src.evaluation import metrics
from src.evaluation.run import attach_scores, load_questions, read_log, run
from src.evaluation.runner_client import get_health

FORBIDDEN_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1"}
FORBIDDEN_PORTS = {22, 3389, 5432, 3306}
SLOW_WARN_MS = 40_000  # Runner 쪽 네트워크 시간까지 더해지므로 40초부터 경고


class Report:
    def __init__(self) -> None:
        self.fails: list[str] = []
        self.warns: list[str] = []

    def ok(self, msg: str) -> None:
        print(f"  [OK]   {msg}")

    def warn(self, msg: str) -> None:
        self.warns.append(msg)
        print(f"  [경고] {msg}")

    def fail(self, msg: str) -> None:
        self.fails.append(msg)
        print(f"  [실패] {msg}")


def _git(*args: str, timeout: int = 10) -> str | None:
    try:
        return subprocess.run(["git", *args], capture_output=True, text=True, timeout=timeout,
                              check=True).stdout.strip()
    except Exception:  # noqa: BLE001
        return None


def check_address(base: str, local: bool, rep: Report) -> None:
    print("\n[1] 제출 주소")
    u = urllib.parse.urlsplit(base)
    if u.scheme not in ("http", "https") or not u.hostname:
        rep.fail("http:// 또는 https:// 로 시작하는 기본 주소여야 함")
        return
    if u.path not in ("", "/"):
        rep.fail(f"경로 없는 기본 주소여야 함 (지금 경로: {u.path})")
    if u.port in FORBIDDEN_PORTS:
        rep.fail(f"관리/DB 포트 {u.port}는 제출 불가")
    if u.hostname in FORBIDDEN_HOSTS:
        (rep.warn if local else rep.fail)(f"{u.hostname}은 포털에서 닿지 않는 주소 (--local 리허설만 가능)")
    elif u.scheme == "http":
        rep.warn("http 주소 - IP가 바뀌면 등록 주소가 무효. ngrok 고정 주소 권장")
    else:
        rep.ok(base)


def check_git(rep: Report) -> str | None:
    print("\n[2] 제출 커밋 (제출한 main 커밋 == 서버에서 실행 중인 코드)")
    head = _git("rev-parse", "HEAD")
    if not head:
        rep.fail("git 저장소가 아니거나 git이 없음 - 저장소 루트에서 실행")
        return None
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    dirty = _git("status", "--porcelain", "--untracked-files=no")
    if dirty:
        rep.fail(f"커밋 안 된 변경이 있음 - 서버 코드가 커밋과 달라짐:\n{dirty}")
    if _git("fetch", "origin", "main", "--quiet", timeout=20) is None:
        rep.warn("origin/main을 받아오지 못함 (네트워크·인증). 아래 비교는 마지막으로 받은 origin/main 기준")
    remote = _git("rev-parse", "origin/main")
    if remote and remote != head:
        rep.fail(f"HEAD {head[:7]} ≠ origin/main {remote[:7]} (지금 브랜치: {branch}) - main을 받아서 서버 재시작")
    elif remote:
        rep.ok(f"HEAD = origin/main = {head[:7]} (브랜치 {branch})")
    else:
        rep.warn("origin/main이 없어 비교하지 못함 - 제출할 main 커밋인지 직접 확인")
    return head


def check_health(base: str, head: str | None, rep: Report) -> None:
    print("\n[3] GET /health")
    status, body, err = get_health(base, HEALTH_TIMEOUT_SECONDS)
    if status != 200:
        rep.fail(f"/health 응답 없음 또는 200 아님: {err or status}")
        return
    rep.ok("200")
    server_commit = (body or {}).get("commit")
    if not server_commit:
        rep.warn("/health에 commit이 없어 서버 실행 코드를 확인할 수 없음 - 서버 재시작 후 바로 판단하거나 /health에 commit 추가 권장")
    elif head and not head.startswith(str(server_commit)) and not str(server_commit).startswith(head[:7]):
        rep.fail(f"서버 실행 커밋 {server_commit} ≠ 로컬 HEAD {head[:7]} - 서버를 이 커밋으로 재시작")
    else:
        rep.ok(f"서버 실행 커밋 {server_commit}")


def check_run(rows: list[dict], rep: Report) -> dict:
    print("\n[4] DEV 전 문항 결과")
    for r in rows:
        qid = r["query_id"]
        if r["kind"] == "timeout":
            rep.fail(f"{qid}: 60초 초과")
        elif r["kind"] != "ok":
            rep.fail(f"{qid}: {r['kind']} - {r['error']}")
        elif r.get("contract_fail"):
            rep.fail(f"{qid}: 응답 형식 위반 - " + "; ".join(m for lv, m in r["contract_issues"] if lv == "fail"))
        else:
            if r["latency_ms"] > SLOW_WARN_MS:
                rep.warn(f"{qid}: {r['latency_ms'] / 1000:.0f}초 - 60초에 가까움")
            if r.get("attempts", 1) > 1:
                rep.warn(f"{qid}: 재시도가 일어남 - 서버가 불안정할 수 있음")
            s = r["scores"]
            if s["unjust_refusal"]:
                rep.warn(f"{qid}: 정답형인데 거부 (오답)")
            if not r.get("answerable", True) and not s["abstain_ok"]:
                rep.warn(f"{qid}: 근거 없는 질문인데 답함 (오답)")
            for lv, m in r["contract_issues"]:
                if lv == "warn":
                    rep.warn(f"{qid}: {m}")
    sm = metrics.summarize(rows)
    if not rep.fails:
        rep.ok(f"{sm['n']}문항 모두 형식에 맞게 응답 · 최대 {sm['latency_ms']['max']} ms")
    comp = sm["composite_estimate"]
    print(f"  추정 Composite {comp:.1f}" if comp is not None else "  추정 Composite - (key_facts 없는 문항이 있으면 계산 안 됨)")
    return sm


def main() -> None:
    sys.stdout.reconfigure(errors="replace")
    p = argparse.ArgumentParser(description="공식 제출 직전 GO / NO-GO 판단")
    p.add_argument("--endpoint", required=True)
    p.add_argument("--config", default="unknown")
    p.add_argument("--llm", default=None)
    p.add_argument("--questions", type=Path, default=QUESTIONS_PATH)
    p.add_argument("--run", type=Path, default=None, help="이미 돌린 run.py 로그 재사용 (새로 호출하지 않음)")
    p.add_argument("--local", action="store_true", help="내 PC 리허설 (localhost 허용)")
    a = p.parse_args()

    rep = Report()
    check_address(a.endpoint, a.local, rep)
    head = check_git(rep)
    check_health(a.endpoint, head, rep)

    questions = load_questions(a.questions)
    if a.run:
        rows = read_log(a.run)
        attach_scores(rows, {q["query_id"]: q for q in questions})
        missing = {q["query_id"] for q in questions} - {r["query_id"] for r in rows}
        if missing:
            rep.fail(f"로그에 없는 문항: {sorted(missing)} - 전체 문항으로 다시 실행")
    else:
        print()
        rows, _, _ = run(a.endpoint, questions, a.config, a.llm, note="gate", questions_path=a.questions)
    check_run(rows, rep)

    print("\n" + "=" * 60)
    if rep.fails:
        print(f"NO-GO  - 실패 {len(rep.fails)}건. 고친 뒤 다시 실행하세요. (경고 {len(rep.warns)}건)")
    else:
        print(f"GO  - 제출 커밋 {head[:7] if head else '?'} · 경고 {len(rep.warns)}건 (점수 손해 가능, 제출은 가능)")
        print("제출 전 사람이 확인: 포털 Preflight 통과 · 등록 주소 = 위 주소 · 결과 확정까지 서버·ngrok·PC 켜 두기")
    print("=" * 60)
    sys.exit(1 if rep.fails else 0)


if __name__ == "__main__":
    main()
