"""Rev6 requirement-coverage Context.

An explicit multi-part question ("...무엇인가요? 또 ...몇 개인가요?") often needs one
source per request, but the single ranked list fills a 5-chunk Context with sources
for the first request. Split the question into its requests, run one local BM25 query
per request (question premise + request, model-filtered), and make sure each
request's best sources are in the Context.

No evaluation labels or IDs, no embedding/LLM calls, no new index. The original
selection is kept as is and in order; additions are appended up to ``cap``.
"""
from __future__ import annotations

import re

_MIN_REQUEST_CHARS = 8
_REQUEST_SPLIT = re.compile(r"(?:하며|이며|으며|고),\s*")
_SENTENCE_END = re.compile(r"(?<=[.!])\s+")


_ASKS = re.compile(r"무엇|어떻|어떤|어느|어디|언제|몇|얼마|왜|인지|나요|가요|까요|니까|하나요|되나요|알려")


def split_requests(question: str) -> list[str]:
    """Requests in question order: '?'-terminated segments, then clause joins ('…하며,').

    A trailing segment without '?' counts only if it is itself phrased as a request
    ("택배로 보낼 때 참고하려고 합니다" is context, not a request)."""
    out = []
    segments = re.split(r"[?？]", question)
    for index, segment in enumerate(segments):
        asked = index < len(segments) - 1 or bool(_ASKS.search(segment))
        if not asked:
            continue
        for part in _REQUEST_SPLIT.split(segment):
            part = part.strip(" .\n\t")
            if len(part) >= _MIN_REQUEST_CHARS:
                out.append(part)
    return out


def premise(question: str) -> str:
    """Leading declarative sentence that sets the situation (empty if the question opens with a request)."""
    head = re.split(r"[?？]", question, maxsplit=1)[0]
    sentences = [s.strip() for s in _SENTENCE_END.split(head) if s.strip()]
    return sentences[0] if len(sentences) > 1 else ""


def request_queries(question: str) -> list[str]:
    requests = split_requests(question)
    if len(requests) < 2:
        return []
    lead = premise(question)
    return [f"{lead} {r}" if lead and lead not in r else r for r in requests]


def _base_section(chunk) -> str:
    return (chunk.section or "").split(" › ", 1)[0].strip()


def _section_index(store) -> dict:
    cached = getattr(store, "_rev6_section_index", None)
    if cached is not None:
        return cached
    index: dict = {}
    all_chunks = getattr(store, "all", None)
    for c in (all_chunks() if callable(all_chunks) else []):
        index.setdefault((c.document_id, _base_section(c)), []).append(c)
    try:
        store._rev6_section_index = index  # type: ignore[attr-defined]
    except AttributeError:
        pass
    return index


_ANNOUNCES_STEPS = re.compile(r"다음\s*(?:단계|절차)|다음과\s*같")
_REFERS_TABLE = re.compile(r"(?:테이블|표)(?:의|에|를|에서)")


