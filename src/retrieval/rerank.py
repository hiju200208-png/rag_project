"""C · LLM 재정렬. B Hybrid 후보를 gpt-6-luna가 0~10점으로 매기고 (점수 높은 순, 같으면 B 순위) 다시 정렬한다.

- 공식 평가 규칙: 질문 처리 중 생성형 LLM 호출은 gpt-6-luna만. 실제 SDK usage(토큰)를 돌려주어
  API 담당이 /agent/invoke의 usage에 합산할 수 있게 한다 (추정값 금지).
- 호출 대상은 LLM 최대 1회. 기본 분기에서 비교·모델 미지정은 재정렬하지 않는다. 옵션을 끄면 비교 후보를 한 번에 채점한다.
- 재정렬 응답 해석 실패는 B 순서로 복귀한다. API 호출 장애는 검색 오류로 전달해 정상 답변으로 숨기지 않는다.
- 프롬프트는 파일로 버전 관리: src/retrieval/prompts/<prompt_version>.txt
"""
from __future__ import annotations

import json
import math
import os
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import pairwise
from pathlib import Path

from src.common.config import RETRIEVAL
from src.common.errors import RetrievalError
from src.retrieval.corpus import ChunkStore

OFFICIAL_LLM = "gpt-6-luna"
PROMPT_DIR = Path(__file__).parent / "prompts"
Hits = list[tuple[str, float]]


@dataclass
class LlmReply:
    text: str
    input_tokens: int
    output_tokens: int


LlmFn = Callable[[str], LlmReply]


