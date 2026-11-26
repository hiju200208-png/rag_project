"""Independent synthetic source/operand tests; no benchmark question data."""
from dataclasses import replace
import pytest
from src.common.schemas import Chunk
from src.common.model_codes import extract
from src.generation import composed_reasoning as r
from test_day4_runtime_candidate import candidate

A='DCP-L2605DW'; B='DCP-L2640DW'; C='DCP-T830DW'
def chunk(i,text,models=(A,),section='부록 > 프린터 사양',kind='table_row'):
    return Chunk(chunk_id=f'MAN-SYNTH#p1#{i:02}',document_id='MAN-SYNTH',applicable_models=list(models),source_url='https://example.test/manual',title='Synthetic',section=section,pdf_page=1,version='fixture',collected_at='fixture',chunk_type=kind,text=text)
def rate(model,a,b=None,i=1):
    body=f'분당 최대 {a}페이지(Letter 크기)' if b is None else f'최대 {a}페이지/분(최대 {b}매/분)(A4 크기)'
    return chunk(i,f'인쇄 속도 1 › {"단면" if b is None else "양면"} 인쇄 ({model}): {body}',(model,))

@pytest.mark.parametrize('pages,minutes',[(22,4),(18,7),(24,9),(40,1)])
def test_rate_is_derived_not_fixed(pages,minutes):
    q=f'{A}가 A4 자동 양면 정격 속도로 {minutes}분간 연속 인쇄한다면 몇 페이지, 실제 종이 몇 장인가요? 준비 시간은 제외합니다.'
    cs=[rate(A,pages,pages//2)];p=r.certify(q,extract(q),cs)
    assert p and f'{pages*minutes}페이지' in p.text and f'{pages*minutes//2}장' in p.text
    assert r.verify_exact(p,q,extract(q),cs)
    assert not r.verify_exact(replace(p,text=p.text+' 999'),q,extract(q),cs)
    assert not r.certify(q,extract(q),[rate(B,pages,pages//2)])
    assert not r.certify(q+' 현재 실제 인쇄량도 알려 주세요.',extract(q),cs)
    assert not r.certify(q,extract(q),cs+[rate(A,pages+2,pages//2+1,2)])
    assert not r.certify(q,extract(q),[rate(A,pages,pages//2+1)])

@pytest.mark.parametrize('v,w,t',[(25,31,2),(19,30,4),(33,21,3)])
def test_comparison_has_correct_model_rate(v,w,t):
    q=f'{A}와 {B}가 Letter 단면 정격 속도로 각각 {t}분 인쇄한다면 출력 페이지 수와 차이는 얼마인가요?'
    cs=[rate(A,v),rate(B,w,i=2)];p=r.certify(q,extract(q),cs)
    assert p and f'{v*t}페이지' in p.text and f'{w*t}페이지' in p.text and f'출력 차이: {abs(v-w)*t}페이지' in p.text
    assert not r.certify(q,extract(q),cs[:1])

@pytest.mark.parametrize('minutes,seconds',[(4,20),(2,15),(7,45)])
def test_timer_conversion(minutes,seconds):
    a='MFC-T930DW';b='MFC-L2885DW';q=f'{a}와 {b}의 LCD 조명타이머 최대 설정 시간을 초로 환산해 차이를 구해 주세요.'
    cs=[chunk(1,f'[조명타이머] [10초], [{minutes}분]',(a,),'LCD 백라이트 On 유지 시간 변경','procedure'),chunk(2,f'[조명타이머] [5초], [{seconds}초]',(b,),'LCD 백라이트 On 유지 시간 변경','procedure')]
    p=r.certify(q,extract(q),cs);assert p and f'{minutes*60}초' in p.text and f'시간 차이: {abs(minutes*60-seconds)}초' in p.text
    assert not r.certify(q,extract(q),[cs[0],cs[1].model_copy(update={'section':'다른 설정'})])

@pytest.mark.parametrize('total,div',[(120,5),(180,9),(144,12)])
def test_nozzle_hypothetical_not_hardware(total,div):
    q=f'{C}의 흑백 프린트 헤드 노즐을 가상의 동일한 크기 {div}개 그룹으로 균등 분할하면 그룹당 몇 개입니까? 실제 구조가 아니라 산술 가정입니다.'
    cs=[chunk(1,f'프린트 헤드 › 흑백: 피에조, {total} 노즐 x 1 포함',(C,),'일반 사양')]
    p=r.certify(q,extract(q),cs);assert p and f'그룹당 {total//div}개' in p.text
    assert not r.certify(q.replace('실제 구조가 아니라 산술 가정입니다.',''),extract(q),cs)

@pytest.mark.parametrize('value,expected',[(45,'하면 안'),(50,'나머지'),(80,'나머지')])
def test_threshold_does_not_assume_other_tanks(value,expected):
    q=f'{C}의 일반 청소가 반복 실패했고 한 잉크 탱크가 {value}%만 채워졌습니다. 지금 특수 청소를 해도 되는지, 최소 잔량 및 위험을 설명해 주세요.'
    cs=[chunk(1,'특수 청소: 모든 잉크 탱크가 절반 이상 채워져있는지 확인하십시오. 잉크 양이 부족한 상태에서 청소를 시작하면 제품이 손상될 수 있습니다.',(C,),'프린트 헤드 세척','procedure')];p=r.certify(q,extract(q),cs)
    assert p and expected in p.text
    assert not r.certify(q,extract(q),[cs[0].model_copy(update={'text':'특수 청소: 잉크를 확인하십시오.'})])

@pytest.mark.parametrize('w,h,g,bad',[(80,125,200,'길이 미달'),(76.2,127,60,'세 수치 조건'),(220,180,250,'폭 초과, 평량 초과')])
def test_three_independent_conditions(w,h,g,bad):
    q=f'{A} 수동 급지에 {w}×{h}mm, {g}g/m² 용지를 쓰려 합니다. 폭·길이·평량 조건을 모두 비교하고 어느 조건이 미달인지 알려 주세요.'
    text='용지 입력 › 수동 급지 슬롯 › 용지 크기: 너비: 76.2~215.9 mm\n용지 입력 › 수동 급지 슬롯 › 용지 크기: 길이: 127~355.6 mm\n용지 입력 › 수동 급지 슬롯 › 용지 무게: 60 - 230 g/m2'
    cs=[chunk(1,text,section='용지 사양')];p=r.certify(q,extract(q),cs);assert p and bad in p.text
    assert not r.certify(q,extract(q),[cs[0].model_copy(update={'text':text.splitlines()[0]})])

@pytest.mark.parametrize('count,capacity',[(21,8),(16,8),(1,7)])
def test_capacity_round_up(count,capacity):
    q=f'{C} 기본 용지함에 85g/m² 봉투 {count}장을 넣으려 합니다. 평량 적합 여부와 최대 매수, 최소 분할 횟수를 알려 주세요.'
    text=f'용지함 (적용 모델: {C})\n용지 크기: 봉투용지(C5, DL)\n용지함 › 용지 종류 봉투용지 › 매수 {capacity} › 무게 75 - 95gsm › 두께 최대 0.52mm'
    cs=[chunk(1,text,(C,),'용지함 용량')];p=r.certify(q,extract(q),cs);assert p and f'최소 {(count+capacity-1)//capacity}회' in p.text
    bad=q.replace('85g','100g');p=r.certify(bad,extract(bad),cs);assert p and '부적합' in p.text and '최소' not in p.text

@pytest.mark.parametrize('phone,cmd,suffix',[('02000123','912','##'),('00123456','953','#')])
def test_remote_input_uses_question_literal(phone,cmd,suffix):
    m='MFC-L2805DW';q=f'{m}에서 원격 팩스 전달 번호 변경을 하며 새 전화번호가 {phone}이라고 가정합니다. 짧은 비프음 두 번 뒤의 명령 숫자와 새 번호 뒤에 붙이는 기호를 구분해 입력 순서를 알려 주세요.'
    text=f'팩스 발송 번호를 변경합니다. 짧은 비프음이 2회 울리면 {" ".join(cmd)}를 누릅니다. 긴 비프음이 울릴 때까지 기다렸다가 새 번호(최대 20자리)와 {suffix}을 차례로 입력합니다.'
    cs=[chunk(1,text,(m,),'원격 팩스','procedure')];p=r.certify(q,extract(q),cs);assert p and f'`{phone}`' in p.text and f'`{cmd}`' in p.text and f'`{suffix}`' in p.text
    assert not r.certify(q,extract(q),[cs[0].model_copy(update={'text':text.replace('긴 비프음이 울릴 때까지 기다렸다가','')})])


@pytest.mark.parametrize("in_rank", [False, True])
def test_runtime_preserves_ranking_and_one_generation(candidate,monkeypatch,tmp_path,in_rank):
    from types import ModuleType,SimpleNamespace
    import sys,src.retrieval as pkg
    from src.common import config,request_budget,usage_audit
    from src.common.schemas import Status
    from src.generation import answer
    from src.retrieval import telemetry
    from test_day4_runtime_candidate import fake_retrieval,MockSDK
    q=f'{A}가 A4 자동 양면 정격 속도로 4분간 연속 인쇄한다면 몇 페이지, 실제 종이 몇 장인가요? 준비 시간은 제외합니다.'
    fact=rate(A,22,11); ranked=[chunk(8,'무관한 원문 '*300),chunk(9,'다른 원문 '*100)]
    if in_rank: ranked.append(fact)
    fake_retrieval(monkeypatch,ranked)
    fake=ModuleType('src.retrieval.runtime');fake.store=lambda:SimpleNamespace(all=lambda:ranked if in_rank else ranked+[fact]);monkeypatch.setitem(sys.modules,'src.retrieval.runtime',fake);monkeypatch.setattr(pkg,'runtime',fake,raising=False)
    monkeypatch.setitem(config.GENERATION,'day4_composed_reasoning',True)
    sdk=MockSDK(['INSUFFICIENT_EVIDENCE']);monkeypatch.setattr(answer,'_client',lambda:sdk)
    with request_budget.capture(seconds=15),telemetry.capture(),usage_audit.capture('test',path=tmp_path/'audit',store=lambda x:None):
        result=answer.answer(q)
    assert len(sdk.calls)==1 and result.status==Status.ANSWERED and '88페이지' in result.answer and '44장' in result.answer
    assert result.retrieved_chunk_ids==[x.chunk_id for x in ranked] and [c.chunk_id for c in result.citations]==[fact.chunk_id]