def structural_siblings(chunks, models, store, *, anchors: int = 5, per_anchor: int = 2,
                        max_chars: int = 400, procedure_chars: int = 700, request_anchors=()) -> list[str]:
    """Same-section sources that a selected chunk structurally depends on.

    - A selected table row: the model-specific rows of the same table (narrower model scope
      that still covers every requested model), e.g. a row that applies to one model only.
    - A selected text that points to a table ("테이블의 버튼"): that table's rows for the requested models.
    - A selected procedure: the short intro text right before it on the same page.
    - A selected intro that announces steps ("다음 단계를 완료하여"), or a text chosen for one
      request of the question (``request_anchors``): the procedure of that section.
    Same document, same base section, same or next PDF page.
    """
    request_anchors = {c.chunk_id for c in request_anchors}
    index = _section_index(store)
    have = {c.chunk_id for c in chunks}
    out: list[str] = []
    for anchor in list(chunks)[:anchors] + [c for c in chunks if c.chunk_id in request_anchors]:
        section = _base_section(anchor)
        if not section:
            continue
        kind = getattr(anchor, "chunk_type", "")
        anchor_models = set(anchor.applicable_models or ())
        added = 0
        for c in index.get((anchor.document_id, section), ()):
            limit = procedure_chars if getattr(c, "chunk_type", "") == "procedure" else max_chars
            if (c.chunk_id in have or c.chunk_id in out or len(c.text) > limit
                    or not 0 <= c.pdf_page - anchor.pdf_page <= 1
                    or (models and not all(m in c.applicable_models for m in models))):
                continue
            if kind == "procedure":
                # The short intro right before a procedure carries its limits and preconditions
                # ("최대 2개까지 생성합니다", "…를 설정하지 않으면 작동되지 않습니다").
                ok = (getattr(c, "chunk_type", "") == "text" and c.pdf_page == anchor.pdf_page
                      and c.chunk_id < anchor.chunk_id and len(c.text) <= 300)
            elif kind == "table_row":
                ok = getattr(c, "chunk_type", "") == "table_row" and set(c.applicable_models) < anchor_models
            elif _REFERS_TABLE.search(anchor.text or ""):
                ok = getattr(c, "chunk_type", "") == "table_row" and set(c.applicable_models) <= anchor_models
            elif _ANNOUNCES_STEPS.search(anchor.text or "") or (
                    anchor.chunk_id in request_anchors and kind == "text"):
                ok = getattr(c, "chunk_type", "") == "procedure" and (c.pdf_page, c.chunk_id) > (anchor.pdf_page, anchor.chunk_id)
            else:
                ok = False
            if not ok:
                continue
            out.append(c.chunk_id)
            added += 1
            if added >= (per_anchor if kind == "table_row" else 1):
                break
    return out


_ANAPHORA = re.compile(r"(?:그|이|해당)\s*(?:항목|설정|기능|조치|메뉴|값|모드|부품)")
_CONDITION_SENTENCE = re.compile(r"[^.!?\n]*(?:하지\s*않으면|않으면|해야\s*합니다|먼저|필요합니다)[^.!?\n]*")

# A joint source attribution lets us resolve an exclusive media specification across
# both documents. The value is read from the question and confirmed in each source.
_BRO = r"(?:제품\s*)?(?:브로슈어|브로셔|카탈로그)"
_MAN = r"(?:(?:온라인|제품|사용자?)\s*)*(?:설명서|매뉴얼)"
_JOIN = r"\s*(?:와|과|및|,\s*(?:그리고)?)\s*"
_JOINT_SOURCES = re.compile(rf"(?:{_BRO}{_JOIN}{_MAN}|{_MAN}{_JOIN}{_BRO})")
_EXCLUSIVE_VALUE = re.compile(r"(?<![\w/-])([\w-]+)\s*전용")
_OMIT_SOURCE = re.compile(r"제외|빼고|말고|인용하지|참고하지")


_COPY_MODES = re.compile(r"(?<![a-z0-9])(?:sort\s*/\s*stack|stack\s*/\s*sort)(?![a-z0-9])", re.I)
_COPY_MENU = re.compile(r"\[\s*(?:정렬\s*/\s*스택|스택\s*/\s*정렬)\s*\]")


def _include_copy_mode_steps(question, models, ranked, chunks, store, cap):
    """Link a brochure option to the same option in a ranked manual section."""
    if (len(models) != 1 or len(chunks) >= cap or not _COPY_MODES.search(question)
            or not re.search(_BRO, question) or not re.search(_MAN, question)
            or not re.search(r"메뉴|제어판|조작부|버튼", question) or _OMIT_SOURCE.search(question)):
        return chunks
    model = models[0]
    if not any(c.document_id.startswith("BRO-") and model in c.applicable_models
               and "복사" in c.text and _COPY_MODES.search(c.text) for c in chunks):
        return chunks
    index = _section_index(store)
    matches = {}
    for anchor in ranked[:20]:
        if not anchor.document_id.startswith("MAN-") or model not in anchor.applicable_models:
            continue
        for row in index.get((anchor.document_id, _base_section(anchor)), ()):
            if (row.chunk_type == "procedure" and model in row.applicable_models
                    and abs(row.pdf_page - anchor.pdf_page) <= 1 and _COPY_MENU.search(row.text)):
                matches[row.chunk_id] = row
    if len(matches) != 1:
        return chunks
    steps = next(iter(matches.values()))
    present = {c.chunk_id for c in chunks}
    additions = [] if steps.chunk_id in present else [steps]
    # The menu instructions and the manual's definition can be separate chunks.
    intros = {c.chunk_id: c for c in ranked[:20] if c.document_id == steps.document_id
              and _base_section(c) == _base_section(steps) and c.pdf_page == steps.pdf_page
              and c.chunk_type == "text" and model in c.applicable_models
              and "정렬" in c.text and "순서" in c.text and len(c.text) <= 400}
    if len(intros) == 1 and not intros.keys() & present:
        additions.extend(intros.values())
    return [*chunks, *additions[:cap - len(chunks)]]


