"""Opt-in B05 policy: diagnose lexical evidence signals, recover, choose a prefix.

Signals are NOT proof of factual support. No gold IDs, model quotas, answer
inference or manual rank promotion. Unknown requirements never trigger recovery.
"""
from __future__ import annotations

import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from src.common.schemas import Chunk
    from src.retrieval.multi_query import DecompositionPlan, SubQuery
    from src.retrieval.query_understanding import QueryAnalysis, Requirement

MAX_POOL = 20
MAX_CONTEXT = 10
MAX_RECOVERY_QUERIES = 3
RECOVERY_BUDGET_S = 0.25
MAX_PRE_RECOVERY_S = 8.0
# Candidate signals use explicit item/feature anchors and evidence-type markers.
# They are intentionally conservative and never establish factual support.
_UNIT_VALUE = re.compile(
    r"(?<![A-Za-z0-9])\d+(?:[.,]\d+)*\s*(?:kg|mm|cm|dpi|ppm|ipm|dB|MB|GB|W|V|Hz|매|장|쪽|초|분|%|℃)"
    r"(?![A-Za-z])", re.IGNORECASE,
)
_MODEL = re.compile(r"(?<![A-Za-z0-9])(?:DCP|MFC|HL)[ -]?[A-Z][ -]?\d{3,4}[A-Z]{0,5}(?![A-Za-z0-9])",
                    re.IGNORECASE)
_SHARED_ROW = re.compile(r"\((?P<models>[^()]*)\)\s*:\s*(?P<value>[^:]+)$")
_NEGATIVE = re.compile(r"미지원|지원하지|사용할 수 없|아니라|말고|대신|제외|예외|불가|않|없")
_GENERIC = {"값", "value", "속도", "용량", "전력", "크기", "규격", "수명", "범위", "LCD"}
_FEATURE_ANCHORS = {
    "function:print": r"인쇄|프린트", "function:copy": r"복사", "function:scan": r"스캔",
    "function:fax": r"팩스|fax", "connection:wired_lan": r"유선\s*(?:랜|lan|네트워크)|이더넷|ethernet",
    "connection:wireless_lan": r"무선\s*(?:랜|lan|네트워크)|wlan|wi-?fi(?!\s*direct)|와이파이(?!\s*다이렉트)",
    "connection:wifi_direct": r"wi-?fi\s*direct|와이파이\s*다이렉트",
    "connection:usb": r"(?<![A-Za-z0-9])usb(?![A-Za-z0-9]|\s*(?:메모리|플래시))", "connection:nfc": r"(?<![A-Za-z0-9])nfc(?![A-Za-z0-9])",
    "device:usb_storage": r"usb\s*(?:메모리|플래시)", "io:duplex": r"양면",
}
_PATH = re.compile(r"(?:\[[^\]\n]+\]\s*(?:>|→|›|/|선택|누르)[^\n]*\[[^\]\n]+\])|(?:[^\n]+\s*[>→›]\s*[^\n]+)")
_SUPPORT = re.compile(r"지원(?:합니다|됩니다|하지\s*않|되지\s*않)|사용할\s*수\s*(?:있|없)|미지원|사용\s*가능|사용\s*불가")
_STEP = re.compile(r"(?:^|\s)\d{1,2}[.)]\s+\S")
_KIND_BY_ANSWER = {"value": "spec_table", "menu_path": "menu_path", "yes_no": "support_statement", "steps": "procedure"}

_UNSAFE_RELATIONS = {"concurrent_use", "mutually_exclusive", "alternative", "conditional", "model_plus_family_common"}
Signal = Literal["candidate", "no_signal", "unknown"]
Hits = list[tuple[str, float]]


@dataclass(frozen=True)
class RequirementSignal:
    requirement_id: str
    model: str | None
    item: str | None
    conditions: tuple[str, ...]
    signal: Signal
    ranks: tuple[int, ...] = ()


@dataclass(frozen=True)
class ContextDecision:
    context_k: int
    reason: str
    requirements: tuple[RequirementSignal, ...]


@dataclass(frozen=True)
class RecoveryDecision:
    reason: str
    searched: int = 0
    missing_ids: tuple[str, ...] = ()


