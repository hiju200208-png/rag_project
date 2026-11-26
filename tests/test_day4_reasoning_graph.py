from dataclasses import replace
import pytest
from src.common.schemas import Chunk
from src.retrieval.reasoning_graph import select

M='HL-L2464DW'; N='DCP-L2605DW'; K='DCP-T830DW'; S='부록 > 사양 › 일반 사양'

def c(i,text,*,page=10,section=S,models=(M,),kind='table_row',doc='DOC'):
    return Chunk(chunk_id=f'{doc}#p{page}#{i:02}',document_id=doc,applicable_models=list(models),source_url='https://example.invalid/'+doc,title=doc,section=section,pdf_page=page,version='v1',collected_at='2026-01-01',chunk_type=kind,text=text)

def render(cs):return '\n'.join(x.chunk_id+' '+x.text for x in cs)
Q=f'{M} 소비 전력 인쇄 값과 측정 조건을 알려 주세요.'

def fixture():
    root=c(1,'소비 전력 (평균) › 인쇄 2: 25 °C에서 약 440 W')
    long=c(2,'제품은 평평한 곳에 설치합니다. '*80,kind='text')
    dup=c(3,'제품은 평평한 곳에 설치합니다. '*40,kind='text')
    note=c(4,'2 표준 시험 방법과 같은 네트워크 연결에서 측정.',page=11)
    return root,long,dup,note

def run(q=Q,models=(M,),transform=None,lookup=None):
    a,b,d,e=fixture()
    if transform:a,b,d,e=transform(a,b,d,e)
    return select(q,models,[a,b,d,e],[a,b,d],render=render,limit=3,lookup=lookup)

def test_explicit_note_and_budget():
    a,b,d,e=fixture(); r=run()
    assert r.chunks==(a,b,e) and r.added==(e.chunk_id,) and r.removed==(d.chunk_id,)
    assert r.edges[0].kind=='numbered_note' and r.after_bytes<=r.before_bytes

@pytest.mark.parametrize('transform',[
    lambda a,b,d,e:(a,b,d,e.model_copy(update={'applicable_models':[N]})),
    lambda a,b,d,e:(a,b,d,e.model_copy(update={'section':'다른 표'})),
    lambda a,b,d,e:(a,b,d,e.model_copy(update={'text':'1 다른 조건.'})),
    lambda a,b,d,e:(a,b,d,e.model_copy(update={'text':e.text+'설명 '*3000})),
    lambda a,b,d,e:(a,b,d,e.model_copy(update={'source_url':'https://other.invalid'})),
    lambda a,b,d,e:(a,b,d.model_copy(update={'text':d.text+'단, 전원은 100 V입니다.'}),e),
    lambda a,b,d,e:(a,b,d,e.model_copy(update={'text':'2. 제품을 켜십시오.'})),
])
def test_reject_wrong_relation_or_budget(transform):assert not run(transform=transform).added

def test_missing_or_ambiguous_note():
    a,b,d,e=fixture(); f=e.model_copy(update={'chunk_id':'DOC#p11#05'})
    assert not select(Q,[M],[a,b,d,e,f],[a,b,d],render=render,limit=3).added
    assert not select(Q,[M],[a,b,d],[a,b,d],render=render,limit=3).added

def test_local_lookup_only_on_missing_explicit_link():
    a,b,d,e=fixture(); calls=[]
    def lookup():calls.append(1);return [a,b,d,e]
    p=select(Q,[M],[a,b,d],[a,b,d],render=render,limit=3,lookup=lookup)
    assert p.added==(e.chunk_id,) and calls==[1]
    calls.clear();p=select(Q,[M],[a,b,d,e],[a,b,d],render=render,limit=3,lookup=lookup)
    assert p.added==(e.chunk_id,) and not calls
    assert not select(Q,[M],[a,b,d],[a,b,d],render=render,limit=3,lookup=lambda:[a,b,d,e,e]).added

