"""Source-bound arithmetic, literal keypad input and multi-model comparison.

Only full, explicit questions are certified. Operands are either literal
question inputs or scoped PDF rows, never arbitrary matching numbers. No gold
labels, fixed answer values, additional SDK calls, or response caching.
"""
from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal, localcontext
import re
from src.common.model_codes import recognition
from src.common.config import target_model_codes
from src.generation import claim_recovery

_MODEL = r'(?:DCP|MFC|HL)-[A-Z0-9]+'
_N = r'\d{1,8}(?:\.\d{1,6})?'
_PREFIX = rf'(?P<model>{_MODEL})\s*(?:의|에서|은|는)?\s*'
_END = r'\s*[?？。.]?\s*'
_ASK = r'(?:얼마(?:인가요|입니까|인지|예요)?|몇\s*(?:Wh|kWh)(?:인가요|입니까)?|계산해\s*주세요|알려\s*주세요)'
_MODE = r'(?:최대\s*절전|저소음\s*인쇄|인쇄\s*\(저소음\s*모드\)|복사|인쇄|대기|절전|전원\s*(?:Off|OFF))'
_DURATION = rf'(?P<duration>{_N})\s*(?P<time>시간|분|초)'
_PAIR = rf'(?P<mode>{_MODE})\s*(?:모드)?\s*(?:로|에서|상태로|상태에서)?\s*{_DURATION}'
_ENERGY = re.compile(_PREFIX + rf'(?P<uses>{_PAIR}(?:\s*(?:,|와|과|및|그리고)\s*{_MODE}\s*(?:모드)?\s*(?:로|에서|상태로|상태에서)?\s*{_N}\s*(?:시간|분|초))*)\s*(?:동안\s*)?(?:사용하면|작동하면|유지하면|사용할\s*때|유지할\s*때)\s*[,.]?\s*(?:예상\s*)?(?:총\s*)?(?:소비\s*)?전력량\s*(?:은|는|을|를)?\s*(?:\(?(?P<unit>kWh|Wh)\)?\s*(?:로|단위로)?\s*)?' + _ASK + _END,re.I)
_PAIR_RE = re.compile(_PAIR,re.I)
_ITEM = r'(?:무게|중량|메모리\s*용량|메모리|인쇄\s*속도|복사\s*속도|스캔\s*속도)'
_COMPARE = re.compile(rf'(?P<a>{_MODEL})\s*(?:와|과|및|,)\s*(?P<b>{_MODEL})\s*(?:의|모델의)?\s*(?P<item>{_ITEM})\s*(?:의\s*)?(?P<op>차이|합계|합)\s*(?:는|가|를|을)?\s*(?:얼마(?:인가요|입니까|인지)?|계산해\s*주세요|알려\s*주세요)' + _END,re.I)
_COMPARE_MANY = re.compile(rf'(?P<models>{_MODEL}(?:\s*(?:와|과|및|,)\s*{_MODEL}){{2,4}})\s*(?:의|모델의)?\s*(?P<item>{_ITEM})\s*(?:의\s*)?(?P<op>합계|합|최대값과\s*최소값의\s*차이|최댓값과\s*최솟값의\s*차이)\s*(?:는|가|를|을)?\s*(?:얼마(?:인가요|입니까|인지)?|계산해\s*주세요|알려\s*주세요)' + _END,re.I)
_SYMBOL = re.compile(_PREFIX + r'(?:USB\s*(?:플래시\s*드라이브)?\s*(?:에서|의)?\s*)?(?:사진|이미지)\s*(?:번호\s*)?(?P<nums>\d{1,4}\s*(?:번)?\s*(?:(?:부터|~|–|-)\s*\d{1,4}\s*(?:번)?\s*(?:까지)?|(?:(?:,|와|과|및)\s*\d{1,4}\s*(?:번)?)+))\s*(?:만\s*)?(?:를|을)?\s*(?:연속으로\s*)?인쇄하려(?:고\s*합니다|면|고\s*해요)\s*[,.]?\s*(?:다이얼\s*패드에\s*)?(?:입력할\s*(?:키|번호|기호)(?:\s*순서)?(?:는|를)?|어떻게\s*입력해야\s*하나요|어떤\s*키를\s*입력하나요)\s*(?:알려\s*주세요)?' + _END,re.I)
_KEY_RULE = re.compile(r'하이픈의\s*경우\s*(?P<range>[^\s])\s*키\s*또는\s*쉼표의\s*경우\s*(?P<list>[^\s])\s*키를\s*사용하여\s*한\s*번에\s*여러\s*번호를\s*입력합니다\.')
_KEY_LIMIT = re.compile(r'인쇄할\s*이미지\s*번호로\s*최대\s*(\d+)자\s*\(쉼표\s*및\s*하이픈\s*포함\)를\s*입력합니다\.')
_POWER_HEAD = re.compile(rf'소비\s*전력(?:\s*\(평균\))?\s*(?P<notes>\d+(?:\s+\d+)*)?\s*(?P<models>\({_MODEL}(?:\s*[,/]\s*{_MODEL})*\))?\s*(?::|›)\s*',re.I)
_POWER_VALUE = re.compile(rf'(?P<mode>{_MODE})\s*(?P<notes>\d+(?:\s+\d+)*)?\s*(?P<models>\({_MODEL}(?:\s*[,/]\s*{_MODEL})*\))?\s*:\s*(?P<condition>{_N}\s*°C에서\s*)?(?P<approx>약\s*)?(?P<value>{_N})\s*(?P<unit>kW|W)(?![A-Za-z])',re.I)
# A bare number is not a footnote. Only the explicitly numbered measurement
# notes in the same manual section can certify these known condition types.
_NOTE_START = re.compile(r'(?<![\w.])(?P<num>\d{1,2})\s+(?=(?:제품|소비\s*전력|IEC\s|ISO\s|단면\s*인쇄|\(DCP-|\(MFC-|\(HL-))')
_NOTE_KIND = re.compile(r'(?:측정|테스트|사용\s*환경|인쇄\s*패턴|자동으로\s*켜졌다가)',re.I)

