"""질문 파일로 검색 구성(A/B)을 일괄 실행 → results/retrieval_results.jsonl에 줄 추가 + Hit@5 요약.

    uv run python -m src.retrieval.run_search                                  # data/questions.json, A·B
    uv run python -m src.retrieval.run_search --methods B_hybrid --questions data/questions.example.json
    uv run python -m src.retrieval.run_search --out results/scratch/retrieval.jsonl   # 개인 실험 (커밋 안 됨)

생성은 부르지 않는다 (질문 임베딩 API만 질문당 1회). 정답 쪽(gold_evidence)이 있는 질문만 Hit@5 분모에 들어간다.
Hit@5는 검색 진단 지표이고 공식 점수(Answer·Evidence Accuracy)가 아니다.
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
from src.retrieval.search_log import LOG_PATH, append, git_commit, make_record, new_run_id

RetrieveFn = Callable[[str, str], RetrievalResult]  # (question, method) → 결과


def load_questions(path: Path) -> list[Question]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data:
        raise ValueError(f"질문이 없음: {path} (공개 DEV 문항을 넣거나 --questions로 다른 파일 지정)")
    return [Question.model_validate(q) for q in data]


def p95(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, math.ceil(0.95 * len(s)) - 1)]


def run(questions: list[Question], methods: list[str], retrieve_fn: RetrieveFn, store: ChunkStore,
        out: Path = LOG_PATH, index_fingerprint: str | None = None) -> list[dict]:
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
                                       error=err, gold=gold, answerable=q.answerable))
        append(records, out)
        scored = [r for r in records if r.get("hit5") is not None]
        lat = [r["latency_ms"] for r in records if r.get("latency_ms") is not None]
        summaries.append({
            "run_id": run_id, "method": method, "questions": len(records), "scored": len(scored),
            "hit5": sum(r["hit5"] for r in scored),
            "mrr20": round(sum(1 / r["gold_rank"] for r in scored if r["gold_rank"]) / len(scored), 3) if scored else None,
            "errors": sum(r["status"] != "ok" for r in records),
            "latency_p95_ms": p95(lat),
            "misses": [r["query_id"] for r in scored if not r["hit5"]],
        })
    return summaries


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="검색 구성 일괄 실행 + 로그")
    p.add_argument("--questions", type=Path, default=QUESTIONS_PATH)
    p.add_argument("--methods", nargs="+", default=list(METHODS), choices=METHODS)
    p.add_argument("--out", type=Path, default=LOG_PATH)
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    try:
        from src.retrieval import runtime
        from src.retrieval.base import retrieve

        questions = load_questions(args.questions)
        runtime.warmup()
        fp = runtime.bm25().fingerprint
        summaries = run(questions, args.methods, lambda q, m: retrieve(q, method=m), runtime.store(), args.out, fp)
    except (RetrievalError, ValueError, OSError) as e:
        print(f"[실패] {e}", file=sys.stderr)
        return 1
    print(f"→ {args.out} (질문 {len(questions)}개 × 구성 {len(args.methods)}개)")
    for s in summaries:
        hit = f"{s['hit5']}/{s['scored']}" if s["scored"] else "정답 쪽 없음"
        print(f"  {s['run_id']}: Hit@5 {hit} · MRR@20 {s['mrr20']} · 오류 {s['errors']} · "
              f"P95 {s['latency_p95_ms']}ms · 놓친 문항 {s['misses'] or '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
