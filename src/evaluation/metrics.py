"""원본 로그 → 지표. 분모 규칙은 발제문 STEP 6 기준.

- Answer Accuracy = 답변 점수 합 / 전체 채점 문항 (오류·타임아웃·누락 0, 정답형 거부 = 오답)
- Evidence Accuracy = v2는 거부 제외 정답형, v3는 답변 가능 전체 (부당 보류·실패 0점)
- Hit@5 = 상위 5개 안에 정답 근거 / 정답형 문항 수
- Abstention Acc. = (정답형 응답 + 근거없음 올바른 거부) / 전체
- Latency = 완료 응답의 평균·P50·P95 ms (+ 완료 n, 오류·타임아웃 건수)
- Tokens / Cost = 재시도 포함 합 / 전체 시도 문항 수
- Success / Timeout = (정상 답변+처리된 거부) / 전체, 60초 초과 / 전체

공식 점수(Composite) = 100 × (0.70 × Answer + 0.30 × Evidence). Hit@5·P95·토큰·비용은 참고 지표.

[가정] 공식 채점기의 문항별 배점은 공개되지 않았다. 여기 값은 팀 내부 추정이다.
- 답변 점수: questions.json의 key_facts(핵심 사실) 포함 비율. key_facts가 없으면 미채점(None).
- 근거 점수: evidence 앞 5개 중 정답 (문서, PDF 쪽)이 있으면 1, pdf_page 없이 문서만 맞으면 DOC_ONLY_CREDIT.
- model_claims가 있으면 답변 점수는 key_facts 대신 모델별 지원·미지원 판정이 맞은 비율.
- evidence_match: "all"이면 근거가 여러 쪽에 나뉜 문항에서 정답 쪽을 모두 찾아야 만점(찾은 비율).
  Hit@5도 모든 쪽이 상위 5개에 있어야 True.
- gold_chunk_ids가 있으면 청크 단위 Hit@5(hit5_chunk)도 계산 — 같은 쪽의 다른 모델·항목 행과 구분.
  gold_chunk_match가 "all"이면 모든 라벨 청크가 Top5에 있어야 True.
"""
from __future__ import annotations

import math
import re
import unicodedata
from decimal import Decimal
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


_INLINE_SOURCE_ID = re.compile(r"\[(?:MAN|QSG)-[A-Z0-9-]+#p\d+#\d+\]", re.I)
_THOUSANDS = re.compile(r"(?<![\d,])\d{1,3}(?:,\d{3})+(?![\d,])")


def _answer_text_for_scoring(text: str | None) -> str:
    # Numeric page/row identifiers are not answer facts. Do not remove [메뉴] etc.
    text = _INLINE_SOURCE_ID.sub("", text or "")
    return _THOUSANDS.sub(lambda m: m.group().replace(",", ""), text)


SCORER_REVISION = "day4-equivalence-v2"

_COUNT_WORDS = {"한": "1", "두": "2", "세": "3", "네": "4", "다섯": "5", "여섯": "6",
                "일곱": "7", "여덟": "8", "아홉": "9", "열": "10"}
_COUNT_RE = re.compile(r"(?<![가-힣A-Za-z0-9])(" + "|".join(_COUNT_WORDS) +
                       r")\s*(자리|회|개|장|매|단계|시간|쪽)(?![가-힣]*[A-Za-z0-9])")


def _equivalent_text(text: str | None) -> str:
    value = unicodedata.normalize("NFKC", _answer_text_for_scoring(text))
    value = _COUNT_RE.sub(lambda m: _COUNT_WORDS[m[1]] + m[2], value)
    # Typography only; no cross-unit dimensional conversion or rounding.
    value = re.sub(r"(?<=\d)\s*(?:gsm|g\s*/\s*m2)(?![A-Za-z0-9])", " g/m2", value, flags=re.I)
    value = re.sub(r"(?<=\d)\s*[–—〜∼~]\s*(?=\d)", "-", value)
    value = value.replace("−", "-")
    return value


