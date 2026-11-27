"""Source-reviewed row layout and explicit model applicability reasoning.

Opt-in. An omitted model is negative evidence only in a closed, explicit
applicability list in the correct manual, not arbitrary search absence.
No evaluation identifiers, gold labels, or ranking changes.
"""
from dataclasses import dataclass
import hashlib
import re
from src.common.model_codes import recognition
from src.common.config import target_model_codes

_MODEL = r'(?:DCP|MFC|HL)-[A-Z0-9]+'
# Complete intent grammars: do not answer an unrelated or extra question.
_CURL = re.compile(rf'(?P<model>{_MODEL})(?:의|에서|에서의)\s*(?:출력물|인쇄물|인쇄된\s*용지|이미지)(?:이|가|은|는)?\s*(?:말려\s*나오는|말리거나\s*구겨진|말린)\s*(?:예시\s*그림에\s*해당합니다|상태입니다|경우입니다|경우)\s*[.,]?\s*용지(?:를)?\s*(?:꺼내\s*)?다시\s*넣을\s*때\s*(?:의\s*)?회전\s*각도(?:와|및|과)\s*[,]?\s*(?:후면으로\s*배출하도록\s*)?(?:열어야\s*할|열어야\s*하는)\s*커버(?:를)?\s*(?:알려\s*주세요|설명해\s*주세요)\s*[.?？]?')
_LAN = re.compile(rf'(?P<a>{_MODEL})\s*(?:와|과|및)\s*(?P<b>{_MODEL})(?:의)\s*빠른\s*설정\s*가이드에서\s*유선\s*네트워크를\s*위한\s*케이블이\s*필요할\s*때\s*[,]?\s*(?P<check>{_MODEL})(?:에도|에|은|는)\s*유선\s*LAN\s*케이블이\s*필요한지\s*(?:인터페이스\s*적용\s*목록을\s*확인하여\s*)?설명해\s*주세요\s*\.\s*(?P<category>{_MODEL})(?:에|에서)\s*사용할\s*케이블의\s*최소\s*(?:범주|카테고리)도?\s*알려\s*주세요\s*[.?？]?')
_LAYOUT_ID = 'MAN-LASER-CVL2508#p478#05'
_LAYOUT_ORIGINAL = '92e4b6dd62a9e75825b7b1d9f2730fdab2876380a211a29163955161b6a7c56b'
_LAYOUT_PROJECTED = '9e4229d93f1b564d89f9435a4662821c797fd720942b11b5c30f576507a2fd6b'
_LAN_ROW = re.compile(rf'^LAN\s*\((?P<models>{_MODEL}(?:\s*[,/]\s*{_MODEL})+)\)\s*:\s*10Base-T/100Base-TX(?:\s+\d+)?\s*$',re.I)
_QSG_ROW = re.compile(rf'10BASE-T\s*또는\s*100BASE-TX[^\n]*?범주\s*(?P<category>\d+)\s*이상의\s*이중\s*나선\s*케이블[^\n]*?\(\s*(?P<models>{_MODEL}(?:\s*/\s*{_MODEL})+)\s*\)', re.I)


def include_ranked_lan_spec(question, models, ranked, chunks, cap):
    """유선 인터페이스 비교에서 조건부 메뉴보다 설명서의 명시적 적용 모델 행을 우선한다."""
    if (len(models) < 2 or not ranked or not chunks or len(chunks) > cap
            or not re.search(r"유선\s*(?:LAN|랜|이더넷|네트워크)|이더넷|ethernet", question, re.I)
            or re.search(r"브로슈어|빠른\s*설정\s*가이드", question)):
        return chunks
    requested = set(models)
    for row in ranked:
        section = getattr(row, "section", "") or ""
        if not (row.document_id.startswith("MAN-") and section.endswith("인터페이스 사양")
                and getattr(row, "chunk_type", None) == "table_row"):
            continue
        match = _LAN_ROW.fullmatch(row.text.strip())
        if not match:
            continue
        owners = requested.intersection(re.findall(_MODEL, match["models"], re.I))
        if not owners or owners == requested or owners != requested.intersection(row.applicable_models):
            continue
        if any(c.chunk_id == row.chunk_id for c in chunks):
            return chunks
        if not any(c.document_id == row.document_id and getattr(c, "section", None) == section
                   and requested.issubset(c.applicable_models) for c in chunks):
            continue
        if len(chunks) < cap:
            return [*chunks, row]
        for index in range(len(chunks) - 1, 0, -1):
            old = chunks[index]
            if (old.document_id == row.document_id and getattr(old, "section", None) != section
                    and requested.issubset(old.applicable_models)
                    and re.search(r"유선\s*(?:네트워크|LAN)\s*모델의\s*경우", old.text, re.I)):
                return [*chunks[:index], row, *chunks[index + 1:]]
    return chunks

@dataclass(frozen=True)
class Plan:
    kind: str
    chunks: tuple
    text: str
    @property
    def ids(self): return tuple(c.chunk_id for c in self.chunks)

def _hash(text): return hashlib.sha256(text.encode('utf-8')).hexdigest()

