from test_day4_runtime_candidate import candidate
from dataclasses import replace
import pytest
from src.generation import source_scope_reasoning as s
from src.common.schemas import Chunk
from src.common.model_codes import extract

P='DCP-T830DW'; N='HL-L2464DW'
Q=f'{P}와 {N}의 빠른 설정 가이드에서 유선 네트워크를 위한 케이블이 필요할 때, {N}에도 유선 LAN 케이블이 필요한지 인터페이스 적용 목록을 확인하여 설명해 주세요. {P}에 사용할 케이블의 최소 카테고리도 알려 주세요.'

def c(doc,idx,text,models,kind='table_row',family='laser_mono'):
    return Chunk(chunk_id=f'{doc}#p1#{idx:02}',document_id=doc,applicable_models=models,source_url='https://example.test/manual',title='fixture',section='부록 › 인터페이스 사양',pdf_page=1,version='test',collected_at='test',chunk_type=kind,product_line=family,text=text)

def facts(category=7):
    return [c('QSG-X',1,f'10BASE-T 또는 100BASE-TX 고속 이더넷 네트워크용의 직선 범주 {category} 이상의 이중 나선 케이블(포함되지 않음)을 사용하십시오. ({P} / DCP-T835DW)',[P,'DCP-T835DW'],'text','inkjet'),c('MAN-Y',2,'LAN (DCP-L2605DW, MFC-L2805DW): 10Base-T/100Base-TX 3',['DCP-L2605DW','MFC-L2805DW']),c('MAN-Y',3,'USB: 유형: USB Type-B 소켓',[N,'DCP-L2605DW','MFC-L2805DW'])]

@pytest.mark.parametrize('category',[5,7,8])
def test_closed_list_and_literal_category(category):
    rows=facts(category);m=extract(Q);p=s.certify(Q,m,rows);assert p and f'범주 {category} 이상' in p.text and '지원하지 않습니다' in p.text
    assert s.verify_exact(p,Q,m,rows)
    assert not s.verify_exact(replace(p,text=p.text.replace('지원하지','지원')),Q,m,rows)
    assert not s.verify_exact(p,Q,m,rows[:2])


def test_ranked_wired_interface_list_displaces_only_conditional_menu():
    _, lan, usb = facts()
    models = [N, 'DCP-L2605DW']
    menu = usb.model_copy(update={'chunk_id': 'MAN-Y#p9#01', 'section': '설정 메뉴',
                                  'text': '[유선 LAN] (유선 네트워크 모델의 경우): 네트워크 메뉴'})
    selected = [usb, menu]
    ranked = [usb, menu, lan]
    assert s.include_ranked_lan_spec('유선 이더넷 연결이 가능한가요?', models, ranked, selected, 2) == [usb, lan]
    for question in ('무선 LAN 연결 방법은?', '브로슈어의 유선 LAN 비교'):
        assert s.include_ranked_lan_spec(question, models, ranked, selected, 2) == selected
    other = menu.model_copy(update={'text':'사용 절차에서 필요한 다른 근거'})
    assert s.include_ranked_lan_spec('유선 LAN 지원?', models, ranked, [usb,other], 2) == [usb,other]

@pytest.mark.parametrize('mutation',[lambda r:r[:2],lambda r:[r[0],r[1].model_copy(update={'text':r[1].text.replace('MFC-L2805DW',N),'applicable_models':['DCP-L2605DW',N]}),r[2]],lambda r:[r[0],r[1].model_copy(update={'applicable_models':['DCP-L2605DW']}),r[2]],lambda r:[r[0],r[1],r[2].model_copy(update={'section':'다른 절'})],lambda r:[r[0].model_copy(update={'text':r[0].text.replace(P,'DCP-T730DW')}),r[1],r[2]]])
def test_no_negative_inference_from_incomplete_or_wrong_scope(mutation):
    assert not s.certify(Q,extract(Q),mutation(facts()))

def test_unconsumed_intent_and_conflict():
    rows=facts();assert not s.certify(Q+' 속도도 알려 주세요.',extract(Q),rows)
    assert not s.certify(Q,extract(Q),rows+[rows[0].model_copy(update={'chunk_id':'QSG-X#p1#04','text':rows[0].text.replace('범주 7','범주 6')})])
    assert s.project(rows[0]) is None

def test_runtime_one_generation_rank_preserved(candidate,monkeypatch,tmp_path):
    from types import ModuleType,SimpleNamespace
    import sys,src.retrieval as pkg
    from src.common import config,request_budget,usage_audit
    from src.common.schemas import Status
    from src.generation import answer
    from src.retrieval import telemetry
    from test_day4_runtime_candidate import fake_retrieval,MockSDK,chunk
    rows=facts(); ranked=[rows[0],rows[2],chunk(9,'다른 정보 '*300)]
    fake_retrieval(monkeypatch,ranked)
    fake=ModuleType('src.retrieval.runtime');fake.store=lambda:SimpleNamespace(all=lambda:rows+ranked[2:]);monkeypatch.setitem(sys.modules,'src.retrieval.runtime',fake);monkeypatch.setattr(pkg,'runtime',fake,raising=False)
    monkeypatch.setitem(config.GENERATION,'day4_source_scope',True)
    monkeypatch.setitem(config.GENERATION,'day4_fast_recovery',False)
    sdk=MockSDK(['INSUFFICIENT_EVIDENCE']);monkeypatch.setattr(answer,'_client',lambda:sdk)
    with request_budget.capture(seconds=15),telemetry.capture(),usage_audit.capture('test',path=tmp_path/'audit',store=lambda x:None):
        result=answer.answer(Q)
    assert len(sdk.calls)==1 and result.status==Status.ANSWERED
    assert result.retrieved_chunk_ids==[x.chunk_id for x in ranked]
    assert rows[1].chunk_id in {x.chunk_id for x in result.citations}
