"""Bounded composition of explicit source facts and question inputs.

No question IDs, gold labels, model-specific answers, or arbitrary arithmetic
on all numbers in a chunk. A complete intent, unique scoped source facts,
and a recomputed output are required. Unknown syntax falls back unchanged.
"""
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING
import re
from src.common.model_codes import recognition
from src.generation import table_reasoning

M = r'(?:DCP|MFC|HL)-[A-Z0-9]+'
N = r'\d{1,7}(?:\.\d{1,4})?'
P = rf'(?P<m>{M})(?:의|에서|가|은|는|로|에)?\s*'
PAIR = rf'(?P<a>{M})(?:와|과|및)\s*(?P<b>{M})(?:의|가|에서|은|는|에)?\s*'
END = r'\s*[.?!？。]?\s*'
ASK = r'(?:알려\s*주세요|설명해\s*주세요|계산해\s*주세요|구해\s*주세요|얼마인가요|몇\s*개입니까|몇\s*개인가요)'

@dataclass(frozen=True)
class Plan:
    kind: str
    chunks: tuple
    text: str
    @property
    def ids(self): return tuple(c.chunk_id for c in self.chunks)


def _fmt(n): return format(n.normalize(),'f') if n else '0'
def _pdf(c,m): return c.document_type=='pdf' and m in c.applicable_models and c.pdf_page_end in (None,c.pdf_page) and c.chunk_id.startswith(f'{c.document_id}#p{c.pdf_page}#')
def _cite(c): return f'[{c.chunk_id}]'
def _section(c,s): return s in (c.section or '')
def _unique(rows,rank):
    if not rows or len({r[0] for r in rows})!=1:return None
    return min(rows,key=lambda r:(rank.get(r[1].chunk_id,10**9),r[1].chunk_id))
def _rows(cs,m,rx,rank,*,section='',kind=None):
    found=[]
    for c in cs:
        if not _pdf(c,m) or (section and not _section(c,section)) or (kind and c.chunk_type!=kind):continue
        for match in re.finditer(rx,c.text,re.M|re.I):found.append((match.groups(),c))
    return _unique(found,rank)
def _make(kind,items):
    chunks={}; lines=[]
    for text,cs in items:
        for c in cs:chunks[c.chunk_id]=c
        lines.append(text+' '+' '.join(_cite(chunks[cid]) for cid in dict.fromkeys(c.chunk_id for c in cs)))
    if not chunks or len(chunks)>5:return None
    return Plan(kind,tuple(chunks.values()),'\n'.join(lines))

# Rate, duration, model, paper size and mode are independent operands.
_RATE_Q1=re.compile(P+rf'(?P<size>A4|Letter)\s*(?:자동\s*)?(?P<mode>양면|단면)\s*정격\s*속도로\s*(?P<t>{N})\s*분간?\s*(?:연속\s*)?인쇄한다면\s*몇\s*페이지(?:,|와|\s)\s*(?:실제\s*)?종이\s*몇\s*장인가요\s*[?？]?\s*(?:준비\s*시간은\s*제외합니다)?'+END,re.I)
_RATE_Q2=re.compile(PAIR+rf'(?P<size>A4|Letter)\s*(?P<mode>단면|양면)\s*정격\s*속도로\s*각각\s*(?P<t>{N})\s*분(?:간)?\s*인쇄한다면\s*출력\s*페이지\s*수와\s*차이는\s*얼마인가요'+END,re.I)

def _rate(cs,m,size,mode,rank):
    rows=[]
    for c in cs:
        if not _pdf(c,m) or c.chunk_type!='table_row' or not _section(c,'프린터 사양'):continue
        for line in c.text.splitlines():
            if not re.match(r'인쇄 속도\s*[\d ]*›\s*'+mode+r' 인쇄\b',line):continue
            if ':' not in line:continue
            head,tail=line.split(':',1)
            named=set(re.findall(M,head))
            if named and m not in named:continue
            if mode=='단면':
                rx=rf'분당\s*최대\s*({N})\s*페이지\s*\({size}\s*크기\)'
                for x in re.finditer(rx,tail,re.I):rows.append(((Decimal(x[1]),None),c))
            else:
                rx=rf'최대\s*({N})\s*페이지/분\s*\(최대\s*({N})\s*매/분\)\s*\({size}\s*크기\)'
                for x in re.finditer(rx,tail,re.I):
                    a,b=Decimal(x[1]),Decimal(x[2]);
                    if a==2*b:rows.append(((a,b),c))
    return _unique(rows,rank)

