"""C · LLM 재정렬. B Hybrid 후보를 gpt-6-luna가 0~10점으로 매기고 (점수 높은 순, 같으면 B 순위) 다시 정렬한다.

- 공식 평가 규칙: 질문 처리 중 생성형 LLM 호출은 gpt-6-luna만. 실제 SDK usage(토큰)를 돌려주어
  API 담당이 /agent/invoke의 usage에 합산할 수 있게 한다 (추정값 금지).
- 한 질문에 LLM 1회. 비교 질문도 모델별 후보를 합쳐 한 번에 채점한다.
- 실패(타임아웃·API 오류·응답 해석 실패)하면 B 순서를 그대로 돌려주고 이유를 남긴다. 검색 실패나 근거 부족으로 바꾸지 않는다.
- 프롬프트는 파일로 버전 관리: src/retrieval/prompts/<prompt_version>.txt
"""
from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from src.common.config import RETRIEVAL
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
    latency_ms: float = 0.0

    def info(self) -> dict:
        return {"fallback": self.fallback, "latency_ms": self.latency_ms, "usage": self.usage.as_dict(),
                "prompt_version": cfg()["prompt_version"],
                "before": {cid: {"rank": r, "score": round(s, 6)} for cid, (r, s) in self.before.items()}}


class RerankFailed(Exception):
    def __init__(self, reason: str, usage: LlmUsage | None = None):
        super().__init__(reason)
        self.reason = reason
        self.usage = usage or LlmUsage()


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
        raise RerankFailed("timeout" if "Timeout" in name else f"api_error:{name}") from e
    usage = getattr(resp, "usage", None)
    if usage is None:
        raise RerankFailed("no_usage")  # 토큰을 추정하지 않는다
    return LlmReply(text=resp.choices[0].message.content or "", input_tokens=int(usage.prompt_tokens),
                    output_tokens=int(usage.completion_tokens))


@lru_cache(maxsize=4)
def load_prompt(version: str) -> str:
    return (PROMPT_DIR / f"{version}.txt").read_text(encoding="utf-8")


def build_prompt(query: str, models: Sequence[str], ids: Sequence[str], store: ChunkStore) -> str:
    limit = int(cfg()["max_chars_per_candidate"])
    lines = []
    for n, cid in enumerate(ids, 1):
        c = store.get(cid)
        text = " ".join(c.text.split())[:limit]
        lines.append(f"[{n}] (PDF {c.pdf_page}쪽 · {c.section or '-'}) [적용 모델: {', '.join(c.applicable_models)}]\n"
                     f"{text}")
    return load_prompt(cfg()["prompt_version"]).format(
        question=query, models=", ".join(models) if models else "(명시 없음)", candidates="\n\n".join(lines))


def parse_scores(text: str, n: int) -> dict[int, float]:
    """LLM 응답에서 {후보 번호: 0~10 점수}. JSON 앞뒤 잡문·코드블록 허용. 해석 못 하면 빈 dict."""
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return {}
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return {}
    raw = data.get("scores", data) if isinstance(data, dict) else data
    pairs = []
    if isinstance(raw, dict):
        pairs = list(raw.items())
    elif isinstance(raw, list):
        pairs = [(d.get("id"), d.get("score")) for d in raw if isinstance(d, dict)]
    out: dict[int, float] = {}
    for k, v in pairs:
        try:
            i, s = int(k), float(v)
        except (TypeError, ValueError):
            continue
        if 1 <= i <= n and not isinstance(v, bool):
            out[i] = max(0.0, min(10.0, s))
    return out


def score_candidates(query: str, models: Sequence[str], ids: Sequence[str], store: ChunkStore,
                     llm_fn: LlmFn) -> tuple[dict[str, float], LlmUsage]:
    """후보 id → LLM 점수. 실패하면 RerankFailed(이유, 실제로 쓴 토큰)."""
    reply = llm_fn(build_prompt(query, models, ids, store))
    usage = LlmUsage(model=llm_model(), input_tokens=reply.input_tokens, output_tokens=reply.output_tokens, calls=1)
    scores = parse_scores(reply.text, len(ids))
    if not scores:
        raise RerankFailed("parse_error", usage)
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
    try:
        if not ids:
            raise RerankFailed("no_candidates")
        scores, usage = score_candidates(query, models, ids, store, llm_fn)
        out = [order(h, scores) for h in lists]
        fallback = None
    except RerankFailed as e:
        out, usage, fallback = lists, e.usage, e.reason
    return out, RerankOutcome(hits=[x for h in out for x in h], before=before, usage=usage, fallback=fallback,
                              latency_ms=round((time.perf_counter() - t0) * 1000, 1))
