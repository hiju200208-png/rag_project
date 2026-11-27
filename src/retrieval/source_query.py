"""Day-5 source routing candidate. Reuse B03; no retrieval/LLM calls or activation."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from collections.abc import Callable

from src.common.config import document_kind, documents_for_model
from src.common.model_recognition import recognize
from src.common.schemas import RequirementSource
from src.retrieval.source_facets import unreviewed_facets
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
    unresolved_facets: tuple[str, ...] = ()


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


# A subject sentence followed by a model-only support question is one request,
# not two independent evidence requirements. Keep this grammar narrow: no
# backward inheritance for independently asked items or multiple source roles.
_SUPPORT_MODEL = r"(?:DCP|MFC|HL)-[TL]\d{3,4}[A-Z0-9]+"
_SUPPORT_TAIL = re.compile(
    rf"(?P<models>{_SUPPORT_MODEL}(?:\s*(?:와|과|및|,|·|랑)\s*{_SUPPORT_MODEL})*)"
    r"\s*(?:의|은|는|이|가)?\s*(?:각각\s*)?(?:의\s*)?"
    r"(?:지원\s*여부|지원하나요|지원합니까|지원하는지|가능\s*여부|가능한지)"
    r"\s*(?:는|를|가)?\s*(?:각각\s*)?"
    r"(?:어떻습니까|어떤가요|구분해\s*주세요|알려\s*주세요|알려줘|확인해\s*주세요)?\s*[.。]?", re.I)
_TOPIC_END = re.compile(
    r"\s*(?:만\s*)?(?:보겠습니다|확인하겠습니다|알아보겠습니다|확인하려(?:고)?\s*합니다|"
    r"지정하려(?:고)?\s*합니다|사용하려(?:고)?\s*합니다|확인하고\s*싶습니다|알고\s*싶습니다)\s*[.。]?$")
_SOURCE_QUALIFIER = re.compile(r"\s*(?:(?P<family>레이저|잉크젯)\s*)?(?:온라인\s*)?(?:사용\s*)?$")
_FOCUS_EXCLUDE = re.compile(r"(?:제외하고|빼고|말고)\s*,?\s*")
_FOCUS_CONTRAST = re.compile(r"별개로\s*,?\s*")
_FOCUS_NEGATIVE = re.compile(r"제외|아닌|아니라|아니고|말고|빼고|불가|미지원|않|못\s*하|없(?:이|는)|\b(?:not|without|except)\b", re.I)
_FAX = re.compile(r"팩스|\bfax\b", re.I)
_SEND = re.compile(r"송신|전송|보내", re.I)
_RECEIVE = re.compile(r"수신|받(?:는|을|기|아)", re.I)
_SCAN = re.compile(r"스캔|\bscan\s*to\b", re.I)
_USB_STORAGE = re.compile(r"\bUSB\s*(?:메모리|플래시(?:\s*드라이브)?)", re.I)
_DIRECT = re.compile(r"직접|대상(?:으로|을|를)|저장")


def _focused_support(question, recognize_scope, analyzer, documents):
    """Resolve a narrow explicit feature-topic / model-support discourse pair.

    Retain the original query in legacy, and only the requested positive topic
    in each scoped search clause. Labels describe requested features, never
    product capabilities. Uncertain contrast, source or model binding stays
    unresolved; no generic backward-source inheritance is enabled.
    """
    sentences = [s.strip() for s in re.split(r"(?<=[.。])\s+|[?？!！]", question) if s.strip()]
    if len(sentences) != 2 or len(list(_SOURCE.finditer(question))) != 1:
        return None
    topic, tail = sentences
    if recognize_scope(topic).targets or not _TOPIC_END.search(topic):
        return None
    marker = _SOURCE.search(question)
    source_sentence = topic if _SOURCE.search(topic) else tail
    local_marker = _SOURCE.search(source_sentence)
    qualifier = _SOURCE_QUALIFIER.fullmatch(source_sentence[:local_marker.start()])
    if qualifier is None:
        return None
    family = qualifier["family"]
    stripped = _without_cue(source_sentence[local_marker.end():]).strip()
    if source_sentence == topic:
        topic = stripped
    else:
        tail = stripped
    scope = recognize_scope(tail)
    matched = _SUPPORT_TAIL.fullmatch(scope.normalized_query.strip())
    if not matched or not scope.targets or scope.outside or scope.unresolved:
        return None
    if len(scope.targets) > MAX_REQUIREMENTS:
        return "too_many_source_requirements"
    if len(re.findall(_SUPPORT_MODEL, matched["models"], re.I)) != len(scope.targets):
        return "ambiguous_model_binding"
    focus = _TOPIC_END.sub("", topic).strip()
    excluded = ""
    exclusion = list(_FOCUS_EXCLUDE.finditer(focus))
    contrast = list(_FOCUS_CONTRAST.finditer(focus))
    if len(exclusion) + len(contrast) > 1:
        return "ambiguous_support_focus"
    if exclusion or contrast:
        boundary = (exclusion or contrast)[0]
        excluded, focus = focus[:boundary.start()].strip(), focus[boundary.end():].strip()
        if not excluded or not focus:
            return "ambiguous_support_focus"
    if (_FOCUS_NEGATIVE.search(focus) or _UNIT.search(focus)
            or re.search(r"용량|크기|속도|해상도|규격|최대|최소|몇|얼마", focus)):
        return "ambiguous_support_focus"
    if re.search(r"또는|혹은|아니면|동시에|함께", focus):
        return "ambiguous_support_focus"
    if _FAX.search(focus) or (_FAX.search(excluded) and (_SEND.search(focus) or _RECEIVE.search(focus))):
        if contrast or _SCAN.search(focus) or bool(_SEND.search(focus)) == bool(_RECEIVE.search(focus)):
            return "ambiguous_support_focus"
        direction = "송신" if _SEND.search(focus) else "수신"
        if not _FAX.search(focus):
            focus = "팩스 " + focus
        item = "function:fax"
        conditions = tuple(label for label, pattern in (
            ("ADF", r"\bADF\b|자동\s*문서\s*급지"), ("양면", r"양면"),
            ("단면", r"단면"), ("자동", r"자동")) if re.search(pattern, focus, re.I)) + (direction,)
        if "양면" in conditions and "단면" in conditions:
            return "ambiguous_support_focus"
    elif (_SCAN.search(focus) or _SCAN.search(excluded)) and _USB_STORAGE.search(focus):
        if exclusion or not _DIRECT.search(focus) or _FAX.search(focus) or re.search(r"컴퓨터|\bPC\b|노트북", focus, re.I):
            return "ambiguous_support_focus"
        if contrast and not re.search(r"컴퓨터|\bPC\b|노트북|파일\s*저장", excluded, re.I):
            return "ambiguous_support_focus"
        if not _SCAN.search(focus):
            focus = "Scan To 스캔 " + focus
        elif not re.search(r"스캔", focus):
            focus = "스캔 " + focus
        item = "function:scan"
        conditions = ("USB 메모리", "직접 대상")
    else:
        return None  # other discourse types remain on the established path
    # B03 still determines recognized models and ordinary features. Only this
    # explicit support-focus grammar overrides its generic item/intent labels.
    if marker["doc"]:
        explicit_id = marker["doc"].upper()
        doc = next((d for d in documents if d["document_id"] == explicit_id), None)
        if doc is None:
            return "unknown_document"
        kind = document_kind(doc)
    else:
        explicit_id, kind = None, marker.lastgroup
    out = []
    for model in scope.targets:
        clause = f"{model} {focus} 지원하나요"
        seed = analyzer(clause)
        if seed.fallback_required or seed.requested_models != (model,) or not seed.requirements:
            return "legacy_requirement_unresolved"
        features = tuple(dict.fromkeys(f for r in seed.requirements for f in r.features))
        # An unrelated named feature is not silently dropped or combined.
        if {f for f in features if f.startswith("function:")} != {item}:
            return "ambiguous_support_focus"
        if item == "function:scan" and (
                {f for f in features if f.startswith("device:")} != {"device:usb_storage"}
                or any(f.startswith("connection:") for f in features)):
            return "ambiguous_support_focus"
        rid = f"R{len(out) + 1}"
        req = replace(seed.requirements[0], requirement_id=rid, model=model,
                      scope_kind="model_specific", item=item, features=features,
                      intents=("support", "comparison") if len(scope.targets) > 1 else ("support",),
                      expected_evidence_type=("support_statement", "spec_table"), answer_type="yes_no",
                      attributes=("support",), conditions=conditions, clause=clause)
        allowed = [d for d in documents_for_model(model, kind, documents=documents)
                   if (explicit_id is None or d == explicit_id)
                   and (family is None or d.partition("-")[2].partition("-")[0] == {"레이저": "LASER", "잉크젯": "INKJET"}[family])]
        out.append(ScopedRequirement(req, RequirementSource(requirement_id=rid, source_kind=kind,
                       source_policy="explicit", allowed_document_ids=allowed)))
    return tuple(out)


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
    risks = unreviewed_facets(question)
    if not marks and not risks and not (measure and "spec" in legacy.question_intents):
        return SourceQuery(legacy, tuple(ScopedRequirement(r, RequirementSource(
            requirement_id=r.requirement_id, source_policy="any")) for r in legacy.requirements),
            legacy_passthrough=True)

    def blocked(reason):
        return SourceQuery(legacy, tuple(ScopedRequirement(r, RequirementSource(
            requirement_id=r.requirement_id, source_policy="unresolved"), risks) for r in legacy.requirements),
            (reason,))

    if global_scope.outside or global_scope.unresolved:
        return blocked("model_scope_unresolved_or_outside")
    if len(registry) != len(documents) or any(document_kind(d) is None for d in documents):
        return blocked("invalid_official_catalog")
    if marks and _negated_source(question):
        return blocked("source_exclusion_unresolved")
    focused = _focused_support(question, recognize_scope, analyzer, documents)
    if isinstance(focused, str):
        return blocked(focused)
    if focused is not None:
        # A focused rewrite must not erase an unreviewed constraint in the original.
        return SourceQuery(legacy, tuple(replace(r, unresolved_facets=risks) for r in focused))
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
    # If a constraint cannot be associated with a clause, conservatively retain
    # it across the request rather than silently losing it in decomposition.
    assigned = {f for r in out for f in unreviewed_facets(r.requirement.clause)}
    unassigned = tuple(f for f in risks if f not in assigned)
    return SourceQuery(legacy, tuple(replace(r, unresolved_facets=tuple(dict.fromkeys(
        (*unreviewed_facets(r.requirement.clause), *unassigned)))) for r in out))


def analyze_independent_sources(question: str, *, documents: list[dict],
                                analyzer: Callable[[str], QueryAnalysis] = analyze) -> SourceQuery:
    """Recover independent explicit clauses from a blocked global analysis.
    Only explicit semicolon/newline boundaries; no pronoun or source inheritance.
    Keep blocked clauses visible. Do not reinterpret cross-clause relations.
    """
    original = analyze_sources(question,documents=documents,analyzer=analyzer)
    parts = [p.strip() for p in re.split(r"[;\n]+",question) if p.strip()]
    if (not original.reasons or len(parts)<2 or len(parts)>MAX_REQUIREMENTS
            or re.search(r"비교|차이|같은|동시에|함께|둘\s*다|각각|위의|앞의|이\s*모델|그\s*모델|대신|또는|혹은",question)
            or any(not _SOURCE.search(p) for p in parts)):
        return original
    out = []
    for part in parts:
        a = analyze_sources(part,documents=documents,analyzer=analyzer)
        if a.legacy_passthrough or not a.requirements or not a.legacy.requested_models:
            return original
        for scoped in a.requirements:
            rid=f"R{len(out)+1}"
            src=scoped.source.model_copy(update={"requirement_id":rid})
            facets=scoped.unresolved_facets
            if a.reasons:
                src=RequirementSource(requirement_id=rid,source_policy="unresolved")
                facets=tuple(dict.fromkeys((*facets,*(f"analysis:{x}" for x in a.reasons))))
            out.append(replace(scoped,requirement=replace(scoped.requirement,requirement_id=rid),
                               source=src,unresolved_facets=facets))
    if len(out)>MAX_REQUIREMENTS or all(x.source.source_policy=="unresolved" for x in out):
        return original
    return SourceQuery(original.legacy,tuple(out))