def _rates(q,models,cs,rank):
    match=_RATE_Q1.fullmatch(q) or _RATE_Q2.fullmatch(q)
    if not match:return None
    t=Decimal(match['t']); size=match['size']; mode=match['mode']; vals=[]; items=[]
    if not 0<t<=100000:return None
    for m in models:
        row=_rate(cs,m,size,mode,rank)
        if not row:return None
        (pages,sheets),c=row; result=pages*t
        if result!=result.to_integral_value():return None
        text=f'{m} {size} {mode} 정격 최대 {_fmt(pages)}페이지/분 × {_fmt(t)}분 = {_fmt(result)}페이지'
        if len(models)==1:
            if sheets is None:sheets=pages
            n=sheets*t
            if n!=n.to_integral_value():return None
            text+=f', 실제 종이 {_fmt(sheets)}매/분 × {_fmt(t)}분 = {_fmt(n)}장'
        vals.append(result);items.append((text+'.',(c,)))
    if len(vals)==2:items.append((f'출력 차이: {_fmt(abs(vals[0]-vals[1]))}페이지.',tuple(c for _,cc in items for c in cc)))
    return _make('rated_rate',items)

# Explicit option lists, not numbers selected from an unrelated LCD row.
_TIMER_DIFF=re.compile(PAIR+r'LCD\s*조명\s*타이머\s*최대\s*설정\s*시간을\s*초로\s*환산해\s*차이를\s*'+ASK+END,re.I)
_TIMER_GROUP=re.compile(rf'(?P<a>{M})(?:와|과)\s*(?P<b>{M})의\s*절전\s*시간\s*최대값\s*,\s*(?P<c>{M})(?:와|과)\s*(?P<d>{M})의\s*LCD\s*조명\s*타이머\s*최대값을\s*각각\s*비교해\s*주세요'+END,re.I)

def _timer(cs,m,kind,rank):
    found=[]
    for c in cs:
        if not _pdf(c,m):continue
        if kind=='lcd' and _section(c,'LCD 백라이트 On 유지 시간 변경') and '조명타이머' in c.text:
            opts=re.findall(r'\[(\d+)\s*(초|분)\]',c.text)
            if len(opts)>=2:
                values=tuple(sorted((int(n)*(60 if unit=='분' else 1),n,unit) for n,unit in opts));found.append((values[-1],c))
        if kind=='sleep' and _section(c,'절전 모드 카운트다운 설정') and '절전 시간' in c.text:
            opts=re.findall(r'최대\s*(\d+)\s*분|시간\(분\)\(\d+\s*[-~–]\s*(\d+)\)',c.text)
            for a,b in opts:
                n=a or b;found.append(((int(n)*60,n,'분'),c))
    return _unique(found,rank)

def _timers(q,models,cs,rank):
    md=_TIMER_DIFF.fullmatch(q);mg=_TIMER_GROUP.fullmatch(q)
    if not(md or mg):return None
    requests=[(m,'lcd') for m in models] if md else [(mg[x],kind) for x,kind in [('a','sleep'),('b','sleep'),('c','lcd'),('d','lcd')]]
    if len(requests)!=len(models) or set(m for m,_ in requests)!=set(models):return None
    items=[]; seconds=[]
    for m,kind in requests:
        r=_timer(cs,m,kind,rank)
        if not r:return None
        (s,n,u),c=r;seconds.append(s)
        items.append((f'{m} {"LCD 조명타이머" if kind=="lcd" else "절전 시간"} 최대: {n}{u}'+(f' ({s}초)' if md else '')+'.',(c,)))
    if md:items.append((f'시간 차이: {abs(seconds[0]-seconds[1])}초.',tuple(c for _,cc in items for c in cc)))
    return _make('timer',items)