@dataclass(frozen=True)
class Request:
    kind: str
    models: tuple[str,...]
    fields: tuple[str,...]
    inputs: tuple = ()
    unit: str = ''
    @property
    def trays(self): return ()

@dataclass(frozen=True)
class Plan:
    request: Request
    ids: tuple[str,...]
    text: str


def _mode(text):
    s=re.sub(r'\s+','',text).casefold()
    return '저소음인쇄' if s=='인쇄(저소음모드)' else s


def parse_request(question, models):
    rec=recognition(question)
    if not models or tuple(rec.targets)!=tuple(models) or not rec.safe_to_apply: return None
    q=(rec.normalized_query or question).strip()
    if len(models)==1:
        m=_ENERGY.fullmatch(q)
        if m and m['model'].upper()==models[0]:
            uses=tuple((_mode(x['mode']),Decimal(x['duration']),x['time']) for x in _PAIR_RE.finditer(m['uses']))
            if 1<=len(uses)<=3 and all(0<t<=100000 for _,t,_ in uses) and len({x[0] for x in uses})==len(uses):
                return Request('energy',tuple(models),('power','duration','energy'),uses,'kWh' if (m['unit'] or '').lower()=='kwh' else 'Wh')
        m=_SYMBOL.fullmatch(q)
        if m and m['model'].upper()==models[0]:
            ns=tuple(int(x) for x in re.findall(r'\d+',m['nums']))
            is_range=bool(re.search(r'부터|~|–|-',m['nums']))
            if 2<=len(ns)<=8 and all(0<n<=9999 for n in ns) and len(set(ns))==len(ns) and (not is_range or len(ns)==2 and ns[0]<ns[1]):
                return Request('keys',tuple(models),('input','separator'),(ns,is_range))
    if len(models)==2:
        m=_COMPARE.fullmatch(q)
        if m and (m['a'].upper(),m['b'].upper())==tuple(models):
            item=claim_recovery._item(m['item'])
            return Request('compare',tuple(models),('operands','result'),(item,m['op']))
    if 3<=len(models)<=5:
        m=_COMPARE_MANY.fullmatch(q)
        if m and tuple(x.upper() for x in re.findall(_MODEL,m['models'],re.I))==tuple(models):
            item=claim_recovery._item(m['item'])
            return Request('compare',tuple(models),('operands','result'),(item,'합계' if m['op'] in ('합계','합') else '최대-최소 차이'))
    return None


def _eligible(c, model):
    return (c.document_type=='pdf' and model in c.applicable_models and c.pdf_page_end in (None,c.pdf_page)
            and c.chunk_id.startswith(f'{c.document_id}#p{c.pdf_page}#'))


