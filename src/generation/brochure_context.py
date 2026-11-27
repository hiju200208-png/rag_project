"""명시적으로 요청한 브로슈어 표 행을 기존 Hybrid 후보에서 모델별로 보존한다."""
from __future__ import annotations

import re
from collections import defaultdict

from src.common.config import GENERATION
from src.common.model_codes import extract
from src.generation.brochure_dimensions import include_dimensions
from src.retrieval.lexical_coverage import _valid
from src.retrieval.tokenizer import remove_model_codes, tokenize

_BROCHURE = re.compile(r"브로\s*(?:슈어|셔)|카탈로그|brochure", re.I)
_OTHER_SOURCE = re.compile(r"설명서|매뉴얼|(?:설정|설치)\s*(?:가이드|안내서)|QSG", re.I)
_EXCLUDED = re.compile(
    r"\s*(?:(?:에서|으로|자료|기준|사양표|근거|은|는|이|가|을|를|의|로|만)\s*)*"
    r"(?:제외|말고|대신|빼고|아닌|아니라|(?:보|쓰|사용하|참고하|인용하|확인하)지\s*(?:않|말))"
)
_CLAUSE = re.compile(r"(?:하며|이며|으며|고),\s*")
_GENERIC = frozenset("모델 제품 기능 사양 사양표 문서 정보 표 항목 질문 확인 비교 지정 설명 기준".split())


def _ranked_rows(question, models, ranked, chunks, *, cap, bm25):
    source = _BROCHURE.search(question)
    if not source or not models or len(chunks) > cap or _EXCLUDED.match(question[source.end():]):
        return chunks
    if len(models) == 1 and any(c.document_id.startswith("BRO-") for c in chunks):
        return chunks
    # 다른 출처에 묻는 후속 절이나 다음 문장의 어휘로 표 행을 승격하지 않는다.
    fragment = _OTHER_SOURCE.split(question[source.end():], maxsplit=1)[0]
    fragment = re.split(r"[?？!]|\.(?=\s|$)", fragment, maxsplit=1)[0]
    rows = {c.chunk_id: c for c in ranked[:20]
            if c.document_id.startswith("BRO-") and c.chunk_type == "table_row"}
    if not rows:
        return chunks
    if bm25 is None:
        from src.retrieval import runtime
        bm25 = runtime.bm25()

    row_terms = {cid: set(tokenize(row.text.partition("\n")[0])) for cid, row in rows.items()}
    out = list(chunks)
    present = {c.chunk_id for c in out}
    brochure_only_comparison = len(models) > 1 and not _OTHER_SOURCE.search(question)
    for clause in _CLAUSE.split(fragment):
        owners = extract(clause) or models
        query = remove_model_codes(clause, owners)
        terms = {t for t in tokenize(query) if _valid(t)} - _GENERIC
        for model in owners:
            if model not in models:
                continue
            eligible = {cid for cid, row in rows.items()
                        if model in row.applicable_models and terms & row_terms[cid]}
            if not eligible:
                continue
            hits = bm25.search(query, k=2, allowed=eligible)
            if not hits or (len(hits) == 2 and hits[0][1] == hits[1][1]):
                continue
            cid = hits[0][0]
            if cid in present:
                continue
            if len(out) < cap:
                out.append(rows[cid])
            elif brochure_only_comparison:
                # 이미 뽑은 브로슈어 표·각주와 최상위 근거는 보호한다.
                pos = next((i for i in range(len(out) - 1, 0, -1)
                            if not out[i].document_id.startswith("BRO-")), None)
                if pos is None:
                    continue
                present.discard(out[pos].chunk_id)
                out[pos] = rows[cid]
            else:
                continue
            present.add(cid)
    return out


_NOTE_LINK = re.compile(r"\[각주 [^\]\n:]+: 같은 브로슈어 PDF \d+쪽, ([^\s\]]+)\]")
_MEASUREMENT = re.compile(r"측정|표준(?!\s*용지함)|각주|시험|\b(?:ISO|IEC)\b", re.I)


