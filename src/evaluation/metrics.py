"""원본 로그 → 지표. 분모 규칙은 발제문 STEP 6 기준.

- Answer Accuracy   = 답변 점수 합 / 전체 채점 문항 (오류·타임아웃·누락 0, 정답형 거부 = 오답)
- Evidence Accuracy = 근거 점수 합 / 거부 제외 정답형 (실패 문항은 0점으로 포함)
- Hit@5             = 상위 5개 안에 정답 근거 / 정답형 문항 수
- Abstention Acc.   = (정답형 응답 + 근거없음 올바른 거부) / 전체
- Latency           = 완료 응답의 평균·P50·P95 ms (+ 완료 n, 오류·타임아웃 건수)
- Tokens / Cost     = 재시도 포함 합 / 전체 시도 문항 수
- Success / Timeout = (정상 답변+처리된 거부) / 전체, 60초 초과 / 전체

공식 점수(Composite) = 100 × (0.70 × Answer + 0.30 × Evidence). Hit@5·P95·토큰·비용은 참고 지표.

[가정] 공식 채점기의 문항별 배점은 공개되지 않았다. 여기 값은 팀 내부 추정이다.
- 답변 점수: questions.json의 key_facts(핵심 사실) 포함 비율. key_facts가 없으면 미채점(None).
- 근거 점수: evidence 앞 5개 중 정답 (문서, PDF 쪽)이 있으면 1, pdf_page 없이 문서만 맞으면 DOC_ONLY_CREDIT.
"""
from __future__ import annotations

import math
import re
from statistics import mean

from src.common.config import EVIDENCE_SCORED, HIT_K

DOC_ONLY_CREDIT = 0.5  # [가정] "pdf_page 생략 시 문서 일치만 인정"의 배점을 모르므로 절반으로 둔다
CHUNK_ID_PAGE = re.compile(r"^(?P<doc>[^#]+)#p(?P<page>\d+)#")  # 예: MAN-LASER-CVL2508#p622#02


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


# ------------------------------------------------------------------ 문항별 점수
def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text or "").lower()


def answer_score(answer: str | None, key_facts: list) -> float | None:
    """key_facts 항목 하나는 문자열 또는 '이 중 하나' 목록. 공백 무시 포함 여부."""
    if not key_facts:
        return None
    a = _norm(answer or "")
    hit = 0
    for fact in key_facts:
        options = fact if isinstance(fact, list) else [fact]
        hit += any(_norm(o) in a for o in options)
    return hit / len(key_facts)


def _gold_set(gold: list[dict]) -> set[tuple[str, int]]:
    return {(g["document_id"], int(g["pdf_page"])) for g in gold}


def evidence_score(evidence: list[dict], gold: list[dict]) -> float:
    top = [e for e in (evidence or [])[:EVIDENCE_SCORED] if isinstance(e, dict)]
    gold_pages = _gold_set(gold)
    if any((e.get("document_id"), e.get("pdf_page")) in gold_pages for e in top):
        return 1.0
    gold_docs = {d for d, _ in gold_pages}
    if any(e.get("pdf_page") is None and e.get("document_id") in gold_docs for e in top):
        return DOC_ONLY_CREDIT
    return 0.0


def hit_at_k(retrieved_chunk_ids: list[str] | None, gold: list[dict], k: int = HIT_K) -> bool | None:
    """chunk_id(문서#p쪽#순번)에서 쪽을 읽어 정답 쪽이 상위 k개에 있는지. ID가 없으면 None."""
    if not retrieved_chunk_ids:
        return None
    gold_pages = _gold_set(gold)
    for cid in retrieved_chunk_ids[:k]:
        m = CHUNK_ID_PAGE.match(cid or "")
        if m and (m["doc"], int(m["page"])) in gold_pages:
            return True
    return False


def score_item(question: dict, row: dict) -> dict:
    """row = run.py가 남긴 한 문항 로그. 반환값은 row['scores']에 들어간다."""
    answerable = question.get("answerable", True)
    completed = row["kind"] == "ok" and not row.get("contract_fail", False)
    abstained = bool(row.get("abstained")) if completed else False
    s = {"completed": completed, "abstained": abstained, "answer": 0.0, "evidence": None,
         "hit5": None, "abstain_ok": False, "unjust_refusal": False}

    if not completed:  # 오류·타임아웃·형식 오류 = 0점 (답변·근거 분모 모두 포함)
        if answerable:
            s["hit5"] = False
            s["evidence"] = 0.0
        return s

    if not answerable:
        s["abstain_ok"] = abstained
        s["answer"] = 1.0 if abstained else 0.0
        return s

    s["hit5"] = hit_at_k(row.get("retrieved_chunk_ids"), question.get("gold_evidence", []))
    if abstained:  # 정답형 거부 = 오답, Evidence 분모에서 제외
        s["unjust_refusal"] = True
        return s
    s["abstain_ok"] = True
    s["answer"] = answer_score(row.get("answer"), question.get("key_facts", []))
    s["evidence"] = evidence_score(row.get("evidence") or [], question.get("gold_evidence", []))
    return s


# ------------------------------------------------------------------ 집계
def _avg(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def summarize(rows: list[dict]) -> dict:
    """rows는 scores가 채워진 로그. 반환값은 지표 8종 + 추정 Composite."""
    n = len(rows)
    sc = [r["scores"] for r in rows]
    answerable = [r for r in rows if r.get("answerable", True)]

    ans_scored = [s["answer"] for s in sc if s["answer"] is not None]
    unscored = sum(1 for s in sc if s["answer"] is None)
    ev = [s["evidence"] for s in sc if s["evidence"] is not None]
    hits = [r["scores"]["hit5"] for r in answerable if r["scores"]["hit5"] is not None]
    lat = [r["latency_ms"] for r in rows if r["scores"]["completed"]]
    tokens = [(r.get("usage") or {}).get("total_tokens") or 0 for r in rows]

    answer_acc = _avg(ans_scored)
    evidence_acc = _avg(ev)
    composite = None
    if answer_acc is not None and evidence_acc is not None:
        composite = 100 * (0.70 * answer_acc + 0.30 * evidence_acc)

    return {
        "n": n,
        "answer_accuracy": answer_acc,
        "answer_unscored": unscored,  # key_facts 없어 자동 채점 못 한 문항 수 (사람이 확인)
        "evidence_accuracy": evidence_acc,
        "evidence_n": len(ev),
        "hit_at_5": _avg([float(h) for h in hits]),
        "hit_n": len(hits),
        "abstention_accuracy": _avg([float(s["abstain_ok"]) for s in sc]),
        "unjust_refusals": sum(s["unjust_refusal"] for s in sc),
        "success_rate": _avg([float(s["completed"]) for s in sc]),
        "timeout_rate": _avg([float(r["kind"] == "timeout") for r in rows]),
        "errors": sum(1 for r in rows if r["kind"] not in ("ok", "timeout")),
        "contract_fails": sum(1 for r in rows if r["kind"] == "ok" and r.get("contract_fail")),
        "timeouts": sum(1 for r in rows if r["kind"] == "timeout"),
        "retries": sum(max(0, r.get("attempts", 1) - 1) for r in rows),
        "latency_ms": {
            "completed_n": len(lat),
            "mean": round(mean(lat), 1) if lat else None,
            "p50": percentile(lat, 50),
            "p95": percentile(lat, 95),
            "max": max(lat) if lat else None,
        },
        "tokens_per_item": _avg([float(t) for t in tokens]),
        "composite_estimate": composite,
    }