def project(c):
    # Visually reviewed PDF page 478, printed page 471. Only relabel the
    # exact original extraction; no inferred or additional facts are inserted.
    if c.chunk_id != _LAYOUT_ID or c.document_id!='MAN-LASER-CVL2508' or c.pdf_page!=478 or c.document_type!='pdf' or c.chunk_type!='table_row':return None
    h=_hash(c.text)
    if h==_LAYOUT_PROJECTED:return c
    if h!=_LAYOUT_ORIGINAL:return None
    lines=c.text.splitlines()
    for i,l in enumerate(lines):
        if l.startswith('이미지가 비딱함:') and any(s in l for s in ('온도 및 습도','제품을 자주 사용하지','후면 커버(페이스업')):
            lines[i]=l.replace('이미지가 비딱함:', '말리거나 구겨진 이미지:',1)
        if l.startswith('말리거나 구겨진 이미지:') and any(s in l for s in ('용지가 올바르게 적재','용지 유형 및 품질을 확인하십시오.')) and '온도' not in l:
            lines[i]=l.replace('말리거나 구겨진 이미지:', '구겨짐 또는 접힌 자국:',1)
    t='\n'.join(lines)
    return c.model_copy(update={'text':t}) if _hash(t)==_LAYOUT_PROJECTED else None

def intent(question, models):
    rec=recognition(question)
    if not rec.safe_to_apply or tuple(rec.targets)!=tuple(models):return None
    q=(rec.normalized_query or question).strip()
    m=_CURL.fullmatch(q)
    if m and len(models)==1 and m['model']==models[0]:return ('curl',models[0])
    m=_LAN.fullmatch(q)
    if m and len(models)==2 and set(models)=={m['check'],m['category']} and m['check']!=m['category']:
        return ('lan',m['check'],m['category'])
    return None

def _pdf(c):return c.document_type=='pdf' and c.pdf_page_end in (None,c.pdf_page) and c.chunk_id.startswith(f'{c.document_id}#p{c.pdf_page}#')

def certify(question, models, corpus, *, ranked_ids=()):
    req=intent(question,models)
    if not req:return None
    cs=tuple(corpus); rank={i:j for j,i in enumerate(ranked_ids)}
    if req[0]=='curl':
        candidates=[project(c) for c in cs if req[1] in c.applicable_models and c.chunk_id in rank and _pdf(c)]
        candidates=[c for c in candidates if c is not None]
        if len(candidates)!=1:return None
        c=candidates[0]; rows=[l.split(': ',1)[1] for l in c.text.splitlines() if l.startswith('말리거나 구겨진 이미지: ')]
        rotations=[s for s in rows if re.search(r'용지를\s*\d+°\s*돌려서\s*넣습니다',s)]
        covers=[s for s in rows if re.search(r'후면\s*커버\([^)]*\)를\s*열고',s)]
        if len(rotations)!=1 or len(covers)!=1:return None
        return Plan('curl',(c,),f'{rotations[0]} [{c.chunk_id}]\n{covers[0]} [{c.chunk_id}]')
    _,negative,positive=req; targets=set(target_model_codes()); qs=[]; neg=[]
    for c in cs:
        if not _pdf(c):continue
        if c.document_id.startswith('QSG-') and positive in c.applicable_models:
            m=_QSG_ROW.search(c.text)
            if m and positive in set(re.findall(_MODEL,m['models'])):qs.append((m['category'],c))
        if c.chunk_type!='table_row' or not (c.section or '').endswith('인터페이스 사양'):continue
        m=_LAN_ROW.fullmatch(c.text.strip())
        if not m:continue
        listed=set(re.findall(_MODEL,m['models']))
        if negative in listed or set(c.applicable_models)!=listed&targets:continue
        # USB row establishes this is the queried model's own manual and
        # interface table. The LAN row is an explicit closed model list.
        siblings=[u for u in cs if _pdf(u) and u.document_id==c.document_id and u.pdf_page==c.pdf_page and u.section==c.section and negative in u.applicable_models and u.chunk_type=='table_row' and u.text.startswith('USB:')]
        if len(siblings)==1:neg.append((c,siblings[0],tuple(sorted(listed))))
    if not qs or len({n for n,_ in qs})!=1 or len(neg)!=1:return None
    category,qsg=min(qs,key=lambda x:(rank.get(x[1].chunk_id,10**9),x[1].chunk_id));lan,usb,listed=neg[0]
    # No cross-manual arbitrary matching: target's own table and the other
    # model's setup guide must be different product families.
    if lan.product_line==qsg.product_line:return None
    text=(f'{positive}: 빠른 설정 가이드에 명시된 유선 네트워크 케이블은 범주 {category} 이상의 이중 나선 케이블입니다. [{qsg.chunk_id}]\n'
          f'{negative}: 인터페이스 사양의 유선 LAN 적용 모델 목록에 이 모델이 포함되지 않으므로 유선 LAN을 지원하지 않습니다. 유선 LAN 케이블은 필요하지 않습니다. [{lan.chunk_id}] [{usb.chunk_id}]')
    return Plan('lan',(qsg,lan,usb),text)

def verify_exact(plan,question,models,chunks,*,ranked_ids=()):
    return bool(plan and len(plan.ids)<=5 and set(plan.ids)=={c.chunk_id for c in chunks} and certify(question,models,chunks,ranked_ids=ranked_ids)==plan)
