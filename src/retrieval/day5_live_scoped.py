"""Opt-in request-path rehearsal for explicit resolved requirements."""
from __future__ import annotations
from dataclasses import dataclass
import re
import time

from src.common import config
from src.common.errors import RetrievalError
from src.common.schemas import Candidate, RetrievalResult
from src.retrieval import telemetry
from src.retrieval.corpus import chunks_fingerprint, evidence_fingerprint
from src.retrieval.source_query import analyze_independent_sources
from src.retrieval.source_search import search_requirement_with


@dataclass(frozen=True)
class ScopedRoute:
    retrieval: RetrievalResult
    protected_ids: tuple[str, ...]
    guidance: str


def plan(question, models, *, documents, allow_single_brochure_spec=False):
    analysis = analyze_independent_sources(question, documents=documents)
    reqs = analysis.requirements
    if (analysis.legacy_passthrough or analysis.reasons or not 1 <= len(reqs) <= 4
            or not models or set(models) != set(analysis.legacy.requested_models)
            or any(r.source.source_policy != "explicit" or not r.source.allowed_document_ids
                   or not r.requirement.model or not r.requirement.item
                   or r.unresolved_facets for r in reqs)):
        return None
    if len(reqs) == 1:
        # Separate opt-in: single explicit brochure numeric/spec requirement.
        # Do not broaden the compound route or admit ambiguous source cues.
        r = reqs[0]
        if (not allow_single_brochure_spec or len(models) != 1
                or r.requirement.model != models[0]
                or r.source.source_kind != "brochure"
                or len(r.source.allowed_document_ids) != 1
                or not r.source.allowed_document_ids[0].startswith("BRO-")
                or not {"spec", "numeric_range"}.intersection(r.requirement.intents)):
            return None
    elif len({(r.requirement.model, tuple(r.source.allowed_document_ids)) for r in reqs}) < 2:
        return None
    return analysis


def verify_runtime(store, bm25, vector, documents, *, expected_corpus, expected_evidence):
    rows = store.all()
    try:
        hashes = {d["document_id"]: d["sha256"] for d in documents}
    except (KeyError, TypeError) as exc:
        raise RetrievalError("Day-5 scoped candidate runtime pin mismatch") from exc
    if any(not isinstance(h, str) or not re.fullmatch(r"[0-9a-f]{64}", h) for h in hashes.values()):
        raise RetrievalError("Day-5 scoped candidate runtime pin mismatch")
    if (len(hashes) != len(documents)
            or any(not re.fullmatch(r"[0-9a-f]{64}", x or "") for x in (expected_corpus, expected_evidence))
            or set(hashes) != {c.document_id for c in rows}
            or chunks_fingerprint(rows) != expected_corpus
            or evidence_fingerprint(rows, hashes) != expected_evidence
            or bm25.fingerprint != expected_corpus or vector.fingerprint != expected_corpus
            or bm25.chunk_ids != [c.chunk_id for c in rows] or vector.count() != len(rows)):
        raise RetrievalError("Day-5 scoped candidate runtime pin mismatch")
    return tuple(hashes)


def build_route(question, models, analysis, *, store, bm25, vector, ready, embed, context_limit):
    if context_limit < len(analysis.requirements):
        raise RetrievalError("Day-5 context budget cannot reserve each requirement")
    started = time.perf_counter()
    cache = {}

    def cached(text):
        if text not in cache:
            cache[text] = telemetry.observe("embedding", embed, text)
        else:
            telemetry.embedding_reuse()
        return cache[text]

    ranked = []
    for scoped in analysis.requirements:
        result = search_requirement_with(scoped, ready_document_ids=ready, store=store,
            bm25=bm25, vector=vector, embed=cached, k=20)
        if result.state not in {"candidates", "missing"}:
            raise RetrievalError("Day-5 scoped requirement not ready: " + result.reason)
        ranked.append((scoped, result))
    hits, seen, protected = [], set(), []
    for _, result in ranked:
        if result.hits and result.hits[0][0] not in protected:
            protected.append(result.hits[0][0])
    for i in range(20):
        for _, result in ranked:
            if i < len(result.hits):
                cid, score = result.hits[i]
                if cid not in seen and len(hits) < 20:
                    hits.append((cid, score))
                    seen.add(cid)
    if not set(protected) <= {cid for cid, _ in hits[:context_limit]}:
        raise RetrievalError("Day-5 requirement candidate reservation failed")
    lines = ["<출처별 검색 후보>",
             "검색 후보는 검증된 사실이 아닙니다. 각 항목은 지정 모델과 문서의 직접 근거로만 답하고, 다른 출처로 대체하지 마세요. 확인된 항목만 답하고 나머지는 확인 불가로 구분하세요."]
    for scoped, result in ranked:
        req = scoped.requirement
        lines.append(f"{req.requirement_id}: {req.model} / {req.item} / "
                     + ", ".join(scoped.source.allowed_document_ids)
                     + (" / 검색 후보 없음" if not result.hits else ""))
    lines.append("</출처별 검색 후보>")
    retrieval = RetrievalResult(method="B_hybrid", query=question, filter_models=list(models),
        candidates=[Candidate(chunk_id=cid, rank=i, score=score) for i, (cid, score) in enumerate(hits, 1)],
        latency_ms=(time.perf_counter()-started)*1000)
    return ScopedRoute(retrieval, tuple(protected), "\n".join(lines))


def maybe_route(question, models, method, context_limit):
    if method != "B_hybrid" or not config.GENERATION.get("day5_scoped_candidate", False):
        return None
    documents = config.metadata()["documents"]
    analysis = plan(question, models, documents=documents,
        allow_single_brochure_spec=config.GENERATION.get("day5_single_brochure_candidate", False))
    if analysis is None:
        return None
    from src.retrieval import runtime
    store, bm, vec = runtime.store(), runtime.bm25(), runtime.vector()
    ready = verify_runtime(store, bm, vec, documents,
        expected_corpus=config.GENERATION.get("day5_corpus_pin"),
        expected_evidence=config.GENERATION.get("day5_evidence_pin"))
    return build_route(question, models, analysis, store=store, bm25=bm, vector=vec,
        ready=ready, embed=vec.embed, context_limit=context_limit)
