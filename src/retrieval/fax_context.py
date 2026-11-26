"""Opt-in selection of distinct outgoing fax troubleshooting rows."""
from __future__ import annotations

import re

_CASES = {
    'vertical': r'검은(?:색)?\s*세로\s*줄',
    'blank': r'백지|빈\s*(?:종이|페이지)',
    'quality': r'품질(?:이|가)?\s*(?:좋지\s*않|나쁘|저하|불량)',
    'failure': r'(?:송신|발신|전송|보내기)(?:\s*자체)?\s*(?:이|가|을|를|은|는)?\s*(?:실패|불가|안\s*되|할\s*수\s*없|되지\s*않|못)',
}
_ROW_LABELS = {
    'vertical': r'팩스\s*송신\s*시\s*검은(?:색)?\s*세로\s*줄',
    'blank': r'송신된\s*팩스(?:가|는)?\s*백지',
    'quality': r'송신된\s*팩스(?:의)?\s*품질(?:이|가)?\s*좋지\s*않',
    'failure': r'팩스(?:를|는)?\s*송신할\s*수\s*없',
}
_OUTGOING = r'송신|발신|전송|보낸|보내|수신자|상대방'
_VOIP = r'(?<![A-Za-z0-9])VoIP(?![A-Za-z0-9])'


def classify(question: str) -> tuple[str, str, bool] | None:
    """Only explicitly separate outgoing-fax cases; no inferred second need."""
    if not re.search(r'팩스|\bfax\b', question, re.I):
        return None
    if not re.search(r'각각|별도|별개|두\s*(?:건|경우|상황)', question) or not re.search(r'조치|해결|점검|방법|어떻게|대처|처리|해야', question):
        return None
    if re.search(r'가격|비용|특정해|보장|실측|정확히|(?:송신|발신|전송)\s*(?:외에|말고)|수신\s*(?:실패|불가|안\s*되|할\s*수\s*없)', question):
        return None
    clauses = re.split(r'[.!?。？!\n]+|\s(?:한편|반면|그리고|별도로)\s', question)
    hits: dict[str, str] = {}
    for clause in clauses:
        if re.search(r'수신한\s*팩스|받은\s*팩스|팩스\s*수신\s*시', clause):
            return None
        if not re.search(_OUTGOING, clause):
            continue
        kinds = [kind for kind, pattern in _CASES.items() if re.search(pattern, clause, re.I)]
        if len(kinds) > 1:
            return None
        if kinds:
            kind = kinds[0]
            if kind in hits or re.search(r'아닌|아니라|없(?:이|음)|발생하지\s*않', clause):
                return None
            hits[kind] = clause
    if len(hits) != 2:
        return None
    # Do not treat VoIP mentioned in a different case as a failure condition.
    voip = bool(re.search(_VOIP, hits.get('failure', ''), re.I))
    if re.search(_VOIP, question, re.I) and not voip:
        return None
    a, b = hits
    return a, b, voip


def ranked_pair(requirement, model, ranked):
    """Pick distinct, unambiguous source rows, not incidental body mentions."""
    if requirement is None:
        return ()
    a, b, voip = requirement
    found = {a: {}, b: {}}
    for chunk in ranked[:20]:
        if (model not in chunk.applicable_models or chunk.document_type != 'pdf'
                or chunk.chunk_type != 'table_row'
                or not re.search(r'전화\s*(?:및|와|과)\s*팩스\s*문제', chunk.section or '')):
            continue
        for line in chunk.text.splitlines():
            label, sep, body = line.partition(':')
            if not sep or not body.strip():
                continue
            label = label.rsplit('›', 1)[-1].strip()
            for kind in found:
                if re.match(_ROW_LABELS[kind], label) and (kind != 'failure' or not voip or re.search(_VOIP, body, re.I)):
                    found[kind][chunk.chunk_id] = chunk
    if any(len(group) != 1 for group in found.values()):
        return ()
    first, second = (next(iter(found[k].values())) for k in (a, b))
    if first.document_id != second.document_id or first.chunk_id == second.chunk_id:
        return ()
    return first, second