@dataclass
class LlmUsage:
    """이 검색에서 실제로 쓴 생성형 LLM 토큰 (SDK가 돌려준 값). /agent/invoke usage에 합산한다."""

    model: str = OFFICIAL_LLM
    input_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def as_dict(self) -> dict:
        return {"model": self.model, "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "total_tokens": self.total_tokens, "calls": self.calls}


@dataclass
class RerankOutcome:
    hits: Hits  # 재정렬 후 (chunk_id, 재정렬 점수). 실패 시 B 순서·B 점수 그대로
    before: dict[str, tuple[int, float]]  # chunk_id → (B 순위, B 점수)
    usage: LlmUsage = field(default_factory=LlmUsage)
    fallback: str | None = None  # None이면 재정렬 성공. 아니면 실패 이유
    fallback_detail: str | None = None  # 실패 상세 (예: 점수 없는 후보 3/20개)
    latency_ms: float = 0.0
    skipped: str | None = None

    def info(self) -> dict:
        info = {"fallback": self.fallback, "fallback_detail": self.fallback_detail, "latency_ms": self.latency_ms,
                "usage": self.usage.as_dict(),
                "prompt_version": cfg()["prompt_version"],
                "before": {cid: {"rank": r, "score": round(s, 6)} for cid, (r, s) in self.before.items()}}
        if self.skipped is not None:
            info["skipped"] = self.skipped
        return info


class RerankFailed(Exception):
    def __init__(self, reason: str, usage: LlmUsage | None = None, detail: str | None = None):
        super().__init__(reason)
        self.reason = reason
        self.usage = usage or LlmUsage()
        self.detail = detail


def cfg() -> dict:
    return RETRIEVAL["C_rerank"]


def llm_model() -> str:
    name = cfg()["llm_model"]
    if name != OFFICIAL_LLM:
        raise ValueError(f"공식 생성 모델이 아님: {name} (허용: {OFFICIAL_LLM})")
    return name


@lru_cache(maxsize=1)
def _client():
    from dotenv import load_dotenv
    from openai import OpenAI

    load_dotenv()
    if not os.environ.get("OPENAI_API_KEY"):
        raise RerankFailed("no_api_key")
    return OpenAI(timeout=float(cfg()["timeout_s"]), max_retries=int(cfg()["max_retries"]))


def openai_llm(prompt: str, client=None) -> LlmReply:
    """gpt-6-luna 1회 호출. 토큰은 SDK usage 그대로 (없으면 0이 아니라 실패로 본다)."""
    client = client or _client()
    extra = {}
    if cfg().get("temperature") is not None:  # gpt-6-luna는 기본값만 허용 → 설정이 없으면 보내지 않는다
        extra["temperature"] = cfg()["temperature"]
    if cfg().get("max_output_tokens"):
        extra["max_completion_tokens"] = int(cfg()["max_output_tokens"])
    try:
        resp = client.chat.completions.create(
            model=llm_model(), messages=[{"role": "user", "content": prompt}], **extra)
    except Exception as e:  # 타임아웃·연결·4xx/5xx
        name = type(e).__name__
        # 운영진 장애 문의에 필요한 정보만 보존한다. 예외 원문에는 민감정보가 섞일 수 있어 기록하지 않는다.
        status = getattr(e, "status_code", None)
        request_id = getattr(e, "request_id", None)
        detail = " ".join(part for part in (
            f"status={status}" if isinstance(status, int) else "",
            f"provider_request_id={request_id}" if request_id else "",
        ) if part) or None
        raise RerankFailed("timeout" if "Timeout" in name else f"api_error:{name}", detail=detail) from e
    usage = getattr(resp, "usage", None)
    if usage is None:
        raise RerankFailed("no_usage")  # 토큰을 추정하지 않는다
    return LlmReply(text=resp.choices[0].message.content or "", input_tokens=int(usage.prompt_tokens),
                    output_tokens=int(usage.completion_tokens))


@lru_cache(maxsize=4)
def load_prompt(version: str) -> str:
    return (PROMPT_DIR / f"{version}.txt").read_text(encoding="utf-8")


def _flat(s: str) -> str:
    return " ".join(s.split())


def excerpt(text: str, query: str, limit: int, mode: str = "head") -> str:
    """재정렬 프롬프트에 넣을 청크 발췌 (원문 그대로, 요약·재작성 없음).

    head : 앞에서 limit자.
    focus: limit자를 넘는 청크만, 첫 줄(절차 1단계·표 머리) + 질문 토큰과 많이 겹치는 줄을 **원문 순서대로** 이어 붙인다.
           빠진 줄 자리는 " … ". 질문과 겹치는 줄이 없으면 head와 같다.
    """
    flat = _flat(text)
    if mode == "head" or len(flat) <= limit:
        return flat[:limit]
    if mode != "focus":
        raise ValueError(f"알 수 없는 발췌 방식: {mode}")
    from src.retrieval.tokenizer import tokenize

    lines = [_flat(x) for x in text.split("\n") if x.strip()]
    q = set(tokenize(query))
    overlap = [(len(q & set(tokenize(line))), i) for i, line in enumerate(lines)]
    keep = {0}

    def size(idx: set[int]) -> int:
        chosen = sorted(idx)
        gaps = sum(1 for a, b in pairwise(chosen) if b != a + 1) + (chosen[-1] != len(lines) - 1)
        return sum(len(lines[i]) for i in chosen) + len(chosen) - 1 + 3 * gaps

    for score, i in sorted(overlap, key=lambda x: (-x[0], x[1])):
        if score == 0:
            break
        if i not in keep and size(keep | {i}) <= limit:
            keep.add(i)
    chosen = sorted(keep)
    out = lines[chosen[0]]
    for a, b in pairwise(chosen):
        out += (" " if b == a + 1 else " … ") + lines[b]
    if chosen[-1] != len(lines) - 1:
        out += " …"
    return out[:limit]


def build_prompt(query: str, models: Sequence[str], ids: Sequence[str], store: ChunkStore) -> str:
    limit = int(cfg()["max_chars_per_candidate"])
    mode = cfg().get("excerpt_mode", "head")
    lines = []
    for n, cid in enumerate(ids, 1):
        c = store.get(cid)
        text = excerpt(c.text, query, limit, mode)
        lines.append(f"[{n}] (PDF {c.pdf_page}쪽 · {c.section or '-'}) [적용 모델: {', '.join(c.applicable_models)}]\n"
                     f"{text}")
    return load_prompt(cfg()["prompt_version"]).format(
        question=query, models=", ".join(models) if models else "(명시 없음)", candidates="\n\n".join(lines))


class ScoreError(ValueError):
    """재정렬 응답을 믿을 수 없음. reason = parse_error | invalid_scores | incomplete_scores, detail = 사람이 읽을 이유."""

    def __init__(self, reason: str, detail: str):
        super().__init__(f"{reason}: {detail}")
        self.reason, self.detail = reason, detail


def _no_duplicate_keys(pairs: list[tuple[str, object]]) -> dict:
    keys = [k for k, _ in pairs]
    dup = sorted({k for k in keys if keys.count(k) > 1})
    if dup:
        raise ScoreError("invalid_scores", f"같은 후보 번호가 두 번 이상 나옴: {dup}")
    return dict(pairs)


def _reject_constant(name: str):
    raise ScoreError("invalid_scores", f"유한한 수가 아닌 값: {name}")  # NaN·Infinity·-Infinity


_ID_STRING = re.compile(r"[1-9][0-9]*")  # "1", "12" — 앞자리 0·부호·소수점·공백 불가


def _candidate_id(k: object) -> int:
    """후보 번호는 JSON 정수(bool 제외) 또는 정규화된 양의 정수 문자열만 허용한다.

    int()로 바꾸면 1.9→1, true→1, "01"→1처럼 다른 번호로 읽히므로 형식을 먼저 검사한다.
    0·음수·범위 밖 번호는 호출한 쪽에서 1..n 범위 검사로 거부된다.
    """
    if isinstance(k, bool):
        raise ScoreError("invalid_scores", f"후보 번호가 정수가 아님: {k!r}")
    if isinstance(k, int):
        return k
    if isinstance(k, str) and _ID_STRING.fullmatch(k):
        return int(k)
    raise ScoreError("invalid_scores", f"후보 번호가 정수가 아님: {k!r}")


def parse_scores(text: str, n: int) -> dict[int, float]:
    """LLM 응답 → {후보 번호 1..n: 0~10 점수}. **모든 후보가 올바른 점수를 받았을 때만** 돌려준다.

    JSON 앞뒤 잡문·코드블록, {"scores": {...}} / {"scores": [{"id","score"}]} / {...} 형식은 허용한다.
    아래는 ScoreError → 재정렬하지 않고 B 순서로 복귀 (불완전한 재정렬이 근거 순위를 망가뜨리지 않도록):
    - parse_error: JSON이 없거나 깨짐, 점수 목록 구조가 아님
    - invalid_scores: NaN·Infinity, 같은 번호 중복, 숫자가 아닌 값(문자열·bool·null), 0~10 밖, 없는 후보 번호
    - incomplete_scores: 점수를 받지 못한 후보가 있음
    """
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        raise ScoreError("parse_error", "응답에 JSON 객체가 없음")
    try:
        data = json.loads(m.group(0), object_pairs_hook=_no_duplicate_keys, parse_constant=_reject_constant)
    except ScoreError:
        raise
    except ValueError as e:
        raise ScoreError("parse_error", f"JSON 형식 오류: {e}") from e
    raw = data.get("scores", data) if isinstance(data, dict) else data
    if isinstance(raw, dict):
        pairs = list(raw.items())
    elif isinstance(raw, list):
        if not all(isinstance(d, dict) and "id" in d and "score" in d for d in raw):
            raise ScoreError("parse_error", "점수 목록 항목에 id·score가 없음")
        pairs = [(d["id"], d["score"]) for d in raw]
    else:
        raise ScoreError("parse_error", f"점수 구조가 객체·목록이 아님: {type(raw).__name__}")
    out: dict[int, float] = {}
    for k, v in pairs:
        i = _candidate_id(k)
        if not 1 <= i <= n:
            raise ScoreError("invalid_scores", f"없는 후보 번호: {i} (후보 1~{n})")
        if i in out:
            raise ScoreError("invalid_scores", f"같은 후보 번호가 두 번 이상 나옴: {i}")
        if isinstance(v, bool) or not isinstance(v, int | float):
            raise ScoreError("invalid_scores", f"후보 {i}의 점수가 숫자가 아님: {v!r}")
        if not math.isfinite(v) or not 0 <= v <= 10:
            raise ScoreError("invalid_scores", f"후보 {i}의 점수가 0~10 밖: {v!r}")
        out[i] = float(v)
    missing = [i for i in range(1, n + 1) if i not in out]
    if missing:
        raise ScoreError("incomplete_scores", f"점수 없는 후보 {len(missing)}/{n}개 (예: {missing[:5]})")
    return out


def score_candidates(query: str, models: Sequence[str], ids: Sequence[str], store: ChunkStore,
                     llm_fn: LlmFn) -> tuple[dict[str, float], LlmUsage]:
    """후보 id → LLM 점수. 실패하면 RerankFailed(이유, 실제로 쓴 토큰, 상세)."""
    reply = llm_fn(build_prompt(query, models, ids, store))
    usage = LlmUsage(model=llm_model(), input_tokens=reply.input_tokens, output_tokens=reply.output_tokens, calls=1)
    try:
        scores = parse_scores(reply.text, len(ids))
    except ScoreError as e:
        raise RerankFailed(e.reason, usage, e.detail) from e  # 해석에 실패해도 실제로 쓴 토큰은 남긴다
    return {ids[i - 1]: s for i, s in scores.items()}, usage


def order(hits: Hits, scores: dict[str, float]) -> Hits:
    """(LLM 점수 높은 순, 같으면 원래 순위). 점수를 못 받은 후보는 받은 후보 뒤에 원래 순서대로."""
    pos = {cid: i for i, (cid, _) in enumerate(hits)}
    scored = sorted((cid for cid, _ in hits if cid in scores), key=lambda c: (-scores[c], pos[c]))
    rest = [cid for cid, _ in hits if cid not in scores]
    return [(c, scores[c]) for c in scored] + [(c, -1.0) for c in rest]


def rerank_lists(query: str, models: Sequence[str], lists: Sequence[Hits], store: ChunkStore,
                 llm_fn: LlmFn | None = None) -> tuple[list[Hits], RerankOutcome]:
    """B 후보 목록들(단일 질문이면 1개, 비교 질문이면 모델별)을 LLM 1회로 채점해 각각 재정렬한다."""
    llm_fn = llm_fn or openai_llm
    t0 = time.perf_counter()
    limit = int(cfg()["candidates"])
    lists = [list(h[:limit]) for h in lists]
    ids: list[str] = []
    for h in lists:
        ids += [cid for cid, _ in h if cid not in ids]
    before = {}
    for h in lists:
        for r, (cid, s) in enumerate(h, 1):
            before.setdefault(cid, (r, s))
    if ids and all(len(h) <= 1 for h in lists):
        # Scores cannot change any list order, including the subsequent interleave.
        return lists, RerankOutcome(hits=[x for h in lists for x in h], before=before,
                                    skipped="no_reorderable_candidates")
    try:
        if not ids:
            raise RerankFailed("no_candidates")
        scores, usage = score_candidates(query, models, ids, store, llm_fn)
        out = [order(h, scores) for h in lists]
        fallback, detail = None, None
    except RerankFailed as e:
        # 인증·한도·연결·시간 초과 등 공급자 호출 실패를 B 결과의 정상 200 응답으로 숨기지 않는다.
        # 응답 해석/점수 오류처럼 공급자 호출 자체는 성공한 경우에만 B 순서로 복귀한다.
        if e.reason in {"no_api_key", "no_usage", "timeout"} or e.reason.startswith("api_error:"):
            detail = f" ({e.detail})" if e.detail else ""
            raise RetrievalError(f"재정렬 LLM 호출 실패: {e.reason}{detail}") from e
        out, usage, fallback, detail = lists, e.usage, e.reason, e.detail
    return out, RerankOutcome(hits=[x for h in out for x in h], before=before, usage=usage, fallback=fallback,
                              fallback_detail=detail, latency_ms=round((time.perf_counter() - t0) * 1000, 1))
