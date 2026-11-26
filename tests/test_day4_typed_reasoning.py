from types import ModuleType, SimpleNamespace
import sys
import pytest
from src.common import config, request_budget, usage_audit
from src.common.schemas import Chunk, Status
from src.generation import answer, table_reasoning as tr
from src.retrieval import telemetry
from src.retrieval.lexical_coverage import CoverageIndex
from test_day4_runtime_candidate import candidate, fake_retrieval, MockSDK

MODEL='DCP-T730DW'

def row(tray='용지함', count=31, weight=123, thickness='0.17', model=MODEL, page=1):
    return Chunk(chunk_id=f'MAN-SYNTHETIC#p{page}#01',document_id='MAN-SYNTHETIC',applicable_models=[model], source_url='https://example.test/manual',title='Synthetic',version='test',collected_at='test',pdf_page=page,chunk_type='table_row',text=f'{tray} (적용 모델: {model})\n용지 크기: Photo(10 x 15cm), 인덱스 카드(13 x 20cm)\n{tray} › 용지 종류 인덱스 카드 › 매수 {count} › 무게 최대 {weight}gsm › 두께 최대 {thickness}mm')

Q=f'{MODEL} 13 x 20cm 인덱스 카드를 기본 용지함에 넣으면 최대 몇 장인가요?'

def test_count_and_model_scope():
    c=row(); p=tr.certify(Q,[MODEL],[c]); assert p and '31매' in p.text and p.ids==(c.chunk_id,)
    assert tr.certify(Q,[MODEL],[row(model='DCP-T830DW')]) is None
    assert tr.certify(Q,[MODEL],[c,row(count=32,page=2)]) is None

@pytest.mark.parametrize('q',[Q.replace('13 x 20','10 x 15'),Q+' 그리고 다른 모델도 알려 주세요',Q.replace('기본 용지함','다용도 용지함'),Q.replace('최대','습도가 90%일 때 최대')])
def test_unresolved_question(q):
    assert tr.certify(q,[MODEL],[row()]) is None

def test_two_trays_all_fields():
    q=f'{MODEL} 인덱스 카드를 기본 용지함과 수동 급지 슬롯에 공급할 때 각각 허용되는 최대 무게와 두께는 얼마인가요?'
    c=row(); d=row('수동 급지 슬롯',1,321,'0.31',page=2)
    p=tr.certify(q,[MODEL],[c,d]); assert p and len(p.ids)==2 and '321gsm' in p.text and '0.31mm' in p.text
    assert tr.certify(q,[MODEL],[c]) is None

def test_coverage_no_drop_or_expansion():
    a,b,c=[row(page=i).model_copy(update={'text':t}) for i,t in [(1,'급지 슬롯'),(2,'급지'),(3,'급지 제한')]]
    x=CoverageIndex([a,b,c],[(z.chunk_id,z.text.split()) for z in (a,b,c)],tokenize=str.split)
    # Tiny synthetic corpus cannot satisfy rarity and budget gates; must safely retain baseline.
    assert x.select('급지 제한',[MODEL],[a.chunk_id,b.chunk_id],[a,b],render=lambda cs:' '.join(z.text for z in cs),limit=2).chunks==(a,b)

def test_actual_one_generation(candidate,monkeypatch,tmp_path):
    import src.retrieval as pkg
    c=row(); distract=row('수동 급지 슬롯',1,page=2)
    fake_retrieval(monkeypatch,[distract,c]); fake=ModuleType('src.retrieval.runtime'); fake.store=lambda:SimpleNamespace(all=lambda:[distract,c],get_many=lambda ids:[{x.chunk_id:x for x in [distract,c]}[i] for i in ids]); monkeypatch.setitem(sys.modules,'src.retrieval.runtime',fake);monkeypatch.setattr(pkg,'runtime',fake,raising=False)
    monkeypatch.setitem(config.GENERATION,'day4_typed_tables',True)
    monkeypatch.setitem(config.GENERATION,'day4_lexical_coverage',False)
    monkeypatch.setitem(config.GENERATION,'day4_fast_recovery',False)
    sdk=MockSDK(['근거에서 확인할 수 없습니다.']);monkeypatch.setattr(answer,'_client',lambda:sdk)
    with request_budget.capture(seconds=15),telemetry.capture() as trace,usage_audit.capture('test',path=tmp_path/'audit',store=lambda x:None):
        result=answer.answer(Q); snap=trace.snapshot()
    assert len(sdk.calls)==1
    assert result.status==Status.ANSWERED and '31매' in result.answer
    assert result.citations[0].chunk_id==c.chunk_id