def _section(c): return (c.section or '').split('›')[-1].strip()
def _fmt(x): return format(x.normalize(),'f') if x else '0'
def _cites(ids): return ' '.join(f'[{x}]' for x in dict.fromkeys(ids))


def _unique(entries,rank):
    if not entries or len({x[0] for x in entries})!=1: return None
    return min(entries,key=lambda x:tuple(rank.get(i,10**9) for i in x[1])+(x[1],))


def _keys(req,corpus,rank):
    ns,is_range=req.inputs; found=[]
    for c in corpus:
        if not _eligible(c,req.models[0]) or c.chunk_type not in ('text','procedure'): continue
        if not re.search(r'다이얼\s*패드를\s*사용하여\s*인쇄할\s*이미지\s*번호를\s*입력',c.text): continue
        rules=list(_KEY_RULE.finditer(c.text)); limits=list(_KEY_LIMIT.finditer(c.text))
        if len(rules)!=1 or len(limits)!=1: continue
        r=rules[0]; a,b=r['range'],r['list']
        if a==b or a not in '*#' or b not in '*#': continue
        seq=(a if is_range else b).join(map(str,ns))
        if len(seq)>int(limits[0][1]): continue
        text=f"입력할 번호: `{seq}`. {r.group(0)} {_cites((c.chunk_id,))}"
        found.append(((a,b,int(limits[0][1])),(c.chunk_id,),text))
    entry=_unique(found,rank)
    return Plan(req,entry[1],entry[2]) if entry else None


def _comparison(req,corpus,rank):
    item,op=req.inputs; chosen=[]
    for model in req.models:
        rows=[]
        for c in corpus:
            if not _eligible(c,model) or c.chunk_type!='table_row': continue
            parsed=[r for r in claim_recovery._parse_rows(c) if r.item==item and model in r.models]
            # Competing unparsed rows are not silently discarded.
            if not parsed and claim_recovery._mentions_item(c,item): return None
            rows.extend(parsed)
        if not rows or len({r.signature for r in rows})!=1: return None
        chosen.append(min(rows,key=lambda r:(rank.get(r.chunk_id,10**9),r.chunk_id)))
    first=chosen[0]
    if any(r.qualifier!=first.qualifier or r.approximate!=first.approximate for r in chosen):return None
    units={r.unit for r in chosen}
    if len(units)==1: values=[r.value for r in chosen];unit=first.unit
    elif item=='중량' and units <= {'kg','g'}:
        values=[r.value/(1000 if r.unit=='g' else 1) for r in chosen];unit='kg'
    else:return None
    difference=op in ('차이','최대-최소 차이')
    result=max(values)-min(values) if difference else sum(values,Decimal(0))
    ids=tuple(dict.fromkeys(r.chunk_id for r in chosen))
    if len(ids)>5:return None
    unit={'mb':'MB','gb':'GB','w':'W','kw':'kW'}.get(unit,unit)
    expr=(f"{_fmt(values[0])} − {_fmt(values[1])}, 절댓값" if len(values)==2 else
          f"{_fmt(max(values))} − {_fmt(min(values))}, 최댓값−최솟값") if difference else ' + '.join(_fmt(v) for v in values)
    text='\n'.join([*(r.line(m) for r,m in zip(chosen,req.models,strict=True)),f"{item} {op}: {'약 ' if first.approximate else ''}{_fmt(result)} {unit} ({expr}). {_cites(ids)}"])
    return Plan(req,ids,text)


def _notes(c,refs,model,corpus):
    if not refs: return ()
    result=[]
    for ref in sorted(set(refs),key=int):
        matches=[]
        for n in corpus:
            if not _eligible(n,model) or n.document_id!=c.document_id or n.section!=c.section or n.chunk_type not in ('text','footnote') or not c.pdf_page<=n.pdf_page<=c.pdf_page+3: continue
            starts=list(_NOTE_START.finditer(n.text))
            for i,m in enumerate(starts):
                if m['num']!=ref: continue
                note=n.text[m.end():starts[i+1].start() if i+1<len(starts) else len(n.text)].strip()
                if not note or len(note)>350 or not _NOTE_KIND.search(note): continue
                listed=set(re.findall(_MODEL,note,re.I)) & set(target_model_codes())
                if listed and model not in listed: continue
                matches.append((note,n.chunk_id))
        if not matches or len({x[0] for x in matches})!=1: return None
        result.append(min(matches))
    return tuple(result)


