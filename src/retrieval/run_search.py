"""질문 파일로 검색 구성(A/B)을 일괄 실행 → 검색 로그에 줄 추가 + Hit@5 요약.

    uv run python -m src.retrieval.run_search                         # data/questions.json, A·B → 공식 로그
    uv run python -m src.retrieval.run_search --questions <다른 파일>   # → results/scratch/ (커밋 안 됨)
    uv run python -m src.retrieval.run_search --strict                # 검색 오류가 하나라도 있으면 종료 코드 1

저장 위치: 공개 DEV 문항(data/questions.json)일 때만 공식 로그 results/retrieval_results.jsonl(커밋 대상)에 쓴다.
다른 질문 파일은 --out을 직접 주지 않는 한 results/scratch/retrieval_results.jsonl(gitignore)에 쓴다.

API 호출: 생성은 부르지 않는다. 질문 임베딩만 **구성마다 질문당 1회** (A·B를 함께 돌리면 질문당 2회).
비교 질문(모델 2개 이상)도 한 구성 안에서는 임베딩을 재사용해 1회다.

Hit@5는 검색 진단 지표이고 공식 점수(Answer·Evidence Accuracy)가 아니다. 정답 쪽(gold_evidence)이 있는 질문만 분모.
지연 P95는 **성공한 검색만**으로 계산하고, 검색 오류 수는 따로 센다.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import sys
from collections.abc import Callable
from pathlib import Path

from src.common.config import QUESTIONS_PATH
from src.common.errors import RetrievalError
from src.common.schemas import Question, RetrievalResult
from src.retrieval.base import METHODS
from src.retrieval.corpus import ChunkStore
from src.retrieval.search_log import (
    LOG_PATH,
    SCRATCH_LOG_PATH,
    append,
    git_commit,
    index_manifest,
    make_record,
    new_run_id,
)

RetrieveFn = Callable[[str, str], RetrievalResult]  # (question, method) → 결과


def load_questions(path: Path) -> list[Question]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data:
        raise ValueError(f"질문이 없음: {path} (공개 DEV 문항을 넣거나 --questions로 다른 파일 지정)")
    return [Question.model_validate(q) for q in data]


def default_out(questions_path: Path) -> Path:
    """공개 DEV 문항 파일일 때만 공식 로그, 그 밖의 질문 파일은 scratch (공식 결과에 다른 질문이 섞이지 않게)."""
    return LOG_PATH if questions_path.resolve() == QUESTIONS_PATH.resolve() else SCRATCH_LOG_PATH


def p95(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, math.ceil(0.95 * len(s)) - 1)]


def run(questions: list[Question], methods: list[str], retrieve_fn: RetrieveFn, store: ChunkStore,
        out: Path = LOG_PATH, index_fingerprint: str | None = None, manifest: dict | None = None) -> list[dict]:
    """질문 × 구성마다 한 줄씩 기록하고 구성별 요약을 돌려준다. 검색 실패도 기록하고 계속 간다."""
    commit = git_commit()
    summaries = []
    for method in methods:
        run_id = new_run_id(method)
        records = []
        for q in questions:
            result, err = None, None
            try:
                result = retrieve_fn(q.question, method)
            except RetrievalError as e:
                err = e
            gold = q.gold_evidence if q.answerable else []
            records.append(make_record(run_id=run_id, query=q.question, method=method, result=result, store=store,
                                       query_id=q.query_id, commit=commit, index_fingerprint=index_fingerprint,
                                       error=err, gold=gold, answerable=q.answerable, manifest=manifest))
        append(records, out)
        ok = [r for r in records if r["status"] == "ok"]
        scored = [r for r in records if r.get("hit5") is not None]
        summaries.append({
            "run_id": run_id, "method": method, "questions": len(records), "scored": len(scored),
            "hit5": sum(r["hit5"] for r in scored),
            "mrr20": round(sum(1 / r["gold_rank"] for r in scored if r["gold_rank"]) / len(scored), 3) if scored else None,
            "errors": len(records) - len(ok),
            "error_ids": [r["query_id"] for r in records if r["status"] != "ok"],
            "latency_p95_ok_ms": p95([r["latency_ms"] for r in ok if r.get("latency_ms") is not None]),
            "misses": [r["query_id"] for r in scored if not r["hit5"]],
        })
    return summaries


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="검색 구성 일괄 실행 + 로그")
    p.add_argument("--questions", type=Path, default=QUESTIONS_PATH)
    p.add_argument("--methods", nargs="+", default=list(METHODS), choices=METHODS)
    p.add_argument("--out", type=Path, default=None,
                   help="기본: data/questions.json이면 results/retrieval_results.jsonl, 아니면 results/scratch/")
    p.add_argument("--strict", action="store_true", help="검색 오류가 하나라도 있으면 종료 코드 1 (자동 검증용)")
    args = p.parse_args(argv)
    out = args.out or default_out(args.questions)
    logging.basicConfig(level=logging.WARNING)
    try:
        from src.retrieval import runtime
        from src.retrieval.base import retrieve

        questions = load_questions(args.questions)
        runtime.warmup()
        summaries = run(questions, args.methods, lambda q, m: retrieve(q, method=m), runtime.store(), out,
                        runtime.bm25().fingerprint, index_manifest())
    except (RetrievalError, ValueError, OSError) as e:
        print(f"[실패] {e}", file=sys.stderr)
        return 1
    print(f"→ {out} (질문 {len(questions)}개 × 구성 {len(args.methods)}개)")
    for s in summaries:
        hit = f"{s['hit5']}/{s['scored']}" if s["scored"] else "정답 쪽 없음"
        print(f"  {s['run_id']}: Hit@5 {hit} · MRR@20 {s['mrr20']} · 검색 오류 {s['errors']}{s['error_ids'] or ''} · "
              f"성공 검색 P95 {s['latency_p95_ok_ms']}ms · 놓친 문항 {s['misses'] or '-'}")
    if args.strict and any(s["errors"] for s in summaries):
        print("[실패] --strict: 검색 오류가 있음", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
