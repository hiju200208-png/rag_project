"""Independent synthetic facts: no evaluation IDs, gold labels or API."""
from dataclasses import replace
from types import ModuleType, SimpleNamespace
import sys
import pytest
from src.common import config, request_budget, usage_audit
from src.common.schemas import Status
from src.generation import answer, derived_reasoning as dr
from src.retrieval import telemetry
from test_day4_runtime_candidate import candidate, chunk, fake_retrieval, MockSDK, MODEL

OTHER='DCP-T730DW'
ENERGY=f'{MODEL} 절전 모드로 3시간 사용하면 전력량은 얼마인가요?'
COMPARE=f'{MODEL}와 {OTHER}의 중량 차이는 얼마인가요?'
KEYS=f'{MODEL} USB에서 사진 번호 13번부터 27번까지 인쇄하려면 입력할 키는 알려 주세요.'

def spec(n,text,model=MODEL,doc='MAN-SYNTHETIC',page=1,kind='table_row'):
    return chunk(n,text,page=page,kind=kind).model_copy(update={'applicable_models':[model], 'document_id':doc,'chunk_id':f'{doc}#p{page}#{n:02}','section':'부록 > 사양 › 일반 사양'})

def power(value='3.6',refs='',mode='절전',n=1):
    return spec(n,f'소비 전력{refs}: {mode}: 약 {value} W')

def symbol_source():
    return chunk(2,'다이얼 패드를 사용하여 인쇄할 이미지 번호를 입력합니다. 하이픈의 경우 * 키 또는 쉼표의 경우 # 키를 사용하여 한 번에 여러 번호를 입력합니다. 인쇄할 이미지 번호로 최대 12자(쉼표 및 하이픈 포함)를 입력합니다.',kind='procedure')

@pytest.mark.parametrize('value,expected',[('3.6','10.8'),('2.5','7.5'),('0.4','1.2')])
def test_energy_exact(value,expected):
    c=power(value);p=dr.certify(ENERGY,[MODEL],[c]);assert p and f'{expected} Wh' in p.text
    assert dr.verify_exact(p,ENERGY,[MODEL],[c]);assert not dr.verify_exact(replace(p,text=p.text.replace(expected,'999')),ENERGY,[MODEL],[c])

def test_energy_units_and_multiple_operands():
    q=f'{MODEL} 절전 모드로 30분과 대기 모드로 2시간 사용하면 총 전력량은 kWh로 얼마인가요?'
    p=dr.certify(q,[MODEL],[power('4'),power('6',mode='대기',n=2)])
    assert p and '0.014 kWh' in p.text and '÷ 1000' in p.text and len(p.ids)==2

def test_power_footnote_unique_or_reject():
    c=power(refs=' 2');note=spec(2,'2 제품을 USB 인터페이스에 연결한 상태로 측정한 것입니다.',page=2,kind='text')
    assert not dr.certify(ENERGY,[MODEL],[c]);p=dr.certify(ENERGY,[MODEL],[c,note]);assert p and len(p.ids)==2 and 'USB' in p.text
    conflict=spec(3,'2 제품을 무선으로 연결한 상태로 측정한 것입니다.',page=2,kind='text');assert not dr.certify(ENERGY,[MODEL],[c,note,conflict])

@pytest.mark.parametrize('q',[ENERGY+' 온도도 알려 주세요.',ENERGY.replace('3시간','0시간'),ENERGY.replace('절전','최대 절전')])
def test_unresolved_energy(q): assert not dr.certify(q,[MODEL],[power()])

def test_conflicting_power_and_scope():
    assert not dr.certify(ENERGY,[MODEL],[power(),power('7',n=2)])
    assert not dr.certify(ENERGY,[MODEL],[power().model_copy(update={'applicable_models':[OTHER]})])
    assert not dr.certify(ENERGY,[MODEL],[power().model_copy(update={'text':'소비 전력: 절전: 3.6 W 및 조건 불명'})])