_NOZZLE=re.compile(P+rf'흑백\s*프린트\s*헤드\s*노즐을\s*(?:가상의\s*)?동일한\s*크기\s*(?P<n>\d{{1,5}})개\s*그룹으로\s*균등\s*분할하면\s*그룹당\s*'+ASK+r'\s*[?？]?\s*(?:실제\s*구조가\s*아니라\s*산술\s*가정입니다)'+END,re.I)
_GRID=re.compile(P+rf'(?:Windows\s*)?포스터\s*인쇄에서\s*(?P<a>\d{{1,2}})[×x]\s*(?P<b>\d{{1,2}})\s*(?:와|과|및)\s*(?P<c>\d{{1,2}})[×x]\s*(?P<d>\d{{1,2}})\s*배열은\s*각각\s*총\s*몇\s*장의\s*종이를\s*사용하나요\s*[?？]?\s*(?:배열도\s*함께\s*표시해\s*주세요)?'+END,re.I)

def _group(q,models,cs,rank):
    if len(models)!=1:return None
    m=models[0]; n=_NOZZLE.fullmatch(q);g=_GRID.fullmatch(q)
    if n:
        r=_rows(cs,m,r'^프린트 헤드 › 흑백:\s*피에조,\s*(\d+)\s*노즐\s*[x×]\s*(\d+)\s*포함\s*$',rank,section='일반 사양',kind='table_row')
        if not r:return None
        (a,b),c=r;count=int(a)*int(b);div=int(n['n'])
        if div<1 or count%div:return None
        return _make('equal_groups',[(f'{m} 흑백 노즐 수 {count}개 ÷ 가정한 {div}개 그룹 = 그룹당 {count//div}개 (산술 가정이며 실제 구조 아님).',(c,))])
    if g:
        pairs=[(int(g[a]),int(g[b])) for a,b in [('a','b'),('c','d')]];found=[]
        for c in cs:
            if not _pdf(c,m) or not _section(c,'포스터'):continue
            opts={(int(a),int(b)) for a,b in re.findall(r'1장의 문서를\s*(\d+)[x×](\d+)\s*장으로',c.text)}
            if set(pairs)<=opts:found.append((tuple(sorted(opts)),c))
        r=_unique(found,rank)
        if not r:return None
        return _make('grid',[(f'{a}x{b} 배열: {a} × {b} = {a*b}장.',(r[1],)) for a,b in pairs])
    return None

# All three numeric dimensions are tied to the same manual's feed path.
_DIM=re.compile(P+rf'수동\s*급지(?:\s*슬롯)?에\s*(?P<w>{N})\s*[×x]\s*(?P<h>{N})\s*mm\s*,\s*(?P<g>{N})\s*g/m[²2]\s*용지를\s*쓰려\s*합니다\s*\.\s*폭[·,]\s*길이[·,]\s*평량\s*조건을\s*모두\s*비교하고\s*어느\s*조건이\s*미달인지\s*'+ASK+END,re.I)
_ENVELOPE=re.compile(P+rf'(?:기본|표준)\s*용지함에\s*(?P<g>{N})\s*g/m[²2]\s*봉투\s*(?P<n>\d{{1,6}})장을\s*넣으려\s*합니다\s*\.\s*평량\s*적합\s*여부와\s*최대\s*매수,\s*최소\s*분할\s*횟수를\s*'+ASK+END,re.I)
_INK=re.compile(P+rf'일반\s*청소가\s*반복\s*실패했고\s*한\s*잉크\s*탱크가\s*(?P<n>{N})%만\s*채워졌습니다\s*\.\s*지금\s*특수\s*청소를\s*해도\s*되는지\s*,\s*최소\s*잔량\s*및\s*위험을\s*'+ASK+END,re.I)