# Match complete numeric tokens, not substrings of other numbers or model IDs.
# ASCII letters immediately after a numeric token are allowed only for a
# recognized measurement unit. A bare numeric label cannot verify unit or
# model scope; use structured claims for those requirements.
_BARE_NUMBER = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?")
_NUMBER_TOKEN = re.compile(r"(?<![0-9A-Za-z.+-])[+-]?[0-9]+(?:\.[0-9]+)?(?![0-9]|[.,]\d)")
_NUMBER_RANGE = re.compile(
    r"(?<![0-9A-Za-z.+-])([+-]?[0-9]+(?:\.[0-9]+)?)\s*-\s*"
    r"([+-]?[0-9]+(?:\.[0-9]+)?)(?![0-9]|[.,]\d)")
_MEASUREMENT_SUFFIX = re.compile(
    r"(?:g/m2|kwh|wh|mah|khz|mhz|ghz|mm|cm|km|kg|mg|ml|ms|dpi|ppm|ipm|gsm|"
    r"kb|mb|gb|tb|hz|kw|mw|mv|ma|db|in|m|g|l|s|h|w|v|a)(?![a-z0-9])", re.I)


def _bare_number_matches(answer: str, expected: str) -> bool:
    target = Decimal(expected)
    # The right endpoint in a recognized range is not a negative number.
    # Standalone signed numbers still preserve their sign.
    for match in _NUMBER_RANGE.finditer(answer):
        tail = answer[match.end():]
        if tail and re.match(r"[a-z]", tail, re.I) and not _MEASUREMENT_SUFFIX.match(tail):
            continue
        if target in (Decimal(match[1]), Decimal(match[2])):
            return True
    for match in _NUMBER_TOKEN.finditer(answer):
        tail = answer[match.end():]
        if tail and re.match(r"[a-z]", tail, re.I) and not _MEASUREMENT_SUFFIX.match(tail):
            continue
        if Decimal(match.group()) == target:
            return True
    return False


def _fact_matches(answer: str, fact: str) -> bool:
    needle = _norm(_equivalent_text(fact))
    if not needle:
        return False
    if _BARE_NUMBER.fullmatch(needle):
        return _bare_number_matches(answer, needle)
    # Keep answer word boundaries before matching numbers. Compacting the
    # whole answer first would join "PIN 4자리" into "PIN4자리".
    pieces = re.findall(r"[0-9]+(?:\.[0-9]+)*|[^0-9]", needle)
    pattern = r"\s*".join(re.escape(part) for part in pieces)
    if needle[0].isdigit():
        pattern = r"(?<![0-9A-Za-z.+-])" + pattern
    if needle[-1].isdigit():
        pattern += r"(?![0-9A-Za-z]|[.,]\d)"
    # Exact explicit support predicates cannot be credited in a negative
    # clause merely because they share a substring. Other semantic labels
    # still require manual review rather than inferred synonyms.
    positive = needle in {"지원", "지원합니다", "가능", "가능합니다", "사용가능"}
    for match in re.finditer(pattern, answer, re.I):
        if positive:
            start = max(answer.rfind(sep, 0, match.start()) for sep in ("\n", ".", ";", "!", "?")) + 1
            end = min([pos for sep in ("\n", ".", ";", "!", "?")
                       if (pos := answer.find(sep, match.end())) >= 0] or [len(answer)])
            clause = _norm(answer[start:end])
            if NEG_RE.search(clause) or "불가능" in clause or "할수없" in clause:
                continue
        return True
    return False


def legacy_answer_score(answer: str | None, key_facts: list) -> float | None:
    if not key_facts:
        return None
    a = _norm(_answer_text_for_scoring(answer))
    return sum(any(_norm(_answer_text_for_scoring(o)) in a
                   for o in (fact if isinstance(fact, list) else [fact])) for fact in key_facts) / len(key_facts)