def _include_media_limit(question, models, ranked, chunks, store, cap):
    """Pair a ranked brochure restriction with a unique matching leaf in the manual spec."""
    if len(models) != 1 or len(chunks) >= cap or not ranked or _OMIT_SOURCE.search(question):
        return chunks
    statements = [s for s in re.split(r"[.!?。！？]", question)
                  if _JOINT_SOURCES.search(s) and "용지" in s and _EXCLUSIVE_VALUE.search(s)]
    if len(statements) != 1:
        return chunks
    statement = statements[0]
    values = _EXCLUSIVE_VALUE.findall(statement)
    if len(values) != 1:
        return chunks
    value = values[0].casefold()
    anchors = [row for row in chunks if row.document_id.startswith("MAN-")
               and row.chunk_type == "table_row" and models[0] in row.applicable_models
               and "사양" in (row.section or "")]
    restriction = re.compile(rf"\(\s*{re.escape(value)}\s*전용\s*\)", re.I)
    brochure_docs = {c.document_id for c in chunks if models[0] in c.applicable_models}
    pairs = []
    for brochure in ranked[:20]:
        if (not brochure.document_id.startswith("BRO-") or brochure.chunk_type != "table_row"
                or models[0] not in brochure.applicable_models
                or brochure.document_id not in brochure_docs):
            continue
        label, _, printed = brochure.text.partition("\n")[0].partition(":")
        label = label.strip()
        if not label or label not in statement or not restriction.search(printed):
            continue
        docs = {c.document_id for c in anchors if any(
            label in line.partition(":")[0] for line in c.text.splitlines())}
        if len(docs) != 1:
            continue
        for row in store.all():
            if (row.document_id not in docs or row.chunk_type != "table_row"
                    or models[0] not in row.applicable_models or "용지 사양" not in (row.section or "")):
                continue
            for line in row.text.splitlines():
                path, _, scalar = line.partition(":")
                parents, sep, field = path.rpartition(" › ")
                operation = parents.rpartition(" › ")[-1].strip()
                if (sep and (operation == label or (label in operation and operation in printed))
                        and field.strip() and field.strip() in question
                        and scalar.strip().casefold() == value):
                    pairs.append((brochure, row))
    if len(pairs) != 1:
        return chunks
    present = {c.chunk_id for c in chunks}
    missing = [row for row in pairs[0] if row.chunk_id not in present]
    return [*chunks, *missing] if len(chunks) + len(missing) <= cap else chunks


def _resolve_anaphora(request: str, previous_top, store) -> str:
    """'그 항목을 설정하려면' -> the condition sentence of the previous request's best source
    ("기지국 ID를 설정하지 않으면 이 기능은 작동되지 않습니다")."""
    if not previous_top or not _ANAPHORA.search(request):
        return ""
    try:
        text = store.get(previous_top).text
    except (KeyError, AttributeError):
        return ""
    match = _CONDITION_SENTENCE.search(text or "")
    return match.group(0).strip(" •") if match else ""