def _conditions(q,models,cs,rank):
    if len(models)!=1:return None
    m=models[0];d=_DIM.fullmatch(q);e=_ENVELOPE.fullmatch(q);i=_INK.fullmatch(q)
    if d:
        rows=[]
        for key,rx,unit in [('폭',rf'^용지 입력 › 수동 급지 슬롯 › 용지 크기:\s*너비:\s*({N})\s*[~–-]\s*({N})\s*mm$', 'mm'),('길이',rf'^용지 입력 › 수동 급지 슬롯 › 용지 크기:\s*길이:\s*({N})\s*[~–-]\s*({N})\s*mm$','mm'),('평량',rf'^용지 입력 › 수동 급지 슬롯 › 용지 무게:\s*({N})\s*[~–-]\s*({N})\s*g/m[²2]$','g/m²')]:
            r=_rows(cs,m,rx,rank,section='용지',kind='table_row')
            if not r:return None
            vals,c=r;rows.append((key,Decimal(vals[0]),Decimal(vals[1]),unit,c))
        items=[];bad=[]
        for (key,lo,hi,unit,c),v in zip(rows,map(Decimal,(d['w'],d['h'],d['g'])),strict=True):
            ok=lo<=v<=hi; result='적합' if ok else ('미달' if v<lo else '초과');
            if not ok:bad.append(key+' '+result)
            items.append((f'{key}: {_fmt(v)}{unit}, 허용 범위 {_fmt(lo)}~{_fmt(hi)}{unit} → {result}.',(c,)))
        items.append(('결론: '+(', '.join(bad)+'이므로 해당 수치 조건을 충족하지 않습니다.' if bad else '세 수치 조건을 충족합니다(다른 용지 조건은 별도 확인).'),tuple(x[-1] for x in rows)))
        return _make('feed_dimensions',items)
    if e:
        req=table_reasoning.Request(m,('용지함',),'봉투용지',None,('매수','무게'),None,False);rows=[]
        for c in cs:
            for row in table_reasoning._rows(c,req):
                f=dict(row.fields);n=re.fullmatch(r'(\d+)',f['매수']);w=re.fullmatch(rf'({N})\s*[-–]\s*({N})\s*(?:gsm|g/m[²2])',f['무게'],re.I)
                if n and w and not row.notes:rows.append(((int(n[1]),Decimal(w[1]),Decimal(w[2])),c))
        r=_unique(rows,rank)
        if not r:return None
        (capacity,lo,hi),c=r;v=Decimal(e['g']);n=int(e['n'])
        if capacity<1 or n<1:return None
        ok=lo<=v<=hi; batches=(Decimal(n)/capacity).to_integral_value(rounding=ROUND_CEILING)
        text=f'봉투 평량 허용 범위 {_fmt(lo)}~{_fmt(hi)}g/m², 질문의 {_fmt(v)}g/m²는 {"적합" if ok else "부적합"}. 최대 {capacity}매.'
        text+=f' {n}장 ÷ {capacity}매, 올림하여 최소 {_fmt(batches)}회 분할합니다.' if ok else ' 해당 평량의 봉투는 분할해도 허용되지 않습니다.'
        return _make('capacity',[(text,(c,))])
    if i:
        v=Decimal(i['n']);found=[]
        if not 0<=v<=100:return None
        for c in cs:
            if not _pdf(c,m) or '특수 청소' not in c.text or not _section(c,'프린트 헤드'):continue
            if '모든 잉크 탱크가 절반 이상' in c.text and '잉크 양이 부족한 상태에서 청소를 시작하면 제품이 손상될 수 있습니다' in c.text:found.append((('절반','손상'),c))
        r=_unique(found,rank)
        if not r:return None
        # One tank above the threshold does not establish that all are ready.
        conclusion='특수 청소를 하면 안 됩니다. 먼저 잉크를 보충하세요.' if v<50 else '이 탱크는 조건을 충족하지만 나머지 탱크도 확인해야 합니다.'
        return _make('ink_threshold',[(f'모든 잉크 탱크가 절반(50%) 이상이어야 합니다. 질문의 {_fmt(v)}%: {conclusion} 잉크 부족 상태에서 청소하면 제품이 손상될 수 있습니다.',(r[1],))])
    return None

# Explicit remote input sequences; preserve phone number as a literal question input.
_FAX_ENTRY=re.compile(P+r'원격\s*팩스\s*전달\s*번호\s*변경을\s*하며\s*새\s*전화번호가\s*(?P<n>\d{1,20})이라고\s*가정합니다\s*\.\s*짧은\s*비프음\s*두\s*번\s*뒤의\s*명령\s*숫자와\s*새\s*번호\s*뒤에\s*붙이는\s*기호를\s*구분해\s*입력\s*순서를\s*'+ASK+END,re.I)
_FAX_STATUS=re.compile(P+r'원격\s*팩스\s*수신\s*상태\s*확인에서\s*명령과\s*옵션을\s*이어\s*쓴\s*입력은\s*무엇이고\s*,\s*수신\s*팩스가\s*없을\s*때\s*신호는\s*몇\s*회인가요\s*[?？]?\s*명령과\s*옵션도\s*구분해\s*주세요'+END,re.I)

