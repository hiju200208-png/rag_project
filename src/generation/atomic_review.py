"""Conservative shadow adapter for atomic, explicitly scoped table-value claims.

Unsupported prose, conditional/multi-line rows, and ambiguous models remain
unmeasured. No evaluation labels, no LLM, and no change to answer disposition.
"""
from __future__ import annotations

import re
from decimal import Decimal

from src.generation.grounding_review import CitedFact, Fact, Scope, check_fact
from src.retrieval.context_requirements import context_requirements
from src.retrieval.query_understanding import analyze

_MODEL = r"(?:DCP|MFC|HL)-[A-Z0-9]+"
_CID = re.compile(r"\[((?:MAN|QSG)-[A-Z0-9-]+#p\d+#\d+)\]")
_VALUE = r"(?P<value>\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<unit>kg|mm|cm|dpi|ppm|ipm|dB|MB|GB|W|V|A|g|매|초|분|%)"
_ROW = re.compile(rf"^(?P<item>[가-힣A-Za-z ]+)\s*:\s*(?:약\s*)?{_VALUE}$", re.I)
_CLAIM = re.compile(rf"^(?:(?P<model>{_MODEL})\s+)?(?P<item>[가-힣A-Za-z ]+?)\s*(?:[:：]|은|는|이|가)\s*(?:약\s*)?{_VALUE}\s*(?:입니다|입니다\.|\.)?$", re.I)


def _item(text):
    return "".join(text.casefold().split())


def _fact(match, model):
    return Fact(Scope(frozenset({model}), _item(match["item"])), "value",
                Decimal(match["value"].replace(",", "")), match["unit"].casefold())


def review(question, text, chunks, models):
    """Only exact single-model rows and explicit atomic claim syntax are bound.

    The result is evidence for diagnostics, not an overall completeness verdict.
    Every unsupported or unparsed requirement is visible as unmeasured.
    """
    analysis = analyze(question)
    reqs = context_requirements(analysis)
    if analysis.fallback_required or set(analysis.requested_models) != set(models):
        return {"state": "unmeasured", "reason": "query_scope_unresolved", "requirements": []}
    lookup = {c.chunk_id: c for c in chunks}
    results = []
    for i, req in enumerate(reqs):
        result = {"requirement_index": i, "state": "unmeasured", "reason": "claim_or_source_unresolved"}
        if not req.model or not req.item or req.conditions:
            results.append(result)
            continue
        matching = []
        for line in text.splitlines():
            ids = _CID.findall(line)
            plain = _CID.sub("", line).strip().strip("-* ")
            claim = _CLAIM.fullmatch(plain)
            if not claim or not ids or _item(claim["item"]) != _item(req.item):
                continue
            model = claim["model"] or (models[0] if len(models) == 1 else None)
            if model != req.model:
                continue
            facts = []
            for cid in ids:
                chunk = lookup.get(cid)
                if (chunk is None or chunk.chunk_type != "table_row" or
                        set(chunk.applicable_models) != {model}):
                    break
                # Whole row must parse; never borrow a value from a different
                # row, model list, continuation, range or conditional clause.
                row = _ROW.fullmatch(chunk.text.strip())
                if row is None or _item(row["item"]) != _item(req.item):
                    break
                facts.append(CitedFact(cid, _fact(row, model)))
            else:
                matching.append(check_fact(_fact(claim, model), tuple(facts)))
        if matching:
            result["state"] = ("unsupported" if "unsupported" in matching else
                               "supported" if set(matching) == {"supported"} else "unmeasured")
            result["reason"] = "exact_atomic_row"
        results.append(result)
    return {"state": "partial_measurement" if any(r["state"] != "unmeasured" for r in results)
            else "unmeasured", "requirements": results}