def adf_copy_sources(question, models, ranked, chunks, *, render, limit, store=None):
    """Pack only the authenticated inputs for a fully specified ADF workload."""
    from src.generation import copy_adf_time, copy_rate_operands

    if limit < 3 or len(models) != 1 or not copy_adf_time.job(question, models[0]):
        return None
    model = models[0]
    pool = {c.chunk_id: c for c in (*ranked[:20], *chunks)}
    weights = [c for c in pool.values() if copy_adf_time.weight_range(c, model)]
    if len(weights) != 1:
        return None
    manual = weights[0].document_id
    if store is None:
        from src.retrieval import runtime
        store = runtime.store()
    # A ranked procedure may refer to the scanner glass while the loading rule
    # itself is in an introductory paragraph on the same page and section.
    index = _section_index(store)
    for anchor in ranked[:20]:
        if anchor.document_id != manual or model not in anchor.applicable_models:
            continue
        for sibling in index.get((manual, _base_section(anchor)), ()):
            if (sibling.pdf_page == anchor.pdf_page and sibling.section == anchor.section
                    and copy_adf_time.glass_source(sibling, model)):
                pool[sibling.chunk_id] = sibling
    proof = copy_rate_operands.supplement(question, models, pool.values())
    if not proof or not proof.complete or len(set(proof.source_ids)) != 3:
        return None
    packed = [pool[cid] for cid in proof.source_ids]
    if len(render(packed).encode("utf-8")) > len(render(chunks).encode("utf-8")):
        return None
    return packed


def extend(question: str, models, chunks, *, ranked=(), store=None, bm25=None, fetch=None,
           per_request: int = 2, cap: int = 10) -> list:
    """Return ``chunks`` plus missing per-request and structural sources (at most ``cap`` in total)."""
    from src.generation.source_scope_reasoning import include_ranked_lan_spec
    from src.generation import power_usage, print_rate_context

    chunks = include_ranked_lan_spec(question, models, ranked, chunks, cap)
    chunks = print_rate_context.include(question, models, chunks, store, cap)
    chunks = power_usage.extend(question, models, ranked, chunks, store, cap)
    if len(chunks) >= cap:
        return list(chunks)
    if store is None:
        from src.retrieval import runtime
        store = runtime.store()
    chunks = _include_copy_mode_steps(question, models, ranked, chunks, store, cap)
    if len(chunks) >= cap:
        return list(chunks)
    if fetch is None:
        from src.retrieval.base import get_chunks as fetch
    from src.retrieval.rewrite import expansion_tokens

    have = {c.chunk_id for c in chunks}
    wanted: list[str] = []
    def want(chunk_id):
        if chunk_id not in have and chunk_id not in wanted:
            wanted.append(chunk_id)
    requests = split_requests(question)
    lead = premise(question)
    if len(requests) >= 2:
        if bm25 is None:
            from src.retrieval import runtime
            bm25 = runtime.bm25()
        allowed = set().union(*(store.ids_for_model(m) for m in models)) if models else None
        previous_top = None
        for request in requests:
            queries = [(request, 1)]
            if lead and lead not in request:
                queries.append((f"{lead} {request}", per_request))
            resolved = _resolve_anaphora(request, previous_top, store)
            if resolved:
                queries.append((f"{resolved} {request}", 4))
            top = None
            for query, k in queries:
                hits = [cid for cid, _score in bm25.search(query, k=k, allowed=allowed,
                                                           extra_tokens=expansion_tokens(query))]
                top = top or (hits[0] if hits else None)
                for chunk_id in hits:
                    want(chunk_id)
            previous_top = top
    texts = {(re.sub(r"\s+", "", c.text), tuple(c.applicable_models or ())) for c in chunks}
    out = list(chunks)

    def add(candidates) -> bool:
        for chunk in candidates:
            key = (re.sub(r"\s+", "", chunk.text), tuple(chunk.applicable_models or ()))
            if key in texts:
                continue
            texts.add(key)
            out.append(chunk)
            if len(out) >= cap:
                return False
        return True

    request_chunks = fetch(wanted)
    if add(request_chunks):
        added = [c for c in out if c.chunk_id not in have]
        add(fetch(structural_siblings(out, models, store, request_anchors=added)))
    from src.generation import borderless_limits, manual_footnotes
    out = manual_footnotes.extend(question, models, out, store=store, cap=cap)
    out = _include_media_limit(question, models, ranked, out, store, cap)
    from src.generation import troubleshooting_links
    out = troubleshooting_links.extend(question, models, ranked, out, store, cap)
    return borderless_limits.include_restriction(question, models, out, store, cap)