def _linked_notes(question, terms, models, chunks, store):
    matches = []
    for row in chunks:
        if not row.document_id.startswith("BRO-") or row.chunk_type != "table_row":
            continue
        label = row.text.partition(":")[0]
        overlap = len(terms.intersection(tokenize(label)))
        if overlap:
            for cid in _NOTE_LINK.findall(row.text):
                if cid in store:
                    note = store.get(cid)
                    if (note.chunk_type == "footnote" and note.document_id == row.document_id
                            and set(note.applicable_models) == set(row.applicable_models)):
                        matches.append((overlap, row, note))
    required = []
    for model in models:
        relevant = [(score, row, note) for score, row, note in matches if model in row.applicable_models]
        best = max((score for score, _, _ in relevant), default=0)
        for score, row, note in relevant:
            if score == best:
                required.extend((row, note))
    return required


def _enumerated_peers(terms, models, ranked, store):
    """Match whole requested items in list-valued cells, then recover their comparable model columns."""
    docs = {row.document_id for row in ranked[:20]
            if row.document_id.startswith("BRO-") and row.chunk_type == "table_row"}
    groups = defaultdict(list)
    matched = defaultdict(set)
    wanted = set(models)
    for row in store.all():
        if (row.document_id not in docs or row.chunk_type != "table_row"
                or not wanted.intersection(row.applicable_models)):
            continue
        label, separator, value = row.text.partition("\n")[0].partition(":")
        if not separator:
            continue
        group = row.document_id, row.section, label
        groups[group].append(row)
        if "," in value:
            matched[group].update(terms.intersection(item.strip().casefold() for item in value.split(",")))
    complete = []
    for group, hits in matched.items():
        if hits and all(sum(model in row.applicable_models for row in groups[group]) == 1 for model in models):
            complete.append(group)
    # A shared term in several tables does not identify two independent requested features.
    if len(complete) < 2 or len(set().union(*(matched[g] for g in complete))) < 2:
        return []
    return [row for group in complete for row in groups[group]]


def include_rows(question, models, ranked, chunks, *, cap=10, bm25=None, store=None):
    out = _ranked_rows(question, models, ranked, chunks, cap=cap, bm25=bm25)
    source = _BROCHURE.search(question)
    if source and GENERATION.get("rev8_brochure_relations") and not _EXCLUDED.match(question[source.end():]):
        clause = re.split(r"[?？!。]|\.(?=\s|$)", question[source.end():], maxsplit=1)[0]
        clause = _OTHER_SOURCE.split(clause, maxsplit=1)[0]
        out = include_dimensions(clause, models, out, store, cap)
    if (not GENERATION.get("rev8_brochure_relations") or not source or not models
            or _EXCLUDED.match(question[source.end():]) or _OTHER_SOURCE.search(question) or len(out) > cap):
        return out
    terms = {t for t in tokenize(remove_model_codes(question, models)) if _valid(t)} - _GENERIC
    check_notes = _MEASUREMENT.search(question) and any(_NOTE_LINK.search(row.text) for row in out)
    check_lists = len(models) > 1 and any(
        row.document_id.startswith("BRO-") and row.chunk_type == "table_row"
        and "," in (value := row.text.partition("\n")[0].partition(":")[2])
        and terms.intersection(item.strip().casefold() for item in value.split(","))
        for row in ranked[:20])
    if not (check_notes or check_lists):
        return out
    from src.retrieval import runtime
    store = runtime.store() if store is None else store
    required = _linked_notes(question, terms, models, out, store) if check_notes else []
    if check_lists:
        required.extend(_enumerated_peers(terms, models, ranked, store))
    needed = {row.chunk_id: row for row in required}
    present = {row.chunk_id for row in out}
    missing = [row for cid, row in needed.items() if cid not in present]
    if not missing:
        return out
    # Keep the leading source and every row the new evidence depends on.
    replaceable = [i for i in reversed(range(1, len(out))) if out[i].chunk_id not in needed]
    if len(missing) > cap - len(out) + len(replaceable):
        return out
    result = list(out)
    for row in missing:
        if len(result) < cap:
            result.append(row)
        else:
            result[replaceable.pop(0)] = row
    return result