def answer_score(answer: str | None, key_facts: list) -> float | None:
    """Conservative orthographic equivalence, still an internal partial-credit estimator."""
    if not key_facts:
        return None
    a = _equivalent_text(answer).lower()
    return sum(any(_fact_matches(a, o) for o in (fact if isinstance(fact, list) else [fact]))
               for fact in key_facts) / len(key_facts)


# ------------------------------------------------------------------ 모델별 지원 판정 (model_claims)
# 비교 질문("A와 B 중 ~를 지원하는 모델은?")은 key_facts 부분 문자열로 채점하면
# 판정을 뒤바꾼 답·"둘 다 지원"도 만점이 되고, 부정 표현이 목록과 다르면 정답이 0.5가 된다.
# model_claims = [{"model": "MFC-L2885DW", "supported": true}, ...] 이면
# 모델마다 자기 구간의 긍정·부정으로 채점한다.
MODEL_CODE_RE = re.compile(r"(?:DCP|MFC|HL)-[A-Z]{1,2}\d{3,4}(?:DWXL|DW)")
# 공백을 지운 문자열(_norm) 기준. 부정을 먼저 본다("지원하지 않" 안에 "지원"이 있으므로).
NEG_RE = re.compile(r"지원하지않|지원되지않|지원안|미지원|불가|안됩니다|되지않"
                    r"|않습니다|않음|않으며|않고|않아|않는"
                    r"|없습니다|없음|없으며|없고|없어|없다|아닙니다|아님|아니며|아니고|아니다")
POS_RE = re.compile(r"지원|가능|있습니다|있음|됩니다")
CONNECTOR_RE = re.compile(r"^(?:와|과|,|및|그리고|와함께)$")


def _polarity(text: str) -> bool | None:
    t = _norm(text)
    if NEG_RE.search(t):
        return False
    if POS_RE.search(t):
        return True
    return None


# 절 경계: 줄바꿈·문장 끝·쉼표·세미콜론, 그리고 "~이고/하고/이며/하며" 뒤 공백
CLAUSE_SPLIT_RE = re.compile(r"[\r\n]+|(?<=[.!?。])\s+|[,，;]|(?<=이고|하고|이며|하며)\s")


def _model_segments(answer: str) -> list[tuple[str, str]]:
    """절마다 모델 코드 위치에서 잘라 (모델, 그 모델 구간) 목록을 만든다.
    절의 첫 모델은 절 앞부분도 포함("지원하는 모델은 X" 형태)."""
    out: list[tuple[str, str]] = []
    for sent in CLAUSE_SPLIT_RE.split(answer or ""):
        found = list(MODEL_CODE_RE.finditer(sent))
        for i, m in enumerate(found):
            start = 0 if i == 0 else m.start()
            end = found[i + 1].start() if i + 1 < len(found) else len(sent)
            out.append((m.group(), sent[start:end]))
    return out


def model_claims_score(answer: str | None, claims: list[dict]) -> float | None:
    """모델별 지원 여부 판정이 맞은 비율. 같은 모델의 구간이 서로 반대로 말하면 오답."""
    if not claims:
        return None
    segs = _model_segments(_answer_text_for_scoring(answer))
    pols: list[bool | None] = [_polarity(text) for _, text in segs]
    # "A와 B 모두 지원"처럼 모델 뒤가 접속어뿐인 구간은 다음 구간의 판정을 따른다.
    for i in range(len(segs) - 2, -1, -1):
        model, text = segs[i]
        tail = _norm(text.split(model, 1)[-1])
        if pols[i] is None and CONNECTOR_RE.match(tail or ","):
            pols[i] = pols[i + 1]
    by_model: dict[str, set[bool]] = {}
    for (model, _), p in zip(segs, pols):
        if p is not None:
            by_model.setdefault(model, set()).add(p)
    hit = 0
    for c in claims:
        got = by_model.get(c["model"])
        if got:
            hit += got == {bool(c["supported"])}
        elif not c["supported"]:
            # 언급이 없는 모델의 미지원은 다른 모델을 "X만 지원"으로 한정한 경우만 인정
            hit += any(p is True and f"{m}만" in _norm(t).upper()
                       for (m, t), p in zip(segs, pols) if m != c["model"])
    return hit / len(claims)