def test_cross_manual_comparison_and_unit_conversion():
    a=spec(1,'중량: 12 kg');b=spec(2,'중량: 8000 g',OTHER,'MAN-OTHER')
    p=dr.certify(COMPARE,[MODEL,OTHER],[a,b]);assert p and '4 kg' in p.text and len(p.ids)==2
    assert dr.verify_exact(p,COMPARE,[MODEL,OTHER],[a,b]);assert not dr.verify_exact(p,COMPARE,[MODEL,OTHER],[a])
    assert not dr.certify(COMPARE,[MODEL,OTHER],[a,b.model_copy(update={'text':'중량 (비품 포함): 8000 g'})])
    assert not dr.certify(COMPARE,[MODEL,OTHER],[a,b,spec(3,'중량: 9 kg',OTHER,'MAN-OTHER')])

def test_keys_question_inputs_not_source_examples():
    c=symbol_source();p=dr.certify(KEYS,[MODEL],[c]);assert p and '`13*27`' in p.text
    q=KEYS.replace('13번부터 27번까지','13번과 27번');p=dr.certify(q,[MODEL],[c]);assert p and '`13#27`' in p.text
    assert not dr.verify_exact(replace(p,text=p.text.replace('13#27','13*27')),q,[MODEL],[c])
    assert not dr.certify(KEYS,[MODEL],[c.model_copy(update={'text':c.text.replace('12자','2자')})])
    assert not dr.certify(KEYS+' 해상도도 알려 주세요.',[MODEL],[c])

@pytest.mark.parametrize('text,expected',[('제공된 공식 설명서에서는 질문에 대한 답을 확인할 수 없습니다.',True),('공식 문서에서 확인할 수 없습니다.',True),('이 기능은 지원되지 않습니다.',False),('오류 메시지: 공식 문서에서 확인할 수 없습니다.',False),('공식 문서에서 확인할 수 없습니다. USB는 지원합니다.',False)])
def test_unknown_status(text,expected):assert dr.pure_unknown(text)==expected

@pytest.mark.parametrize('q,c',[(ENERGY,power()),(KEYS,symbol_source())])
def test_single_generation_and_no_legacy_bypass(candidate,monkeypatch,tmp_path,q,c):
    import src.retrieval as pkg
    distract=chunk(9,'다른 정보 '*200);items=[distract,c];fake_retrieval(monkeypatch,items)
    fake=ModuleType('src.retrieval.runtime');fake.store=lambda:SimpleNamespace(all=lambda:items,get_many=lambda ids:[{x.chunk_id:x for x in items}[i] for i in ids]);monkeypatch.setitem(sys.modules,'src.retrieval.runtime',fake);monkeypatch.setattr(pkg,'runtime',fake,raising=False)
    monkeypatch.setitem(config.GENERATION,'day4_derived_reasoning',True);monkeypatch.setitem(config.GENERATION,'day4_fast_recovery',False)
    sdk=MockSDK(['INSUFFICIENT_EVIDENCE']);monkeypatch.setattr(answer,'_client',lambda:sdk)
    with request_budget.capture(seconds=15),telemetry.capture(),usage_audit.capture('test',path=tmp_path/'audit',store=lambda x:None):
        result=answer.answer(q)
    assert len(sdk.calls)==1 and result.status==Status.ANSWERED and result.citations[0].chunk_id==c.chunk_id

def test_three_model_sum_and_range():
    third='DCP-T530DW'
    models=[MODEL,OTHER,third]
    a=spec(1,'중량: 12 kg');b=spec(2,'중량: 8000 g',OTHER,'MAN-OTHER');c=spec(3,'중량: 6 kg',third,'MAN-THIRD')
    q=f'{MODEL}, {OTHER}, {third}의 중량 합계는 얼마인가요?'
    p=dr.certify(q,models,[a,b,c]);assert p and '26 kg' in p.text and len(p.ids)==3
    assert dr.verify_exact(p,q,models,[a,b,c]);assert not dr.certify(q,models,[a,b])
    q=q.replace('합계','최댓값과 최솟값의 차이');p=dr.certify(q,models,[a,b,c]);assert p and '6 kg' in p.text
    assert not dr.certify(q.replace('최댓값과 최솟값의 차이','차이'),models,[a,b,c])
