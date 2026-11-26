"""Opt-in, source-extractive completion for fully resolved scalar specification requests.

No evaluation data, answer cache or extra model call. This is deliberately not a
free-text verifier: unparsed questions, source qualifications, contradictory rows,
ambiguous drafts and non-scalar tasks stay on the existing generation path.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from src.common import config
from src.generation.grounding_review import CitedFact, Fact, Scope, check_fact
from src.retrieval.query_understanding import analyze

# Generic scalar vocabulary, not question IDs, values or document page numbers.
_ALIASES = {"무게": "중량", "중량": "중량", "메모리": "메모리 용량", "메모리 용량": "메모리 용량",
            "전압": "전압", "소비 전력": "소비 전력", "전력": "소비 전력", "인쇄 속도": "인쇄 속도",
            "복사 속도": "복사 속도", "스캔 속도": "스캔 속도"}
_UNITS = {"중량": {"kg", "g"}, "메모리 용량": {"mb", "gb"}, "전압": {"v"},
          "소비 전력": {"w", "kw"}, "인쇄 속도": {"ppm", "ipm"}, "복사 속도": {"ppm", "ipm"},
          "스캔 속도": {"ppm", "ipm"}}
_SECTION_ITEMS = {"일반 사양": {"중량", "메모리 용량", "전압", "소비 전력"},
                  "프린터 사양": {"인쇄 속도"}, "복사 사양": {"복사 속도"},
                  "복사기 사양": {"복사 속도"}, "스캐너 사양": {"스캔 속도"}}
_MODEL = r"(?:DCP|MFC|HL)-[A-Z0-9]+(?:[-_][A-Z0-9]+)*"
_ID = r"(?:MAN|QSG)-[A-Z0-9-]+#p\d+#\d+"
_CITE = re.compile(rf"\[({_ID})\]")
_ITEM = "(?:" + "|".join(re.escape(k).replace(r"\ ", r"\s*") for k in sorted(_ALIASES, key=len, reverse=True)) + ")"
_JOIN = r"\s*(?:와|과|및|,|·)\s*"
_QUESTION = re.compile(rf"(?P<models>{_MODEL}(?:{_JOIN}{_MODEL})*)\s*(?:의\s*|모델의\s*|모델\s*)?"
                       rf"(?P<items>{_ITEM}(?:{_JOIN}{_ITEM})*)\s*(?:은|는|이|가|을|를)?\s*(?:각각\s*)?"
                       r"(?:얼마(?:인가요|입니까|인지|예요|에요)?|몇(?:인가요|입니까)?|알려\s*(?:주세요|줘|주십시오)|"
                       r"무엇(?:인가요|입니까)|어떻게\s*되나요)\s*[?.？。]?", re.I)
_VALUE = r"(?P<approx>약\s*)?(?P<number>\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<unit>kg|g|MB|GB|kW|W|V|ppm|ipm|dpi)"
# These qualifiers are retained verbatim in the response; unknown qualifiers,
# nested paths, footnote numbers, ranges, and multiple values are never inferred.
_QUAL = r"(?P<qual>\s*\(비품\s*포함\)|\s*›\s*표준)?"
_MODEL_LIST = rf"(?P<scope>\s*\({_MODEL}(?:\s*[,/]\s*{_MODEL})*\))?"
_ROW = re.compile(rf"(?P<item>{_ITEM}){_QUAL}{_MODEL_LIST}\s*:\s*{_VALUE}", re.I)
_DRAFT = re.compile(rf"(?:(?P<model>{_MODEL})\s*(?:의\s*)?)?(?P<item>{_ITEM}){_QUAL}\s*"
                    rf"(?:[:：]|은|는|이|가)\s*{_VALUE}\s*(?:입니다|입니다\.|\.)?", re.I)
_KEY = tuple[str, str]


def enabled() -> bool:
    return config.GENERATION.get("day4_integration") is True and config.GENERATION.get("day4_claim_recovery") is True


def _compact(s: str) -> str:
    return "".join(s.split()).casefold()


_CANON = {_compact(k): v for k, v in _ALIASES.items()}


def _item(s: str) -> str:
    return _CANON[_compact(s)]


def _qual(s: str | None) -> str:
    return _compact(s or "")


@dataclass(frozen=True)
class Row:
    chunk_id: str
    models: frozenset[str]
    item: str
    label: str
    qualifier: str
    approximate: bool
    value: Decimal
    unit: str
    display: str

    @property
    def signature(self):
        return self.qualifier, self.approximate, self.value, self.unit

    def fact(self, model: str) -> Fact:
        conditions = frozenset(filter(None, (self.qualifier, "approximate" if self.approximate else "")))
        return Fact(Scope(frozenset({model}), self.item, conditions), "value", self.value, self.unit)

    def line(self, model: str) -> str:
        return f"{model} {self.label}: {self.display} [{self.chunk_id}]"


@dataclass(frozen=True)
class Plan:
    keys: tuple[_KEY, ...]
    rows: tuple[Row, ...]
    reason: str

    @property
    def complete(self):
        return bool(self.keys) and len(self.rows) == len(self.keys) and self.reason == "certified"

    @property
    def ids(self):
        return tuple(dict.fromkeys(r.chunk_id for r in self.rows)) if self.complete else ()


@dataclass(frozen=True)
class Repair:
    text: str
    reason: str
    supported: int = 0
    missing: int = 0
    replaced: int = 0
    items: tuple[tuple[str, str, str], ...] = ()


def _keys(question: str, models) -> tuple[_KEY, ...]:
    analysis = analyze(question)
    match = _QUESTION.fullmatch(analysis.normalized_query.strip())
    if (match is None or analysis.fallback_required or analysis.unresolved_mentions
            or set(analysis.requested_models) != set(models) or not models
            or set(analysis.relation_types) - {"comparison", "multi_item"}):
        return ()
    explicit = tuple(re.findall(_MODEL, match["models"], re.I))
    if explicit != tuple(models) or len(set(explicit)) != len(explicit):
        return ()
    items = tuple(_item(s) for s in re.split(_JOIN, match["items"]))
    if len(set(items)) != len(items):
        return ()
    keys = tuple((m, i) for m in explicit for i in items)
    # The generic parser must agree with the fully consumed grammar. No guessed
    # cross-product for mixed scopes or unknown requested items.
    try:
        extracted = {(r.model, _item(r.item)) for r in analysis.requirements
                     if r.item and not r.conditions and r.answer_type == "value"}
    except KeyError:
        return ()
    if (len(keys) > 5 or set(keys) != extracted or len(analysis.requirements) != len(keys)
            or any(set(r.attributes) - {"value"} for r in analysis.requirements)):
        return ()
    return keys


def _parse_rows(chunk) -> tuple[Row, ...]:
    if (chunk.chunk_type != "table_row" or chunk.document_type != "pdf"
            or chunk.pdf_page_end not in (None, chunk.pdf_page) or not re.fullmatch(_ID, chunk.chunk_id)
            or not chunk.chunk_id.startswith(f"{chunk.document_id}#p{chunk.pdf_page}#")
            or not chunk.document_id.startswith("MAN-") or not chunk.applicable_models
            or not set(chunk.applicable_models) <= set(config.target_model_codes())):
        return ()
    section = re.split(r"\s*[>›]\s*", chunk.section or "")[-1].strip()
    if section not in _SECTION_ITEMS:
        return ()
    result = []
    for line in chunk.text.splitlines():
        if not line.strip():
            continue
        m = _ROW.fullmatch(line.strip())
        if m is None:
            # Do not extract one apparently clean row from a partially parsed
            # chunk: preceding conditions or continuations might govern it.
            return ()
        item, unit = _item(m["item"]), m["unit"].casefold()
        if item not in _SECTION_ITEMS[section] or unit not in _UNITS[item]:
            return ()
        scope = frozenset(chunk.applicable_models)
        if m["scope"]:
            listed = frozenset(re.findall(_MODEL, m["scope"], re.I))
            if listed & set(config.target_model_codes()) != scope:
                return ()
        if m["qual"] and (_qual(m["qual"]) not in {"중량": {"(비품포함)"},
                                  "메모리 용량": {"›표준"}}.get(item, set())):
            return ()
        label = m["item"].strip() + (m["qual"] or "")
        display = ("약 " if m["approx"] else "") + m["number"] + " " + m["unit"]
        result.append(Row(chunk.chunk_id, scope, item, label, _qual(m["qual"]), bool(m["approx"]),
                          Decimal(m["number"].replace(",", "")), unit, display))
    return tuple(result)


def _mentions_item(chunk, item: str) -> bool:
    # A competing unparsed row beginning with this label is not evidence of a
    # value. It is a reason to stop automatic completion for that requirement.
    aliases = [k for k, v in _ALIASES.items() if v == item]
    return any(re.match(re.escape(_compact(alias)) + r"(?=[:：›(]|\d|$)", _compact(line))
               for alias in aliases for line in chunk.text.splitlines())


def certify(question: str, models, ranked, selected) -> Plan:
    keys = _keys(question, models)
    if not keys:
        return Plan((), (), "query_unresolved")
    # Prefer the already-selected direct source, but inspect the retrieved pool
    # for contradictory or unparsed competing rows before making a claim.
    all_chunks = {c.chunk_id: c for c in (*selected, *ranked)}
    if any(all_chunks[c.chunk_id] != c for c in (*selected, *ranked)):
        return Plan(keys, (), "source_identity_conflict")
    parsed = {cid: _parse_rows(c) for cid, c in all_chunks.items()}
    chosen = []
    for model, item in keys:
        candidates = []
        for cid, chunk in all_chunks.items():
            if model not in chunk.applicable_models or chunk.chunk_type != "table_row":
                continue
            rows = [r for r in parsed[cid] if model in r.models and r.item == item]
            if not rows and _mentions_item(chunk, item):
                return Plan(keys, (), "competing_source_unresolved")
            candidates.extend(rows)
        if not candidates or len({r.signature for r in candidates}) != 1:
            return Plan(keys, (), "source_missing_or_conflicting")
        chosen.append(candidates[0])
    return Plan(keys, tuple(chosen), "certified")


def select(plan: Plan, ranked, baseline, *, limit: int, render):
    """Use only already retrieved chunks and never grow the baseline byte budget."""
    if not plan.complete or set(plan.ids) <= {c.chunk_id for c in baseline}:
        return tuple(baseline), "unchanged"
    lookup = {c.chunk_id: c for c in ranked}
    if len(plan.ids) > min(limit, 5) or not set(plan.ids) <= set(lookup):
        return tuple(baseline), "source_or_citation_budget"
    budget = len(render(baseline).encode("utf-8"))
    selected = [lookup[cid] for cid in plan.ids]
    if len(render(selected).encode("utf-8")) > budget:
        return tuple(baseline), "context_budget"
    for chunk in baseline:
        if len(selected) == limit:
            break
        if chunk.chunk_id not in plan.ids and len(render([*selected, chunk]).encode("utf-8")) <= budget:
            selected.append(chunk)
    order = {c.chunk_id: i for i, c in enumerate(ranked)}
    if not all(c.chunk_id in order for c in selected):
        return tuple(baseline), "baseline_outside_pool"
    return tuple(sorted(selected, key=lambda c: order[c.chunk_id])), "packed"


def recover(plan: Plan, draft: str, chunks, models) -> Repair:
    """Preserve verified draft lines, complete only an entirely certified request.

    Unknown prose or additional claims cause no rewrite. All replacement lines
    are literal source values (including explicit qualifiers), not new guesses.
    """
    if not plan.complete:
        return Repair(draft, plan.reason)
    selected = {c.chunk_id: c for c in chunks}
    if not set(plan.ids) <= set(selected):
        return Repair(draft, "source_outside_context")
    rows = dict(zip(plan.keys, plan.rows, strict=True))
    if any(row not in _parse_rows(selected[row.chunk_id]) for row in plan.rows):
        return Repair(draft, "selected_source_changed")
    preserved: dict[_KEY, str] = {}
    seen = set()
    replaced = 0
    lines = [] if draft.strip() == "INSUFFICIENT_EVIDENCE" else [line.strip() for line in draft.splitlines() if line.strip()]
    if not lines and draft.strip() != "INSUFFICIENT_EVIDENCE":
        return Repair(draft, "draft_unresolved")
    for line in lines:
        ids = _CITE.findall(line)
        plain = _CITE.sub("", line).strip().lstrip("-• ").strip()
        match = _DRAFT.fullmatch(plain)
        if match is None or any(cid not in selected for cid in ids):
            return Repair(draft, "draft_unresolved")
        model = match["model"] or (models[0] if len(models) == 1 else None)
        key = (model, _item(match["item"]))
        if key not in rows or key in seen:
            return Repair(draft, "draft_scope_or_duplicate")
        seen.add(key)
        row = rows[key]
        # Never discard an explicit condition which the scalar source plan does
        # not establish. A missing known qualifier can be restored from source.
        if match["qual"] and _qual(match["qual"]) != row.qualifier:
            return Repair(draft, "draft_condition_unresolved")
        conditions = frozenset(filter(None, (_qual(match["qual"]), "approximate" if match["approx"] else "")))
        claim = Fact(Scope(frozenset({model}), key[1], conditions), "value",
                     Decimal(match["number"].replace(",", "")), match["unit"].casefold())
        cited = tuple(CitedFact(cid, r.fact(model)) for cid in ids for r in _parse_rows(selected[cid])
                      if model in r.models and r.item == key[1] and r.signature == row.signature)
        if ids and set(ids) == {c.source_id for c in cited} and check_fact(claim, cited) == "supported":
            preserved[key] = line
        else:
            replaced += 1
    missing = len(plan.keys) - len(seen)
    items = tuple((key[0], key[1], "preserved" if key in preserved else
                   "source_replaced" if key in seen else "source_added") for key in plan.keys)
    if not missing and not replaced:
        return Repair(draft, "already_complete", len(preserved), items=items)
    text = "\n".join(preserved.get(key, rows[key].line(key[0])) for key in plan.keys)
    if len(set(_CITE.findall(text))) > 5:
        return Repair(draft, "citation_budget", len(preserved), missing, replaced)
    return Repair(text, "candidate_repaired", len(preserved), missing, replaced, items)