def _code(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", text).upper()


def _anchors(req: Requirement) -> tuple[str, ...]:
    item = req.item or ""
    if not item or "|" in item or item in _GENERIC:
        return ()
    if ":" not in item:
        # Preserve explicit function context for numeric items. A scan resolution
        # row must not be treated as a print resolution candidate.
        functions = tuple(f for f in getattr(req, "features", ()) if f.startswith("function:"))
        if len(functions) > 1:
            return ()  # ambiguous association within the same clause
        if any(f not in _FEATURE_ANCHORS for f in functions):
            return ()
        return (r"\s*".join(re.escape(p) for p in item.split()),
                *(_FEATURE_ANCHORS[f] for f in functions))
    if item not in _FEATURE_ANCHORS:
        return ()
    extra = tuple(f for f in getattr(req, "features", ()) if f != item and f in _FEATURE_ANCHORS)
    # Do not let a generic function alone match arbitrary instructions.
    if item.startswith("function:") and not extra:
        return ()
    return tuple(dict.fromkeys(_FEATURE_ANCHORS[f] for f in (item, *extra)))


def _eligible(req: Requirement) -> bool:
    kind = _KIND_BY_ANSWER.get(req.answer_type)
    return bool(req.model and req.scope_kind in {"model_specific", "inherited"}
                and kind in req.expected_evidence_type and _anchors(req)
                and not (kind == "spec_table" and ":" in (req.item or ""))
                and not req.conditions and not _NEGATIVE.search(req.clause)
                and not set(req.attributes) & {"condition", "limitation", "range", "max", "min"})


def _row_scope(req: Requirement, chunk: Chunk, row: str) -> bool:
    if req.model not in chunk.applicable_models:
        return False
    codes = {_code(m.group()) for m in _MODEL.finditer(row)}
    if codes and codes != {_code(req.model or "")}:
        # A flattened spec row may enumerate several models for one value.
        # Accept only an explicit terminal list with a single typed value.
        shared = _SHARED_ROW.search(row) if chunk.chunk_type == "table_row" else None
        if shared is None:
            return False
        listed = shared["models"]
        residue = _MODEL.sub("", listed)
        return (not residue.strip(" /,\t") and codes == {_code(m.group()) for m in _MODEL.finditer(listed)}
                and _code(req.model or "") in codes and len(_UNIT_VALUE.findall(shared["value"])) == 1
                and len(re.findall(r"\d+(?:[.,]\d+)*", shared["value"])) == 1)
    # Shared model metadata is not sufficient for model/value attribution.
    return tuple(chunk.applicable_models) == (req.model,) or bool(codes)


def _row_signal(req: Requirement, chunk: Chunk) -> bool:
    kind = _KIND_BY_ANSWER[req.answer_type]
    for row in chunk.text.splitlines():
        if not _row_scope(req, chunk, row):
            continue
        searchable = row
        if "connection:wireless_lan" in (req.item, *getattr(req, "features", ())):
            searchable = re.sub(_FEATURE_ANCHORS["connection:wifi_direct"], " ", searchable, flags=re.IGNORECASE)
        if not all(re.search(a, searchable, re.IGNORECASE) for a in _anchors(req)):
            continue
        if kind == "spec_table":
            if chunk.chunk_type == "table_row" and not _NEGATIVE.search(row) and _UNIT_VALUE.search(row):
                return True
        elif kind == "menu_path" and _PATH.search(row) and not _NEGATIVE.search(row):
            return True
        elif kind == "support_statement" and _SUPPORT.search(row):
            # Explicit negative support is also a possible answer; never infer polarity.
            return True
        elif kind == "procedure" and chunk.chunk_type == "procedure" and _STEP.search(row):
            return True
    return False


def diagnose(analysis: QueryAnalysis, ranked_ids: Sequence[str],
             lookup: Callable[[str], Chunk]) -> tuple[RequirementSignal, ...]:
    """A diagnostic of *potential* evidence, not an answerability verdict."""
    safe = not analysis.fallback_required and not set(analysis.relation_types) & _UNSAFE_RELATIONS
    ids = tuple(ranked_ids)[:MAX_POOL]
    chunks = [lookup(cid) for cid in ids] if safe and any(_eligible(r) for r in analysis.requirements) else []
    out = []
    for req in analysis.requirements:
        ranks = tuple(i for i, c in enumerate(chunks, 1) if _row_signal(req, c)) if safe and _eligible(req) else ()
        signal: Signal = ("candidate" if ranks else "no_signal") if safe and _eligible(req) else "unknown"
        out.append(RequirementSignal(req.requirement_id, req.model, req.item, req.conditions, signal, ranks))
    return tuple(out)


def choose_context(analysis: QueryAnalysis, ranked_ids: Sequence[str], lookup: Callable[[str], Chunk],
                   base_k: int) -> ContextDecision:
    """Only consider larger existing prefixes; never move/remove any candidate."""
    if base_k < 1:
        raise ValueError("base_k must be positive")
    signals = diagnose(analysis, ranked_ids, lookup)
    if not signals or any(s.signal != "candidate" for s in signals):
        return ContextDecision(base_k, "unconfirmed_requirements", signals)
    needed = max(s.ranks[0] for s in signals)
    if needed <= base_k:
        return ContextDecision(base_k, "baseline_has_signals", signals)
    for k in (8, MAX_CONTEXT):
        if base_k < k and needed <= min(k, len(ranked_ids)):
            return ContextDecision(min(k, len(ranked_ids)), "additional_prefix_signals", signals)
    return ContextDecision(base_k, "beyond_context_limit", signals)


def recover_lists(analysis: QueryAnalysis, ranked_ids: Sequence[str], lookup: Callable[[str], Chunk],
                  plan: DecompositionPlan | None, groups: list[list[str]], lists: list[Hits],
                  search: Callable[[str, list[str]], Hits],
                  merge: Callable[[DecompositionPlan, list[list[str]], list[Hits], Callable[[str, list[str]], Hits]],
                                  list[Hits]], *, rank: Callable[[list[Hits]], Sequence[str]], started: float,
                  clock: Callable[[], float] = time.perf_counter,
                  protected_k: int = 5) -> tuple[list[Hits], RecoveryDecision]:
    """Search at most three distinct preplanned subqueries with cached embeddings.

    The caller's normal RRF merger owns ranking. On absent/uncertain diagnosis,
    unavailable plan, budget expiry or optional recovery error, keep baseline.
    The budget is cooperative between local calls, not a hard interrupt.
    """
    signals = diagnose(analysis, ranked_ids, lookup)
    if not signals or any(s.signal == "unknown" for s in signals):
        return lists, RecoveryDecision("uncertain_analysis")
    missing = tuple(s.requirement_id for s in signals if s.signal == "no_signal")
    if not missing:
        return lists, RecoveryDecision("pool_has_signals")
    if plan is None:
        return lists, RecoveryDecision("no_distinct_subquery", missing_ids=missing)
    # A subquery must target a missing requirement; dedup is still enforced
    # across model groups (family-common queries can otherwise repeat).
    selected: tuple[SubQuery, ...] = tuple(s for s in plan.subqueries if set(s.requirement_ids) & set(missing))
    keys = {(s.text, s.models) for s in selected}
    if not selected or len(keys) > MAX_RECOVERY_QUERIES:
        return lists, RecoveryDecision("subquery_limit_or_empty", missing_ids=missing)
    cache: dict[tuple[str, tuple[str, ...]], Hits] = {}
    attempted = 0

    def bounded_search(text: str, models: list[str]) -> Hits:
        nonlocal attempted
        key = (text, tuple(models))
        if key in cache:
            return cache[key]
        if clock() - started >= RECOVERY_BUDGET_S or attempted >= MAX_RECOVERY_QUERIES or key not in keys:
            raise TimeoutError("adaptive recovery budget")
        attempted += 1
        cache[key] = search(text, models)
        return cache[key]

    try:
        recovered = merge(replace(plan, subqueries=selected), groups, lists, bounded_search)
        if clock() - started >= RECOVERY_BUDGET_S:
            return lists, RecoveryDecision("budget_expired", attempted, missing)
        # Do not promote IDs. Keep the normal merger's ranking only when its pool
        # contains an additional candidate signal and retains the existing signals.
        after = diagnose(analysis, rank(recovered), lookup)
    except (TimeoutError, RuntimeError, ValueError, KeyError):
        return lists, RecoveryDecision("recovery_failed", attempted, missing)
    old = {s.requirement_id for s in signals if s.signal == "candidate"}
    new = {s.requirement_id for s in after if s.signal == "candidate"}
    if not old < new:
        return lists, RecoveryDecision("no_signal_gain", attempted, missing)
    # Pool-level gain alone is insufficient: do not lose a signal already
    # present in the baseline generation prefix. Reject, never force a rank.
    old_top = {s.requirement_id for s in signals if s.ranks and s.ranks[0] <= protected_k}
    new_top = {s.requirement_id for s in after if s.ranks and s.ranks[0] <= protected_k}
    if not old_top <= new_top:
        return lists, RecoveryDecision("baseline_prefix_signal_loss", attempted, missing)
    return recovered, RecoveryDecision("candidate_signal_gain", attempted, missing)
