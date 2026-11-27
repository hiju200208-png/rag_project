"""Local, model-scoped BM25 for a missing part of a compound request.

Adapted from Rev6 request coverage. The original hybrid ranking stays intact.
Any replacement must fit the original rendered budget and leave other sources,
warnings and linked rows intact. Selection is not a certificate of factual support.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from src.common.model_codes import extract
from src.retrieval import multi_query, scoped_evidence
from src.retrieval.lexical_coverage import _valid
from src.retrieval.query_understanding import analyze
from src.retrieval.tokenizer import tokenize

_ROLES = {"BRO": r"브로슈어|카탈로그", "QSG": r"빠른\s*(?:설정|설치)\s*(?:가이드|안내서)|QSG",
          "MAN": r"(?:사용자|온라인)\s*(?:설명서|매뉴얼)|(?<![가-힣])매뉴얼"}
_ASK = re.compile(r"무엇|어떻|어떤|어느|어디|언제|몇|얼마|왜|인지|나요|가요|까요|니까|알려|주세요")
_ANAPHORA = re.compile(r"(?:그|해당|앞의|위의|이)\s*(?:항목|모델|제품|수치|단계|조건|버튼)")
_NEXT_STEPS = re.compile(r"다음\s*(?:단계|절차)|아래\s*(?:단계|절차)")
_PROCEDURE = re.compile(r"절차|단계|어떻게|순서|방법")
_DOCUMENT_WORDS = frozenset("사용자 온라인 설명서 매뉴얼 브로슈어 카탈로그 가이드 안내서 qsg".split())
_CONTRASTS = (("송신", "수신"), ("흑백", "컬러"), ("단면", "양면"), ("가로", "세로"),
              ("초기 설치", "문제 해결"), ("일반 모드", "저소음 모드"))


@dataclass(frozen=True)
class Request:
    text: str
    premise: str
    model: str
    role: str | None


def requests(question, models):
    analysis = analyze(question)
    if not models or analysis.fallback_required or analysis.compared_families:
        return ()
    # Unlike splitting on every period, preserve decimal values and leading
    # conditions. Never transplant a premise about a different model.
    before_ask = re.split(r"[?？]", question, maxsplit=1)[0]
    first = re.split(r"(?<=[.。])\s+", before_ask)
    premise = " ".join(first[:-1]).strip()
    lead_models = set(extract(premise)) if premise else set()
    fragments = [s.strip() for s in re.split(r"[?？]", question.removeprefix(premise)) if s.strip()]
    if len(fragments) > 1:
        # An explicit question delimiter or interrogative ending identifies a
        # request. Unqualified multi-model references have no unique owner.
        if not question.rstrip().endswith(("?", "？")) and not _ASK.search(fragments[-1]):
            return ()
        parts = [(text, tuple(extract(text)) or tuple(models)) for text in fragments]
    else:
        plan = multi_query.plan(analysis, list(models))
        if not plan or len(plan.subqueries) < 2:
            return ()
        parts = [(s.text, s.models) for s in plan.subqueries if s.attach_model]
        if len(parts) != len(plan.subqueries):
            return ()
    if not 2 <= len(parts) <= multi_query.MAX_SUBQUERIES:
        return ()
    result = []
    for text, owners in parts:
        if (len(owners) != 1 or owners[0] not in models or (lead_models and owners[0] not in lead_models)
                or _ANAPHORA.search(text)):
            return ()
        roles = [key for key, pattern in _ROLES.items() if re.search(pattern, text, re.I)]
        if not roles and premise:
            roles = [key for key, pattern in _ROLES.items() if re.search(pattern, premise, re.I)]
        if len(roles) > 1:
            return ()
        result.append(Request(text, premise, owners[0], next(iter(roles), None)))
    return tuple(dict.fromkeys(result)) if len(set(result)) >= 2 else ()


def _terms(text):
    return {t for t in tokenize(text) if _valid(t)} - _DOCUMENT_WORDS


def _eligible(chunk, request):
    return (request.model in chunk.applicable_models
            and (not request.role or chunk.document_id.partition("-")[0] == request.role))


def _conflicts(chunk, request):
    scope = re.sub(r"\s+", "", f"{request.premise} {request.text}")
    evidence = re.sub(r"\s+", "", f"{chunk.section or ''} {chunk.text}")
    for axis in _CONTRASTS:
        a, b = (tag.replace(" ", "") for tag in axis)
        if ((a in scope) != (b in scope) and (a in evidence) != (b in evidence)
                and (a in scope) != (a in evidence)):
            return True
    return False


def _next_procedure(store, anchor, request, terms):
    """An explicit introduction and immediately following numbered steps."""
    if not (_PROCEDURE.search(request.text) and anchor.chunk_type == "text" and anchor.section
            and _NEXT_STEPS.search(anchor.text) and _eligible(anchor, request)
            and len(terms & _terms(anchor.text + " " + anchor.section)) >= 2):
        return None
    prefix, sep, ordinal = anchor.chunk_id.rpartition("#")
    if not sep or not ordinal.isdigit():
        return None
    cid = f"{prefix}#{int(ordinal) + 1:0{len(ordinal)}d}"
    if cid not in store:
        return None
    other = store.get(cid)
    if (other.chunk_type == "procedure" and other.document_id == anchor.document_id
            and other.pdf_page == anchor.pdf_page and other.section == anchor.section
            and _eligible(other, request) and re.match(r"^\s*1[.)]\s", other.text)):
        return other
    return None


def select(requests, baseline, *, store, bm25, render):
    if len(baseline) < 2:
        return None
    budget = len(render(baseline).encode())
    selected = list(baseline)
    scoped_terms = [(r, _terms(r.text)) for r in requests]
    question_terms = set().union(*(t | _terms(r.premise) for r, t in scoped_terms))
    body_terms = lru_cache(maxsize=48)(_terms)
    protected = {baseline[0].chunk_id}
    for req, terms in scoped_terms:
        if not terms:
            continue
        present = [c for c in selected if _eligible(c, req)]
        existing_terms = set().union(*(body_terms(c.text) & terms for c in present))
        linked = [c for anchor in present if (c := _next_procedure(store, anchor, req, terms))]
        if len({c.chunk_id for c in linked}) == 1:
            candidate = linked[0]
        else:
            if len(linked) > 1 or terms <= existing_terms:
                continue
            # Query all eligible IDs in the *existing* lexical index. Do not
            # consult a remote embedding or count these IDs as hybrid hits.
            allowed = store.ids_for_model(req.model)
            if req.role:
                allowed = {cid for cid in allowed if store.get(cid).document_id.partition("-")[0] == req.role}
            hits = bm25.search(f"{req.premise} {req.text}".strip(), k=2, allowed=allowed)
            if not hits or (len(hits) == 2 and hits[0][1] == hits[1][1]):
                continue
            candidate = store.get(hits[0][0])
            matched = body_terms(candidate.text) & terms
            if (not _eligible(candidate, req) or len(matched) < 2 or not matched - existing_terms
                    or candidate.chunk_type == "footnote"):
                continue
        if _conflicts(candidate, req):
            continue
        if any(c.chunk_id == candidate.chunk_id for c in selected):
            protected.add(candidate.chunk_id)
            continue
        for pos in range(len(selected) - 1, 0, -1):
            old = selected[pos]
            if (old.chunk_id in protected or old.chunk_type != "text" or not scoped_evidence._single_scope_unit(old)
                    or scoped_evidence._PREREQUISITE.search(old.text)
                    or re.search(r"주의|경고|금지|각주|하지\s*(?:않|마)|다음\s*(?:단계|절차)", old.text)
                    or question_terms & body_terms(f"{old.section or ''} {old.text}")):
                continue
            trial = [*selected[:pos], candidate, *selected[pos + 1:]]
            if len(render(trial).encode()) <= budget:
                selected = trial
                protected.add(candidate.chunk_id)
                break
    return selected if selected != list(baseline) else None