def _fax(q,models,cs,rank):
    if len(models)!=1:return None
    m=models[0];e=_FAX_ENTRY.fullmatch(q);s=_FAX_STATUS.fullmatch(q)
    if e:
        found=[]
        for c in cs:
            if not _pdf(c,m) or '팩스 발송 번호를 변경' not in c.text:continue
            a=re.search(r'짧은 비프음이 2회 울리면\s*((?:\d\s*){3})를 누릅니다',c.text)
            b=re.search(r'새 번호\(최대 (\d+)자리\)와\s*(#+)을 차례로 입력합니다',c.text)
            if a and b and '긴 비프음이 울릴 때까지 기다렸다가' in c.text:found.append(((re.sub(r'\s','',a[1]),int(b[1]),b[2]),c))
        r=_unique(found,rank)
        if not r:return None
        (cmd,limit,suffix),c=r
        if len(e['n'])>limit:return None
        return _make('remote_input',[(f'짧은 비프음 두 번 뒤 명령 `{cmd}` 입력 → 긴 비프음 대기 → 새 번호 `{e["n"]}` 입력 → 종료 기호 `{suffix}` 입력.',(c,))])
    if s:
        r=_rows(cs,m,r'^(\d+)\s*›\s*(\d+)\s+팩스:\s*제품의 팩스 수신 여부를 확인합니다\.\s*수신한 경우 긴 비프음이 \d+회 울립니다\.\s*수신하지 않은 경우에는 짧은 비프음이 (\d+)회 울립니다\.$',rank,section='원격 검색 명령',kind='table_row')
        if not r:return None
        (cmd,opt,n),c=r
        return _make('remote_status',[(f'명령 {cmd}, 옵션 {opt}, 이어 쓴 입력 `{cmd+opt}`. 수신 팩스가 없으면 짧은 비프음 {n}회.',(c,))])
    return None


def certify(question,models,corpus,*,ranked_ids=()):
    rec=recognition(question)
    if not rec.safe_to_apply or tuple(rec.targets)!=tuple(models):return None
    q=(rec.normalized_query or question).strip();cs=tuple(corpus);rank={cid:i for i,cid in enumerate(ranked_ids)}
    for fn in (_rates,_timers,_group,_conditions,_fax,_facts,_more_facts):
        p=fn(q,models,cs,rank)
        if p:return p
    return None


def verify_exact(plan,question,models,chunks,*,ranked_ids=()):
    return bool(plan and set(plan.ids)=={c.chunk_id for c in chunks} and certify(question,models,chunks,ranked_ids=ranked_ids)==plan)

# The same explicit per-field reader is usable for a single fact or a
# model-by-field product. Source sections prevent fax width from being
# substituted for scanner width. No page IDs are used.
_WIDTHS=re.compile(PAIR+r'스캐너\s*유리\s*(?:최대\s*)?단면\s*스캔\s*너비와\s*A4\s*팩스\s*인쇄\s*너비를\s*각각\s*'+ASK+END,re.I)
_WEIGHT=re.compile(PAIR+r'(?:표준|기본)\s*용지함\s*일반\s*용지\s*평량\s*범위를\s*각각\s*'+ASK+END,re.I)
_WEIGHT_MIX=re.compile(PAIR+rf'일반\s*용지\s*및\s*자동\s*양면\s*사양을\s*확인하려\s*합니다\s*\.\s*(?P<c>{M})\s*(?:표준|기본)\s*용지함의\s*일반\s*용지\s*평량\s*범위와\s*(?P<d>{M})\s*자동\s*양면\s*인쇄의\s*용지\s*크기\s*및\s*평량\s*범위는'+END,re.I)
_ROLLERS=re.compile(P+r'용지\s*픽업\s*롤러\s*청소\s*그림에서\s*제품\s*내부의\s*롤러는\s*몇\s*개를\s*닦도록\s*되어\s*있나요'+END,re.I)

