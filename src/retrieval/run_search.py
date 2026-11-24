"""질문 파일로 검색 구성(A/B)을 일괄 실행 → 검색 로그에 줄 추가 + Hit@5 요약.

    uv run python -m src.retrieval.run_search                         # data/questions.json, A·B → 공식 로그
    uv run python -m src.retrieval.run_search --questions <다른 파일>   # → results/scratch/ (커밋 안 됨)
    uv run python -m src.retrieval.run_search --strict                # 검색 오류가 하나라도 있으면 종료 코드 1

저장 위치: 공개 DEV 문항(data/questions.json)일 때만 공식 로그 results/retrieval_results.jsonl(커밋 대상)에 쓴다.
다른 질문 파일은 기본으로 results/scratch/retrieval_results.jsonl(gitignore)에 쓰고, --out으로 공식 로그를
지정하면(상대 경로·`..`·대소문자·링크로 돌려 써도) 실행을 거절한다.

색인 검증: 시작 전에 index/manifest.json을 실제로 로드한 색인(fingerprint·임베딩 모델·청크 수)과 대조한다.
- 공식 로그: manifest가 없거나·깨졌거나·다르면 검색을 하나도 하지 않고 종료 코드 1 (기존 로그는 건드리지 않음).
- scratch 실험: 기본은 똑같이 실패. 개발 중에만 --allow-unverified-index로 실행할 수 있고, 각 줄에
  index.verified=false와 이유가 남는다. 이 옵션은 공식 로그 경로에서는 거부된다.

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
import os
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from src.common.config import QUESTIONS_PATH
from src.common.errors import RetrievalError
from src.common.schemas import Question, RetrievalResult
from src.retrieval import search_log, telemetry
from src.retrieval.base import METHODS, SearchOutcome
from src.retrieval.corpus import ChunkStore
from src.retrieval.search_log import (
    LOG_PATH,
    SCRATCH_LOG_PATH,
    ManifestError,
    append,
    git_commit,
    index_info,
    make_record,
    new_run_id,
    verify_manifest,
)

DEFAULT_METHODS = ("A_vector", "B_hybrid")  # C_rerank는 LLM 비용이 들어 기본 실행에서 뺀다
RetrieveFn = Callable[[str, str], "RetrievalResult | SearchOutcome"]  # (question, method) → 결과


def load_questions(path: Path) -> list[Question]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data:
        raise ValueError(f"질문이 없음: {path} (공개 DEV 문항을 넣거나 --questions로 다른 파일 지정)")
    return [Question.model_validate(q) for q in data]


def load_gold_chunks(path: Path) -> dict[str, list[str]]:
    """질문 파일의 정답 청크 ID 목록. 공통 계약 Question은 바꾸지 않고 따로 읽는다.

    키 이름: 평가기(src.evaluation.metrics)와 같은 gold_chunk_ids를 먼저 보고, 예전 검색 실험 파일의 gold_chunks도 읽는다
    (11/24 두 이름이 섞여 자체29 라벨이 검색 비교에서 안 읽히던 문제). 빈 목록·없는 문항은 미측정.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, list[str]] = {}
    for q in data:
        if not isinstance(q, dict):
            continue
        ids = q.get("gold_chunk_ids", q.get("gold_chunks"))
        if isinstance(ids, list) and ids and all(isinstance(c, str) for c in ids):
            out[q["query_id"]] = list(ids)
    return out


def same_path(a: Path, b: Path) -> bool:
    """같은 파일인지. 상대 경로·`..`·대소문자(Windows)·심볼릭/하드 링크로 돌려 쓴 경로도 같은 것으로 본다."""
    if os.path.normcase(str(a.resolve())) == os.path.normcase(str(b.resolve())):
        return True
    try:
        return a.exists() and b.exists() and os.path.samefile(a, b)
    except OSError:
        return False


def is_dev_questions(questions_path: Path) -> bool:
    return same_path(questions_path, QUESTIONS_PATH)


def default_out(questions_path: Path) -> Path:
    """공개 DEV 문항 파일일 때만 공식 로그, 그 밖의 질문 파일은 scratch (공식 결과에 다른 질문이 섞이지 않게)."""
    return LOG_PATH if is_dev_questions(questions_path) else SCRATCH_LOG_PATH


def is_official(out: Path) -> bool:
    return same_path(out, LOG_PATH)


def p95(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, math.ceil(0.95 * len(s)) - 1)]


