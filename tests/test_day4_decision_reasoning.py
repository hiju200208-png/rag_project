from types import ModuleType, SimpleNamespace
import sys
import pytest
from src.common import config, request_budget, usage_audit
from src.common.schemas import Status
from src.generation import answer, decision_reasoning as dr
from src.retrieval import telemetry
from test_day4_runtime_candidate import candidate, chunk, fake_retrieval, MockSDK, MODEL

FAX=f'{MODEL} 원격 팩스 검색 중 팩스 수신 여부만 확인하려고 합니다. 원격 명령 번호 및 옵션 번호를 알려 주시고 수신한 팩스가 없으면 어떤 신호가 울리나요?'
CURL=f'{MODEL}에서 5mm 말린 일반 용지를 사용하려고 합니다. 말림 기준과 위험을 알려 주세요.'

def fax_source(cmd=42,opt=6,count=8):
    return chunk(1,f'원격 명령 › 옵션: 설명\n{cmd} › {opt} 팩스: 제품의 팩스 수신 여부를 확인합니다. 수신한 경우 긴 비프음이 2회 울립니다. 수신하지 않은 경우에는 짧은 비프음이 {count}회 울립니다.')

def curl_source(value=4):
    return chunk(2,f'다음과 같은 종류의 용지는 사용하지 마십시오.\n• 손상되었거나 말렸거나 구겨졌거나 모양이 불규칙한 용지\n1. {value}mm 이상 말리면 용지 걸림이 발생할 수 있습니다.',kind='procedure')

@pytest.mark.parametrize('cmd,opt,count',[(42,6,8),(83,9,5)])
def test_literal_command_and_signal(cmd,opt,count):
    c=fax_source(cmd,opt,count); p=dr.certify(FAX,[MODEL],[c]); assert p and f'{cmd} › {opt}' in p.text and f'{count}회' in p.text and '긴 비프음' not in p.text
    assert answer._claims_are_grounded(p.text,[MODEL],[c])
    pos=dr.certify(FAX.replace('없으면','있으면'),[MODEL],[c]);assert pos and '긴 비프음이 2회' in pos.text

@pytest.mark.parametrize('q',[FAX+' 그리고 비밀번호는?',FAX.replace('수신 여부','전송 여부'),CURL+' 습도도 알려 주세요',CURL.replace('5mm','0mm')])
def test_unconsumed(q):
    assert not dr.certify(q,[MODEL],[fax_source(),curl_source()])

def test_curl_boundaries_and_conflict():
    c=curl_source();p=dr.certify(CURL,[MODEL],[c]);assert p and '4mm' in p.text and answer._claims_are_grounded(p.text,[MODEL],[c])
    assert dr.certify(CURL.replace('5mm','4mm'),[MODEL],[c])
    assert not dr.certify(CURL.replace('5mm','3mm'),[MODEL],[c])
    assert not dr.certify(CURL,[MODEL],[c,curl_source(6).model_copy(update={'chunk_id':'MAN-SYNTHETIC#p1#03'})])
    assert not dr.certify(CURL,[MODEL],[c.model_copy(update={'applicable_models':['DCP-T730DW']})])
    assert not dr.certify(CURL,[MODEL],[c.model_copy(update={'text':'4mm 이상 말리면 용지 걸림이 발생할 수 있습니다.'})])

@pytest.mark.parametrize('question,source',[(FAX,fax_source()),(CURL,curl_source())])
def test_one_sdk_call(candidate,monkeypatch,tmp_path,question,source):
    import src.retrieval as pkg
    distract=chunk(9,'설명서 '+('다른 정보 '*200)); items=[distract,source]
    fake_retrieval(monkeypatch,items)
    fake=ModuleType('src.retrieval.runtime');fake.store=lambda:SimpleNamespace(all=lambda:items,get_many=lambda ids:[{x.chunk_id:x for x in items}[i] for i in ids]);monkeypatch.setitem(sys.modules,'src.retrieval.runtime',fake);monkeypatch.setattr(pkg,'runtime',fake,raising=False)
    monkeypatch.setitem(config.GENERATION,'day4_condition_reasoning',True);monkeypatch.setitem(config.GENERATION,'day4_fast_recovery',False)
    sdk=MockSDK(['INSUFFICIENT_EVIDENCE']);monkeypatch.setattr(answer,'_client',lambda:sdk)
    with request_budget.capture(seconds=15),telemetry.capture(),usage_audit.capture('test',path=tmp_path/'audit',store=lambda x:None):
        result=answer.answer(question)
    assert len(sdk.calls)==1 and result.status==Status.ANSWERED and result.citations[0].chunk_id==source.chunk_id
