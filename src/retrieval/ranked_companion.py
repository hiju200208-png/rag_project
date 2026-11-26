"""Bounded in-rank companion selection. No labels, new search or LLM calls.

Only explicit manual references or numbered table notes can nominate a source.
A replacement requires literal redundancy, or a separate, unrelated section
with no lost query-term coverage for any requested model.
This is candidate context selection, not a factual verification decision.
"""
from __future__ import annotations

import re
import unicodedata

_CONDITION = re.compile(r'조건|각주|주석|기준|측정|시험|테스트|제한|예외|적용|경우|전제|때')
_REFERENCE = re.compile(r'관련\s*정보\s*[:：]\s*([^\n•→]{4,100})')
_STOP = frozenset('제품 모델 설명서 매뉴얼 알려 주세요 경우 조건 기준 시험 측정 사용 적용 확인 어떤 무엇 얼마 관련 정보 각각 모두 함께'.split())
_MODEL = re.compile(r'(?:DCP|MFC|HL)[\s-]?[A-Z]\d{3,4}[A-Z]*', re.I)
_WORD = re.compile(r'[가-힣]{2,}|[A-Za-z]{2,}')
_TAIL = re.compile(r'(?:에서는|에서|으로|까지|부터|에도|에게|은|는|이|가|을|를|의|와|과|도|에|로)$')


def _norm(s):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', s).casefold())


def _terms(s):
    terms=set()
    for t in _WORD.findall(_MODEL.sub(' ', s)):
        t=t.casefold()
        if t in _STOP:
            continue
        # Strip only when at least two characters remain; use literal source
        # matching rather than claiming full Korean semantic equivalence.
        stem=_TAIL.sub('',t)
        if len(stem)>=2:
            t=stem
        if len(t)>=2 and t not in _STOP:
            terms.add(t)
    return terms


def _relevant(text, terms):
    body=_norm(text)
    return {t for t in terms if _norm(t) in body}


def _leaf(section):
    return (section or '').split('>')[-1].split('›')[-1].strip()


def _markers(c):
    if c.chunk_type != 'table_row':
        return set()
    result=set()
    for line in c.text.splitlines():
        if ':' not in line:
            continue
        label=line.split(':',1)[0]
        label=re.sub(r'\([^()]*\)', '', label)
        # Labels such as "인쇄 2 (모델...)" or "음압 5 › 인쇄".
        # Avoid decimal values, part numbers and embedded model digits.
        for match in re.finditer(r'(?<=[가-힣)])\s+([1-9](?:\s+[1-9])*)(?=\s*(?:›|$))',label):
            result.update(int(n) for n in match.group(1).split())
    return result


def _notes(c):
    if c.chunk_type not in {'table_row','footnote','text'}:
        return set()
    # A numbered procedure is not a table note. Require an unpunctuated
    # number followed by prose, and not a numeric/table value.
    if not re.match(r'^\s*[1-9]\s+[가-힣A-Za-z]',c.text):
        return set()
    return {int(m.group(1)) for m in re.finditer(r'(?:^|[.。\n]\s*)\s*([1-9])\s+(?=[가-힣A-Za-z])',c.text)}


def _same_scope(a,b):
    return (a.document_id==b.document_id and a.source_url==b.source_url
            and a.version==b.version and set(a.applicable_models)==set(b.applicable_models))


def _redundant(victim, retained):
    # Literal containment (not semantic similarity) preserves all numbers,
    # negations, conditions, and instructions in the removed source.
    body=victim.text.replace("\r\n", "\n").strip()
    return len(body)>=24 and any(_same_scope(victim,c) and victim.section==c.section
        and victim.chunk_type==c.chunk_type and victim.pdf_page==c.pdf_page
        and victim.pdf_page_end==c.pdf_page_end and body in c.text.replace("\r\n", "\n").strip() for c in retained)


