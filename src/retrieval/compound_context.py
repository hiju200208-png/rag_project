"""Opt-in, bounded evidence selection for explicit compound information needs.

No answer values, evaluation IDs, extra retrieval or LLM calls. A selection is
not a claim of answerability. On ambiguity or a budget miss retain baseline.
"""
from __future__ import annotations

import re
from src.retrieval.context_packing import PackRequirement


def _has(text, *patterns):
    return all(re.search(p, text, re.I) for p in patterns)


def classify(question: str) -> str | None:
    # Narrow opt-in contracts: do not generalise a measured specification to
    # a different operating condition or a question about a real-world result.
    if re.search(r"정확히|실제로|실측|보장|최소\s*대기|수동\s*급지|절전\s*모드|다른\s*조건에서|아닌\s*경우", question):
        return None
    if _has(question, r"무선", r"성공|완료", r"LCD|표시|문구", r"앱|소프트웨어", r"주소|사이트|URL", r"설정\s*가이드"):
        return "setup_followup"
    if _has(question, r"날짜\s*(?:및|와|·|ㆍ|/|과)\s*시간", r"설정\s*가이드", r"정전|전원\s*장애", r"유지|보존", r"지시|지침|안내"):
        return "clock_setup_retention"
    if _has(question, r"ADF", r"길이", r"\d+(?:\.\d+)?\s*mm", r"각주|주석", r"최대|여유", r"한\s*번에", r"장수|몇\s*장|급지"):
        return "adf_length_note"
    if _has(question, r"첫\s*복사본\s*출력\s*시간|첫\s*복사\s*시간", r"온도", r"(?:시작|대기)\s*모드", r"급지함|용지함", r"조건"):
        return "copy_time_note"
    return None


def _qsg(c):
    return (c.section or "").startswith("빠른 설정 가이드")


def _unique(items):
    by_id = {c.chunk_id: c for c in items}
    return next(iter(by_id.values())) if len(by_id) == 1 else None


def ranked_pair(kind, model, ranked):
    """Use only model-compatible, original ranked chunks, with explicit source ties."""
    pool = [c for c in ranked if model in c.applicable_models and c.document_type == "pdf"]
    if kind == "setup_followup":
        starts = [c for c in pool if _qsg(c) and _has(c.text, r"무선\s*설정에\s*성공", r"LCD에\s*\[[^\]\n]+\]", r"[a-z]\s*단계로\s*이동", r"다운로드")]
        pairs = []
        for start in starts:
            refs = set(re.findall(r"\b([a-z])\s*단계로\s*이동", start.text, re.I))
            if len(refs) != 1:
                continue
            step = next(iter(refs))
            for c in pool:
                if (c.chunk_id != start.chunk_id and c.document_id == start.document_id and _qsg(c)
                        and re.search(r">\s*" + re.escape(step) + r"\s+", c.section or "", re.I)
                        and _has(c.text, r"앱|소프트웨어", r"다운로드", r"(?:https?://)?[a-z0-9-]+(?:\.[a-z0-9-]+){2,}")):
                    pairs.append((start, c))
        unique = {(a.chunk_id, b.chunk_id): (a,b) for a,b in pairs}
        return next(iter(unique.values())) if len(unique) == 1 else ()
    if kind == "clock_setup_retention":
        a = _unique(c for c in pool if _qsg(c) and _has(c.section or "", r"날짜\s*(?:및|와|·)\s*시간\s*설정")
                    and _has(c.text, r"LCD\s*지침", r"날짜\s*(?:및|와|·)\s*시간", r"설정"))
        b = _unique(c for c in pool if not _qsg(c) and _has(c.section or "", r"정전|전원\s*장애")
                    and _has(c.text, r"날짜\s*(?:및|와|·)\s*시간", r"약\s*\d+(?:\.\d+)?\s*시간", r"유지"))
        if a and b and a.document_id != b.document_id:
            return a,b
    return ()


def reviewed_requirement(kind, model, ranked, bundle):
    """Resolve the exact original item_path label, not a stripped guessed marker.

    Only an independently approved root can participate. Actual link validation
    and budget checking remain in pack_verified_conditional.
    """
    label = {"adf_length_note": "ADF 길이", "copy_time_note": "첫 복사본 출력 시간"}.get(kind)
    if not label:
        return None
    ranked_ids = {c.chunk_id for c in ranked}
    pattern = re.compile(re.escape(label).replace(r"\ ", r"\s*") + r"\s+\d+(?:\s*\((?:[A-Z]+-[A-Z0-9]+)(?:\s*,\s*[A-Z]+-[A-Z0-9]+)*\))?\s*$", re.I)
    roots = [(r, term) for r in bundle.records if r.record_id in bundle.reviewed_root_ids
             and r.verified and r.content_type == "table_row" and r.parent_chunk_id in ranked_ids
             and model in r.applicable_models and r.linked_record_ids
             for term in r.item_path if pattern.fullmatch(term)]
    if len(roots) != 1:
        return None
    return PackRequirement(model, roots[0][1])


def pack_ranked_pair(pair, ranked, baseline, *, limit, render):
    if len(pair) != 2 or len({c.chunk_id for c in pair}) != 2 or limit < 2:
        return ()
    rank = {c.chunk_id:i for i,c in enumerate(ranked)}
    if any(c.chunk_id not in rank for c in (*pair,*baseline)):
        return ()
    size = lambda cs: len(render(cs).encode("utf-8"))
    budget = size(baseline)
    order = lambda cs: tuple(sorted(cs, key=lambda c: rank[c.chunk_id]))
    chosen = order(pair)
    if size(chosen) > budget:
        return ()
    for c in baseline:
        if len(chosen) >= limit:
            break
        if c.chunk_id in {x.chunk_id for x in chosen}:
            continue
        trial = order((*chosen,c))
        if size(trial) <= budget:
            chosen = trial
    return chosen