def _gold_set(gold: list[dict]) -> set[tuple[str, int]]:
    return {(g["document_id"], int(g["pdf_page"])) for g in gold}


def evidence_score(evidence: list[dict], gold: list[dict], require_all: bool = False) -> float:
    """require_all이면 정답 쪽이 여러 개일 때 찾은 쪽 비율(전부 찾아야 1)."""
    top = [e for e in (evidence or [])[:EVIDENCE_SCORED] if isinstance(e, dict)]
    gold_pages = _gold_set(gold)
    found = {(e.get("document_id"), e.get("pdf_page")) for e in top} & gold_pages
    if found:
        return len(found) / len(gold_pages) if require_all else 1.0
    gold_docs = {d for d, _ in gold_pages}
    if any(e.get("pdf_page") is None and e.get("document_id") in gold_docs for e in top):
        return DOC_ONLY_CREDIT
    return 0.0


def hit_at_k(retrieved_chunk_ids: list[str] | None, gold: list[dict], k: int = HIT_K,
             require_all: bool = False) -> bool | None:
    """chunk_id(문서#p쪽#순번)에서 쪽을 읽어 정답 쪽이 상위 k개에 있는지. ID가 없으면 None.
    require_all이면 정답 쪽이 모두 상위 k개에 있어야 True."""
    if not retrieved_chunk_ids:
        return None
    gold_pages = _gold_set(gold)
    pages = set()
    for cid in retrieved_chunk_ids[:k]:
        m = CHUNK_ID_PAGE.match(cid or "")
        if m:
            pages.add((m["doc"], int(m["page"])))
    return gold_pages <= pages if require_all else bool(gold_pages & pages)


def chunk_hit_at_k(retrieved_chunk_ids: list[str] | None, gold_chunk_ids: list[str] | None,
                   k: int = HIT_K, *, require_all: bool = False) -> bool | None:
    """정답 청크(사양 행) 자체가 상위 k개에 있는지. 정답 청크 라벨이나 검색 ID가 없으면 None."""
    if not gold_chunk_ids or not retrieved_chunk_ids:
        return None
    gold = set(gold_chunk_ids)
    top = set(retrieved_chunk_ids[:k])
    return gold <= top if require_all else bool(gold & top)


def score_item(question: dict, row: dict) -> dict:
    """row = run.py가 남긴 한 문항 로그. 반환값은 row['scores']에 들어간다."""
    answerable = question.get("answerable", True)
    completed = row["kind"] == "ok" and not row.get("contract_fail", False)
    abstained = bool(row.get("abstained")) if completed else False
    require_all = question.get("evidence_match") == "all"
    s = {"completed": completed, "abstained": abstained, "answer": 0.0, "evidence": None,
         "hit5": None, "hit5_chunk": None, "abstain_ok": False, "unjust_refusal": False}

    if not completed:  # 오류·타임아웃·형식 오류 = 0점 (답변·근거 분모 모두 포함)
        if answerable:
            s["hit5"] = False
            s["evidence"] = 0.0
            if question.get("gold_chunk_ids"):
                s["hit5_chunk"] = False
        return s

    if not answerable:
        s["abstain_ok"] = abstained
        s["answer"] = 1.0 if abstained else 0.0
        return s

    s["hit5"] = hit_at_k(row.get("retrieved_chunk_ids"), question.get("gold_evidence", []),
                         require_all=require_all)
    s["hit5_chunk"] = chunk_hit_at_k(
        row.get("retrieved_chunk_ids"), question.get("gold_chunk_ids"),
        require_all=question.get("gold_chunk_match") == "all",
    )
    if abstained:
        s["unjust_refusal"] = True
        if row.get("document_profile") == "v3":
            s["evidence"] = 0.0
        return s
    s["abstain_ok"] = True
    if question.get("model_claims"):
        s["answer"] = model_claims_score(row.get("answer"), question["model_claims"])
    else:
        s["answer"] = answer_score(row.get("answer"), question.get("key_facts", []))
    s["evidence"] = evidence_score(row.get("evidence") or [], question.get("gold_evidence", []),
                                   require_all=require_all)
    return s