def run(questions: list[Question], methods: list[str], retrieve_fn: RetrieveFn, store: ChunkStore,
        out: Path = LOG_PATH, index_fingerprint: str | None = None, index: dict | None = None,
        gold_chunks: dict[str, list[str]] | None = None) -> list[dict]:
    """질문 × 구성마다 한 줄씩 기록하고 구성별 요약을 돌려준다. 검색 실패도 기록하고 계속 간다."""
    commit = git_commit()
    summaries = []
    for method in methods:
        run_id = new_run_id(method)
        records = []
        for q in questions:
            result, err, llm_usage, rerank = None, None, None, None
            with telemetry.capture() as trace:
                try:
                    out_ = retrieve_fn(q.question, method)
                    if isinstance(out_, SearchOutcome):  # C처럼 LLM을 부르는 구성: 실제 토큰·재정렬 기록
                        result, llm_usage, rerank = out_.result, out_.llm_usage.as_dict(), out_.rerank
                    else:
                        result = out_
                except RetrievalError as e:
                    err = e
            gold = q.gold_evidence if q.answerable else []
            records.append(make_record(run_id=run_id, query=q.question, method=method, result=result, store=store,
                                       query_id=q.query_id, commit=commit, index_fingerprint=index_fingerprint,
                                       error=err, gold=gold, answerable=q.answerable, index=index,
                                       llm_usage=llm_usage, rerank=rerank,
                                       gold_chunks=(gold_chunks or {}).get(q.query_id) if q.answerable else None))
            records[-1]["retrieval_trace"] = trace.snapshot()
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
            # 후보 확보율: 후보 전체(최대 20) 안에 정답 쪽이 있는 문항 수. Hit@5와 차이 = 순위 문제, 여기서 빠짐 = 후보 단계 문제
            "recall20": sum(bool(r.get("recall20")) for r in scored),
            "recall_misses": [r["query_id"] for r in scored if not r.get("recall20")],
            # 비교 질문: 모든 비교 모델의 정답 근거가 상위 5개에 있는 문항 수 / 비교 문항 수
            "comparison_full5": sum(all(r["model_coverage5"].values()) for r in scored if r.get("model_coverage5")),
            "comparison_total": sum(1 for r in scored if r.get("model_coverage5")),
            "scope_violations": sum(len(r.get("scope_violations") or []) for r in records),
            # 생성형 LLM 사용량(C만). 재정렬 실패로 B 순서를 그대로 쓴 문항 수도 따로 센다
            "llm_tokens": sum((r.get("llm_usage") or {}).get("total_tokens", 0) for r in records),
            "rerank_fallbacks": [r["query_id"] for r in records if (r.get("rerank") or {}).get("fallback")],
            "rerank_fallback_reasons": dict(Counter((r.get("rerank") or {}).get("fallback") for r in records
                                                    if (r.get("rerank") or {}).get("fallback"))),
            # C 재정렬 상태 (검색 성공·실패와 별개): 시도 = 검색이 성공해 재정렬을 부른 문항, 성공 = 그중 재정렬이 적용된 문항.
            # 시도 - 성공 = B 순서로 복귀한 문항(rerank_fallbacks). 검색 자체가 실패하면 시도에 들어가지 않는다
            "rerank_attempted": sum(r.get("rerank_status") in ("success", "fallback") for r in records),
            "rerank_success": sum(r.get("rerank_status") == "success" for r in records),
            # 설정상 재정렬하지 않은 문항 (비교·모델 미지정, single_model_only). 시도에 들어가지 않는다
            "rerank_skipped": sum(r.get("rerank_status") == "skipped" for r in records),
            # 청크 기준 근거 적합성 (검증된 정답 청크가 있는 문항만). 위 hit5·recall20·comparison은 PDF 쪽 기준
            **chunk_summary(records),
        })
    return summaries


def chunk_summary(records: list[dict]) -> dict:
    measured = [r for r in records if r.get("chunk_hit5") is not None]
    cmp_ = [r for r in measured if r.get("chunk_model_coverage5")
            and all(v is not None for v in r["chunk_model_coverage5"].values())]
    return {"chunk_scored": len(measured),
            "chunk_hit5": sum(r["chunk_hit5"] for r in measured),
            "chunk_recall20": sum(r["chunk_recall20"] for r in measured),
            "chunk_misses": [r["query_id"] for r in measured if not r["chunk_hit5"]],
            "chunk_comparison_full5": sum(all(r["chunk_model_coverage5"].values()) for r in cmp_),
            "chunk_comparison_total": len(cmp_)}