def _energy(req,corpus,rank):
    model=req.models[0]; items=[]
    for mode,duration,unit_time in req.inputs:
        found=[]
        for c in corpus:
            if not _eligible(c,model) or c.chunk_type!='table_row' or _section(c)!='일반 사양': continue
            for line in c.text.splitlines():
                h=_POWER_HEAD.match(line.strip())
                if not h: continue
                tail=line.strip()[h.end():]; rows=list(_POWER_VALUE.finditer(tail))
                if not rows or _POWER_VALUE.sub('',tail).strip(): continue
                for m in rows:
                    if _mode(m['mode'])!=mode: continue
                    scopes=[set(re.findall(_MODEL,x,re.I)) & set(target_model_codes()) for x in (h['models'],m['models']) if x]
                    if any(model not in s or s!=set(c.applicable_models) for s in scopes): continue
                    refs=re.findall(r'\d+', ' '.join((h['notes'] or '',m['notes'] or '')))
                    notes=_notes(c,refs,model,corpus)
                    if notes is None: continue
                    value=Decimal(m['value'])*(1000 if m['unit'].lower()=='kw' else 1)
                    if value<=0: continue
                    sig=(value,bool(m['approx']),m['condition'] or '',tuple(n[0] for n in notes))
                    ids=tuple(dict.fromkeys((c.chunk_id,*(n[1] for n in notes))))
                    found.append((sig,ids,(m['mode'],notes)))
        chosen=_unique(found,rank)
        if not chosen: return None
        (power,approx,cond,_),ids,(label,notes)=chosen
        # Convert only the explicit time in the question; no inferred duration.
        with localcontext() as ctx:
            ctx.prec=40
            hours=duration/Decimal({'시간':1,'분':60,'초':3600}[unit_time]); energy=power*hours
            # Avoid printing nonterminating approximations as exact values.
            if unit_time!='시간' and hours*Decimal({'분':60,'초':3600}[unit_time])!=duration: return None
            if req.unit=='kWh': energy/=1000
        items.append((power,approx,cond,ids,label,notes,duration,unit_time,energy))
    ids=tuple(dict.fromkeys(i for item in items for i in item[3]))
    if len(ids)>5: return None
    lines=[]; seen=set()
    for power,approx,cond,source,label,notes,duration,timeunit,energy in items:
        lines.append(f"{model} {label}: {cond}{'약 ' if approx else ''}{_fmt(power)} W × (질문의 {_fmt(duration)}{timeunit}를 시간으로 환산){' ÷ 1000' if req.unit=='kWh' else ''} = {'약 ' if approx else ''}{_fmt(energy)} {req.unit}. {_cites(source)}")
        for note,nid in notes:
            if (note,nid) not in seen: lines.append(f'{note} [{nid}]');seen.add((note,nid))
    if len(items)>1:
        lines.append(f"총 전력량: {'약 ' if any(x[1] for x in items) else ''}{_fmt(sum((x[-1] for x in items),Decimal(0)))} {req.unit}. {_cites(ids)}")
    return Plan(req,ids,'\n'.join(lines))


def certify(question,models,corpus,*,ranked_ids=()):
    req=parse_request(question,models)
    if not req: return None
    rank={x:i for i,x in enumerate(ranked_ids)}
    return {'energy':_energy,'compare':_comparison,'keys':_keys}[req.kind](req,tuple(corpus),rank)


def verify_exact(plan,question,models,chunks,*,ranked_ids=()):
    # Only a byte-identical independently rederived output is accepted by the
    # typed path. Free-form LLM claims still go through the original verifier.
    if not plan or len(plan.ids)>5 or set(plan.ids)!={c.chunk_id for c in chunks}: return False
    return certify(question,models,chunks,ranked_ids=ranked_ids)==plan


# Narrow status-only recognition: a pure statement of unavailable official
# information, no quoted error, no number, no supported/unsupported assertion.
_UNKNOWN = re.compile(r'(?:제공된\s*(?:공식\s*)?(?:설명서|문서|자료|근거)|공식\s*(?:설명서|문서)|매뉴얼)(?:에서는|에서|에)\s*(?:질문(?:에\s*대한)?\s*(?:답|정보|내용|값|근거)(?:을|를|이|가)?\s*)?(?:확인할\s*수\s*없습니다|찾을\s*수\s*없습니다|명시되어\s*있지\s*않습니다|기재되어\s*있지\s*않습니다)\s*[.。]?')
def pure_unknown(text):
    return bool(_UNKNOWN.fullmatch(text.strip()))