# ------------------------------------------------------------------ 집계
def _avg(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def reported_tokens(row: dict) -> tuple[int | None, str]:
    usage = row.get("usage")
    if usage is None:
        return None, "missing"
    if not isinstance(usage, dict):
        return None, "invalid"
    values = [usage.get(key) for key in ("input_tokens", "output_tokens", "total_tokens")]
    if any(value is None for value in values):
        return None, "missing"
    if any(type(value) is not int or value < 0 for value in values):
        return None, "invalid"
    input_tokens, output_tokens, total = values
    return (total, "reported") if input_tokens + output_tokens == total else (None, "mismatch")


def summarize(rows: list[dict]) -> dict:
    """rows는 scores가 채워진 로그. 반환값은 지표 8종 + 추정 Composite."""
    n = len(rows)
    sc = [r["scores"] for r in rows]
    answerable = [r for r in rows if r.get("answerable", True)]

    ans_scored = [s["answer"] for s in sc if s["answer"] is not None]
    unscored = sum(1 for s in sc if s["answer"] is None)
    profiles = {r.get("document_profile", "v2") for r in rows}
    if len(profiles) > 1:
        raise ValueError("Cannot aggregate different document profiles; rescore to one profile first")
    # Older logs may have no per-item Evidence for an unjust abstention.
    answerable_ev = [r["scores"]["evidence"] or 0.0 for r in answerable]
    if profiles == {"v3"}:
        ev = answerable_ev
    else:
        ev = [s["evidence"] for s in sc if s["evidence"] is not None]
    hits = [r["scores"]["hit5"] for r in answerable if r["scores"]["hit5"] is not None]
    chunk_hits = [r["scores"].get("hit5_chunk") for r in answerable
                  if r["scores"].get("hit5_chunk") is not None]
    lat = [r["latency_ms"] for r in rows if r["scores"]["completed"]]
    all_lat = [v for r in rows if type(v := r.get("latency_ms")) in (int, float)
               and math.isfinite(v) and v >= 0]
    usage = [reported_tokens(r) for r in rows]
    tokens = [total for total, _ in usage if total is not None]
    unanswerable = [r["scores"] for r in rows if not r.get("answerable", True)]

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
        "hit_at_5_chunk": _avg([float(h) for h in chunk_hits]),  # gold_chunk_ids 라벨이 있는 문항만
        "hit_chunk_n": len(chunk_hits),
        "abstention_accuracy": _avg([float(s["abstain_ok"]) for s in sc]),
        "correct_abstention_rate": _avg([float(s["abstain_ok"]) for s in unanswerable]),
        "correct_abstention_n": len(unanswerable),
        "false_answers": sum(s["completed"] and not s["abstained"] for s in unanswerable),
        "internal_evidence_accuracy": _avg(answerable_ev),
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
        "latency_all_outcomes_ms": {
            "measured": len(all_lat), "missing": n - len(all_lat),
            "p50": percentile(all_lat, 50), "p95": percentile(all_lat, 95),
            "max": max(all_lat, default=None),
        },
        "tokens_per_item": _avg(tokens) if len(tokens) == n else None,
        "reported_tokens_per_measured_item": _avg(tokens),
        "usage_counts": {status: sum(state == status for _, state in usage)
                         for status in ("reported", "missing", "invalid", "mismatch")},
        "composite_estimate": composite,
    }