def verified_index(runtime, *, official: bool, allow_unverified: bool) -> dict:
    """manifest를 실제 로드된 색인과 대조해 로그용 색인 정보를 돌려준다. 허용되지 않는 실패면 ManifestError."""
    from src.retrieval.embedding import model_name

    try:
        m = verify_manifest(search_log.MANIFEST_PATH, bm25_fingerprint=runtime.bm25().fingerprint,
                            vector_fingerprint=runtime.vector().fingerprint, embedding_model=model_name(),
                            chunk_count=len(runtime.store()))
        return index_info(m, verified=True)
    except ManifestError as e:
        if official or not allow_unverified:
            raise
        print(f"[경고] 미검증 색인으로 scratch 실험을 진행합니다 (로그에 verified=false): {e}", file=sys.stderr)
        return index_info(None, verified=False, problem=str(e))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="검색 구성 일괄 실행 + 로그")
    p.add_argument("--questions", type=Path, default=QUESTIONS_PATH)
    p.add_argument("--methods", nargs="+", default=list(DEFAULT_METHODS), choices=METHODS,
                   help="기본 A_vector B_hybrid. C_rerank는 gpt-6-luna를 질문마다 1회 호출하므로 직접 지정할 때만 실행")
    p.add_argument("--out", type=Path, default=None,
                   help="기본: data/questions.json이면 results/retrieval_results.jsonl, 아니면 results/scratch/")
    p.add_argument("--strict", action="store_true", help="검색 오류가 하나라도 있으면 종료 코드 1 (자동 검증용)")
    p.add_argument("--allow-unverified-index", action="store_true",
                   help="개발용: scratch 로그에 한해 manifest 검증 실패를 경고로 낮춤 (공식 로그에서는 거부)")
    args = p.parse_args(argv)
    out = args.out or default_out(args.questions)
    official = is_official(out)
    if official and not is_dev_questions(args.questions):
        print(f"[실패] 공식 로그({LOG_PATH})에는 공개 DEV 문항(data/questions.json)만 기록합니다. "
              f"다른 질문 파일({args.questions})은 --out을 빼면 {SCRATCH_LOG_PATH}에 저장됩니다", file=sys.stderr)
        return 1
    if official and args.allow_unverified_index:
        print("[실패] --allow-unverified-index는 공식 로그(results/retrieval_results.jsonl)에 쓸 수 없습니다", file=sys.stderr)
        return 1
    logging.basicConfig(level=logging.WARNING)
    try:
        from src.retrieval import runtime
        from src.retrieval.base import retrieve_detailed

        questions = load_questions(args.questions)
        runtime.warmup()  # 생성 잠금·색인 일관성 확인 (실패 시 RetrievalError)
        index = verified_index(runtime, official=official, allow_unverified=args.allow_unverified_index)
        summaries = run(questions, args.methods, lambda q, m: retrieve_detailed(q, method=m), runtime.store(), out,
                        runtime.bm25().fingerprint, index, gold_chunks=load_gold_chunks(args.questions))
    except ManifestError as e:
        where = "공식 로그" if official else "scratch (개발 중이면 --allow-unverified-index로 실행 가능)"
        print(f"[실패] 색인 검증 실패로 시작하지 않음 — {where}: {e}", file=sys.stderr)
        return 1
    except (RetrievalError, ValueError, OSError) as e:
        print(f"[실패] {e}", file=sys.stderr)
        return 1
    print(f"→ {out} (질문 {len(questions)}개 × 구성 {len(args.methods)}개, 색인 검증 {'OK' if index['verified'] else '안 됨'})")
    for s in summaries:
        hit = f"{s['hit5']}/{s['scored']}" if s["scored"] else "정답 쪽 없음"
        llm = (f" · 재정렬 성공 {s.get('rerank_success')}/{s.get('rerank_attempted')} (B 순서 복귀 "
               f"{s['rerank_fallbacks'] or '-'} {s['rerank_fallback_reasons'] or ''}, 비단일 모델 질문 건너뜀 "
               f"{s.get('rerank_skipped', 0)}) · LLM 토큰 {s['llm_tokens']}"
               if s["method"] == "C_rerank" else "")
        cmp = (f" · 비교 질문 양쪽 근거 top5(쪽) {s.get('comparison_full5')}/{s['comparison_total']}"
               if s.get("comparison_total") else "")
        chunk = ""
        if s.get("chunk_scored"):  # 검증된 정답 청크가 있는 문항만
            chunk = (f" · [청크 기준, 검증 {s['chunk_scored']}문항] Hit@5 {s['chunk_hit5']}/{s['chunk_scored']}"
                     f" · Recall@20 {s['chunk_recall20']}/{s['chunk_scored']}")
            if s.get("chunk_comparison_total"):
                chunk += f" · 양쪽 근거 top5 {s['chunk_comparison_full5']}/{s['chunk_comparison_total']}"
        print(f"  {s['run_id']}: [쪽 기준] Hit@5 {hit} · Recall@20 {s.get('recall20')}/{s['scored']} · "
              f"MRR@20 {s['mrr20']} · 검색 오류 {s['errors']}{s['error_ids'] or ''} · 성공 검색 P95 "
              f"{s['latency_p95_ok_ms']}ms · 놓친 문항 {s['misses'] or '-'} · 후보 단계 누락 "
              f"{s.get('recall_misses') or '-'}{cmp}{chunk} · 모델 범위 혼입 {s.get('scope_violations', 0)}{llm}")
    if args.strict and any(s["errors"] for s in summaries):
        print("[실패] --strict: 검색 오류가 있음", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
