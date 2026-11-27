"""명시적으로 요청한 브로슈어 표 행을 기존 Hybrid 후보에서 모델별로 보존한다."""
from __future__ import annotations

import re

from src.common.model_codes import extract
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


def include_rows(question, models, ranked, chunks, *, cap=10, bm25=None):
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