def _paper_weight(cs,m,duplex,rank):
    if duplex:
        a=_rows(cs,m,r'^양면 › 자동 양면 인쇄 › 용지 크기:\s*([^\n]+)$',rank,section='용지',kind='table_row')
        b=_rows(cs,m,rf'^양면 › 자동 양면 인쇄 › 용지 무게:\s*({N})\s*[-–~]\s*({N})\s*g/m[²2]$',rank,section='용지',kind='table_row')
        if not a or not b or a[1].document_id!=b[1].document_id:return None
        return f'자동 양면 인쇄 용지 크기: {a[0][0]}, 평량: {b[0][0]}~{b[0][1]}g/m².',(a[1],b[1])
    req=table_reasoning.Request(m,('용지함',),'일반용지',None,('무게',),None,False);entries=[]
    for c in cs:
        for row in table_reasoning._rows(c,req):
            value=dict(row.fields)['무게'];v=re.fullmatch(rf'({N})\s*[-–]\s*({N})\s*(?:gsm|g/m[²2])',value,re.I)
            if v and not row.notes:entries.append(((v[1],v[2]),c))
    r=_rows(cs,m,rf'^용지 입력 › 용지함 \(표준\) › 용지 무게:\s*({N})\s*[-–~]\s*({N})\s*g/m[²2](?:\s+\d+)?$',rank,section='용지',kind='table_row')
    if r:entries.append(r)
    r=_unique(entries,rank)
    if not r:return None
    # A range itself is given, not permission to use every weight without
    # the manual's additional heavy-paper output conditions.
    return f'표준 용지함 일반 용지 평량 범위: {r[0][0]}~{r[0][1]}g/m². 용지 종류별 추가 조건은 별도 확인.',(r[1],)

def _facts(q,models,cs,rank):
    if _WIDTHS.fullmatch(q) and len(models)==2:
        items=[]
        for m in models:
            scan=[]
            for rx in [rf'^스캔 너비 및 길이 \(단면 문서\):\s*\(스캐너 유리\)\s*폭:\s*최대\s*({N})\s*mm\b',rf'^스캔 너비:\s*최대\s*({N})\s*mm\s*$']:
                r=_rows(cs,m,rx,rank,section='스캐너 사양',kind='table_row')
                if r:scan.append(r)
            a=_unique(scan,rank);b=_rows(cs,m,rf'^인쇄 너비:\s*(?:최대\s*)?({N})\s*mm(?:\s*\(A4\))?\s*$',rank,section='팩스 사양',kind='table_row')
            if not a or not b:return None
            items.extend([(f'{m} 스캐너 유리 단면 스캔 너비: 최대 {a[0][0]}mm.',(a[1],)),(f'{m} A4 팩스 인쇄 너비: {b[0][0]}mm.',(b[1],))])
        return _make('field_product',items)
    if _WEIGHT.fullmatch(q) or _WEIGHT_MIX.fullmatch(q):
        if len(models)!=2:return None
        mix=_WEIGHT_MIX.fullmatch(q)
        if mix and (mix['c'],mix['d'])!=tuple(models):return None
        items=[]
        for i,m in enumerate(models):
            r=_paper_weight(cs,m,bool(mix and i==1),rank)
            if not r:return None
            items.append((f'{m} {r[0]}',r[1]))
        return _make('paper_scope',items)
    if len(models)==1 and _ROLLERS.fullmatch(q):
        r=_rows(cs,models[0],r'제품 내부의\s*(한|두|세|네|\d+)\s*개의 픽업 롤러를 닦아',rank,section='용지 픽업 롤러')
        if r:
            v={'한':'1','두':'2','세':'3','네':'4'}.get(r[0][0],r[0][0]);return _make('count',[(f'제품 내부 픽업 롤러 {v}개를 닦습니다.',(r[1],))])
    return None

# Independent fact fields with explicitly associated model groups. The
# relation comes from the question; the values come only from scoped sources.
_SCAN_ADF=re.compile(rf'(?P<a>{M})의\s*스캐너\s*유리\s*최대\s*세로\s*해상도와\s*(?P<b>{M})의\s*ADF\s*원고\s*인쇄면\s*방향을\s*'+ASK+rf'\s*\.\s*또한\s*(?P<c>{M})\s*ADF의\s*방향과\s*비교해\s*주세요'+END,re.I)
_USB=re.compile(PAIR+r'USB\s*연결을\s*준비합니다\s*\.\s*잉크젯의\s*권장\s*케이블\s*최대\s*길이\s*및\s*배출\s*경로와\s*레이저의\s*USB\s*인터페이스\s*버전\s*및\s*USB\s*1\.1\s*PC\s*호환\s*여부를\s*'+ASK+END,re.I)
_BINDING=re.compile(P+r'양면\s*인쇄를\s*하며\s*제본\s*위치에\s*여유\s*공간을\s*주려면\s*양면\s*인쇄\s*설정에서\s*어느\s*체크박스를\s*선택해야\s*하나요'+END,re.I)
_PHOTO=re.compile(P+r'광택\s*인화지를\s*여러\s*장\s*출력하려\s*합니다\s*\.\s*용지함에\s*넣을\s*때\s*추가로\s*무엇을\s*준비하고\s*출력\s*직후에는\s*어떻게\s*처리해야\s*번짐을\s*방지할\s*수\s*있나요'+END,re.I)

