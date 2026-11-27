"""/agent/invoke 요청마다 한 줄씩 남기는 서버 기록 (logs/agent.jsonl, Git 제외) + 요약 명령.

공식 평가 뒤 "몇 문항이 어떤 이유로 보류·실패했고 어디서 느렸는지"를 보기 위한 것이다.
Day-1(11/23)에는 uvicorn 화면의 상태 코드만 있어서 500의 원인을 화면을 세어 추측해야 했다.

남기는 것: 시각(KST), request_id, 실행 커밋, HTTP 상태, 내부 상태, 실패 단계·이유(앞 300자),
근거 검증 실패로 보류했는지, 지연, 토큰, 교정 재시도 수, 요청 모델, 인용한 문서·쪽, 검색 청크 ID.
남기지 않는 것: 질문 원문(Hidden 문항 보호 — sha256 앞 16자와 글자 수만), 답변 원문, API 키·요청 헤더.

기록에 실패해도 응답에는 영향을 주지 않는다 (예외를 삼킨다).
기록 위치: 파일(기본, PC·VM) | Supabase <RAG_DB_SCHEMA>.request_logs (Vercel 서버. 색인 backend가 supabase이면 자동,
AGENT_LOG_SINK=file|supabase로 직접 고를 수도 있다). 요약은 --supabase로 DB 기록을 읽는다.
Usage 보존(#62) 이벤트도 같은 sink를 따른다: 파일이면 logs/usage_audit.jsonl, Supabase이면 <RAG_DB_SCHEMA>.usage_audit.

사용:
  python -m src.ops.request_log                      # 오늘(KST) 요청 요약
  python -m src.ops.request_log --since 2026-11-24T09:00 --commit 1a07d09
  python -m src.ops.request_log --path logs/agent.jsonl --all
  python -m src.ops.request_log --supabase --since 2026-11-26T09:00   # Vercel 서버 기록 (SUPABASE_DB_URL 필요)
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import sys
import threading
from collections import Counter
from pathlib import Path

from src.common.config import ROOT, VECTOR_STORE
from src.common.schemas import ABSTAIN_STATUSES, runner_citations

KST = dt.timezone(dt.timedelta(hours=9))
LOG_PATH = Path(os.environ.get("AGENT_LOG_PATH") or ROOT / "logs" / "agent.jsonl")
ERROR_CHARS = 300
_lock = threading.Lock()


def question_fingerprint(question: str) -> str:
    """같은 질문인지 구분만 할 수 있게 sha256 앞 16자. 원문은 남기지 않는다."""
    return hashlib.sha256((question or "").encode("utf-8")).hexdigest()[:16]


def build_record(*, question: str, request_id: str | None, commit: str, http_status: int, result,
                 grounding_failure: bool, latency_ms: float, retrieval_trace: dict | None = None,
                 usage_audit_id: str | None = None) -> dict:
    m = result.metrics
    # evidence는 Runner 응답(api.to_runner)과 같은 쪽: 보류면 없음, 아니면 문서·쪽이 다른 앞 5개.
    # evidence_chunk_ids는 그 쪽들의 인용 청크를 모두 남긴다 (readiness가 청크 단위로 필수 근거를 대조).
    sent = [] if result.status in ABSTAIN_STATUSES else runner_citations(result.citations)
    sent_pages = {(c.document_id, c.pdf_page) for c in sent}
    sent_chunks = [c for c in result.citations if (c.document_id, c.pdf_page) in sent_pages]
    return {
        "ts": dt.datetime.now(KST).isoformat(timespec="seconds"),
        "request_id": request_id,
        "commit": commit,
        "question_sha": question_fingerprint(question),
        "question_len": len(question or ""),
        "http_status": http_status,
        "status": result.status.value,
        "grounding_failure": grounding_failure,
        "failed_stage": result.failed_stage,
        "error": (result.error or "")[:ERROR_CHARS] or None,
        "latency_ms": round(latency_ms, 1),
        "input_tokens": m.input_tokens,
        "output_tokens": m.output_tokens,
        "retry_count": m.retry_count,
        "requested_models": list(result.requested_models),
        "evidence": [[c.document_id, c.pdf_page] for c in sent],
        "evidence_chunk_ids": [c.chunk_id for c in sent_chunks],
        "retrieved_chunk_ids": list(result.retrieved_chunk_ids[:20]),
        **({"retrieval_trace": retrieval_trace} if retrieval_trace is not None else {}),
        **({"usage_audit_id": usage_audit_id} if usage_audit_id is not None else {}),
    }


def sink() -> str:
    """기록 위치. Vercel은 파일을 쓸 수 없으므로 색인이 Supabase이면 기록도 Supabase로."""
    s = os.environ.get("AGENT_LOG_SINK") or ("supabase" if VECTOR_STORE["backend"] == "supabase" else "file")
    return s if s in ("file", "supabase") else "file"


def _write_supabase(record: dict) -> None:
    from src.common import supabase_db as db

    db.execute(f"insert into {db.schema()}.request_logs (request_id, commit, record) values (%s, %s, %s::jsonb)",
               (record.get("request_id"), record.get("commit"), json.dumps(record, ensure_ascii=False)))


def usage_audit_store():
    """usage_audit.capture(store=...)에 넘길 함수. 파일 sink(기본)이면 None = 지금처럼 JSONL."""
    return write_usage_audit if sink() == "supabase" else None


def write_usage_audit(rows: list[dict]) -> None:
    """한 요청의 usage audit 이벤트 전부를 한 문장으로 넣는다 (왕복 1번). 실패는 호출한 쪽(Audit.flush)이 삼킨다."""
    from src.common import supabase_db as db

    db.execute(
        f"insert into {db.schema()}.usage_audit (invocation_id, request_id, event, record) "
        "select r->>'invocation_id', r->>'request_id', r->>'event', r "
        "from jsonb_array_elements(%s::jsonb) with ordinality as t(r, n) order by n",
        (json.dumps(rows, ensure_ascii=False),))


def load_usage_audit_supabase() -> list[dict]:
    """<스키마>.usage_audit → usage_audit.jsonl과 같은 dict 줄 목록 (넣은 순서)."""
    from src.common import supabase_db as db

    return [r[0] for r in db.fetch(f"select record from {db.schema()}.usage_audit order by id")]


def write_record(record: dict, path: Path | None = None) -> None:
    """한 줄 추가. 실패해도 조용히 넘어간다 (응답이 우선)."""
    if path is None and sink() == "supabase":
        try:
            _write_supabase(record)
        except Exception as e:  # noqa: BLE001 - 기록 실패가 Runner 응답을 막으면 안 된다
            print(f"[request_log] Supabase 기록 실패: {type(e).__name__}", file=sys.stderr)
        return
    try:
        p = Path(path or LOG_PATH)
        line = json.dumps(record, ensure_ascii=False)
        with _lock:
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except Exception as e:  # noqa: BLE001 - 기록 실패가 Runner 응답을 막으면 안 된다
        print(f"[request_log] 기록 실패: {type(e).__name__}: {e}", file=sys.stderr)


def load(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue  # 쓰다 끊긴 줄
    return rows


def db_schema() -> str:
    from src.common import supabase_db as db

    return db.schema()


def load_supabase(since: dt.datetime | None = None) -> list[dict]:
    """Vercel 서버 기록 (<스키마>.request_logs) — 파일 기록과 같은 dict 모양."""
    from src.common import supabase_db as db

    if since is None:
        rows = db.fetch(f"select record from {db.schema()}.request_logs order by id")
    else:
        rows = db.fetch(f"select record from {db.schema()}.request_logs where ts >= %s order by id", (since,))
    return [r[0] for r in rows]


def _p95(xs: list[float]) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)]


def summarize(rows: list[dict]) -> dict:
    lat = [r["latency_ms"] for r in rows if isinstance(r.get("latency_ms"), (int, float))]
    return {
        "requests": len(rows),
        "http_status": dict(Counter(str(r.get("http_status")) for r in rows)),
        "status": dict(Counter(r.get("status") for r in rows)),
        "grounding_failure_abstained": sum(1 for r in rows if r.get("grounding_failure")),
        "errors": dict(Counter((r.get("failed_stage"), (r.get("error") or "")[:80]) for r in rows
                               if r.get("http_status", 200) >= 500).most_common(5)),
        "retry_count_total": sum(r.get("retry_count") or 0 for r in rows),
        "latency_ms": {"mean": round(sum(lat) / len(lat), 1) if lat else None, "p95": _p95(lat),
                       "max": max(lat) if lat else None},
        "tokens_per_request": round(sum((r.get("input_tokens") or 0) + (r.get("output_tokens") or 0)
                                        for r in rows) / len(rows), 1) if rows else None,
        "commits": dict(Counter(r.get("commit") for r in rows)),
    }


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    p = argparse.ArgumentParser(description="/agent/invoke 서버 기록 요약")
    p.add_argument("--path", type=Path, default=LOG_PATH)
    p.add_argument("--since", help="이 KST 시각 이후만 (예: 2026-11-24T09:00). 기본: 오늘 00:00")
    p.add_argument("--commit", help="이 커밋으로 처리한 요청만")
    p.add_argument("--all", action="store_true", help="날짜 거르지 않음")
    p.add_argument("--supabase", action="store_true", help="파일 대신 Supabase <RAG_DB_SCHEMA>.request_logs (Vercel 서버 기록)")
    args = p.parse_args(argv)

    rows = load_supabase() if args.supabase else load(args.path)
    if not args.all:
        since = (dt.datetime.fromisoformat(args.since) if args.since
                 else dt.datetime.now(KST).replace(hour=0, minute=0, second=0, microsecond=0))
        since = since.replace(tzinfo=KST) if since.tzinfo is None else since
        rows = [r for r in rows if dt.datetime.fromisoformat(r["ts"]) >= since]
    if args.commit:
        rows = [r for r in rows if (r.get("commit") or "").startswith(args.commit)]
    print(f"[기록] {'Supabase ' + db_schema() + '.request_logs' if args.supabase else args.path} · {len(rows)}건")
    print(json.dumps(summarize(rows), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
