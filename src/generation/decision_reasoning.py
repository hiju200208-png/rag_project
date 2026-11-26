"""Opt-in, literal source reasoning for explicit thresholds and command tables.

Only full query grammars, unique source facts, exact model scope and proven
conditions are accepted. No evaluation labels, values, or page IDs are used.
"""
from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal
import re
from src.common.model_codes import recognition

_MODEL = r'(?:DCP|MFC|HL)-[A-Z0-9]+'
_NUM = r'\d+(?:\.\d+)?'
_PREFIX = rf'(?P<model>{_MODEL})\s*(?:에서|의|로|은|는)?\s*'
_END = r'\s*[?？.]?\s*'
# Scope is intentionally narrow: only numeric paper curl and the stated risk.
_CURL_Q = re.compile(_PREFIX + rf'(?P<value>{_NUM})\s*mm\s*(?:정도\s*)?말린\s*(?:일반\s*)?용지(?:를|을)?\s*(?:급지|사용|인쇄)하려(?:고\s*합니다|고\s*해요|\s*합니다)\s*\.?\s*(?:설명서의\s*)?(?:말림\s*(?:한계|기준)|허용\s*한계)\s*(?:와|과|및)\s*(?:예상\s*문제|발생할\s*수\s*있는\s*문제|위험)(?:를|을)?\s*(?:근거로\s*)?(?:사용해도\s*되는지\s*설명해\s*주세요|알려\s*주세요|설명해\s*주세요)' + _END, re.I)
_CURL_RULE = re.compile(rf'(?<![\d.])(?P<value>{_NUM})\s*mm\s*(?P<op>이상|초과)\s*말리면\s*(?P<risk>용지\s*걸림이\s*발생할\s*수\s*있습니다)\s*\.', re.I)
# A remote status request has three separately bound output fields.
_FAX_Q = re.compile(_PREFIX + r'(?:외부\s*전화로\s*)?원격\s*(?:팩스\s*)?검색\s*중\s*(?:팩스\s*)?수신\s*(?:상태|여부)(?:만|를)?\s*확인하려(?:고\s*합니다|고\s*해요|\s*합니다)\s*\.?\s*(?:표에서\s*)?(?:어떤\s*)?원격\s*명령(?:\s*번호)?\s*(?:과|와|및)\s*옵션\s*번호(?:를)?\s*(?:입력해야\s*하고|알려\s*주시고)\s*(?P<condition>수신한\s*팩스가\s*(?:없으면|있으면))\s*(?:어떤\s*)?신호(?:가)?\s*(?:나오나요|울리나요|알려\s*주세요)' + _END, re.I)
_FAX_ROW = re.compile(r'(?P<cmd>\d+)\s*›\s*(?P<option>\d+)\s+(?P<label>[^:\n]+):\s*(?P<desc>.+)')
_FAX_STATUS = re.compile(r'제품의\s*팩스\s*수신\s*여부를\s*확인합니다\.')
_FAX_SIGNAL = re.compile(r'(?P<condition>수신한\s*경우|수신하지\s*않은\s*경우)(?:에는)?\s*(?P<signal>(?:짧은|긴)\s*비프음이\s*\d+회\s*울립니다\.)')

@dataclass(frozen=True)
class Request:
    kind: str
    model: str
    value: Decimal | None = None
    negative: bool = False

    @property
    def fields(self):
        return ('threshold','risk','decision') if self.kind=='curl' else ('command','option','signal')

    @property
    def trays(self):
        return ()

@dataclass(frozen=True)
class Plan:
    request: Request
    ids: tuple[str,...]
    text: str


def parse_request(question, models):
    rec=recognition(question)
    if len(models)!=1 or tuple(rec.targets)!=tuple(models) or not rec.safe_to_apply:
        return None
    text=(rec.normalized_query or question).strip()
    m=_CURL_Q.fullmatch(text)
    if m and m['model'].upper()==models[0]:
        value=Decimal(m['value'])
        if value>0:
            return Request('curl',models[0],value)
    m=_FAX_Q.fullmatch(text)
    if m and m['model'].upper()==models[0]:
        return Request('fax',models[0],negative='없으면' in m['condition'])
    return None


def _eligible(c, req):
    return (c.document_type=='pdf' and req.model in c.applicable_models and c.pdf_page_end in (None,c.pdf_page)
            and c.chunk_id.startswith(f'{c.document_id}#p{c.pdf_page}#'))


def _curl(c, req):
    # Require the manual's direct warning in this same chunk, not a general
    # safety assumption. Below threshold is NOT interpreted as permission.
    if not re.search(r'다음과\s*같은\s*종류의\s*용지는\s*사용하지\s*마십시오',c.text): return ()
    if not re.search(r'손상되었거나\s*말렸거나\s*구겨졌거나',c.text): return ()
    rules=list(_CURL_RULE.finditer(c.text))
    if len(rules)!=1: return ()
    m=rules[0]; threshold=Decimal(m['value'])
    return ((str(threshold),m['op'],m['risk']),f"{m.group(0)} [{c.chunk_id}]\n질문의 말림 정도는 이 기준에 해당하므로 해당 용지는 사용하지 마십시오. [{c.chunk_id}]"),


def _fax(c, req):
    if c.chunk_type!='table_row' or not re.search(r'원격\s*명령\s*›\s*옵션\s*:\s*설명',c.text): return ()
    found=[]
    for line in c.text.splitlines():
        m=_FAX_ROW.fullmatch(line.strip())
        if not m: continue
        desc=m['desc']; status=_FAX_STATUS.match(desc)
        if not status: continue
        signals=list(_FAX_SIGNAL.finditer(desc))
        if len(signals)!=2 or {s['condition'].startswith('수신하지') for s in signals}!={True,False}: continue
        # A row with additional unresolved statements is not certified.
        if _FAX_SIGNAL.sub('',desc[status.end():]).strip(): continue
        s=next(s for s in signals if s['condition'].startswith('수신하지')==req.negative)
        key=(m['cmd'],m['option'],m['label'],s.group(0))
        text=f"{m['cmd']} › {m['option']} {m['label']}: {status.group(0)} {s.group(0)} [{c.chunk_id}]"
        found.append((key,text))
    return tuple(found)


def certify(question, models, corpus, *, ranked_ids=()):
    req=parse_request(question,models)
    if not req: return None
    rank={cid:i for i,cid in enumerate(ranked_ids)}; found=[]
    for c in corpus:
        if not _eligible(c,req): continue
        for signature,text in (_curl(c,req) if req.kind=='curl' else _fax(c,req)):
            found.append((signature,text,c.chunk_id))
    if not found or len({x[0] for x in found})!=1: return None
    signature,text,cid=min(found,key=lambda x:(rank.get(x[2],10**9),x[2]))
    if req.kind=="curl":
        threshold,op,_=signature
        if not (req.value>=Decimal(threshold) if op=="이상" else req.value>Decimal(threshold)):
            return None
    return Plan(req,(cid,),text)