def test_two_hop_explicit_reference():
    a,b,d,e=fixture()
    a=a.model_copy(update={'text':'소비 전력 인쇄 값은 시험 조건에 따릅니다. 관련 정보: 시험 방법'})
    e=e.model_copy(update={'section':'부록 > 시험 방법','text':'인쇄 시험은 표준 측정 조건으로 실행합니다. 관련 정보: 측정 환경','chunk_type':'text'})
    f=c(5,'측정 환경은 온도와 습도를 유지합니다.',page=12,section='부록 > 측정 환경',kind='text')
    d2=c(6,b.text[:len(b.text)//2],kind='text')
    p=select(Q,[M],[a,b,d,d2,e,f],[a,b,d,d2],render=render,limit=4)
    assert set(p.added)=={e.chunk_id,f.chunk_id} and len(p.edges)==2 and p.after_bytes<=p.before_bytes
    assert not select(Q,[M],[a,b,d,d2,e],[a,b,d,d2],render=render,limit=4).added
    e2=e.model_copy(update={'text':e.text+' 관련 정보: 다른 시험'})
    assert not select(Q,[M],[a,b,d,d2,e2,f],[a,b,d,d2],render=render,limit=4).added

def test_cross_document_model_requirement():
    a,b,d,_=fixture()
    a=a.model_copy(update={'text':'중량: 12 kg'})
    b=b.model_copy(update={'applicable_models':[N]})
    d=d.model_copy(update={'applicable_models':[N]})
    e=c(4,'중량: 8 kg',models=(N,),doc='OTHER')
    q=f'{M}와 {N}의 중량을 각각 알려 주세요.'
    p=select(q,[M,N],[a,b,d,e],[a,b,d],render=render,limit=3)
    assert p.added==(e.chunk_id,) and len(p.covered)==2
    f=e.model_copy(update={'text':'중량: 9 kg','chunk_id':'OTHER#p10#05'})
    assert not select(q,[M,N],[a,b,d,e,f],[a,b,d],render=render,limit=3).added

def test_ambiguous_or_external_intent_unchanged():
    assert not run(q=f'{M} 소비 전력 인쇄 가격과 측정 조건을 알려 주세요.').added
    assert not run(models=(N,)).added

def test_no_partial_number_duplicate():
    from src.retrieval.ranked_companion import _redundant
    a=c(1,'설명 '*10+'용량 1 0 W',kind='text');b=c(2,'설명 '*10+'용량 10 W',kind='text')
    assert not _redundant(a,[b])

def test_answer_path_keeps_original_rank(monkeypatch,tmp_path):
    from src.common import config, request_budget, usage_audit
    from src.retrieval import telemetry
    from src.generation import answer
    from test_day4_runtime_candidate import fake_retrieval, MockSDK
    a,b,d,e=fixture(); fake_retrieval(monkeypatch,[a,b,d,e])
    for key in ('day4_claim_recovery','day4_fast_recovery','day4_derived_reasoning','day4_condition_reasoning','day4_typed_tables','day4_lexical_coverage'):
        monkeypatch.setitem(config.GENERATION,key,False)
    monkeypatch.setitem(config.GENERATION,'day4_integration',True)
    monkeypatch.setitem(config.GENERATION,'day4_reasoning_graph',True)
    monkeypatch.setitem(config.GENERATION,'max_context_chunks',3)
    for key in ('verified_context_records','verified_context_review','verified_context_fingerprint'):
        monkeypatch.setitem(config.GENERATION,key,'')
    sdk=MockSDK([f'표준 시험 방법과 같은 네트워크 연결에서 측정합니다. [{e.chunk_id}]'])
    monkeypatch.setattr(answer,'_client',lambda:sdk)
    with request_budget.capture(seconds=15),telemetry.capture() as trace,usage_audit.capture('test',path=tmp_path/'audit',store=lambda x:None):
        result=answer.answer(Q);ctx=trace.snapshot()['context']
    assert result.retrieved_chunk_ids==[x.chunk_id for x in [a,b,d,e]]
    assert ctx['top20']==result.retrieved_chunk_ids and ctx['chunk_ids']==[x.chunk_id for x in [a,b,e]]
    assert len(sdk.calls)==1 and e.chunk_id in sdk.calls[0]['messages'][-1]['content']