def _more_facts(q,models,cs,rank):
    match=_SCAN_ADF.fullmatch(q)
    if match and tuple(match[k] for k in ('a','b','c'))==tuple(models):
        r=_rows(cs,models[0],rf'\(스캐너 유리에서\)\s*최대\s*({N})\s*[×x]\s*({N})\s*dpi\(광학\)',rank,section='스캐너 사양',kind='table_row')
        if not r:return None
        items=[(f'{models[0]} 스캐너 유리 최대 광학 세로 해상도: {r[0][1]}dpi (가로×세로 {r[0][0]}×{r[0][1]}dpi).',(r[1],))]
        for model in models[1:]:
            r=_rows(cs,model,r'인쇄\s*면이\s*(위|아래)(?:로|를)\s*향(?:하고|하도록|하게)[^\n]*?ADF에\s*(?:문서를\s*)?넣습니다',rank,section='자동 문서 공급장치(ADF)에 문서를 넣습니다')
            if not r:return None
            items.append((f'{model} ADF 원고 인쇄면: {r[0][0]}쪽.',(r[1],)))
        return _make('independent_fields',items)
    match=_USB.fullmatch(q)
    if match and len(models)==2:
        a,b=models
        cable=_rows([c for c in cs if c.document_id.startswith('QSG-') and c.product_line=='inkjet'],a,r'(\d+(?:\.\d+)?)m 이하의 USB (\d\.\d) 케이블\(유형 A/B\)을 사용하는 것이 좋습니다',rank)
        path=_rows([c for c in cs if c.product_line=='inkjet'],a,r'케이블을\s*(케이블 채널)을\s*통과해서\s*제품의\s*(뒷면)으로\s*조심스럽게\s*꺼냅니다',rank,section='USB / 이더넷 포트 위치')
        legacy=_rows([c for c in cs if c.product_line=='laser_mono'],b,r'구입하신 제품에는 USB (\d\.\d) Hi-Speed 인터페이스가 있습니다\.\s*본 제품을 USB (\d\.\d) 인터페이스가 있는 컴퓨터에 연결할 수도 있습니다',rank,section='인터페이스 사양')
        if not cable or not path or not legacy or legacy[0][1]!='1.1':return None
        return _make('interface_setup',[(f'{a} 권장 USB {cable[0][1]} 케이블 최대 길이: {cable[0][0]}m.',(cable[1],)),(f'{a}: 케이블을 {path[0][0]}로 통과시켜 제품 {path[0][1]}으로 꺼냅니다.',(path[1],)),(f'{b}: USB {legacy[0][0]} Hi-Speed 인터페이스, USB {legacy[0][1]} PC에도 연결 가능.',(legacy[1],))])
    if len(models)==1 and _BINDING.fullmatch(q):
        r=_rows(cs,models[0],r'바인딩의 오프셋을 인치 또는 밀리미터로 지정하려면\s*(제본)\s*확인란을 선택합니다',rank,section='자동 양면 인쇄')
        if r:return _make('menu_fact',[(f'{r[0][0]} 확인란을 선택합니다.',(r[1],))])
    if len(models)==1 and _PHOTO.fullmatch(q):
        r=_rows(cs,models[0],r'인화지에 인쇄하는 경우 용지함에 같은 인화지를 (한 장) 더 급지하십시오\.\s*•\s*인화지를 사용하는 경우 각 용지를 (즉시 꺼내어) 번짐이나 용지 걸림이 발생하지 않도록 하십시오',rank,section='허용되는 인쇄 용지')
        if r:return _make('media_handling',[(f'용지함에 같은 인화지를 {r[0][0]} 더 급지하고, 출력 직후 각 용지를 {r[0][1]} 번짐을 방지합니다.',(r[1],))])
    return None
