"""Day-5 source routing candidate. Reuse B03; no retrieval/LLM calls or activation."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from collections.abc import Callable

from src.common.config import document_kind, documents_for_model
from src.common.model_recognition import recognize
from src.common.schemas import RequirementSource
from src.retrieval.query_understanding import MAX_REQUIREMENTS, QueryAnalysis, Requirement, analyze

_SOURCE = re.compile(
    r"(?<![A-Za-z0-9가-힣_-])(?:(?:공식|브라더)\s*){0,2}(?:(?P<doc>(?:MAN|BRO|QSG)-[A-Z0-9-]+)"
    r"|(?P<manual>(?:온라인\s*)?(?:사용자\s*|제품\s*)?설명서|매뉴얼|manual|MAN)"
    r"|(?P<brochure>브로슈어|브로셔|카탈로그|brochure|BRO)"
    r"|(?P<qsg>빠른\s*(?:설정|설치)\s*가이드|퀵\s*가이드|QSG))(?![A-Za-z0-9_-])",
    re.IGNORECASE,
)
_CUE = re.compile(r"^\s*(?:(?:사양표\s*)?기준(?:으로|에서는)?|에\s*따르면|에\s*나온|에서|의|상)\s*")
_BREAK = re.compile(r"[?？!！;\n]+|(?<=\.)\s+|\s+(?:그리고|또한)\s+")
_SHARED = re.compile(r"^\s*(?:와|과|및|,|·|/|랑|또는|혹은|아니면)\s*$")
_OR = re.compile(r"^\s*(?:또는|혹은|아니면)\s*$")
# Bind negation only to the source role, not to a later product feature.
_SOURCE_NEGATION = re.compile(
    r"^\s*(?:(?:에서|으로|로|은|는|이|가|을|를|만|도)\s*){0,2}"
    r"(?:(?:사양표\s*)?(?:기준|참고|근거|출처)(?:으로|로|이|은|을|는)?\s*(?:은|는|만|도)?\s*)?"
    r"(?:말고|제외|아닌|아니라|아니고|빼고|없이|참고하지|사용하지|"
    r"(?:찾|검색하|답하|답변하|인용하|참고하|사용하|읽|보|확인하|가져오|하|삼)\s*지\s*(?:말|않))"
)
_NEGATION_BEFORE = re.compile(r"(?:제외(?:할|한|하는)|빼야\s*할)\s*$")
_JOIN = re.compile(
    r"(?:와|과|및|,|·|랑)\s*(?P<model>(?:(?:DCP|MFC|HL)[ -]*)?[TL]\d{3,4}[A-Z0-9]*(?:의|는|은)?\s*)?$",
    re.IGNORECASE,
)
# Apply only to catalog-normalized model codes, never guess a suffix.
_MODEL_JOIN = re.compile(
    r"(?:와|과|및|,|·|랑)\s*(?=(?:DCP|MFC|HL)-[TL]\d{3,4}[A-Z0-9]+(?![A-Za-z0-9_-]))"
)
_MEASURE = (
    ("mode", "ESAT", r"(?<![A-Za-z0-9])ESAT(?![A-Za-z0-9])"),
    ("mode", "에코 모드", r"에코\s*모드|\bECO\s*MODE\b"),
    ("mode", "저소음 모드", r"저소음\s*모드"),
    ("mode", "일반 모드", r"일반\s*모드"),
    ("standard", None, r"\bISO(?:\s*/\s*IEC)?(?:\s+\d{4,5}(?:-\d+)?)?"),
    ("paper", "A4", r"\bA4(?![A-Za-z0-9])"),
    ("paper", "Letter", r"(?<![A-Za-z])(?:Letter|LTR)(?![A-Za-z])|레터"),
    ("color", "흑백", r"흑백|모노"),
    ("color", "컬러", r"컬러|칼라"),
    ("side", "단면", r"단면"),
    ("side", "양면", r"양면"),
)
_UNIT = re.compile(r"(?<![A-Za-z])(?:ipm|ppm|dpi|mm|cm|kg|MB|GB|kW|dB|W|V)(?![A-Za-z])", re.I)


@dataclass(frozen=True)
class ScopedRequirement:
    requirement: Requirement
    source: RequirementSource


@dataclass(frozen=True)
class SourceQuery:
    legacy: QueryAnalysis
    requirements: tuple[ScopedRequirement, ...]
    reasons: tuple[str, ...] = ()
    legacy_passthrough: bool = False


def _without_cue(text: str) -> str:
    return _CUE.sub("", text, count=1)


def _negated_source(question: str) -> bool:
    """Exclusions are not positive source authorizations; defer ambiguous polarity."""
    return any(_SOURCE_NEGATION.search(question[m.end():])
               or _NEGATION_BEFORE.search(question[:m.start()])
               for m in _SOURCE.finditer(question))


def _pieces(clause: str):
    """Return (source marker group, text) pairs; None means unresolved binding.

    One group with several markers denotes OR (one requirement, restricted union).
    Separate groups denote independently required sources.
    """
    marks = list(_SOURCE.finditer(clause))
    if not marks:
        return [((), clause)]
    prefix = clause[:marks[0].start()]
    if len(marks) == 1:
        return [((marks[0],), prefix + " " + _without_cue(clause[marks[0].end():]))]
    gaps = [clause[a.end():b.start()] for a, b in zip(marks, marks[1:], strict=False)]
    if all(_SHARED.fullmatch(g) for g in gaps):
        shared = prefix + " " + _without_cue(clause[marks[-1].end():])
        choices = [_OR.fullmatch(g) is not None for g in gaps]
        if any(choices):
            if not all(choices) or re.search(r"비교|차이|각각|둘\s*다", shared):
                return None
            return [(tuple(marks), shared)]
        # A slash alone does not clearly specify AND versus OR.
        if any(g.strip() == "/" for g in gaps):
            return None
        return [((m,), shared) for m in marks]
    out = []
    for mark, gap in zip(marks, gaps, strict=False):
        body = _without_cue(gap)
        boundary = _JOIN.search(body)
        if not boundary or not body[:boundary.start()].strip():
            return None
        out.append(((mark,), prefix + " " + body[:boundary.start()]))
        prefix = boundary["model"] or ""
    out.append(((marks[-1],), prefix + " " + _without_cue(clause[marks[-1].end():])))
    return out


def _conditions(text: str) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for axis, canonical, pattern in _MEASURE:
        for match in re.finditer(pattern, text, re.I):
            label = canonical or " ".join(match.group().upper().split())
            if label not in result.setdefault(axis, []):
                result[axis].append(label)
    return result


# Negative or excluded measurement labels must not become positive facts.
# Conservative scope guard, not a general negation parser.
_MEASURE_NEG_AFTER = re.compile(
    r"^\s*(?:(?:가|이|은|는|을|를|와|과|도|만|로|으로)\s*)?"
    r"(?:아닌|아니라|아니고|아닐|말고|제외|이외|외의|빼고|없이|"
    r"(?:사용|적용|지원|선택|설정|인쇄|측정)(?:하|되)?지\s*(?:않|말)|"
    r"not\b|excluded\b|except\b|only\s+not\b)", re.I)
_MEASURE_NEG_BEFORE = re.compile(
    r"(?:\b(?:not|except|excluding|without|other\s+than|non[- ]?)\s*|"
    r"(?:제외(?:할|한|하는)|빼야\s*할)\s*)$", re.I)


def measurement_excluded(text: str) -> bool:
    return any(
        _MEASURE_NEG_AFTER.search(text[m.end():]) or _MEASURE_NEG_BEFORE.search(text[:m.start()])
        for _, _, pattern in _MEASURE for m in re.finditer(pattern, text, re.I)
    )


def _bound_model_parts(body, recognize_scope, analyzer):
    """Split explicitly paired model/items; never infer a Cartesian product."""
    scope = recognize_scope(body)
    if scope.outside or scope.unresolved or len(scope.targets) < 2:
        return [body]
    fragments = [p.strip() for p in _MODEL_JOIN.split(scope.normalized_query)]
    if len(fragments) == 1:
        return [body]
    scopes = [recognize_scope(part) for part in fragments]
    analyses = [analyzer(part) for part in fragments]
    has_item = [any(r.item is not None for r in a.requirements) for a in analyses]
    if (all(len(s.targets) == 1 and not s.outside and not s.unresolved
            for s in scopes)
            and set(m for s in scopes for m in s.targets) == set(scope.targets)
            and all(a.requirements and all(r.model == s.targets[0] and r.item is not None
                                           for r in a.requirements)
                    for s, a in zip(scopes, analyses, strict=True))):
        return fragments
    # A model-only prefix can share a following single item. A substantive
    # earlier fragment without a complete pairing is not a shared list.
    return None if any(has_item[:-1]) else [body]


def analyze_sources(question: str, *, documents: list[dict],
                    analyzer: Callable[[str], QueryAnalysis] = analyze) -> SourceQuery:
    """Explicit official document catalog required; never infer indexing state.

    Source-unresolved output is not permission to run unrestricted retrieval.
    Existing analyze() and its coverage_key remain unchanged.
    """
    legacy = analyzer(question)
    registry = {d["document_id"]: d for d in documents}
    targets = list(dict.fromkeys(m for d in documents for m in d["target_models"]))
    outside = list(dict.fromkeys(m for d in documents for m in d["out_of_scope_models"]))

    def recognize_scope(text):
        return recognize(_SOURCE.sub(" ", text), target_codes=targets, outside_codes=outside)

    global_scope = recognize_scope(question)
    marks = bool(_SOURCE.search(question))
    measure = _conditions(question)
    if not marks and not (measure and "spec" in legacy.question_intents):
        return SourceQuery(legacy, tuple(ScopedRequirement(r, RequirementSource(
            requirement_id=r.requirement_id, source_policy="any")) for r in legacy.requirements),
            legacy_passthrough=True)

    def blocked(reason):
        return SourceQuery(legacy, tuple(ScopedRequirement(r, RequirementSource(
            requirement_id=r.requirement_id, source_policy="unresolved")) for r in legacy.requirements),
            (reason,))

    if global_scope.outside or global_scope.unresolved:
        return blocked("model_scope_unresolved_or_outside")
    if len(registry) != len(documents) or any(document_kind(d) is None for d in documents):
        return blocked("invalid_official_catalog")
    if marks and _negated_source(question):
        return blocked("source_exclusion_unresolved")
    if measure and measurement_excluded(question) and ("spec" in legacy.question_intents or "numeric_range" in legacy.question_intents):
        return blocked("measurement_exclusion_unresolved")
    parts = []
    inherited = ()
    for clause in filter(str.strip, _BREAK.split(question)):
        pieces = _pieces(clause)
        if pieces is None:
            return blocked("ambiguous_source_binding")
        if not pieces[0][0] and marks:
            # Never widen an explicitly scoped compound question to all sources.
            # Only a unique preceding source group can be carried forward.
            if not inherited:
                return blocked("ambiguous_source_inheritance")
            pieces = [(inherited, body) for _, body in pieces]
        else:
            inherited = pieces[0][0] if len(pieces) == 1 else ()
        parts.extend(pieces)
    bound_parts = []
    for markers, body in parts:
        fragments = _bound_model_parts(body, recognize_scope, analyzer)
        if fragments is None:
            return blocked("ambiguous_model_item_binding")
        bound_parts.extend((markers, fragment) for fragment in fragments)
    out = []
    for markers, body in bound_parts:
        body = body.strip()
        if not body:
            return blocked("empty_source_requirement")
        if markers and re.search(r"다운로드|파일\s*링크|자료\s*원본", body):
            return blocked("source_is_requested_object")
        scope = recognize_scope(body)
        if scope.outside or scope.unresolved:
            return blocked("model_scope_unresolved_or_outside")
        if not scope.targets and len(global_scope.targets) > 1:
            return blocked("ambiguous_model_binding")
        if not scope.targets and len(global_scope.targets) == 1:
            body = global_scope.targets[0] + " " + body
        selections = []
        for marker in markers:
            if marker["doc"]:
                explicit_id = marker["doc"].upper()
                if explicit_id not in registry:
                    return blocked("unknown_document")
                selections.append((document_kind(registry[explicit_id]), explicit_id))
            else:
                selections.append((marker.lastgroup, None))
        kind = selections[0][0] if len(selections) == 1 else None
        conditions = _conditions(body)
        alternatives = [axis for axis, values in conditions.items() if len(values) > 1]
        units = list(dict.fromkeys(m.group() for m in _UNIT.finditer(body)))
        # Only expand a single explicit comparison axis. Do not guess cross products.
        if len(alternatives) > 1 or (alternatives and not re.search(r"각각|비교|차이", body)):
            return blocked("ambiguous_measurement_binding")
        if len(units) > 1:
            return blocked("ambiguous_unit_binding")
        analysis = analyzer(body.replace("각각", "") if alternatives else body)
        if conditions and measurement_excluded(body) and any(
                {"spec", "numeric_range"}.intersection(r.intents) for r in analysis.requirements):
            return blocked("measurement_exclusion_unresolved")
        if analysis.fallback_required and set(analysis.fallback_reasons) - {"no_intent_matched"}:
            return blocked("legacy_requirement_unresolved")
        if not analysis.requirements:
            return blocked("empty_source_requirement")
        items = {r.item for r in analysis.requirements}
        if len(scope.targets) > 1 and (len(items) != 1 or None in items):
            return blocked("ambiguous_model_item_binding")
        if conditions and any("spec" in r.intents or "numeric_range" in r.intents for r in analysis.requirements) and (len(items) != 1 or None in items):
            return blocked("ambiguous_measurement_item")
        if alternatives and not all("spec" in r.intents or "numeric_range" in r.intents for r in analysis.requirements):
            return blocked("measurement_not_specification")
        for req in analysis.requirements:
            spec = "spec" in req.intents or "numeric_range" in req.intents
            axes = conditions if spec else {}
            variants = axes.get(alternatives[0], []) if alternatives and spec else []
            for variant in variants or [None]:
                values = [v for axis, labels in axes.items() for v in labels
                          if not alternatives or axis != alternatives[0] or v == variant]
                rid = f"R{len(out) + 1}"
                enriched = replace(req, requirement_id=rid,
                                   conditions=tuple(dict.fromkeys((*req.conditions, *values))))
                if selections:
                    allowed = list(dict.fromkeys(
                        d for selected_kind, selected_id in selections
                        for d in documents_for_model(req.model, selected_kind, documents=documents)
                        if selected_id is None or d == selected_id))
                else:
                    allowed = documents_for_model(req.model, documents=documents)
                source = RequirementSource(requirement_id=rid, source_kind=kind,
                                           source_policy="explicit" if len(selections) == 1 else "any",
                                           allowed_document_ids=allowed,
                                           requested_unit=units[0] if units and spec else None)
                out.append(ScopedRequirement(enriched, source))
                if len(out) > MAX_REQUIREMENTS:
                    return blocked("too_many_source_requirements")
    return SourceQuery(legacy, tuple(out))
